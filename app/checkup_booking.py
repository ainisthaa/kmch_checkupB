"""Health-checkup booking v2 (advisor's design): AM/PM sessions with capacity, no time slots.

Pure functions, no DB. Times are naive Asia/Bangkok datetimes.

Rules (2026-12-07)
  * Patient sees ``days_shown`` (5) working days, each with AM and PM marked available / full
    for THEM, and picks the day AND the session. A patient who must fast may only pick AM
    (2026-12-09); only patients who do not need to fast choose between AM and PM.
  * Capacity per session (AM 10, PM 10, PM blood draws <= 5) comes from ``BookingConfig`` and can
    be overridden per day (``DayOverride``) -> this is what the admin page edits.
  * Lead time: a booking made before ``day_cutoff`` (16:00) on a working day belongs to that day;
    after the cut-off or on a non-working day it belongs to the next working day. The earliest
    appointment is that booking day + ``min_lead_working_days`` (2) working days, so staff always
    have at least one full working day to key it into MEDHIS and send the slip.
    (Mon 10:00 -> Wed, Mon 23:00 -> Thu, Fri 17:00 -> Wed.)
  * Picking a day + session HOLDS the seat for a fixed ``hold_ttl`` (15 min), whether or not the
    mini-app stays open. Confirm turns the hold into a booking.
  * A new booking is ``pending_staff``; staff key it into MEDHIS and send the appointment slip
    -> ``confirmed``. Both states hold the seat.
  * The patient may cancel any time before the session starts (no penalty). If staff had already
    confirmed, the cancel record says MEDHIS must be cancelled too, and the seat stays taken until
    staff have done that (2026-12-12; kept in ``seat_claims`` by app/checkup/service.py). To change
    the day the patient cancels first, then books again; the package interest is kept (``Interest``).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Iterable, Mapping, Optional

from app.checkup_slots import needs_from_items

AM, PM = "AM", "PM"
PENDING, CONFIRMED, CANCELED = "pending_staff", "confirmed", "canceled"
ACTIVE_STATUSES = (PENDING, CONFIRMED)   # both hold a seat and block a second booking


@dataclass(frozen=True)
class SessionConfig:
    name: str
    start: time                      # when the clinic opens for this session
    capacity: int
    blood_max: Optional[int] = None  # cap on blood-draw patients (None = no cap)


@dataclass(frozen=True)
class BookingConfig:
    service_id: str = "checkup"      # one config + counters per service
    am: SessionConfig = SessionConfig(AM, time(8, 30), 10, None)
    pm: SessionConfig = SessionConfig(PM, time(13, 0), 10, 5)
    days_shown: int = 5
    max_ahead_days: int = 60
    day_cutoff: time = time(16, 0)   # bookings from this time on count as the next working day
    min_lead_working_days: int = 2   # earliest appointment = booking day + this many working days
    hold_ttl: timedelta = timedelta(minutes=15)   # fixed; not extended and not released on close

    def session(self, name: str) -> SessionConfig:
        return self.am if name == AM else self.pm


@dataclass(frozen=True)
class DayOverride:
    """Admin changes for one date. None = use the default from BookingConfig."""
    closed: bool = False
    am_capacity: Optional[int] = None
    pm_capacity: Optional[int] = None
    pm_blood_max: Optional[int] = None


@dataclass(frozen=True)
class Booking:
    booking_id: str
    patient_id: str
    day: date
    session: str
    needs_blood: bool
    items: tuple[str, ...] = ()
    status: str = PENDING
    service_id: str = "checkup"


@dataclass(frozen=True)
class Hold:
    patient_id: str
    day: date
    session: str
    needs_blood: bool
    expires_at: datetime


@dataclass(frozen=True)
class DayOption:
    day: date
    am_available: bool               # False -> that session cannot be picked by this patient
    pm_available: bool               # always False for a patient who must fast
    fasting_am_only: bool = False    # PM is closed because the patient must fast (not because it is full)

    @property
    def available(self) -> bool:
        return self.am_available or self.pm_available


Overrides = Mapping[date, DayOverride]


# ---------- calendar ----------
def is_working_day(d: date, holidays: Iterable[date] = (), overrides: Overrides = {}) -> bool:
    ov = overrides.get(d)
    return d.weekday() < 5 and d not in set(holidays) and not (ov and ov.closed)


def booking_day(now: datetime, holidays: Iterable[date] = (), overrides: Overrides = {},
                cfg: BookingConfig = BookingConfig()) -> date:
    """The working day a booking made at ``now`` counts for (the staff's processing day).

    Before ``day_cutoff`` on a working day -> that day; otherwise the next working day.
    """
    holidays = set(holidays)
    d = now.date()
    if is_working_day(d, holidays, overrides) and now.time() < cfg.day_cutoff:
        return d
    d += timedelta(days=1)
    while not is_working_day(d, holidays, overrides):
        d += timedelta(days=1)
    return d


def first_bookable_day(now: datetime, holidays: Iterable[date] = (), overrides: Overrides = {},
                       cfg: BookingConfig = BookingConfig()) -> date:
    """``booking_day(now)`` + ``min_lead_working_days`` working days."""
    holidays = set(holidays)
    d, seen = booking_day(now, holidays, overrides, cfg), 0
    while seen < cfg.min_lead_working_days:
        d += timedelta(days=1)
        if is_working_day(d, holidays, overrides):
            seen += 1
    return d


def is_bookable_day(day: date, now: datetime, holidays: Iterable[date] = (),
                    overrides: Overrides = {}, cfg: BookingConfig = BookingConfig()) -> bool:
    return (is_working_day(day, holidays, overrides)
            and day >= first_bookable_day(now, holidays, overrides, cfg)
            and day <= now.date() + timedelta(days=cfg.max_ahead_days))


# ---------- capacity ----------
def capacity(day: date, session: str, cfg: BookingConfig, overrides: Overrides = {}) -> tuple[int, Optional[int]]:
    sc, ov = cfg.session(session), overrides.get(day)
    cap, blood = sc.capacity, sc.blood_max
    if ov:
        o_cap = ov.am_capacity if session == AM else ov.pm_capacity
        cap = cap if o_cap is None else o_cap
        if session == PM and ov.pm_blood_max is not None:
            blood = ov.pm_blood_max
    return cap, blood


def remaining(day: date, session: str, needs_blood: bool, bookings: Iterable[Booking],
              holds: Iterable[Hold], now: datetime, cfg: BookingConfig = BookingConfig(),
              overrides: Overrides = {}, owner: Optional[str] = None) -> int:
    """Seats left for this kind of patient. Other people's live holds count as taken."""
    taken = [x for x in bookings if x.day == day and x.session == session and x.status in ACTIVE_STATUSES]
    taken += [x for x in holds if x.day == day and x.session == session
              and x.expires_at > now and x.patient_id != owner]
    cap, blood_max = capacity(day, session, cfg, overrides)
    free = cap - len(taken)
    if needs_blood and blood_max is not None:
        free = min(free, blood_max - sum(x.needs_blood for x in taken))
    return max(free, 0)


def day_options(now: datetime, bookings: Iterable[Booking], holds: Iterable[Hold],
                needs_blood: bool, needs_fasting: bool, holidays: Iterable[date] = (),
                overrides: Overrides = {}, cfg: BookingConfig = BookingConfig(),
                owner: Optional[str] = None) -> list[DayOption]:
    """The first ``days_shown`` bookable working days; AM and PM each marked available or full."""
    bookings, holds, holidays = list(bookings), list(holds), set(holidays)
    days, d = [], first_bookable_day(now, holidays, overrides, cfg)
    last = now.date() + timedelta(days=cfg.max_ahead_days)
    while d <= last and len(days) < cfg.days_shown:
        if is_working_day(d, holidays, overrides):
            days.append(d)
        d += timedelta(days=1)
    out = []
    for day in days:
        am = remaining(day, AM, needs_blood, bookings, holds, now, cfg, overrides, owner) > 0
        pm = (not needs_fasting
              and remaining(day, PM, needs_blood, bookings, holds, now, cfg, overrides, owner) > 0)
        out.append(DayOption(day, am, pm, fasting_am_only=needs_fasting))
    return out


# ---------- hold + confirm ----------
def has_active_booking(patient_id: str, bookings: Iterable[Booking], service_id: str = "checkup") -> bool:
    """One active booking per patient PER SERVICE (a patient may hold bookings in several services)."""
    return any(b.patient_id == patient_id and b.status in ACTIVE_STATUSES and b.service_id == service_id
               for b in bookings)


def make_hold(patient_id: str, day: date, session: str, needs_blood: bool, needs_fasting: bool,
              now: datetime, bookings: Iterable[Booking], holds: Iterable[Hold],
              holidays: Iterable[date] = (), overrides: Overrides = {},
              cfg: BookingConfig = BookingConfig()) -> tuple[Optional[Hold], Optional[str]]:
    """Patient picked ``day`` and ``session``. Returns (hold, None) or (None, reason).

    Reasons: already_booked | bad_session | fasting_am_only | day_not_bookable | full.
    A patient who must fast can only hold an AM seat.
    The hold lasts ``hold_ttl`` from now (not extended, not released when the mini-app closes)
    and replaces the patient's earlier hold.
    """
    bookings, holds = list(bookings), list(holds)
    if has_active_booking(patient_id, bookings, cfg.service_id):
        return None, "already_booked"
    if session not in (AM, PM):
        return None, "bad_session"
    if needs_fasting and session == PM:
        return None, "fasting_am_only"
    if not is_bookable_day(day, now, holidays, overrides, cfg):
        return None, "day_not_bookable"
    if remaining(day, session, needs_blood, bookings, holds, now, cfg, overrides, patient_id) <= 0:
        return None, "full"
    return Hold(patient_id, day, session, needs_blood, now + cfg.hold_ttl), None


@dataclass(frozen=True)
class ConfirmResult:
    booking: Optional[Booking]
    reason: Optional[str] = None     # None | hold_expired_full | already_booked | day_not_bookable


def confirm(hold: Hold, booking_id: str, items: tuple[str, ...], now: datetime,
            bookings: Iterable[Booking], holds: Iterable[Hold], holidays: Iterable[date] = (),
            overrides: Overrides = {}, cfg: BookingConfig = BookingConfig()) -> ConfirmResult:
    """Hold alive -> becomes the booking. Hold expired -> allowed only if that session still has room."""
    bookings, holds = list(bookings), list(holds)
    if has_active_booking(hold.patient_id, bookings, cfg.service_id):
        return ConfirmResult(None, "already_booked")
    if not is_bookable_day(hold.day, now, holidays, overrides, cfg):
        return ConfirmResult(None, "day_not_bookable")
    if hold.expires_at <= now and remaining(hold.day, hold.session, hold.needs_blood, bookings, holds, now,
                                            cfg, overrides, hold.patient_id) <= 0:
        return ConfirmResult(None, "hold_expired_full")
    return ConfirmResult(Booking(booking_id, hold.patient_id, hold.day, hold.session, hold.needs_blood, items,
                                 service_id=cfg.service_id))


# ---------- cancel / reschedule ----------
CANCEL_REASONS = {
    "schedule_conflict": "ไม่สะดวกวัน/เวลา",
    "sick": "ไม่สบาย / มีเหตุสุขภาพ",
    "not_ready": "เตรียมตัวไม่ทัน (เช่น งดอาหารไม่ได้)",
    "changed_mind": "เปลี่ยนใจ / ยังไม่ตรวจ",
    "other_hospital": "ไปตรวจที่อื่น",
    "price_package": "ราคา/แพ็กเกจไม่ตรงความต้องการ",
    "other": "อื่น ๆ",
}


def session_start(b: Booking, cfg: BookingConfig = BookingConfig()) -> datetime:
    return datetime.combine(b.day, cfg.session(b.session).start)


def can_cancel(b: Booking, now: datetime, cfg: BookingConfig = BookingConfig()) -> bool:
    """Any time before the session starts (ASSUMPTION: 'any time' ends when the session begins)."""
    return b.status in ACTIVE_STATUSES and now < session_start(b, cfg)


def staff_confirm(b: Booking) -> tuple[Optional[Booking], Optional[str]]:
    """Staff keyed the appointment into MEDHIS and sent the slip: pending_staff -> confirmed."""
    if b.status != PENDING:
        return None, "not_pending"
    return Booking(b.booking_id, b.patient_id, b.day, b.session, b.needs_blood, b.items, CONFIRMED, b.service_id), None


@dataclass(frozen=True)
class CancelRecord:
    """What the hospital learns from a cancellation (the 'value' behind the cancel button)."""
    booking_id: str
    reason: str
    canceled_at: datetime
    hours_before_session: float
    session: str
    items: tuple[str, ...]
    wants_reschedule: bool
    medhis_cancel_needed: bool = False   # staff had already confirmed -> they must cancel it in MEDHIS


@dataclass(frozen=True)
class Interest:
    """Remembered so a reschedule does not make the patient pick the package again."""
    patient_id: str
    items: tuple[str, ...]

    def needs(self) -> tuple[bool, bool]:
        return needs_from_items(self.items)


def cancel(b: Booking, now: datetime, reason: str, wants_reschedule: bool,
           cfg: BookingConfig = BookingConfig()) -> tuple[Optional[Booking], Optional[CancelRecord], Optional[Interest], Optional[str]]:
    """Returns (canceled booking, record, interest, None) or (None, None, None, 'too_late'|'not_active'|'bad_reason')."""
    if b.status not in ACTIVE_STATUSES:
        return None, None, None, "not_active"
    if reason not in CANCEL_REASONS:
        return None, None, None, "bad_reason"
    if not can_cancel(b, now, cfg):
        return None, None, None, "too_late"
    start = session_start(b, cfg)
    rec = CancelRecord(b.booking_id, reason, now, round((start - now).total_seconds() / 3600, 1),
                       b.session, b.items, wants_reschedule, medhis_cancel_needed=b.status == CONFIRMED)
    done = Booking(b.booking_id, b.patient_id, b.day, b.session, b.needs_blood, b.items, CANCELED, b.service_id)
    return done, rec, Interest(b.patient_id, b.items), None
