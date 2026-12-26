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
FRI, TUE = "2026-12-04", "2026-12-08"   # Mon 7 Dec 2026 is a public holiday (default list), so Tue comes next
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
    assert [x["date"] for x in d["days"]][:2] == [FRI, TUE] and len(d["days"]) == 5
    assert d["days"][0]["am_available"] and not d["days"][0]["pm_available"] and d["days"][0]["fasting_am_only"]
    assert code(c.post("/api/booking/hold", headers=H(1), json={"date": FRI, "session": "PM"})) == "fasting_am_only"
    assert code(c.post("/api/booking/hold", headers=H(1), json={"date": "2026-12-03", "session": "AM"})) == "day_not_bookable"
    assert c.post("/api/booking/hold", headers=H(1), json={"date": FRI, "session": "AM"}).status_code == 200
    b = c.post("/api/booking/confirm", headers=H(1)).json()
    assert b["status"] == "pending_staff" and b["date"] == FRI and b["session"] == "AM" and b["can_cancel"]
    assert c.get("/api/my/booking", headers=H(1)).json()["booking"]["id"] == b["id"]
    # to change the day the patient must cancel first
    assert code(c.post("/api/booking/hold", headers=H(1), json={"date": TUE, "session": "AM"})) == "already_booked"


def test_package_50_up_from_the_hospital_list(c):
    """K1703004 (added 2026-12-26): 6,500 baht, the 21 tests of the hospital list, fasting -> morning only."""
    pkg = next(p for p in c.get("/api/screening/catalog").json() if p["code"] == "PKG_50_UP")
    assert pkg["price"] == 6500 and len(pkg["items"]) == 21
    book_50 = book(c, 1, codes=("PKG_50_UP",)).json()
    assert book_50["session"] == "AM" and book_50["packages"] == ["โปรแกรมตรวจสุขภาพ อายุ 50 ปีขึ้นไป"]
    assert len(book_50["items"]) == 21
    join(c, 2, ("PKG_50_UP",))
    assert code(c.post("/api/booking/hold", headers=H(2), json={"date": FRI, "session": "PM"})) == "fasting_am_only"


def test_booking_without_a_package(c):
    """2026-12-19: no screening / no package is allowed; treated as blood + fasting (morning only)."""
    assert c.post("/api/consent", headers=H(5), json={"consent": True}).status_code == 200
    assert c.post("/api/register", headers=H(5), json={"hn": "6800005"}).status_code == 200
    assert not c.get("/api/me", headers=H(5)).json()["has_packages"]
    pk = c.get("/api/my/packages", headers=H(5)).json()
    assert pk["packages"] == [] and pk["without_package"]
    assert pk["needs_blood"] and pk["needs_fasting"] and len(pk["notes"]) == 2      # fasting + blood prep
    d = c.get("/api/booking/days", headers=H(5)).json()
    assert d["without_package"] and d["needs_fasting"] and len(d["days"]) == 5
    assert d["days"][0]["am_available"] and not d["days"][0]["pm_available"]
    assert code(c.post("/api/booking/hold", headers=H(5), json={"date": FRI, "session": "PM"})) == "fasting_am_only"
    assert c.post("/api/booking/hold", headers=H(5), json={"date": FRI, "session": "AM"}).status_code == 200
    b = c.post("/api/booking/confirm", headers=H(5)).json()
    assert b["status"] == "pending_staff" and b["packages"] == [] and b["items"] == [] and b["without_package"]
    assert b["needs_fasting"] and b["notes"]
    login(c)
    a = c.get(f"/api/admin/bookings/{b['id']}").json()
    assert a["without_package"] and a["packages"] == [] and a["patient"]["hn"] == "6800005"
    # a booking made with a package says so
    assert not book(c, 6).json()["without_package"]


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


def test_double_confirm_keeps_the_seat(c, monkeypatch):
    """The patient presses "ยืนยันการนัด" twice: the second press arrives while the first is still running.
    Before 2026-12-19 the second press failed on the one-active-booking index and then deleted the seat
    claims of the first press, so the booking was left without a seat and the slot could be sold again."""
    db, service = c.app.state.db, c.app.state.service
    join(c, 1)
    assert c.post("/api/booking/hold", headers=H(1), json={"date": FRI, "session": "AM"}).status_code == 200
    patient = db.patients.find_one({"line_user_id": "demo-user-1"})
    real, second = svc.is_bookable_day, []

    def bookable_then_press_again(*a, **kw):              # runs inside the first confirm, before it saves
        if not second:
            second.append("pending")
            try:
                svc.confirm(db, service, patient)
                second[0] = "ok"
            except svc.BookingError as e:
                second[0] = (e.status, e.code)
        return real(*a, **kw)

    monkeypatch.setattr(svc, "is_bookable_day", bookable_then_press_again)
    first = c.post("/api/booking/confirm", headers=H(1))
    assert first.status_code == 200, first.text
    assert second == [(409, "confirm_in_progress")]
    assert db.appointment_requests.count_documents({"active": True}) == 1
    seat = db.seat_claims.find_one({"kind": "seat"})
    assert seat and seat["status"] == "booked" and seat["request_id"] == db.appointment_requests.find_one()["_id"]
    # a press after the first one finished just gets the same booking back
    again = c.post("/api/booking/confirm", headers=H(1))
    assert again.status_code == 200 and again.json()["id"] == first.json()["id"]
    assert db.seat_claims.count_documents({"kind": "seat", "status": "booked"}) == 1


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
    occ = c.get("/api/admin/occupancy").json()[1]["AM"]
    assert occ["booked"] == 0 and occ["waiting_medhis_cancel"] == 1                       # seat kept for MEDHIS
    tasks = c.get("/api/admin/bookings", params={"status": "medhis_cancel"}).json()
    assert len(tasks) == 1 and tasks[0]["medhis_cancel_needed"] and tasks[0]["cancel_reason"]
    assert c.post(f"/api/admin/bookings/{b['id']}/medhis-canceled").status_code == 200
    assert c.get("/api/admin/bookings", params={"status": "medhis_cancel"}).json() == []
    assert c.get("/api/admin/occupancy").json()[1]["AM"]["waiting_medhis_cancel"] == 0    # now it is free
    # after cancelling the patient may book again with the remembered package
    assert c.post("/api/booking/hold", headers=H(1), json={"date": TUE, "session": "AM"}).status_code == 200
    assert c.post("/api/booking/confirm", headers=H(1)).json()["date"] == TUE


def test_cancel_before_staff_confirm_needs_no_medhis_task_and_too_late(c):
    login(c)
    book(c, 1)
    assert c.post("/api/my/booking/cancel", headers=H(1), json={}).status_code == 200     # reason is optional
    assert c.get("/api/admin/bookings", params={"status": "medhis_cancel"}).json() == []
    book(c, 2)
    dbm.set_now(datetime(2026, 12, 4, 8, 30))                             # the session has started
    assert code(c.post("/api/my/booking/cancel", headers=H(2), json={})) == "too_late"


def test_seat_of_a_confirmed_booking_waits_for_the_medhis_cancel(c):
    login(c)
    c.put("/api/admin/config", json={"sessions": [{"name": "AM", "start": "08:30", "capacity": 1},
                                                  {"name": "PM", "start": "13:00", "capacity": 10, "blood_max": 5}]})
    b = book(c, 1).json()                                                 # the only AM seat on Friday
    c.post(f"/api/admin/bookings/{b['id']}/confirm", files={"slip": ("slip.png", PNG, "image/png")})
    assert c.post("/api/my/booking/cancel", headers=H(1), json={}).status_code == 200
    join(c, 2)
    fri = c.get("/api/booking/days", headers=H(2)).json()["days"][0]
    assert fri["date"] == FRI and not fri["am_available"]                 # still in MEDHIS -> not free yet
    assert code(c.post("/api/booking/hold", headers=H(2), json={"date": FRI, "session": "AM"})) == "full"
    assert c.post(f"/api/admin/bookings/{b['id']}/medhis-canceled").status_code == 200
    assert c.get("/api/booking/days", headers=H(2)).json()["days"][0]["am_available"]
    assert c.post("/api/booking/hold", headers=H(2), json={"date": FRI, "session": "AM"}).status_code == 200
    # cancelled before staff keyed it in: nothing in MEDHIS, so the seat is free at once
    c.post("/api/booking/confirm", headers=H(2))
    assert c.post("/api/my/booking/cancel", headers=H(2), json={}).status_code == 200
    join(c, 3)
    assert c.post("/api/booking/hold", headers=H(3), json={"date": FRI, "session": "AM"}).status_code == 200


def test_admin_override_closes_a_day_and_validates_input(c):
    login(c)
    join(c, 1)
    assert c.put("/api/admin/overrides", json={"date": FRI, "closed": True}).status_code == 200
    assert c.get("/api/booking/days", headers=H(1)).json()["days"][0]["date"] == TUE
    assert c.delete(f"/api/admin/overrides/{FRI}").status_code == 200
    assert c.get("/api/booking/days", headers=H(1)).json()["days"][0]["date"] == FRI
    assert c.put("/api/admin/config", json={"hold_ttl_minutes": 0}).status_code == 400
    assert c.put("/api/admin/config", json={"day_cutoff": "25:00"}).status_code == 400


def test_default_thai_holidays_are_skipped_and_staff_can_edit_them(c):
    from app.checkup.holidays import TH_HOLIDAYS
    from app.checkup.seed import seed
    assert all(date.fromisoformat(d).weekday() < 5 for d in TH_HOLIDAYS)          # weekends need no entry
    login(c)
    join(c, 1)
    cfg = c.get("/api/admin/config").json()
    assert set(TH_HOLIDAYS) <= set(cfg["holidays"]) and "2026-12-16" in cfg["holiday_names"]
    assert not any("แรงงาน" in n for n in cfg["holiday_names"].values())           # not a government holiday
    days = lambda: [x["date"][5:] for x in c.get("/api/booking/days", headers=H(1)).json()["days"]]
    assert days() == ["12-04", "12-08", "12-09", "12-11", "12-14"]                # 7 and 10 Dec are holidays
    dbm.set_now(datetime(2026, 12, 10, 10, 0))      # booking ON a holiday counts as the next working day
    assert days() == ["12-15", "12-17", "12-18", "12-21", "12-22"]                # 16 Dec is a holiday too
    dbm.set_now(NOW)

    # staff remove one date and add their own; the name is kept, other names stay
    mine = [d for d in cfg["holidays"] if d != "2026-12-07"] + ["2026-12-09"]
    r = c.put("/api/admin/config", json={"holidays": mine, "holiday_names": {"2026-12-09": "ปิดคลินิก"}}).json()
    assert "2026-12-07" not in r["holidays"] and "2026-12-07" not in r["holiday_names"]
    assert r["holiday_names"]["2026-12-09"] == "ปิดคลินิก" and r["holiday_names"]["2026-12-31"] == "วันสิ้นปี"
    assert days() == ["12-04", "12-07", "12-08", "12-11", "12-14"]
    seed(c.app.state.db)                                                          # a restart never puts it back
    assert "2026-12-07" not in c.get("/api/admin/config").json()["holidays"]
    assert c.put("/api/admin/config", json={"holidays": ["31/12/2026"]}).status_code == 400

    # a database made before the default list existed gets it once, keeping what staff had typed
    db = c.app.state.db
    db.booking_configs.update_one({}, {"$set": {"holidays": ["2026-12-25"]},
                                       "$unset": {"holiday_sources": "", "holiday_names": ""}})
    seed(db)
    got = c.get("/api/admin/config").json()["holidays"]
    assert "2026-12-25" in got and "2026-12-16" in got


def test_holidays_fill_themselves_in_for_the_next_year(c, monkeypatch):
    """The `holidays` library supplies this year and next year; staff edits always win."""
    from app.checkup import holidays as hol
    from app.checkup.seed import seed
    pytest.importorskip("holidays")
    login(c)
    join(c, 1)
    cfg = c.get("/api/admin/config").json()
    assert cfg["holiday_auto"]["enabled"] and cfg["holiday_auto"]["years"] == [2026, 2027]
    assert not any(d.startswith("2028") for d in cfg["holidays"])
    assert cfg["holiday_sources"]["2026-12-16"] == "system"

    # staff delete a system date and add their own
    mine = [d for d in cfg["holidays"] if d != "2027-04-06"] + ["2027-03-01"]
    r = c.put("/api/admin/config", json={"holidays": mine, "holiday_names": {"2027-03-01": "ปิดปรับปรุง"}}).json()
    assert r["holiday_sources"]["2027-03-01"] == "staff" and "2027-04-06" not in r["holidays"]

    dbm.set_now(datetime(2027, 1, 4, 9, 0))          # a new year: the first request of the day syncs
    c.get("/api/booking/days", headers=H(1))
    r = c.get("/api/admin/config").json()
    assert r["holiday_auto"]["years"] == [2027, 2028]
    assert "2028-04-06" in r["holidays"] and r["holiday_sources"]["2028-04-06"] == "system"   # Chakri Day 2028
    assert "2028-01-03" in r["holidays"]                               # 1 Jan 2028 is a Saturday -> Monday
    assert "2027-04-06" not in r["holidays"] and "2027-03-01" in r["holidays"]              # staff edits kept
    assert all(date.fromisoformat(d).weekday() < 5 for d in r["holidays"])
    seed(c.app.state.db)                                               # a restart changes nothing
    assert c.get("/api/admin/config").json()["holidays"] == r["holidays"]

    # staff put the deleted date back themselves: it is no longer remembered as removed
    r2 = c.put("/api/admin/config", json={"holidays": r["holidays"] + ["2027-04-06"]}).json()
    assert "2027-04-06" in r2["holidays"]

    # without the library the hand-checked list still works
    monkeypatch.setattr(hol, "library_holidays", lambda years: {})
    assert set(hol.default_holidays(date(2030, 1, 1))) == set(hol.TH_HOLIDAYS)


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
