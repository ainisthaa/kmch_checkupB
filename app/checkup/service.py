"""Business operations of the health-checkup booking system (database-backed).

The booking RULES live in app/checkup_booking.py (pure functions, unit-tested). This module loads the
state from the database, asks those functions for the decision, and writes the result. Seats are
written as one document per seat so the unique index (not this code) prevents double booking.
Spec: specs/checkup_system.md.
"""
from __future__ import annotations

import re
import secrets
from datetime import date, datetime, time, timedelta, timezone

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.checkup import db as dbm
from app.checkup.holidays import sync_holidays
from app.checkup.seed import package_flags
from app.checkup_booking import (
    AM, CANCEL_REASONS, CONFIRMED, PENDING, PM, Booking, BookingConfig, DayOverride, Hold, SessionConfig,
    can_cancel, capacity, day_options, is_bookable_day, make_hold, session_start,
)

MESSAGES = {
    "no_consent": "กรุณายินยอมให้เก็บข้อมูลก่อนใช้งาน",
    "not_registered": "กรุณายินยอมและกรอกข้อมูลก่อน",
    "already_booked": "คุณมีนัดตรวจสุขภาพอยู่แล้ว หากต้องการเปลี่ยนวัน กรุณายกเลิกนัดเดิมก่อน",
    "bad_session": "ช่วงเวลาไม่ถูกต้อง",
    "fasting_am_only": "รายการตรวจของคุณต้องงดอาหาร จึงเลือกได้เฉพาะช่วงเช้า",
    "day_not_bookable": "วันนี้จองไม่ได้แล้ว กรุณาเลือกวันอื่น",
    "full": "ช่วงเวลานี้เต็มแล้ว กรุณาเลือกวันหรือช่วงอื่น",
    "no_hold": "ยังไม่ได้เลือกวันและช่วงเวลา",
    "confirm_in_progress": "กำลังยืนยันนัดอยู่ กรุณารอสักครู่",
    "hold_expired_full": "เกิน 15 นาทีและช่วงเวลานี้เต็มแล้ว กรุณาเลือกวันหรือช่วงใหม่",
    "no_booking": "ไม่พบนัดตรวจสุขภาพ",
    "too_late": "ถึงเวลานัดแล้ว จึงยกเลิกผ่านระบบไม่ได้",
    "bad_reason": "เหตุผลไม่ถูกต้อง",
    "not_pending": "นัดนี้ไม่ได้อยู่ในสถานะรอเจ้าหน้าที่",
    "bad_token": "ลิงก์แบบคัดกรองไม่ถูกต้อง",
    "bad_input": "ข้อมูลไม่ถูกต้อง",
}


class BookingError(Exception):
    def __init__(self, code: str, status: int = 400, message: str | None = None):
        super().__init__(code)
        self.code, self.status, self.message = code, status, message or MESSAGES.get(code, code)


def _t(s: str) -> time:
    return time.fromisoformat(s)


# ---------- configuration ----------
def load_config(db, service):
    """-> (BookingConfig, {date: DayOverride}, {holiday dates}, raw config document)."""
    sid = service["_id"]
    raw = db.booking_configs.find_one({"service_id": sid})
    today = dbm.now().date()
    if raw.get("holidays_synced_on") != today.isoformat():       # once a day: a new year fills itself in
        sync_holidays(db, sid, today)
        raw = db.booking_configs.find_one({"service_id": sid})
    ses = {s["name"]: s for s in raw["sessions"]}
    cfg = BookingConfig(
        service_id=str(sid),
        am=SessionConfig(AM, _t(ses["AM"]["start"]), int(ses["AM"]["capacity"]), ses["AM"].get("blood_max")),
        pm=SessionConfig(PM, _t(ses["PM"]["start"]), int(ses["PM"]["capacity"]), ses["PM"].get("blood_max")),
        days_shown=int(raw["days_shown"]), day_cutoff=_t(raw["day_cutoff"]),
        min_lead_working_days=int(raw["min_lead_working_days"]),
        hold_ttl=timedelta(minutes=int(raw["hold_ttl_minutes"])))
    overrides = {date.fromisoformat(o["date"]): DayOverride(bool(o.get("closed")), o.get("am_capacity"),
                                                            o.get("pm_capacity"), o.get("pm_blood_max"))
                 for o in db.booking_day_overrides.find({"service_id": sid})}
    holidays = {date.fromisoformat(d) for d in raw.get("holidays", [])}
    return cfg, overrides, holidays, raw


def update_config(db, service, body: dict) -> dict:
    """Admin edits. Only known fields are accepted; values are range-checked."""
    raw = db.booking_configs.find_one({"service_id": service["_id"]})
    upd = {}
    try:
        if "sessions" in body:
            new = []
            for s in body["sessions"]:
                if s["name"] not in (AM, PM):
                    raise ValueError
                cap = int(s["capacity"])
                bm = s.get("blood_max")
                bm = None if bm in (None, "") else int(bm)
                if not 0 <= cap <= 200 or (bm is not None and not 0 <= bm <= 200):
                    raise ValueError
                new.append({"name": s["name"], "start": _t(s["start"]).strftime("%H:%M"), "capacity": cap,
                            "blood_max": bm})
            if {s["name"] for s in new} != {AM, PM}:
                raise ValueError
            upd["sessions"] = sorted(new, key=lambda s: s["name"])
        for key, lo, hi in (("days_shown", 1, 30), ("min_lead_working_days", 0, 30), ("hold_ttl_minutes", 1, 120)):
            if key in body:
                v = int(body[key])
                if not lo <= v <= hi:
                    raise ValueError
                upd[key] = v
        if "day_cutoff" in body:
            upd["day_cutoff"] = _t(body["day_cutoff"]).strftime("%H:%M")
        if "holidays" in body:
            # the whole list replaces the old one; names are optional and kept only for listed dates
            days = sorted({date.fromisoformat(d).isoformat() for d in body["holidays"]})
            if len(days) > 400:
                raise ValueError
            names = {**raw.get("holiday_names", {}), **dict(body.get("holiday_names") or {})}
            old, src = set(raw.get("holidays", [])), raw.get("holiday_sources", {})
            upd["holidays"] = days
            upd["holiday_names"] = {d: str(names[d]).strip()[:80] for d in days if str(names.get(d) or "").strip()}
            upd["holiday_sources"] = {d: src.get(d, "staff") for d in days}      # a date staff add = "staff"
            # dates staff took out are remembered, so the automatic fill never puts them back
            upd["holidays_removed"] = sorted((set(raw.get("holidays_removed", [])) | (old - set(days))) - set(days))
        if "notes" in body:
            upd["notes"] = {k: str(body["notes"].get(k, raw["notes"].get(k, "")))[:300]
                            for k in ("fasting", "blood", "pm_blood")}
    except (ValueError, KeyError, TypeError):
        raise BookingError("bad_input")
    if upd:
        db.booking_configs.update_one({"_id": raw["_id"]}, {"$set": upd})
    return db.booking_configs.find_one({"_id": raw["_id"]})


def set_override(db, service, body: dict) -> None:
    try:
        d = date.fromisoformat(body["date"]).isoformat()
        doc = {"closed": bool(body.get("closed"))}
        for k in ("am_capacity", "pm_capacity", "pm_blood_max"):
            v = body.get(k)
            doc[k] = None if v in (None, "") else int(v)
            if doc[k] is not None and not 0 <= doc[k] <= 200:
                raise ValueError
    except (ValueError, KeyError, TypeError):
        raise BookingError("bad_input")
    db.booking_day_overrides.update_one({"service_id": service["_id"], "date": d}, {"$set": doc}, upsert=True)


# ---------- patient identity + screening ----------
CONSENT_VERSION = "2026-12-checkup"


def give_consent(db, line_user_id: str) -> None:
    """First time the patient opens the mini app (Rich Menu): they must agree before anything is stored."""
    db.pdpa_consents.update_one({"line_user_id": line_user_id}, {
        "$set": {"consented_at": dbm.now(), "consent_version": CONSENT_VERSION, "declined_at": None}}, upsert=True)


def has_consent(db, line_user_id: str) -> bool:
    doc = db.pdpa_consents.find_one({"line_user_id": line_user_id})
    return bool(doc and doc.get("consented_at"))


def is_registered(patient) -> bool:
    return bool(patient and (patient.get("hn") or patient.get("national_id_enc")))


def display_name(patient) -> str:
    return patient.get("full_name") or (f"HN {patient['hn']}" if patient.get("hn") else "")


def register(db, line_user_id: str, hn: str = "", full_name: str = "", phone: str = "", national_id: str = "") -> dict:
    """Identity after consent: an HN if the patient has one, otherwise name + phone + national ID.

    The HN is NOT verified here (this system has no MEDHIS data); staff check it when they key the
    appointment into MEDHIS.
    """
    if not has_consent(db, line_user_id):
        raise BookingError("no_consent", 403)
    hn = hn.strip().upper()
    if hn:
        if not re.fullmatch(r"[0-9A-Z/-]{4,15}", hn):
            raise BookingError("bad_input", message="HN ไม่ถูกต้อง")
        fields = {"hn": hn, "identity_method": "hn"}
    else:
        full_name, phone = full_name.strip(), phone.strip().replace("-", "")
        national_id = national_id.strip().replace("-", "").replace(" ", "")
        if len(full_name) < 3:
            raise BookingError("bad_input", message="กรุณากรอกชื่อ-นามสกุล")
        if not (phone.isdigit() and 9 <= len(phone) <= 10 and phone.startswith("0")):
            raise BookingError("bad_input", message="เบอร์โทรไม่ถูกต้อง")
        if not dbm.valid_thai_id(national_id):
            raise BookingError("bad_input", message="เลขบัตรประชาชนไม่ถูกต้อง")
        fields = {"full_name": full_name, "phone": phone, "national_id_enc": dbm.encrypt_id(national_id),
                  "identity_method": "id_card"}
    defaults = {"hn": None, "full_name": None, "phone": None, "national_id_enc": None, "language": "th",
                "created_at": dbm.now()}
    db.patients.update_one({"line_user_id": line_user_id}, {
        "$set": fields, "$setOnInsert": {k: v for k, v in defaults.items() if k not in fields}}, upsert=True)
    patient = db.patients.find_one({"line_user_id": line_user_id})
    db.screening_sessions.update_many({"line_user_id": line_user_id, "patient_id": None},
                                      {"$set": {"patient_id": patient["_id"]}})
    return patient


def new_screening_session(db, line_user_id: str) -> dict:
    """Quick Reply "แบบคัดกรองสุขภาพ": no consent or identity needed, only a random token for this LINE user."""
    patient = db.patients.find_one({"line_user_id": line_user_id})
    doc = {"token": secrets.token_urlsafe(16), "line_user_id": line_user_id,
           "patient_id": patient["_id"] if patient else None, "created_at": dbm.now()}
    db.screening_sessions.insert_one(doc)
    return doc


def record_screening(db, token: str, package_codes: list[str]) -> int:
    """STAND-IN for the friend's screening web, which writes these rows itself in the shared database."""
    if not db.screening_sessions.find_one({"token": token}):
        raise BookingError("bad_token")
    codes = [c for c in dict.fromkeys(package_codes) if isinstance(c, str) and c]
    if not codes:
        raise BookingError("bad_input", message="กรุณาเลือกอย่างน้อย 1 แพ็กเกจ")
    db.package_screenings.delete_many({"session_token": token})      # one result per screening session
    now = dbm.now()
    db.package_screenings.insert_many([{"session_token": token, "external_package_code": c, "screened_at": now}
                                       for c in codes])
    return len(codes)


def has_packages(db, line_user_id: str) -> bool:
    return bool(_latest_packages(db, line_user_id, None))


def selected_packages(db, patient) -> list[dict]:
    """Packages of the patient's LATEST screening that match our catalogue."""
    return _latest_packages(db, patient["line_user_id"], patient)


def _latest_packages(db, line_user_id: str, patient) -> list[dict]:
    # the screening is done BEFORE the patient is known, so it is found through the LINE user id
    tokens = [s["token"] for s in db.screening_sessions.find({"line_user_id": line_user_id})]
    rows = list(db.package_screenings.find({"session_token": {"$in": tokens}}))
    if not rows:
        return []
    latest = max(rows, key=lambda r: r["screened_at"])["session_token"]
    out = []
    for r in rows:
        if r["session_token"] != latest:
            continue
        pkg = db.health_packages.find_one({"external_package_code": r["external_package_code"], "is_active": True})
        db.package_screenings.update_one({"_id": r["_id"]}, {"$set": {
            "patient_id": patient["_id"] if patient else None, "line_user_id": line_user_id,
            "health_package_id": pkg["_id"] if pkg else None}})
        if pkg:
            out.append(pkg)
    return out


def needs_of(db, packages: list[dict]) -> tuple[list[str], bool, bool]:
    codes = list(dict.fromkeys(c for p in packages for c in p["item_codes"]))
    blood, fasting = package_flags(db, codes)
    return codes, blood, fasting


# Booking WITHOUT a package (2026-12-19): a patient who has not done the screening, or picked nothing,
# may still book. Staff choose the package on the day, and almost every checkup package draws blood
# after fasting, so such a booking is treated as blood + fasting: morning only, fasting/blood prep notes,
# and it counts like a blood draw. Set these to False to open the afternoon to them as well.
NO_PACKAGE_NEEDS_BLOOD = True
NO_PACKAGE_NEEDS_FASTING = True


def booking_needs(db, patient) -> tuple[list[dict], list[str], bool, bool]:
    """(packages, item codes, needs_blood, needs_fasting) the booking is made with; packages may be []."""
    packages = selected_packages(db, patient)
    if not packages:
        return [], [], NO_PACKAGE_NEEDS_BLOOD, NO_PACKAGE_NEEDS_FASTING
    items, blood, fasting = needs_of(db, packages)
    return packages, items, blood, fasting


# ---------- seats ----------
# seat_claims.status: "held" (patient picked a slot) -> "confirming" (one confirm request owns it, for a moment)
# -> "booked". A "confirming" claim counts as taken like a hold and expires like one if that request died.
CONFIRMING = "confirming"
CONFIRM_GRACE = timedelta(minutes=2)


def _purge_expired(db, sid, now) -> None:
    db.seat_claims.delete_many({"service_id": sid, "status": {"$in": ["held", CONFIRMING]},
                                "expires_at": {"$lte": now}})


def load_state(db, sid, cfg) -> tuple[list[Booking], list[Hold]]:
    bookings, holds = [], []
    for c in db.seat_claims.find({"service_id": sid, "kind": "seat"}):
        day = date.fromisoformat(c["date"])
        if c["status"] == "booked":
            bookings.append(Booking(str(c.get("request_id")), str(c["patient_id"]), day, c["session"],
                                    c["needs_blood"], status=PENDING, service_id=cfg.service_id))
        else:
            holds.append(Hold(str(c["patient_id"]), day, c["session"], c["needs_blood"], c["expires_at"]))
    return bookings, holds


def _insert_first(db, base: dict, kind: str, keys: list[str]):
    for k in keys:
        try:
            doc = {**base, "kind": kind, "slot_key": k}
            doc["_id"] = db.seat_claims.insert_one(doc).inserted_id
            return doc
        except DuplicateKeyError:
            continue                      # somebody else has this one; try the next
    return None


def days_for(db, service, patient) -> dict:
    cfg, ov, hol, raw = load_config(db, service)
    packages, _, blood, fasting = booking_needs(db, patient)
    now = dbm.now()
    _purge_expired(db, service["_id"], now)
    bookings, holds = load_state(db, service["_id"], cfg)
    opts = day_options(now, bookings, holds, blood, fasting, hol, ov, cfg, owner=str(patient["_id"]))
    return {"needs_blood": blood, "needs_fasting": fasting, "without_package": not packages,
            "days": [{"date": o.day.isoformat(), "am_available": o.am_available, "pm_available": o.pm_available,
                      "fasting_am_only": o.fasting_am_only} for o in opts],
            "sessions": {s["name"]: s["start"] for s in raw["sessions"]},
            "hold_ttl_minutes": raw["hold_ttl_minutes"]}


def hold(db, service, patient, day: date, session: str, status: str = "held") -> dict:
    """Patient picked a day + session: lock one seat for cfg.hold_ttl (fixed, not extended).
    confirm() passes status=CONFIRMING when it re-holds an expired seat, so no other request can take it."""
    cfg, ov, hol, _ = load_config(db, service)
    sid, pid = service["_id"], patient["_id"]
    packages, items, blood, fasting = booking_needs(db, patient)
    now = dbm.now()
    _purge_expired(db, sid, now)
    db.seat_claims.delete_many({"service_id": sid, "patient_id": pid, "status": "held"})   # one hold at a time
    bookings, holds = load_state(db, sid, cfg)
    h, why = make_hold(str(pid), day, session, blood, fasting, now, bookings, holds, hol, ov, cfg)
    if why:
        raise BookingError(why, 409 if why in ("full", "already_booked") else 400)
    cap, blood_max = capacity(day, session, cfg, ov)
    base = {"service_id": sid, "date": day.isoformat(), "session": session, "patient_id": pid,
            "status": status, "expires_at": h.expires_at, "needs_blood": blood, "needs_fasting": fasting,
            "expires_utc": datetime.now(timezone.utc).replace(tzinfo=None) + cfg.hold_ttl + timedelta(minutes=5),
            "claim_id": secrets.token_hex(8), "item_codes": items,
            "package_codes": [p["external_package_code"] for p in packages]}
    seat = _insert_first(db, base, "seat", [f"S{n:02d}" for n in range(1, cap + 1)])
    if seat and blood and blood_max is not None:        # PM blood-draw quota: a second unique slot
        if not _insert_first(db, base, "blood", [f"B{n}" for n in range(1, blood_max + 1)]):
            db.seat_claims.delete_many({"claim_id": base["claim_id"]})
            seat = None
    if not seat:
        raise BookingError("full", 409)
    return seat


def my_hold(db, service, patient):
    return db.seat_claims.find_one({"service_id": service["_id"], "patient_id": patient["_id"],
                                    "status": "held", "kind": "seat", "expires_at": {"$gt": dbm.now()}})


def confirm(db, service, patient) -> dict:
    """Hold -> booking in status pending_staff. After the hold expired it still works if a seat is left."""
    cfg, ov, hol, _ = load_config(db, service)
    sid, pid = service["_id"], patient["_id"]
    now = dbm.now()
    # Take the hold atomically: if the patient presses twice, only one request gets it (the other sees no
    # held seat). Every later step works on this request's own claim, so a failure deletes only that.
    lock = {"$set": {"status": CONFIRMING, "expires_at": now + CONFIRM_GRACE,
                     "expires_utc": datetime.now(timezone.utc).replace(tzinfo=None) + CONFIRM_GRACE}}
    seat = db.seat_claims.find_one_and_update(      # returns the claim as it was: its real expires_at
        {"service_id": sid, "patient_id": pid, "status": "held", "kind": "seat"}, lock)
    if not seat:
        if db.seat_claims.find_one({"service_id": sid, "patient_id": pid, "status": CONFIRMING,
                                    "expires_at": {"$gt": now}}):     # a dead request's claim does not block
            raise BookingError("confirm_in_progress", 409)
        done = current_booking(db, service, patient)
        if done:                          # pressed again after the first press finished: same booking back
            return done
        raise BookingError("no_hold")
    db.seat_claims.update_many({"claim_id": seat["claim_id"], "kind": "blood"}, lock)
    day = date.fromisoformat(seat["date"])
    if seat["expires_at"] <= now:
        db.seat_claims.delete_many({"claim_id": seat["claim_id"]})
        try:
            seat = hold(db, service, patient, day, seat["session"], status=CONFIRMING)
        except BookingError as e:
            raise BookingError("hold_expired_full", 409) if e.code == "full" else e
    if not is_bookable_day(day, now, hol, ov, cfg):
        db.seat_claims.delete_many({"claim_id": seat["claim_id"]})
        raise BookingError("day_not_bookable")
    req = {"patient_id": pid, "service_id": sid, "request_type": "book", "related_appointment_id": None,
           "requested_datetime": datetime.combine(day, cfg.session(seat["session"]).start),
           "status": PENDING, "active": True, "session": seat["session"], "item_codes": seat["item_codes"],
           "package_codes": seat["package_codes"], "needs_blood": seat["needs_blood"],
           "needs_fasting": seat["needs_fasting"], "medhis_keyed_at": None, "selection_channel": "miniapp_direct",
           "created_at": now, "updated_at": now}
    try:
        req["_id"] = db.appointment_requests.insert_one(req).inserted_id
    except DuplicateKeyError:
        db.seat_claims.delete_many({"claim_id": seat["claim_id"]})
        raise BookingError("already_booked", 409)
    db.seat_claims.update_many({"claim_id": seat["claim_id"]},
                               {"$set": {"status": "booked", "request_id": req["_id"]},
                                "$unset": {"expires_at": "", "expires_utc": ""}})
    tokens = [s["token"] for s in db.screening_sessions.find({"line_user_id": patient["line_user_id"]})]
    db.package_screenings.update_many({"session_token": {"$in": tokens},
                                       "external_package_code": {"$in": seat["package_codes"]}},
                                      {"$set": {"booked_appointment_request_id": req["_id"]}})
    return req


def current_booking(db, service, patient):
    return db.appointment_requests.find_one({"patient_id": patient["_id"], "service_id": service["_id"],
                                             "active": True})


def _as_booking(req, cfg) -> Booking:
    return Booking(str(req["_id"]), str(req["patient_id"]), req["requested_datetime"].date(), req["session"],
                   req["needs_blood"], tuple(req["item_codes"]), req["status"], cfg.service_id)


def cancellable(db, service, req) -> bool:
    cfg, *_ = load_config(db, service)
    return can_cancel(_as_booking(req, cfg), dbm.now(), cfg)


def cancel(db, service, patient, reason: str | None, wants_reschedule: bool) -> dict:
    """Patient cancels by themselves, any time before the session starts.

    Not yet keyed into MEDHIS (pending_staff): the seat is freed at once.
    Already in MEDHIS (confirmed): the seat stays taken until staff cancel it in MEDHIS and press
    "ยกเลิกใน MEDHIS แล้ว" (``mark_medhis_canceled``), so MEDHIS never holds more people than a session takes.
    """
    cfg, *_ = load_config(db, service)
    req = current_booking(db, service, patient)
    if not req:
        raise BookingError("no_booking", 404)
    if reason is not None and reason not in CANCEL_REASONS:
        raise BookingError("bad_reason")
    b, now = _as_booking(req, cfg), dbm.now()
    if not can_cancel(b, now, cfg):
        raise BookingError("too_late", 409)
    hours = round((session_start(b, cfg) - now).total_seconds() / 3600, 1)
    in_medhis = req["status"] == CONFIRMED
    db.appointment_requests.update_one({"_id": req["_id"]}, {
        "$set": {"status": "canceled", "canceled_at": now, "cancel_reason": reason, "cancel_hours_before": hours,
                 "wants_reschedule": bool(wants_reschedule), "medhis_cancel_needed": in_medhis,
                 "medhis_canceled_at": None, "updated_at": now},
        "$unset": {"active": ""}})
    if in_medhis:      # keep the seat (and blood slot) until staff have cancelled it in MEDHIS
        db.seat_claims.update_many({"request_id": req["_id"]}, {"$set": {"waiting_medhis_cancel": True}})
    else:
        db.seat_claims.delete_many({"request_id": req["_id"]})
    return db.appointment_requests.find_one({"_id": req["_id"]})


# ---------- staff ----------
SLIP_TYPES = {"image/jpeg": ".jpg", "image/png": ".png"}


def staff_confirm(db, req_id, slip: bytes, content_type: str, hn: str | None, admin_id) -> dict:
    """Staff keyed the appointment into MEDHIS and uploads the slip: pending_staff -> confirmed."""
    req = db.appointment_requests.find_one({"_id": req_id})
    if not req:
        raise BookingError("no_booking", 404)
    if req["status"] != PENDING:
        raise BookingError("not_pending", 409)
    if content_type not in SLIP_TYPES or not slip or len(slip) > 5 * 1024 * 1024:
        raise BookingError("bad_input", message="ใบนัดต้องเป็นไฟล์ JPEG หรือ PNG ขนาดไม่เกิน 5 MB")
    folder = dbm.DATA_DIR / "slips"
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{req_id}{SLIP_TYPES[content_type]}"
    (folder / name).write_bytes(slip)
    now = dbm.now()
    db.appointment_requests.update_one({"_id": req_id}, {"$set": {
        "status": CONFIRMED, "medhis_keyed_at": now, "slip_image": name, "slip_content_type": content_type,
        "slip_sent_at": now, "assigned_admin_id": admin_id, "updated_at": now}})
    patient = db.patients.find_one({"_id": req["patient_id"]})
    if hn and hn.strip():
        db.patients.update_one({"_id": patient["_id"]}, {"$set": {"hn": hn.strip()}})
    # LINE is not connected yet: the message that WOULD be pushed is kept here
    db.line_outbox.insert_one({"line_user_id": patient["line_user_id"], "kind": "slip", "request_id": req_id,
                               "text": "ยืนยันนัดตรวจสุขภาพแล้ว ดูใบนัดได้ในโปรแกรมตรวจสุขภาพ", "created_at": now})
    return db.appointment_requests.find_one({"_id": req_id})


def slip_path(req):
    if not req or not req.get("slip_image"):
        return None
    p = dbm.DATA_DIR / "slips" / req["slip_image"]
    return p if p.exists() else None


def mark_medhis_canceled(db, req_id) -> None:
    """Staff cancelled the appointment in MEDHIS: only now does the seat go back to other patients."""
    r = db.appointment_requests.update_one(
        {"_id": req_id, "status": "canceled", "medhis_cancel_needed": True},
        {"$set": {"medhis_canceled_at": dbm.now(), "updated_at": dbm.now()}})
    if not r.matched_count:
        raise BookingError("no_booking", 404)
    db.seat_claims.delete_many({"request_id": req_id})


def occupancy(db, service, days: int = 10) -> list[dict]:
    """Seats used per session for the next working days (admin overview)."""
    cfg, ov, hol, _ = load_config(db, service)
    now = dbm.now()
    _purge_expired(db, service["_id"], now)
    out, d = [], now.date()
    while len(out) < days:
        d += timedelta(days=1)
        if d.weekday() >= 5 or d in hol or (d in ov and ov[d].closed):
            continue
        row = {"date": d.isoformat()}
        for s in (AM, PM):
            cap, bm = capacity(d, s, cfg, ov)
            seats = list(db.seat_claims.find({"service_id": service["_id"], "date": d.isoformat(), "session": s,
                                              "kind": "seat"}))
            row[s] = {"capacity": cap, "blood_max": bm,
                      "booked": sum(c["status"] == "booked" and not c.get("waiting_medhis_cancel") for c in seats),
                      "held": sum(c["status"] in ("held", CONFIRMING) for c in seats),
                      "waiting_medhis_cancel": sum(bool(c.get("waiting_medhis_cancel")) for c in seats),
                      "blood": sum(bool(c["needs_blood"]) for c in seats)}
        out.append(row)
    return out
