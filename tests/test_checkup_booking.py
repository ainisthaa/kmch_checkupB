import random
from datetime import date, datetime, timedelta

from app.checkup_booking import (
    AM, PM, Booking, BookingConfig, DayOverride, booking_day, can_cancel, cancel, confirm, day_options,
    first_bookable_day, is_bookable_day, make_hold, remaining, staff_confirm,
)

CFG = BookingConfig()
NOW = datetime(2026, 12, 2, 10, 0)        # Wednesday 10:00 -> first bookable day is Friday
FRI, MON, TUE, WED, THU = (date(2026, 12, d) for d in (4, 7, 8, 9, 10))
_n = [0]


def at(day, hh, mm=0):
    return datetime(2026, 12, day, hh, mm)


def bk(day, session, blood=False, pid=None, status="pending_staff"):
    _n[0] += 1
    return Booking(f"b{_n[0]}", pid or f"p{_n[0]}", day, session, blood, status=status)


def fill(day, session, n, blood=False):
    return [bk(day, session, blood) for _ in range(n)]


def test_cutoff_decides_which_working_day_a_booking_counts_for():
    assert booking_day(at(7, 10)) == MON                    # Monday morning
    assert booking_day(at(7, 15, 59)) == MON
    assert booking_day(at(7, 16)) == TUE                    # from 16:00 on -> next working day
    assert booking_day(at(7, 23)) == TUE
    assert booking_day(at(4, 17)) == MON                    # Friday evening -> Monday
    assert booking_day(at(5, 9)) == MON                     # Saturday -> Monday
    assert booking_day(at(4, 17), holidays=[MON]) == TUE


def test_lead_time_is_booking_day_plus_two_working_days():
    assert first_bookable_day(at(7, 10)) == WED             # Mon 10:00 -> Wed
    assert first_bookable_day(at(7, 23)) == THU             # Mon 23:00 -> Thu (the advisor's question)
    assert first_bookable_day(at(4, 9)) == TUE              # Fri 09:00 -> Tue
    assert first_bookable_day(at(4, 17)) == WED             # Fri 17:00 -> counts as Mon -> Wed
    assert first_bookable_day(at(5, 9)) == WED              # Sat -> counts as Mon -> Wed
    assert first_bookable_day(at(4, 9), holidays=[MON]) == WED
    assert is_bookable_day(FRI, NOW) and not is_bookable_day(date(2026, 12, 3), NOW)
    assert not is_bookable_day(FRI, at(2, 16, 30))          # Wed after cut-off: Friday is too soon
    assert is_bookable_day(MON, at(2, 16, 30))


def test_staff_always_get_one_full_working_day():
    for day in range(1, 12):
        for hh in (0, 9, 15, 16, 23):
            now = at(day, hh)
            first = first_bookable_day(now)
            between = [d for d in (now.date() + timedelta(days=i) for i in range(1, 10))
                       if d < first and d.weekday() < 5]
            assert len(between) >= 1, (now, first)


def test_shows_5_working_days_skipping_weekend_and_holiday():
    days = [o.day for o in day_options(NOW, [], [], False, False, holidays=[MON])]
    assert days == [FRI, TUE, WED, THU, date(2026, 12, 11)]
    late = [o.day for o in day_options(at(7, 23), [], [], False, False)]
    assert late[0] == THU and len(late) == 5


def test_each_session_is_marked_available_or_full():
    bs = fill(FRI, AM, 10)
    o = day_options(NOW, bs, [], False, False)[0]
    assert o.day == FRI and not o.am_available and o.pm_available and o.available
    bs += fill(FRI, PM, 10)
    o = day_options(NOW, bs, [], False, False)[0]
    assert not o.am_available and not o.pm_available and not o.available      # shown as full, not hidden
    assert len(day_options(NOW, bs, [], False, False)) == 5


def test_pm_blood_cap_per_patient_type():
    bs = fill(FRI, PM, 5, True)
    blood = day_options(NOW, bs, [], True, False)[0]
    plain = day_options(NOW, bs, [], False, False)[0]
    assert blood.am_available and not blood.pm_available      # PM blood cap hit
    assert plain.pm_available
    assert remaining(FRI, PM, True, bs, [], NOW) == 0
    assert remaining(FRI, PM, False, bs, [], NOW) == 5


def test_fasting_patient_can_only_pick_am():
    o = day_options(NOW, [], [], True, True)[0]
    assert o.am_available and not o.pm_available and o.fasting_am_only    # PM closed although it is empty
    assert make_hold("A", FRI, PM, True, True, NOW, [], [])[1] == "fasting_am_only"
    h, why = make_hold("A", FRI, AM, True, True, NOW, [], [])
    assert why is None and h.session == AM
    # fasting without a blood draw (e.g. upper-abdomen ultrasound) is AM-only too
    assert make_hold("A", FRI, PM, False, True, NOW, [], [])[1] == "fasting_am_only"
    # morning full -> the whole day is unavailable for a fasting patient, even with PM empty
    full_am = fill(FRI, AM, 10)
    o = day_options(NOW, full_am, [], True, True)[0]
    assert not o.available
    assert make_hold("A", FRI, AM, True, True, NOW, full_am, [])[1] == "full"


def test_non_fasting_patient_chooses_am_or_pm():
    o = day_options(NOW, [], [], True, False)[0]
    assert o.am_available and o.pm_available and not o.fasting_am_only
    assert make_hold("A", FRI, PM, True, False, NOW, [], [])[0].session == PM
    assert make_hold("A", FRI, AM, False, False, NOW, [], [])[0].session == AM


def test_admin_override_capacity_and_closed_day():
    ov = {FRI: DayOverride(am_capacity=2, pm_capacity=0), MON: DayOverride(closed=True),
          TUE: DayOverride(pm_blood_max=1)}
    bs = fill(FRI, AM, 2)
    assert not day_options(NOW, bs, [], False, False, overrides=ov)[0].available
    days = [o.day for o in day_options(NOW, [], [], False, False, overrides=ov)]
    assert MON not in days
    assert remaining(TUE, PM, True, [], [], NOW, overrides=ov) == 1
    assert remaining(WED, PM, True, [], [], NOW, overrides=ov) == 5


def test_patient_picks_session_and_full_session_is_refused():
    bs = fill(FRI, AM, 10)
    assert make_hold("A", FRI, AM, False, False, NOW, bs, [])[1] == "full"
    assert make_hold("A", FRI, PM, False, False, NOW, bs, [])[1] is None
    assert make_hold("A", FRI, "EVENING", False, False, NOW, bs, [])[1] == "bad_session"
    assert make_hold("A", date(2026, 12, 3), AM, False, False, NOW, [], [])[1] == "day_not_bookable"


def test_hold_lasts_fixed_15_minutes():
    h, why = make_hold("A", FRI, PM, False, False, NOW, [], [])
    assert why is None and h.expires_at == NOW + timedelta(minutes=15)
    others = fill(FRI, PM, 9)
    assert remaining(FRI, PM, False, others, [h], NOW, owner="B") == 0                          # held seat counts
    assert remaining(FRI, PM, False, others, [h], NOW, owner="A") == 1                          # own hold does not
    assert remaining(FRI, PM, False, others, [h], NOW + timedelta(minutes=14), owner="B") == 0  # still held
    assert remaining(FRI, PM, False, others, [h], NOW + timedelta(minutes=15), owner="B") == 1  # released


def test_many_people_never_overbook_when_holding():
    rng = random.Random(3)
    bookings, holds = [], []
    for i in range(120):
        blood = rng.random() < 0.6
        fast = blood and rng.random() < 0.9
        session = rng.choice([AM, PM])
        h, why = make_hold(f"p{i}", FRI, session, blood, fast, NOW, bookings, holds)
        if h is None:
            assert why == ("fasting_am_only" if fast and session == PM else "full")
            continue
        assert not (fast and h.session == PM)                 # a fasting patient never lands in PM
        holds.append(h)
        if rng.random() < 0.7:                                # confirm; the others just leave (hold stays)
            r = confirm(h, f"b{i}", (), NOW, bookings, [x for x in holds if x is not h])
            assert r.booking
            bookings.append(r.booking)
            holds = [x for x in holds if x is not h]
    for s in (AM, PM):
        assert sum(b.session == s for b in bookings) + sum(x.session == s for x in holds) <= 10
    assert sum(b.needs_blood for b in bookings if b.session == PM) + \
        sum(x.needs_blood for x in holds if x.session == PM) <= 5


def test_confirm_with_live_hold():
    h, _ = make_hold("A", FRI, AM, True, True, NOW, [], [])
    r = confirm(h, "b1", ("U30",), NOW + timedelta(minutes=10), [], [h])
    assert r.reason is None and r.booking.session == AM and r.booking.day == FRI
    assert r.booking.status == "pending_staff" and r.booking.items == ("U30",)


def test_confirm_after_expiry_only_if_the_session_still_has_room():
    h, _ = make_hold("A", FRI, AM, True, True, NOW, [], [])
    later = NOW + timedelta(minutes=20)
    assert confirm(h, "b1", (), later, fill(FRI, AM, 9, True), []).booking.session == AM
    assert confirm(h, "b1", (), later, fill(FRI, AM, 10, True), []).reason == "hold_expired_full"


def test_confirm_refused_when_too_soon_and_for_second_booking():
    h, _ = make_hold("A", FRI, PM, False, False, NOW, [], [])
    assert confirm(h, "b1", (), at(2, 16, 5), [], [h]).reason == "day_not_bookable"   # passed the cut-off
    mine = bk(TUE, AM, pid="A")
    assert confirm(h, "b2", (), NOW, [mine], [h]).reason == "already_booked"
    assert make_hold("A", FRI, PM, False, False, NOW, [mine], [])[1] == "already_booked"


def test_cancel_any_time_before_session_starts():
    am, pm = bk(TUE, AM), bk(TUE, PM)
    assert can_cancel(am, at(8, 8, 29)) and not can_cancel(am, at(8, 8, 30))
    assert can_cancel(pm, at(8, 12, 59)) and not can_cancel(pm, at(8, 13))


def test_staff_confirm_then_cancel_flags_medhis():
    b = Booking("b1", "A", TUE, AM, True, ("U30",))
    assert b.status == "pending_staff"
    ok, why = staff_confirm(b)
    assert why is None and ok.status == "confirmed"
    assert staff_confirm(ok)[1] == "not_pending"
    assert remaining(TUE, AM, False, [ok], [], NOW) == 9                 # confirmed still holds the seat
    assert make_hold("A", WED, AM, True, True, NOW, [ok], [])[1] == "already_booked"
    _, rec_pending, _, _ = cancel(b, NOW, "sick", False)
    done, rec_confirmed, _, _ = cancel(ok, NOW, "sick", False)
    assert not rec_pending.medhis_cancel_needed and rec_confirmed.medhis_cancel_needed
    assert make_hold("A", WED, AM, True, True, NOW, [done], [])[1] is None   # cancelled -> may book again


def test_cancel_returns_record_interest_and_frees_seat():
    b = Booking("b1", "A", TUE, AM, True, ("U30", "EKG"))
    done, rec, interest, why = cancel(b, at(5, 9), "sick", True)
    assert why is None and done.status == "canceled"
    assert rec.reason == "sick" and rec.wants_reschedule and rec.session == AM
    assert rec.hours_before_session == 71.5
    assert interest.items == ("U30", "EKG") and interest.needs() == (True, True)
    assert remaining(TUE, AM, False, [done], [], NOW) == 10          # seat returned


def test_cancel_refusals():
    b = Booking("b1", "A", TUE, AM, True)
    assert cancel(b, at(8, 9), "sick", False)[3] == "too_late"       # session already started
    assert cancel(b, NOW, "nonsense", False)[3] == "bad_reason"
    gone = Booking("b1", "A", TUE, AM, True, status="canceled")
    assert cancel(gone, NOW, "sick", False)[3] == "not_active"


def test_change_day_means_cancel_then_book_again():
    b = Booking("b1", "A", TUE, AM, True, ("U30",))
    assert make_hold("A", WED, AM, True, True, NOW, [b], [])[1] == "already_booked"
    done, _, interest, _ = cancel(b, NOW, "schedule_conflict", True)
    blood, fast = interest.needs()                                   # no need to re-pick the package
    h, why = make_hold("A", WED, AM, blood, fast, NOW, [done], [])
    assert why is None and h.session == AM


def test_patient_may_book_several_services_but_one_per_service():
    other = BookingConfig(service_id="vaccine")
    mine = Booking("b1", "A", TUE, AM, False, service_id="vaccine")
    assert make_hold("A", FRI, PM, False, False, NOW, [mine], [])[1] is None              # checkup still free
    assert make_hold("A", FRI, PM, False, False, NOW, [mine], [], cfg=other)[1] == "already_booked"
