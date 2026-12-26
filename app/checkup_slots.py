"""Slot-assignment algorithm for the health-checkup clinic (pure functions, no DB).

Rules (see specs / plan):
  * Two sessions per working day: AM (starts 08:30) and PM (starts 13:00),
    10-minute slots, 1 person per slot, ``slots_per_session`` slots each.
  * PM: at most ``pm_blood_max`` blood-draw patients. Blood-draw patients take the
    EARLIEST free slot (the lab closes early), non-blood patients the LATEST.
  * AM: no blood-draw cap; everyone takes the earliest free slot.
  * Offer the first ``offer_days`` working days that still have room for this patient.
  * Skip Saturday/Sunday and holidays.

Everything that was still an open question is a field on ``CheckupConfig``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Iterable, Optional

AM = "AM"
PM = "PM"


@dataclass(frozen=True)
class CheckupConfig:
    am_start: time = time(8, 30)
    pm_start: time = time(13, 0)
    slot_minutes: int = 10
    slots_per_session: int = 10      # 10 -> AM 08:30-10:00, PM 13:00-14:30 (set 11 for 10:10/14:40)
    session_capacity: int = 10       # people per session (can be < slots if slots_per_session=11)
    pm_blood_max: int = 5
    am_reserved_for_fasting: int = 0   # AM slots that people who do NOT need fasting may not take
    offer_days: int = 3              # days the patient submits (and candidate_days hint size)
    max_proposals: int = 3           # 1st proposal + 2 more, then refer to phone
    min_lead_days: int = 1           # earliest bookable day = today + this
    allow_pm_when_fasting: bool = True   # fasting patients: morning first; PM only when no morning is free at all


@dataclass(frozen=True)
class Booking:
    day: date
    slot: time
    needs_blood: bool


@dataclass(frozen=True)
class DayOffer:
    day: date
    session: str                       # AM | PM, chosen by the system
    slot: time                         # slot the patient would get (not reserved yet)
    fasting_pm_warning: bool = False   # PM assigned but patient must fast


def session_of(slot: time, cfg: CheckupConfig = CheckupConfig()) -> str:
    return AM if slot < cfg.pm_start else PM


def session_slots(session: str, cfg: CheckupConfig = CheckupConfig()) -> list[time]:
    start = cfg.am_start if session == AM else cfg.pm_start
    base = datetime.combine(date.min, start)
    return [
        (base + timedelta(minutes=cfg.slot_minutes * i)).time()
        for i in range(cfg.slots_per_session)
    ]


def is_working_day(d: date, holidays: Iterable[date] = ()) -> bool:
    return d.weekday() < 5 and d not in set(holidays)


def _in_session(bookings: Iterable[Booking], session: str, cfg: CheckupConfig) -> list[Booking]:
    return [b for b in bookings if session_of(b.slot, cfg) == session]


def remaining(day_bookings: Iterable[Booking], session: str, needs_blood: bool,
              cfg: CheckupConfig = CheckupConfig(), needs_fasting: bool = False) -> int:
    """How many more patients of this kind the session can take."""
    booked = _in_session(day_bookings, session, cfg)
    free = min(cfg.session_capacity, cfg.slots_per_session) - len(booked)
    if session == AM and not needs_fasting:
        free -= cfg.am_reserved_for_fasting      # keep the last AM slots for people who must fast
    if session == PM and needs_blood:
        free = min(free, cfg.pm_blood_max - sum(b.needs_blood for b in booked))
    return max(free, 0)


def assign_slot(day_bookings: Iterable[Booking], session: str, needs_blood: bool,
                cfg: CheckupConfig = CheckupConfig(), needs_fasting: bool = False) -> Optional[time]:
    """Pick the slot for a new patient, or None if the session cannot take them."""
    day_bookings = list(day_bookings)
    if remaining(day_bookings, session, needs_blood, cfg, needs_fasting) <= 0:
        return None
    taken = {b.slot for b in day_bookings}
    free = [s for s in session_slots(session, cfg) if s not in taken]
    if not free:
        return None
    # PM non-blood and not fasting -> latest free slot (keep early slots for blood draws, lab
    # closes early); everyone else (AM, PM blood, anyone fasting) -> earliest free slot
    latest = session == PM and not needs_blood and not needs_fasting
    return free[-1] if latest else free[0]


def pick_session(day_bookings: Iterable[Booking], needs_blood: bool, needs_fasting: bool,
                 cfg: CheckupConfig = CheckupConfig()) -> Optional[str]:
    """System chooses AM/PM for the patient (the patient does not pick).

    * must fast  -> AM first; PM as fallback (see ``next_proposal`` for the stricter cross-day rule)
    * no fasting -> PM first (keeps AM free for people who must fast); AM as fallback
    """
    day_bookings = list(day_bookings)
    order = (AM, PM) if needs_fasting else (PM, AM)
    for s in order:
        if s == PM and needs_fasting and not cfg.allow_pm_when_fasting:
            continue
        if remaining(day_bookings, s, needs_blood, cfg, needs_fasting) > 0:
            return s
    return None


def candidate_days(bookings: Iterable[Booking], needs_blood: bool, needs_fasting: bool,
                   today: date, window_end: date, holidays: Iterable[date] = (),
                   cfg: CheckupConfig = CheckupConfig()) -> list[DayOffer]:
    """First ``cfg.offer_days`` working days where the system can place this patient.

    Each offer already carries the session + slot the patient would get.
    """
    by_day: dict[date, list[Booking]] = {}
    for b in bookings:
        by_day.setdefault(b.day, []).append(b)
    holidays = set(holidays)

    offers: list[DayOffer] = []
    d = today + timedelta(days=cfg.min_lead_days)
    while d <= window_end and len(offers) < cfg.offer_days:
        if is_working_day(d, holidays):
            day_b = by_day.get(d, [])
            session = pick_session(day_b, needs_blood, needs_fasting, cfg)
            if session:
                slot = assign_slot(day_b, session, needs_blood, cfg, needs_fasting)
                offers.append(DayOffer(d, session, slot,
                                       fasting_pm_warning=needs_fasting and session == PM))
        d += timedelta(days=1)
    return offers


@dataclass(frozen=True)
class Negotiation:
    """State of one booking conversation: the patient's days + what was already refused."""
    preferred_days: tuple[date, ...]
    rejected_days: tuple[date, ...] = ()
    proposals_made: int = 0


REFER_MAX = "max_proposals"   # refused too many times -> suggest calling the hospital
REFER_NONE = "no_slot"        # none of the patient's days can take them -> suggest calling


def validate_preferred_days(days: Iterable[date], today: date, holidays: Iterable[date] = (),
                            cfg: CheckupConfig = CheckupConfig()) -> tuple[date, ...]:
    """Patient submits up to ``offer_days`` days. Returns them sorted, or raises ValueError."""
    days = sorted(set(days))
    if not days:
        raise ValueError("no days given")
    if len(days) > cfg.offer_days:
        raise ValueError(f"at most {cfg.offer_days} days")
    first = today + timedelta(days=cfg.min_lead_days)
    last = window_end_for(today)
    for d in days:
        if d < first or d > last:
            raise ValueError(f"{d} outside bookable window {first}..{last}")
        if not is_working_day(d, holidays):
            raise ValueError(f"{d} is not a working day")
    return tuple(days)


def next_proposal(neg: Negotiation, bookings: Iterable[Booking], needs_blood: bool,
                  needs_fasting: bool, cfg: CheckupConfig = CheckupConfig()
                  ) -> tuple[Optional[DayOffer], Negotiation, Optional[str]]:
    """Best single date+time for the patient, or (None, neg, reason) -> refer to phone.

    "Best" = the earliest of the patient's non-rejected days that the system can place.
    Fasting patients: the earliest day with a free MORNING; only if no day has a free morning
    is the earliest day with a free afternoon used (with a fasting warning).
    The slot is NOT reserved here; it is recomputed when the patient confirms.
    """
    if neg.proposals_made >= cfg.max_proposals:
        return None, neg, REFER_MAX
    by_day: dict[date, list[Booking]] = {}
    for b in bookings:
        by_day.setdefault(b.day, []).append(b)
    days = [d for d in sorted(neg.preferred_days) if d not in neg.rejected_days]

    def offer_for(d: date, session: str) -> tuple[DayOffer, Negotiation, None]:
        slot = assign_slot(by_day.get(d, []), session, needs_blood, cfg, needs_fasting)
        offer = DayOffer(d, session, slot, fasting_pm_warning=needs_fasting and session == PM)
        return offer, Negotiation(neg.preferred_days, neg.rejected_days, neg.proposals_made + 1), None

    if needs_fasting:
        # morning is mandatory: look at ALL the patient's days for a free morning first,
        # and only when there is no free morning anywhere may the afternoon be used
        sessions = [AM] + ([PM] if cfg.allow_pm_when_fasting else [])
        for session in sessions:
            for d in days:
                if remaining(by_day.get(d, []), session, needs_blood, cfg, True) > 0:
                    return offer_for(d, session)
        return None, neg, REFER_NONE

    for d in days:
        session = pick_session(by_day.get(d, []), needs_blood, needs_fasting, cfg)
        if session:
            return offer_for(d, session)
    return None, neg, REFER_NONE


def reject(neg: Negotiation, day: date) -> Negotiation:
    """Patient says the proposed day does not suit them."""
    return Negotiation(neg.preferred_days, neg.rejected_days + (day,), neg.proposals_made)


# --- what each test needs (DRAFT from the hospital price sheets; nurses must confirm) ---
# code: (needs_blood, requires_fasting)
ITEM_FLAGS: dict[str, tuple[bool, bool]] = {
    "FBS": (True, True), "LIPID": (True, True), "CHOLESTEROL": (True, True),
    "URIC": (True, True), "US_UPPER_ABD": (False, True),
    "CBC": (True, False), "LFT": (True, False), "KIDNEY": (True, False),
    "HBA1C": (True, False), "ELECTROLYTE": (True, False), "TUMOR_MARKER": (True, False),
    "HEPATITIS": (True, False), "THYROID": (True, False), "HIV": (True, False),
    "BLOOD_GROUP": (True, False),
    "PHYSICAL": (False, False), "VA": (False, False), "CXR": (False, False),
    "URINE": (False, False), "STOOL": (False, False), "STOOL_OB": (False, False),
    "EKG": (False, False), "STRESS_TEST": (False, False), "ECHO": (False, False),
    "THINPREP": (False, False),
    # added 2026-12-26 for the 50+ programme (hospital list K1703004): one code per test on that list
    "HBSAG": (True, False), "ANTI_HBS": (True, False), "AFP": (True, False), "CEA": (True, False),
    "BMD": (False, False),
}
_BASE = ["PHYSICAL", "VA", "CXR", "CBC", "FBS", "URINE", "STOOL", "KIDNEY"]
PACKAGES: dict[str, list[str]] = {
    "U30": _BASE + ["LFT", "URIC", "CHOLESTEROL"],
    "30_39": _BASE + ["LFT", "URIC", "LIPID"],
    "40_49": _BASE + ["LFT", "URIC", "LIPID", "STOOL_OB", "EKG", "US_UPPER_ABD"],
    # K1703004 อายุ 50 ปีขึ้นไป (6,500 บาท, 21 รายการ); LFT here is the full liver panel
    "50_UP": _BASE + ["HBA1C", "LIPID", "LFT", "URIC", "STOOL_OB", "EKG", "US_UPPER_ABD", "ELECTROLYTE",
                      "HBSAG", "ANTI_HBS", "AFP", "CEA", "BMD"],
}


def needs_from_items(codes: Iterable[str]) -> tuple[bool, bool]:
    """(needs_blood, requires_fasting) for any mix of package codes and single-item codes."""
    blood = fasting = False
    for c in codes:
        for item in PACKAGES.get(c, [c]):
            b, f = ITEM_FLAGS[item]
            blood, fasting = blood or b, fasting or f
    return blood, fasting


def window_end_for(month_of_request: date) -> date:
    """Last day of the month AFTER the request month (request month + 1 month)."""
    y, m = month_of_request.year, month_of_request.month + 2
    if m > 12:
        y, m = y + 1, m - 12
    return date(y, m, 1) - timedelta(days=1)
