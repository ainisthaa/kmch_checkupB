"""End-to-end tests of the health-checkup booking API (in-memory database, frozen clock).

Run: .venv/bin/python -m pytest tests/test_checkup_api.py -q
Against a real MongoDB (each test uses its own throw-away database, dropped afterwards):
     CHECKUP_TEST_MONGO_URL=mongodb://localhost:27017 .venv/bin/python -m pytest tests/test_checkup_api.py -q
"""
import os
import secrets
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

import mongomock
import pytest
from fastapi.testclient import TestClient

from app.checkup import db as dbm
from app.checkup import service as svc
from app.checkup.server import create_app

MONGO_URL = os.getenv("CHECKUP_TEST_MONGO_URL")

NOW = datetime(2026, 12, 2, 10, 0)     # Wednesday 10:00 -> first bookable day is Friday 4 Dec
FRI, MON = "2026-12-04", "2026-12-07"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


def thai_id(n: int) -> str:
    body = f"{n:012d}"
    return body + str((11 - sum(int(body[i]) * (13 - i) for i in range(12)) % 11) % 10)


@pytest.fixture
def c(tmp_path, monkeypatch):
    monkeypatch.setenv("CHECKUP_ADMIN_USER", "tester")
    monkeypatch.setenv("CHECKUP_ADMIN_PASSWORD", "test-password-123")
    monkeypatch.setattr(dbm, "DATA_DIR", tmp_path)
    dbm.set_now(NOW)
    if MONGO_URL:
        from pymongo import MongoClient
        mongo = MongoClient(MONGO_URL, serverSelectionTimeoutMS=3000)
        name = "kmch_checkup_test_" + secrets.token_hex(4)      # never the real kmch_chatbot database
        database, mode = mongo[name], "mongo"
    else:
        mongo, name, database, mode = None, None, mongomock.MongoClient()["t"], "memory"
    try:
        with TestClient(create_app(database, mode)) as client:
            yield client
    finally:
        dbm.set_now(None)
        if mongo:
            mongo.drop_database(name)


def H(uid):
    return {"X-Line-User-Id": f"demo-user-{uid}"}


def join(c, uid, codes=("PKG_U30",), hn=None):
    """the real order: screening first (no identity), then consent + identity in the mini app"""
    r = c.post("/api/screening/session", headers=H(uid))
    assert r.status_code == 200, r.text
    r = c.post("/api/screening/mock", json={"token": r.json()["screening_token"], "package_codes": list(codes)})
    assert r.status_code == 200, r.text
    assert c.post("/api/consent", headers=H(uid), json={"consent": True}).status_code == 200
    body = {"hn": hn} if hn else {"full_name": f"ผู้ทดสอบ {uid}", "phone": "0812345678",
                                  "national_id": thai_id(1000 + uid)}
    r = c.post("/api/register", headers=H(uid), json=body)
    assert r.status_code == 200, r.text


def book(c, uid, day=FRI, session="AM", codes=("PKG_U30",), hn=None):
    join(c, uid, codes, hn)
    r = c.post("/api/booking/hold", headers=H(uid), json={"date": day, "session": session})
    if r.status_code != 200:
        return r
    return c.post("/api/booking/confirm", headers=H(uid))


def login(c):
    assert c.post("/api/admin/login", json={"username": "tester", "password": "test-password-123"}).status_code == 200


def code(r):
    return r.json()["detail"]["code"]


def test_screening_first_then_consent_then_identity(c):
    assert c.get("/api/me").status_code == 401                         # no identity header
    assert c.get("/api/me", headers=H(1)).json() == {"consented": False, "registered": False, "display_name": None,
                                                     "has_packages": False, "has_booking": False}
    # 1) Quick Reply: the screening needs neither consent nor identity
    token = c.post("/api/screening/session", headers=H(1)).json()["screening_token"]
    assert c.post("/api/screening/mock", json={"token": token, "package_codes": ["PKG_U30"]}).status_code == 200
    me = c.get("/api/me", headers=H(1)).json()
    assert me["has_packages"] and not me["consented"] and not me["registered"]
    assert c.app.state.db.patients.count_documents({}) == 0             # nothing about the person is stored yet
    assert c.get("/api/my/packages", headers=H(1)).status_code == 403  # the mini app needs consent + identity
    # 2) Rich Menu, first time: consent, then identity
    ok = {"full_name": "ก ข", "phone": "0812345678", "national_id": thai_id(7)}
    assert code(c.post("/api/register", headers=H(1), json=ok)) == "no_consent"
    assert c.post("/api/consent", headers=H(1), json={"consent": False}).status_code == 400
    assert c.post("/api/consent", headers=H(1), json={"consent": True}).status_code == 200
    assert c.post("/api/register", headers=H(1), json={**ok, "national_id": "1234567890123"}).status_code == 400
    assert c.post("/api/register", headers=H(1), json={}).status_code == 400            # neither HN nor name
    assert c.post("/api/register", headers=H(1), json=ok).json() == {"registered": True, "display_name": "ก ข"}
    me = c.get("/api/me", headers=H(1)).json()
    assert me["consented"] and me["registered"] and me["has_packages"]
    # the screening done before registration is now the patient's package
    assert [p["code"] for p in c.get("/api/my/packages", headers=H(1)).json()["packages"]] == ["PKG_U30"]
    p = c.app.state.db.patients.find_one({"line_user_id": "demo-user-1"})
    assert thai_id(7) not in str(p) and dbm.decrypt_id(p["national_id_enc"]) == thai_id(7)   # stored encrypted
    assert p["identity_method"] == "id_card" and p["hn"] is None


def test_patient_with_hn_gives_only_the_hn(c):
    assert c.post("/api/consent", headers=H(2), json={"consent": True}).status_code == 200
    assert c.post("/api/register", headers=H(2), json={"hn": "12"}).status_code == 400    # too short
    assert c.post("/api/register", headers=H(2), json={"hn": " 6812345 "}).json() == {
        "registered": True, "display_name": "HN 6812345"}
    p = c.app.state.db.patients.find_one({"line_user_id": "demo-user-2"})
    assert p["hn"] == "6812345" and p["identity_method"] == "hn" and p["national_id_enc"] is None
    # and the HN patient can book; staff see the HN, no name and no national ID
    b = book(c, 3, hn="6800001").json()
    assert b["status"] == "pending_staff"
    login(c)
    row = c.get(f"/api/admin/bookings/{b['id']}").json()["patient"]
    assert row["hn"] == "6800001" and row["display_name"] == "HN 6800001" and row["national_id"] is None
    assert row["identity_method"] == "hn"


def test_fasting_package_flow(c):
    join(c, 1)
    pk = c.get("/api/my/packages", headers=H(1)).json()
    assert pk["needs_blood"] and pk["needs_fasting"] and pk["notes"]
    d = c.get("/api/booking/days", headers=H(1)).json()
    assert [x["date"] for x in d["days"]][:2] == [FRI, MON] and len(d["days"]) == 5
    assert d["days"][0]["am_available"] and not d["days"][0]["pm_available"] and d["days"][0]["fasting_am_only"]
    assert code(c.post("/api/booking/hold", headers=H(1), json={"date": FRI, "session": "PM"})) == "fasting_am_only"
    assert code(c.post("/api/booking/hold", headers=H(1), json={"date": "2026-12-03", "session": "AM"})) == "day_not_bookable"
    assert c.post("/api/booking/hold", headers=H(1), json={"date": FRI, "session": "AM"}).status_code == 200
    b = c.post("/api/booking/confirm", headers=H(1)).json()
    assert b["status"] == "pending_staff" and b["date"] == FRI and b["session"] == "AM" and b["can_cancel"]
    assert c.get("/api/my/booking", headers=H(1)).json()["booking"]["id"] == b["id"]
    # to change the day the patient must cancel first
    assert code(c.post("/api/booking/hold", headers=H(1), json={"date": MON, "session": "AM"})) == "already_booked"


def test_session_capacity_and_pm_blood_quota(c):
    for u in range(1, 11):
        assert book(c, u).status_code == 200
    r = book(c, 11)
    assert r.status_code == 409 and code(r) == "full"
    assert not c.get("/api/booking/days", headers=H(11)).json()["days"][0]["am_available"]
    # PM: at most 5 blood draws (thyroid = blood, no fasting); non-blood (EKG) is still accepted
    for u in range(20, 25):
        assert book(c, u, session="PM", codes=("PKG_THYROID",)).status_code == 200
    assert code(book(c, 25, session="PM", codes=("PKG_THYROID",))) == "full"
    assert book(c, 26, session="PM", codes=("PKG_EKG",)).status_code == 200


def test_hold_is_fixed_15_minutes(c):
    c.put  # noqa
    login(c)
    cfg = c.get("/api/admin/config").json()
    cfg["sessions"][0]["capacity"] = 1                                   # AM has a single seat
    assert c.put("/api/admin/config", json={"sessions": cfg["sessions"]}).status_code == 200
    join(c, 1); join(c, 2)
    assert c.post("/api/booking/hold", headers=H(1), json={"date": FRI, "session": "AM"}).status_code == 200
    assert code(c.post("/api/booking/hold", headers=H(2), json={"date": FRI, "session": "AM"})) == "full"
    dbm.set_now(NOW + timedelta(minutes=14))
    assert code(c.post("/api/booking/hold", headers=H(2), json={"date": FRI, "session": "AM"})) == "full"
    dbm.set_now(NOW + timedelta(minutes=16))                             # user 1 never confirmed
    assert c.post("/api/booking/hold", headers=H(2), json={"date": FRI, "session": "AM"}).status_code == 200
    assert code(c.post("/api/booking/confirm", headers=H(1))) == "no_hold"   # the expired hold is gone
    assert c.post("/api/booking/confirm", headers=H(2)).status_code == 200


def test_confirm_after_expiry_works_while_a_seat_is_left(c):
    join(c, 1)
    assert c.post("/api/booking/hold", headers=H(1), json={"date": FRI, "session": "AM"}).status_code == 200
    dbm.set_now(NOW + timedelta(minutes=30))
    assert c.post("/api/booking/confirm", headers=H(1)).status_code == 200


def test_admin_confirm_slip_and_patient_cancel(c):
    b = book(c, 1).json()
    assert c.get("/api/admin/bookings").status_code == 401               # admin pages need a login
    assert c.post("/api/admin/login", json={"username": "tester", "password": "wrong"}).status_code == 401
    login(c)
    rows = c.get("/api/admin/bookings", params={"status": "pending_staff"}).json()
    assert len(rows) == 1 and rows[0]["patient"]["national_id"].startswith("xxxxxxxxx")     # masked in the list
    assert c.get(f"/api/admin/bookings/{b['id']}").json()["patient"]["national_id"] == thai_id(1001)
    assert c.get("/api/my/booking/slip", headers=H(1)).status_code == 404
    bad = c.post(f"/api/admin/bookings/{b['id']}/confirm", files={"slip": ("a.txt", b"hello", "text/plain")})
    assert bad.status_code == 400
    r = c.post(f"/api/admin/bookings/{b['id']}/confirm", files={"slip": ("slip.png", PNG, "image/png")},
               data={"hn": "6812345"})
    assert r.status_code == 200 and r.json()["status"] == "confirmed" and r.json()["patient"]["hn"] == "6812345"
    assert c.post(f"/api/admin/bookings/{b['id']}/confirm",
                  files={"slip": ("slip.png", PNG, "image/png")}).status_code == 409      # already confirmed
    mine = c.get("/api/my/booking", headers=H(1)).json()["booking"]
    assert mine["status"] == "confirmed" and mine["has_slip"]
    assert c.get("/api/my/booking/slip", headers=H(1)).content == PNG
    assert c.get("/api/my/booking/slip", headers=H(2)).status_code == 403                 # other people cannot see it

    occ = c.get("/api/admin/occupancy").json()[1]                         # [0] is Thu 3 Dec, [1] is Fri 4 Dec
    assert occ["date"] == FRI and occ["AM"]["booked"] == 1
    assert code(c.post("/api/my/booking/cancel", headers=H(1), json={"reason": "nope"})) == "bad_reason"
    assert c.post("/api/my/booking/cancel", headers=H(1), json={"reason": "sick", "wants_reschedule": True}).status_code == 200
    assert c.get("/api/my/booking", headers=H(1)).json()["booking"] is None
    assert c.get("/api/admin/occupancy").json()[1]["AM"]["booked"] == 0                   # seat returned at once
    tasks = c.get("/api/admin/bookings", params={"status": "medhis_cancel"}).json()
    assert len(tasks) == 1 and tasks[0]["medhis_cancel_needed"] and tasks[0]["cancel_reason"]
    assert c.post(f"/api/admin/bookings/{b['id']}/medhis-canceled").status_code == 200
    assert c.get("/api/admin/bookings", params={"status": "medhis_cancel"}).json() == []
    # after cancelling the patient may book again with the remembered package
    assert c.post("/api/booking/hold", headers=H(1), json={"date": MON, "session": "AM"}).status_code == 200
    assert c.post("/api/booking/confirm", headers=H(1)).json()["date"] == MON


def test_cancel_before_staff_confirm_needs_no_medhis_task_and_too_late(c):
    login(c)
    book(c, 1)
    assert c.post("/api/my/booking/cancel", headers=H(1), json={}).status_code == 200     # reason is optional
    assert c.get("/api/admin/bookings", params={"status": "medhis_cancel"}).json() == []
    book(c, 2)
    dbm.set_now(datetime(2026, 12, 4, 8, 30))                             # the session has started
    assert code(c.post("/api/my/booking/cancel", headers=H(2), json={})) == "too_late"


def test_admin_override_closes_a_day_and_validates_input(c):
    login(c)
    join(c, 1)
    assert c.put("/api/admin/overrides", json={"date": FRI, "closed": True}).status_code == 200
    assert c.get("/api/booking/days", headers=H(1)).json()["days"][0]["date"] == MON
    assert c.delete(f"/api/admin/overrides/{FRI}").status_code == 200
    assert c.get("/api/booking/days", headers=H(1)).json()["days"][0]["date"] == FRI
    assert c.put("/api/admin/config", json={"hold_ttl_minutes": 0}).status_code == 400
    assert c.put("/api/admin/config", json={"day_cutoff": "25:00"}).status_code == 400


@pytest.mark.skipif(not MONGO_URL, reason="needs a real MongoDB (set CHECKUP_TEST_MONGO_URL)")
def test_concurrent_holds_never_overbook(c):
    """30 people press the same Friday-afternoon slot at the same moment: 10 seats, 5 blood draws."""
    db, service = c.app.state.db, c.app.state.service
    for u in range(30):
        join(c, 100 + u, ("PKG_THYROID",) if u % 2 else ("PKG_EKG",))     # 15 blood draws, 15 without
    patients = [db.patients.find_one({"line_user_id": f"demo-user-{100 + u}"}) for u in range(30)]

    def press(p):
        try:
            svc.hold(db, service, p, date(2026, 12, 4), "PM")
            return "ok"
        except svc.BookingError as e:
            return e.code

    with ThreadPoolExecutor(max_workers=30) as pool:
        results = list(pool.map(press, patients))
    seats = list(db.seat_claims.find({"kind": "seat"}))
    blood_slots = db.seat_claims.count_documents({"kind": "blood"})
    assert len(seats) <= 10 and blood_slots <= 5
    assert len({s["slot_key"] for s in seats}) == len(seats)             # nobody shares a seat
    assert results.count("ok") == len(seats) and set(results) <= {"ok", "full"}
    assert sum(bool(s["needs_blood"]) for s in seats) == blood_slots     # every blood draw holds a quota slot
    assert len(seats) >= 5                                                # and the session really filled up
