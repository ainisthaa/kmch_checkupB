"""Thai government holidays for the booking calendar: filled in automatically, edited by staff.

Where the dates come from (``default_holidays``):
  1. the open-source ``holidays`` library (PyPI "holidays", Thailand, categories public + government),
     for THIS year and NEXT year. It calculates the Buddhist days and the substitute days, so a new
     year needs no typing. National Labour Day is left out (government offices stay open).
  2. ``TH_HOLIDAYS`` below: the list checked by hand on 2026-12-10. It covers what the library cannot
     know until its next release, e.g. the Cabinet special holiday of 16 Dec 2569.

``sync_holidays`` ADDS missing dates to ``booking_configs.holidays`` at start-up and once a day. It
never removes a date and never puts back one the staff deleted (``holidays_removed``). Staff can add,
rename and delete dates in the admin page; their list is what the booking rules use.

Still manual: a Cabinet special holiday declared after the library's last release, วันพืชมงคล of a
future year (announced yearly), and closures of the hospital itself. Upgrade the library
(``pip install -U holidays``) or add the date in the admin page.
"""
from __future__ import annotations

from datetime import date


TH_HOLIDAYS: dict[str, str] = {
    # ---- B.E. 2569 (2026) ----
    "2026-01-01": "วันขึ้นปีใหม่",
    "2026-01-02": "วันหยุดราชการกรณีพิเศษ (ช่วงปีใหม่)",
    "2026-03-03": "วันมาฆบูชา",
    "2026-04-06": "วันจักรี",
    "2026-04-13": "วันสงกรานต์",
    "2026-04-14": "วันสงกรานต์",
    "2026-04-15": "วันสงกรานต์",
    "2026-05-04": "วันฉัตรมงคล",
    "2026-05-13": "วันพืชมงคล",
    "2026-06-01": "ชดเชยวันวิสาขบูชา",
    "2026-06-03": "วันเฉลิมพระชนมพรรษาสมเด็จพระนางเจ้าฯ พระบรมราชินี",
    "2026-07-28": "วันเฉลิมพระชนมพรรษาพระบาทสมเด็จพระเจ้าอยู่หัว",
    "2026-07-29": "วันอาสาฬหบูชา",
    "2026-07-30": "วันเข้าพรรษา",
    "2026-08-12": "วันแม่แห่งชาติ",
    "2026-10-13": "วันนวมินทรมหาราช",
    "2026-10-23": "วันปิยมหาราช",
    "2026-12-07": "ชดเชยวันพ่อแห่งชาติ",
    "2026-12-10": "วันรัฐธรรมนูญ",
    "2026-12-16": "วันหยุดราชการกรณีพิเศษ (พระราชพิธีถวายพระเพลิงพระบรมศพ)",
    "2026-12-31": "วันสิ้นปี",
    # ---- B.E. 2570 (2027) ----
    "2027-01-01": "วันขึ้นปีใหม่",
    "2027-02-22": "ชดเชยวันมาฆบูชา",
    "2027-04-06": "วันจักรี",
    "2027-04-13": "วันสงกรานต์",
    "2027-04-14": "วันสงกรานต์",
    "2027-04-15": "วันสงกรานต์",
    "2027-05-04": "วันฉัตรมงคล",
    "2027-05-20": "วันวิสาขบูชา",
    "2027-06-03": "วันเฉลิมพระชนมพรรษาสมเด็จพระนางเจ้าฯ พระบรมราชินี",
    "2027-07-19": "วันเข้าพรรษา",
    "2027-07-20": "ชดเชยวันอาสาฬหบูชา (รอประกาศ)",
    "2027-07-28": "วันเฉลิมพระชนมพรรษาพระบาทสมเด็จพระเจ้าอยู่หัว",
    "2027-08-12": "วันแม่แห่งชาติ",
    "2027-10-13": "วันนวมินทรมหาราช",
    "2027-10-25": "ชดเชยวันปิยมหาราช",
    "2027-12-06": "ชดเชยวันพ่อแห่งชาติ",
    "2027-12-10": "วันรัฐธรรมนูญ",
    "2027-12-31": "วันสิ้นปี",
}


def library_info() -> dict:
    try:
        import holidays as lib
        return {"enabled": True, "library_version": lib.__version__}
    except ImportError:
        return {"enabled": False, "library_version": None}


def library_holidays(years) -> dict[str, str]:
    """Weekday government holidays of the given years from the ``holidays`` library ({} if not installed)."""
    try:
        import holidays as lib
    except ImportError:
        return {}
    out = {}
    for d, name in lib.TH(years=list(years), categories=("public", "government"), language="th").items():
        if d.weekday() < 5 and "แรงงาน" not in name:        # weekends are closed anyway; Labour Day is not
            out[d.isoformat()] = name                       # a government holiday
    return out


def auto_years(today: date) -> list[int]:
    return [today.year, today.year + 1]


def default_holidays(today: date) -> dict[str, str]:
    """{"YYYY-MM-DD": name}: library dates of this year and next year + the hand-checked list."""
    return {**library_holidays(auto_years(today)), **TH_HOLIDAYS}


def sync_holidays(db, service_id, today: date) -> list[str]:
    """Adds the default holidays that are missing. Returns the dates it added.

    Atomic updates only ($addToSet / per-key $set), so a staff edit made at the same moment is not lost.
    """
    cfg = db.booking_configs.find_one({"service_id": service_id})
    have, removed = set(cfg.get("holidays", [])), set(cfg.get("holidays_removed", []))
    sources = cfg.get("holiday_sources", {})
    defaults = default_holidays(today)
    new = sorted(d for d in defaults if d not in have and d not in removed)
    sets = {"holidays_synced_on": today.isoformat()}
    for d in new:
        sets[f"holiday_names.{d}"] = defaults[d]
        sets[f"holiday_sources.{d}"] = "system"
    for d in have:                                           # lists made before sources were recorded
        if d not in sources:
            sets[f"holiday_sources.{d}"] = "system" if d in defaults else "staff"
    upd = {"$set": sets}
    if new:
        upd["$addToSet"] = {"holidays": {"$each": new}}
    db.booking_configs.update_one({"_id": cfg["_id"]}, upd)
    return new
