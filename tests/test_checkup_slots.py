import random

import pytest
from datetime import date, time

from app.checkup_slots import (
    AM, PM, REFER_MAX, REFER_NONE, Booking, CheckupConfig, Negotiation,
    assign_slot, candidate_days, next_proposal, reject, validate_preferred_days,
    needs_from_items, remaining, session_slots, window_end_for,
)

CFG = CheckupConfig()
MON = date(2026, 12, 7)  # a Monday


def book(bookings, day, session, blood, cfg=CFG):
    slot = assign_slot([b for b in bookings if b.day == day], session, blood, cfg)
    assert slot is not None
    bookings.append(Booking(day, slot, blood))
    return slot


def test_slot_times():
    am = session_slots(AM)
    pm = session_slots(PM)
    assert am[0] == time(8, 30) and am[-1] == time(10, 0) and len(am) == 10
    assert pm[0] == time(13, 0) and pm[-1] == time(14, 30) and len(pm) == 10
    c11 = CheckupConfig(slots_per_session=11)
    assert session_slots(AM, c11)[-1] == time(10, 10)
    assert session_slots(PM, c11)[-1] == time(14, 40)


def test_pm_blood_cap_and_non_blood_still_accepted():
    bs = []
    for _ in range(5):
        book(bs, MON, PM, True)
    assert assign_slot(bs, PM, True) is None            # 6th blood refused
    assert assign_slot(bs, PM, False) is not None        # non-blood still ok
    assert remaining(bs, PM, True) == 0
    assert remaining(bs, PM, False) == 5


def test_pm_blood_goes_first_non_blood_goes_last_any_order():
    bs = []
    order = [True, False, True, False, False, True, False, True, False, True]  # 5 blood
    for blood in order:
        book(bs, MON, PM, blood)
    slots = sorted(bs, key=lambda b: b.slot)
    flags = [b.needs_blood for b in slots]
    assert flags == [True] * 5 + [False] * 5


def test_am_fills_earliest_first_and_caps_at_10():
    bs = []
    got = [book(bs, MON, AM, True) for _ in range(10)]
    assert got == session_slots(AM)
    assert assign_slot(bs, AM, True) is None


def test_no_double_slot():
    bs = []
    for _ in range(10):
        book(bs, MON, AM, False)
    assert len({b.slot for b in bs}) == 10


def test_skips_weekends_and_holidays_and_returns_3_days():
    today = date(2026, 12, 3)   # Thursday; lead 1 -> Fri Dec 4
    offers = candidate_days([], False, False, today, date(2027, 1, 31),
                            holidays=[date(2026, 12, 7)])
    days = [o.day for o in offers]
    assert days == [date(2026, 12, 4), date(2026, 12, 8), date(2026, 12, 9)]


def test_full_day_is_skipped():
    bs = []
    for _ in range(10):
        book(bs, MON, AM, False)
        book(bs, MON, PM, False)
    offers = candidate_days(bs, False, False, date(2026, 12, 4), date(2027, 1, 31))
    assert MON not in [o.day for o in offers]


def test_blood_patient_skips_day_when_pm_blood_full_and_am_full():
    bs = []
    for _ in range(10):
        book(bs, MON, AM, False)
    for _ in range(5):
        book(bs, MON, PM, True)
    blood = candidate_days(bs, True, False, date(2026, 12, 4), date(2027, 1, 31))
    nonblood = candidate_days(bs, False, False, date(2026, 12, 4), date(2027, 1, 31))
    assert MON not in [o.day for o in blood]
    assert MON in [o.day for o in nonblood]


def test_system_picks_session_fasting_am_nonfasting_pm():
    f = candidate_days([], True, True, date(2026, 12, 4), date(2027, 1, 31))[0]
    n = candidate_days([], False, False, date(2026, 12, 4), date(2027, 1, 31))[0]
    assert f.session == AM and f.slot == time(8, 30) and not f.fasting_pm_warning
    assert n.session == PM and n.slot == time(14, 30)   # non-blood takes the latest PM slot


def test_candidate_days_fasting_pm_fallback_with_warning_and_strict_option():
    bs = []
    for _ in range(10):
        book(bs, MON, AM, True)
    o = [x for x in candidate_days(bs, True, True, date(2026, 12, 4), date(2027, 1, 31)) if x.day == MON]
    assert o and o[0].session == PM and o[0].fasting_pm_warning and o[0].slot == time(13, 0)
    strict = CheckupConfig(allow_pm_when_fasting=False)
    days = [x.day for x in candidate_days(bs, True, True, date(2026, 12, 4), date(2027, 1, 31), cfg=strict)]
    assert MON not in days


def test_fasting_prefers_a_free_morning_on_a_later_day_over_pm_on_an_earlier_day():
    bs = []
    for _ in range(10):
        book(bs, D1, AM, True)                         # D1 morning is full, D2 morning is free
    offer, _, why = next_proposal(_neg(D1, D2, D3), bs, True, True)
    assert why is None and offer.day == D2 and offer.session == AM and not offer.fasting_pm_warning


def test_fasting_uses_pm_only_when_no_morning_is_free_anywhere():
    bs = []
    for d in (D1, D2, D3):
        for _ in range(10):
            book(bs, d, AM, True)
    offer, _, why = next_proposal(_neg(D1, D2, D3), bs, True, True)
    assert why is None and offer.day == D1 and offer.session == PM
    assert offer.fasting_pm_warning and offer.slot == time(13, 0)
    strict = CheckupConfig(allow_pm_when_fasting=False)
    assert next_proposal(_neg(D1, D2, D3), bs, True, True, strict)[2] == REFER_NONE


def test_fasting_non_blood_in_pm_gets_earliest_slot():
    bs = []
    book(bs, MON, PM, False)                           # takes 14:30 (latest)
    assert assign_slot(bs, PM, False, needs_fasting=True) == time(13, 0)
    assert assign_slot(bs, PM, False) == time(14, 20)  # non-fasting non-blood still goes last


def test_offer_slot_matches_assign_slot():
    bs = []
    book(bs, MON, PM, False)
    book(bs, MON, PM, True)
    o = candidate_days(bs, True, False, date(2026, 12, 4), date(2027, 1, 31))[0]
    assert o.day == date(2026, 12, 4) or o.day == MON
    if o.day == MON:
        assert o.slot == assign_slot([x for x in bs if x.day == MON], o.session, True)


def test_needs_from_items_packages_and_singles():
    assert needs_from_items(["U30"]) == (True, True)
    assert needs_from_items(["40_49"]) == (True, True)
    assert needs_from_items(["EKG"]) == (False, False)
    assert needs_from_items(["THINPREP", "STOOL_OB"]) == (False, False)
    assert needs_from_items(["US_UPPER_ABD"]) == (False, True)
    assert needs_from_items(["TUMOR_MARKER"]) == (True, False)
    assert needs_from_items(["EKG", "FBS"]) == (True, True)


def test_window_end():
    assert window_end_for(date(2026, 11, 25)) == date(2026, 12, 31)
    assert window_end_for(date(2026, 12, 5)) == date(2027, 1, 31)


def test_simulation_invariants():
    rng = random.Random(7)
    bs = []
    today = date(2026, 12, 1)
    end = window_end_for(today)
    for _ in range(600):
        blood = rng.random() < 0.8
        fasting = blood and rng.random() < 0.9
        offers = candidate_days(bs, blood, fasting, today, end)
        if not offers:
            break
        offer = rng.choice(offers)
        bs.append(Booking(offer.day, offer.slot, blood))
    by_day = {}
    for b in bs:
        by_day.setdefault(b.day, []).append(b)
    for d, day_b in by_day.items():
        assert d.weekday() < 5
        assert len({b.slot for b in day_b}) == len(day_b)          # unique slots
        am = [b for b in day_b if b.slot < CFG.pm_start]
        pm = [b for b in day_b if b.slot >= CFG.pm_start]
        assert len(am) <= 10 and len(pm) <= 10
        assert sum(b.needs_blood for b in pm) <= 5
        # in PM all blood draws come before all non-blood
        ordered = [b.needs_blood for b in sorted(pm, key=lambda b: b.slot)]
        assert ordered == sorted(ordered, reverse=True)


TODAY = date(2026, 12, 3)  # Thursday
D1, D2, D3 = date(2026, 12, 8), date(2026, 12, 9), date(2026, 12, 10)  # Tue, Wed, Thu


def _neg(*days):
    return Negotiation(tuple(days))


def test_validate_preferred_days():
    assert validate_preferred_days([D3, D1, D1], TODAY) == (D1, D3)
    bad_inputs = [
        [],                                          # empty
        [D1, D2, D3, date(2026, 12, 11)],            # more than 3
        [TODAY],                                     # no lead time
        [date(2026, 12, 12)],                        # Saturday
        [date(2027, 2, 2)],                          # beyond end of next month
    ]
    for bad in bad_inputs:
        with pytest.raises(ValueError):
            validate_preferred_days(bad, TODAY)
    with pytest.raises(ValueError):
        validate_preferred_days([D1], TODAY, holidays=[D1])


def test_first_proposal_is_earliest_preferred_day():
    offer, neg, why = next_proposal(_neg(D3, D1, D2), [], True, True)
    assert why is None and offer.day == D1 and offer.session == AM and offer.slot == time(8, 30)
    assert neg.proposals_made == 1


def test_rejection_moves_to_next_day_then_phone_after_3():
    neg = _neg(D1, D2, D3)
    days = []
    for _ in range(3):
        offer, neg, why = next_proposal(neg, [], False, False)
        assert why is None
        days.append(offer.day)
        neg = reject(neg, offer.day)
    assert days == [D1, D2, D3]
    offer, neg, why = next_proposal(neg, [], False, False)
    assert offer is None and why == REFER_MAX


def test_proposal_max_is_3_even_with_more_options_than_days_rejected():
    cfg = CheckupConfig(max_proposals=2)
    neg = _neg(D1, D2, D3)
    for _ in range(2):
        offer, neg, _ = next_proposal(neg, [], False, False, cfg)
        neg = reject(neg, offer.day)
    assert next_proposal(neg, [], False, False, cfg)[2] == REFER_MAX


def test_full_day_is_skipped_and_no_slot_refers_to_phone():
    bs = []
    for d in (D1, D2, D3):
        for _ in range(10):
            book(bs, d, AM, False)
            book(bs, d, PM, False)
    offer, neg, why = next_proposal(_neg(D1, D2, D3), bs, False, False)
    assert offer is None and why == REFER_NONE and neg.proposals_made == 0

    bs2 = [b for b in bs if b.day != D2]               # only D2 has room
    offer, _, why = next_proposal(_neg(D1, D2, D3), bs2, False, False)
    assert why is None and offer.day == D2


def test_proposal_uses_slot_rules():
    bs = []
    book(bs, D1, PM, True)
    book(bs, D1, PM, True)
    offer, _, _ = next_proposal(_neg(D1), bs, True, False)     # blood, no fasting -> PM
    assert offer.session == PM and offer.slot == time(13, 20)  # earliest free for blood
    offer, _, _ = next_proposal(_neg(D1), bs, False, False)    # non-blood -> PM latest
    assert offer.session == PM and offer.slot == time(14, 30)


def test_am_reservation_blocks_non_fasting_from_last_am_slots_only():
    cfg = CheckupConfig(am_reserved_for_fasting=3)
    bs = []
    for _ in range(7):
        book(bs, MON, AM, True, cfg)
    assert remaining(bs, AM, False, cfg, needs_fasting=False) == 0   # non-fasting: 10 - 3 reserved - 7 booked
    assert remaining(bs, AM, True, cfg, needs_fasting=True) == 3     # fasting may still use the last 3
    assert assign_slot(bs, AM, False, cfg) is None
    assert assign_slot(bs, AM, True, cfg, needs_fasting=True) == time(9, 40)
    assert remaining(bs, PM, False, cfg) == 10                       # PM unaffected
