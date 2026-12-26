"""Idempotent seed data for the health-checkup booking system.

DRAFT data: blood-draw / fasting flags come from app/checkup_slots.py (ITEM_FLAGS, PACKAGES) and still
need the clinic nurses' confirmation. Package prices are from the hospital posters. The two "add-on"
packages have no price (unknown) and exist so that the non-fasting paths can be tried.
"""
from __future__ import annotations

import os

import bcrypt

from app.checkup import db as dbm
from app.checkup.holidays import sync_holidays
from app.checkup_slots import ITEM_FLAGS, PACKAGES

SERVICE_NAME = "คลินิกตรวจสุขภาพ"

ITEM_NAMES = {
    "FBS": "น้ำตาลในเลือด (FBS)", "LIPID": "ไขมันในเลือด (Lipid profile)", "CHOLESTEROL": "คอเลสเตอรอล",
    "URIC": "กรดยูริค", "US_UPPER_ABD": "อัลตราซาวด์ช่องท้องส่วนบน", "CBC": "ความสมบูรณ์ของเม็ดเลือด (CBC)",
    "LFT": "การทำงานของตับ", "KIDNEY": "การทำงานของไต", "HBA1C": "น้ำตาลสะสม (HbA1c)",
    "ELECTROLYTE": "เกลือแร่", "TUMOR_MARKER": "สารบ่งชี้มะเร็ง", "HEPATITIS": "ไวรัสตับอักเสบ",
    "THYROID": "ไทรอยด์", "HIV": "HIV", "BLOOD_GROUP": "หมู่เลือด", "PHYSICAL": "ตรวจร่างกายโดยแพทย์",
    "VA": "วัดสายตา", "CXR": "เอกซเรย์ทรวงอก", "URINE": "ตรวจปัสสาวะ", "STOOL": "ตรวจอุจจาระ",
    "STOOL_OB": "เลือดแฝงในอุจจาระ", "EKG": "คลื่นไฟฟ้าหัวใจ (EKG)", "STRESS_TEST": "วิ่งสายพาน",
    "ECHO": "คลื่นเสียงสะท้อนหัวใจ (Echo)", "THINPREP": "ตรวจมะเร็งปากมดลูก (ThinPrep)",
    "HBSAG": "เชื้อไวรัสตับอักเสบบี (HBsAg)", "ANTI_HBS": "ภูมิคุ้มกันไวรัสตับอักเสบบี (Anti-HBs)",
    "AFP": "คัดกรองมะเร็งตับ (AFP)", "CEA": "คัดกรองมะเร็งลำไส้ (CEA)",
    "BMD": "ความหนาแน่นมวลกระดูก 2 ส่วน (สะโพกและหลัง)",
}

PACKAGE_SEED = [
    # external code (what the screening web writes), name, price, item codes, add-on?
    ("PKG_U30", "โปรแกรมตรวจสุขภาพ อายุน้อยกว่า 30 ปี", 800, PACKAGES["U30"], False),
    ("PKG_30_39", "โปรแกรมตรวจสุขภาพ อายุ 30–39 ปี", 1250, PACKAGES["30_39"], False),
    ("PKG_40_49", "โปรแกรมตรวจสุขภาพ อายุ 40–49 ปี", 2500, PACKAGES["40_49"], False),
    ("PKG_50_UP", "โปรแกรมตรวจสุขภาพ อายุ 50 ปีขึ้นไป", 6500, PACKAGES["50_UP"], False),   # K1703004, 2026-12-26
    ("PKG_EKG", "รายการเสริม: คลื่นไฟฟ้าหัวใจ (EKG)", None, ["EKG"], True),
    ("PKG_THYROID", "รายการเสริม: ไทรอยด์", None, ["THYROID"], True),
]

DEFAULT_CONFIG = {
    "sessions": [
        {"name": "AM", "start": "08:30", "capacity": 10, "blood_max": None},
        {"name": "PM", "start": "13:00", "capacity": 10, "blood_max": 5},
    ],
    "days_shown": 5,
    "day_cutoff": "16:00",
    "min_lead_working_days": 2,
    "hold_ttl_minutes": 15,
    # "YYYY-MM-DD" public holidays (weekends are always closed). Filled by holidays.sync_holidays right
    # after the insert and then kept up to date; staff edit it in the admin page.
    "holidays": [],
    "holiday_names": {},     # only for display
    "notes": {               # shown to the patient; DRAFT wording, the clinic must confirm it
        "fasting": "งดน้ำงดอาหารตั้งแต่ 23:00 น. ของคืนก่อนวันตรวจ",
        "blood": "มีการเจาะเลือด",
        "pm_blood": "นัดช่วงบ่ายที่มีการเจาะเลือด กรุณามาถึงตั้งแต่ 13:00 น.",
    },
}


def package_flags(db, item_codes) -> tuple[bool, bool]:
    items = list(db.checkup_items.find({"code": {"$in": list(item_codes)}}))
    return any(i["needs_blood"] for i in items), any(i["requires_fasting"] for i in items)


def seed(db) -> dict:
    """Creates what is missing; never overwrites values an admin has changed. Returns the service doc."""
    service = db.services.find_one({"name_th": SERVICE_NAME})
    if not service:
        sid = db.services.insert_one({"name_th": SERVICE_NAME, "name_en": "Health Checkup Clinic",
                                      "kind": "clinic", "is_active": True}).inserted_id
        service = db.services.find_one({"_id": sid})

    for code, (blood, fasting) in ITEM_FLAGS.items():
        db.checkup_items.update_one({"code": code}, {"$setOnInsert": {
            "code": code, "name_th": ITEM_NAMES.get(code, code), "needs_blood": blood,
            "requires_fasting": fasting, "fasting_hours": None, "is_active": True,
            "confirmed_by_nurse_at": None}}, upsert=True)

    for ext, name, price, items, addon in PACKAGE_SEED:
        blood, fasting = package_flags(db, items)
        db.health_packages.update_one({"external_package_code": ext}, {"$setOnInsert": {
            "external_package_code": ext, "package_name_th": name, "price": price,
            "service_id": service["_id"], "item_codes": list(items), "needs_blood": blood,
            "requires_fasting": fasting, "is_active": True, "is_addon": addon, "aliases": []}}, upsert=True)

    db.booking_configs.update_one({"service_id": service["_id"]},
                                  {"$setOnInsert": {"service_id": service["_id"], **DEFAULT_CONFIG}}, upsert=True)
    sync_holidays(db, service["_id"], dbm.now().date())

    user, pw = os.getenv("CHECKUP_ADMIN_USER"), os.getenv("CHECKUP_ADMIN_PASSWORD")
    if user and pw and not db.admins.find_one({"username": user}):
        db.admins.insert_one({"username": user, "role": "admin",
                              "password_hash": bcrypt.hashpw(pw.encode(), bcrypt.gensalt()).decode()})
    return service
