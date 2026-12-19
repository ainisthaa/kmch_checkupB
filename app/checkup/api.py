"""HTTP API of the health-checkup booking system. Spec: specs/checkup_system.md (API table).

Patient side: the mini app is not connected to LINE yet, so the patient is identified by the header
X-Line-User-Id that the mini app generates and keeps in the browser (DEMO identity). When LIFF is
connected this header must be replaced by a verified LIFF ID token.
Admin side: session cookie (Redis when it is running, otherwise kept in memory).
"""
from __future__ import annotations

import secrets
import time as _time
from datetime import date

import bcrypt
from bson import ObjectId
from bson.errors import InvalidId
from fastapi import APIRouter, Cookie, Depends, File, Form, Header, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse

from app.checkup import db as dbm
from app.checkup.holidays import auto_years, library_info
from app.checkup import service as svc
from app.checkup_booking import CANCEL_REASONS

router = APIRouter(prefix="/api")
SESSION_TTL = 8 * 3600


def fail(e: svc.BookingError):
    raise HTTPException(e.status, {"code": e.code, "message": e.message})


def oid(s: str) -> ObjectId:
    try:
        return ObjectId(s)
    except (InvalidId, TypeError):
        raise HTTPException(404, {"code": "not_found", "message": "ไม่พบข้อมูล"})


def ctx(request: Request):
    return request.app.state.db, request.app.state.service


# ---------- shared views ----------
def _item_names(db, codes):
    names = {i["code"]: i["name_th"] for i in db.checkup_items.find({"code": {"$in": list(codes)}})}
    return [{"code": c, "name": names.get(c, c)} for c in codes]


def _package_view(db, p):
    return {"code": p["external_package_code"], "name": p["package_name_th"], "price": p.get("price"),
            "is_addon": bool(p.get("is_addon")), "needs_blood": bool(p.get("needs_blood")),
            "requires_fasting": bool(p.get("requires_fasting")), "items": _item_names(db, p["item_codes"])}


def _notes(raw, needs_blood, needs_fasting, session=None):
    n = raw.get("notes", {})
    out = []
    if needs_fasting:
        out.append(n.get("fasting", ""))
    if needs_blood:
        out.append(n.get("blood", ""))
        if session == "PM":
            out.append(n.get("pm_blood", ""))
    return [x for x in out if x]


def _booking_view(db, service, req):
    _, _, _, raw = svc.load_config(db, service)
    pk = list(db.health_packages.find({"external_package_code": {"$in": req.get("package_codes", [])}}))
    starts = {s["name"]: s["start"] for s in raw["sessions"]}
    return {"id": str(req["_id"]), "date": req["requested_datetime"].date().isoformat(), "session": req["session"],
            "session_start": starts.get(req["session"]), "status": req["status"],
            "packages": [p["package_name_th"] for p in pk], "without_package": not req.get("package_codes"),
            "items": _item_names(db, req["item_codes"]),
            "needs_blood": req["needs_blood"], "needs_fasting": req["needs_fasting"],
            "notes": _notes(raw, req["needs_blood"], req["needs_fasting"], req["session"]),
            "has_slip": bool(svc.slip_path(req)),
            "can_cancel": req["status"] != "canceled" and svc.cancellable(db, service, req),
            "created_at": req["created_at"].isoformat(timespec="minutes")}


# ---------- patient (mini app) ----------
def line_id(x_line_user_id: str | None = Header(default=None)) -> str:
    if not x_line_user_id or not 8 <= len(x_line_user_id) <= 100:
        raise HTTPException(401, {"code": "no_identity", "message": "ไม่พบตัวตนผู้ใช้"})
    return x_line_user_id


def patient_dep(request: Request, lid: str = Depends(line_id)) -> dict:
    p = request.app.state.db.patients.find_one({"line_user_id": lid})
    if not svc.is_registered(p):
        raise HTTPException(403, {"code": "not_registered", "message": svc.MESSAGES["not_registered"]})
    return p


@router.get("/health")
def health(request: Request):
    return {"status": "ok", "db_mode": request.app.state.db_mode, "time": dbm.now().isoformat(timespec="seconds")}


@router.get("/me")
def me(request: Request, lid: str = Depends(line_id)):
    db, service = ctx(request)
    p = db.patients.find_one({"line_user_id": lid})
    registered = svc.is_registered(p)
    return {"consented": svc.has_consent(db, lid), "registered": registered,
            "display_name": svc.display_name(p) if registered else None,
            "has_packages": svc.has_packages(db, lid),
            "has_booking": bool(registered and svc.current_booking(db, service, p))}


@router.post("/consent")
def consent(request: Request, body: dict, lid: str = Depends(line_id)):
    """First time in the mini app. Nothing about the person is stored before this."""
    if body.get("consent") is not True:
        raise HTTPException(400, {"code": "bad_input", "message": "ต้องยินยอมให้เก็บข้อมูลก่อนจึงจะใช้บริการได้"})
    svc.give_consent(request.app.state.db, lid)
    return {"consented": True}


@router.post("/register")
def register(request: Request, body: dict, lid: str = Depends(line_id)):
    """Identity: {"hn"} if the patient has one, otherwise {"full_name", "phone", "national_id"}."""
    db, _ = ctx(request)
    try:
        p = svc.register(db, lid, hn=str(body.get("hn") or ""), full_name=str(body.get("full_name") or ""),
                         phone=str(body.get("phone") or ""), national_id=str(body.get("national_id") or ""))
    except svc.BookingError as e:
        fail(e)
    return {"registered": True, "display_name": svc.display_name(p)}


@router.post("/screening/session")
def screening_session(request: Request, lid: str = Depends(line_id)):
    """Quick Reply "แบบคัดกรองสุขภาพ": a random token for the screening web. No consent or identity needed."""
    return {"screening_token": svc.new_screening_session(request.app.state.db, lid)["token"]}


@router.get("/screening/catalog")
def screening_catalog(request: Request):
    """Used only by the stand-in screening page."""
    db, _ = ctx(request)
    return [_package_view(db, p) for p in db.health_packages.find({"is_active": True, "item_codes": {"$ne": []}})]


@router.post("/screening/mock")
def screening_mock(request: Request, body: dict):
    """STAND-IN for the friend's screening web (which writes package_screenings itself)."""
    try:
        n = svc.record_screening(request.app.state.db, str(body.get("token", "")), list(body.get("package_codes", [])))
    except svc.BookingError as e:
        fail(e)
    return {"saved": n}


@router.get("/my/packages")
def my_packages(request: Request, p: dict = Depends(patient_dep)):
    db, service = ctx(request)
    pk, _, blood, fasting = svc.booking_needs(db, p)     # no package: the flags a no-package booking gets
    _, _, _, raw = svc.load_config(db, service)
    return {"packages": [_package_view(db, x) for x in pk], "without_package": not pk,
            "needs_blood": blood, "needs_fasting": fasting, "notes": _notes(raw, blood, fasting)}


@router.get("/booking/days")
def booking_days(request: Request, p: dict = Depends(patient_dep)):
    db, service = ctx(request)
    try:
        out = svc.days_for(db, service, p)
    except svc.BookingError as e:
        fail(e)
    h = svc.my_hold(db, service, p)
    out["hold"] = {"date": h["date"], "session": h["session"],
                   "expires_at": h["expires_at"].isoformat(timespec="seconds")} if h else None
    out["now"] = dbm.now().isoformat(timespec="seconds")
    return out


@router.post("/booking/hold")
def booking_hold(request: Request, body: dict, p: dict = Depends(patient_dep)):
    db, service = ctx(request)
    try:
        day = date.fromisoformat(str(body.get("date", "")))
    except ValueError:
        fail(svc.BookingError("bad_input"))
    try:
        seat = svc.hold(db, service, p, day, str(body.get("session", "")))
    except svc.BookingError as e:
        fail(e)
    return {"date": seat["date"], "session": seat["session"],
            "expires_at": seat["expires_at"].isoformat(timespec="seconds"),
            "now": dbm.now().isoformat(timespec="seconds")}


@router.post("/booking/confirm")
def booking_confirm(request: Request, p: dict = Depends(patient_dep)):
    db, service = ctx(request)
    try:
        req = svc.confirm(db, service, p)
    except svc.BookingError as e:
        fail(e)
    return _booking_view(db, service, req)


@router.get("/my/booking")
def my_booking(request: Request, p: dict = Depends(patient_dep)):
    db, service = ctx(request)
    req = svc.current_booking(db, service, p)
    last = db.appointment_requests.find_one({"patient_id": p["_id"], "service_id": service["_id"],
                                             "status": "canceled"}, sort=[("canceled_at", -1)])
    return {"booking": _booking_view(db, service, req) if req else None,
            "last_canceled": {"date": last["requested_datetime"].date().isoformat(), "session": last["session"]}
            if last and not req else None,
            "cancel_reasons": [{"code": k, "label": v} for k, v in CANCEL_REASONS.items()]}


@router.get("/my/booking/slip")
def my_slip(request: Request, p: dict = Depends(patient_dep)):
    db, service = ctx(request)
    req = svc.current_booking(db, service, p)
    path = svc.slip_path(req)
    if not path:
        raise HTTPException(404, {"code": "no_slip", "message": "ยังไม่มีใบนัด"})
    return FileResponse(path, media_type=req.get("slip_content_type", "image/jpeg"))


@router.post("/my/booking/cancel")
def my_cancel(request: Request, body: dict, p: dict = Depends(patient_dep)):
    db, service = ctx(request)
    try:
        svc.cancel(db, service, p, body.get("reason") or None, bool(body.get("wants_reschedule")))
    except svc.BookingError as e:
        fail(e)
    return {"canceled": True}


# ---------- admin ----------
class Sessions:
    """Redis when it answers, otherwise an in-memory dict (lost on restart)."""

    def __init__(self):
        self.mem, self.redis = {}, None
        try:
            import redis
            r = redis.Redis(host="localhost", port=6379, socket_connect_timeout=0.3, decode_responses=True)
            r.ping()
            self.redis = r
        except Exception:
            pass

    def create(self, data: dict) -> str:
        sid = secrets.token_urlsafe(32)
        if self.redis:
            self.redis.hset(f"session:{sid}", mapping=data)
            self.redis.expire(f"session:{sid}", SESSION_TTL)
        else:
            self.mem[sid] = (data, _time.time() + SESSION_TTL)
        return sid

    def get(self, sid: str | None):
        if not sid:
            return None
        if self.redis:
            data = self.redis.hgetall(f"session:{sid}")
            if data:
                self.redis.expire(f"session:{sid}", SESSION_TTL)
            return data or None
        data, exp = self.mem.get(sid, (None, 0))
        if not data or exp < _time.time():
            self.mem.pop(sid, None)
            return None
        self.mem[sid] = (data, _time.time() + SESSION_TTL)
        return data

    def delete(self, sid: str | None):
        if self.redis and sid:
            self.redis.delete(f"session:{sid}")
        self.mem.pop(sid, None)


def admin_dep(request: Request, session_id: str | None = Cookie(default=None)) -> dict:
    data = request.app.state.sessions.get(session_id)
    if not data:
        raise HTTPException(401, {"code": "not_logged_in", "message": "กรุณาเข้าสู่ระบบ"})
    return data


@router.post("/admin/login")
def admin_login(request: Request, response: Response, body: dict):
    db, _ = ctx(request)
    user = db.admins.find_one({"username": str(body.get("username", ""))})
    pw = str(body.get("password", "")).encode()[:72]
    ok = bool(user) and bcrypt.checkpw(pw, user["password_hash"].encode())
    if not ok:      # same answer whether the user exists or not
        raise HTTPException(401, {"code": "bad_login", "message": "ชื่อผู้ใช้หรือรหัสผ่านไม่ถูกต้อง"})
    sid = request.app.state.sessions.create({"admin_id": str(user["_id"]), "username": user["username"],
                                             "role": user.get("role", "staff")})
    response.set_cookie("session_id", sid, httponly=True, samesite="lax", max_age=SESSION_TTL)
    return {"username": user["username"], "role": user.get("role", "staff")}


@router.post("/admin/logout")
def admin_logout(request: Request, response: Response, session_id: str | None = Cookie(default=None)):
    request.app.state.sessions.delete(session_id)
    response.delete_cookie("session_id")
    return {"ok": True}


@router.get("/admin/me")
def admin_me(a: dict = Depends(admin_dep)):
    return {"username": a["username"], "role": a["role"]}


def _mask_id(enc: str | None) -> str | None:
    if not enc:
        return None
    try:
        return "x" * 9 + dbm.decrypt_id(enc)[-4:]
    except Exception:
        return None


def _admin_booking(db, service, req, full_id: bool = False):
    v = _booking_view(db, service, req)
    p = db.patients.find_one({"_id": req["patient_id"]}) or {}
    v["patient"] = {"display_name": svc.display_name(p), "identity_method": p.get("identity_method"),
                    "full_name": p.get("full_name"), "phone": p.get("phone"), "hn": p.get("hn"),
                    "national_id": dbm.decrypt_id(p["national_id_enc"]) if full_id and p.get("national_id_enc")
                    else _mask_id(p.get("national_id_enc"))}
    for k in ("medhis_keyed_at", "slip_sent_at", "canceled_at", "medhis_canceled_at"):
        v[k] = req[k].isoformat(timespec="minutes") if req.get(k) else None
    v["cancel_reason"] = CANCEL_REASONS.get(req.get("cancel_reason")) if req.get("cancel_reason") else None
    v["cancel_hours_before"] = req.get("cancel_hours_before")
    v["wants_reschedule"] = req.get("wants_reschedule")
    v["medhis_cancel_needed"] = bool(req.get("medhis_cancel_needed"))
    return v


@router.get("/admin/bookings")
def admin_bookings(request: Request, status: str | None = None, a: dict = Depends(admin_dep)):
    db, service = ctx(request)
    q = {"service_id": service["_id"], "session": {"$in": ["AM", "PM"]}}
    if status == "medhis_cancel":
        q.update({"status": "canceled", "medhis_cancel_needed": True, "medhis_canceled_at": None})
    elif status in ("pending_staff", "confirmed", "canceled"):
        q["status"] = status
    rows = sorted(db.appointment_requests.find(q), key=lambda r: (r["requested_datetime"], r["created_at"]))
    return [_admin_booking(db, service, r) for r in rows]


@router.get("/admin/bookings/{rid}")
def admin_booking(rid: str, request: Request, a: dict = Depends(admin_dep)):
    db, service = ctx(request)
    req = db.appointment_requests.find_one({"_id": oid(rid), "service_id": service["_id"]})
    if not req:
        raise HTTPException(404, {"code": "not_found", "message": "ไม่พบนัด"})
    return _admin_booking(db, service, req, full_id=True)      # full national ID: staff need it for MEDHIS


@router.post("/admin/bookings/{rid}/confirm")
async def admin_confirm(rid: str, request: Request, slip: UploadFile = File(...), hn: str = Form(default=""),
                        a: dict = Depends(admin_dep)):
    db, service = ctx(request)
    data = await slip.read(5 * 1024 * 1024 + 1)
    try:
        req = svc.staff_confirm(db, oid(rid), data, slip.content_type or "", hn, a["admin_id"])
    except svc.BookingError as e:
        fail(e)
    return _admin_booking(db, service, req)


@router.get("/admin/bookings/{rid}/slip")
def admin_slip(rid: str, request: Request, a: dict = Depends(admin_dep)):
    req = request.app.state.db.appointment_requests.find_one({"_id": oid(rid)})
    path = svc.slip_path(req)
    if not path:
        raise HTTPException(404, {"code": "no_slip", "message": "ยังไม่มีใบนัด"})
    return FileResponse(path, media_type=req.get("slip_content_type", "image/jpeg"))


@router.post("/admin/bookings/{rid}/medhis-canceled")
def admin_medhis_canceled(rid: str, request: Request, a: dict = Depends(admin_dep)):
    try:
        svc.mark_medhis_canceled(request.app.state.db, oid(rid))
    except svc.BookingError as e:
        fail(e)
    return {"ok": True}


def _config_view(db, service):
    _, _, _, raw = svc.load_config(db, service)
    ov = sorted(db.booking_day_overrides.find({"service_id": service["_id"]}), key=lambda o: o["date"])
    return {"sessions": raw["sessions"], "days_shown": raw["days_shown"], "day_cutoff": raw["day_cutoff"],
            "min_lead_working_days": raw["min_lead_working_days"], "hold_ttl_minutes": raw["hold_ttl_minutes"],
            "holidays": sorted(raw.get("holidays", [])), "holiday_names": raw.get("holiday_names", {}),
            "holiday_sources": raw.get("holiday_sources", {}),
            "holiday_auto": {**library_info(), "years": auto_years(dbm.now().date())},
            "notes": raw.get("notes", {}),
            "overrides": [{k: o.get(k) for k in ("date", "closed", "am_capacity", "pm_capacity", "pm_blood_max")}
                          for o in ov]}


@router.get("/admin/config")
def admin_config(request: Request, a: dict = Depends(admin_dep)):
    return _config_view(*ctx(request))


@router.put("/admin/config")
def admin_config_put(request: Request, body: dict, a: dict = Depends(admin_dep)):
    db, service = ctx(request)
    try:
        svc.update_config(db, service, body)
    except svc.BookingError as e:
        fail(e)
    return _config_view(db, service)


@router.put("/admin/overrides")
def admin_override_put(request: Request, body: dict, a: dict = Depends(admin_dep)):
    db, service = ctx(request)
    try:
        svc.set_override(db, service, body)
    except svc.BookingError as e:
        fail(e)
    return _config_view(db, service)


@router.delete("/admin/overrides/{day}")
def admin_override_delete(day: str, request: Request, a: dict = Depends(admin_dep)):
    db, service = ctx(request)
    db.booking_day_overrides.delete_one({"service_id": service["_id"], "date": day})
    return _config_view(db, service)


@router.get("/admin/occupancy")
def admin_occupancy(request: Request, a: dict = Depends(admin_dep)):
    return svc.occupancy(*ctx(request))
