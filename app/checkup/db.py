"""Database, clock and encryption helpers for the health-checkup booking system.

Spec: specs/checkup_system.md. Collections: schema.md.

Database mode (env CHECKUP_DB):
  auto   (default) use MongoDB at MONGO_URL if it answers, otherwise an in-memory database
  mongo  MongoDB only (fail if it is not reachable)
  memory in-memory database (mongomock) - data is lost when the server stops; for demo and tests
"""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from cryptography.fernet import Fernet
from pymongo import ASCENDING, MongoClient

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = Path(os.getenv("CHECKUP_DATA_DIR", ROOT / "data" / "checkup"))
MONGO_URL = os.getenv("MONGO_URL", "mongodb://localhost:27017")
DB_NAME = os.getenv("CHECKUP_DB_NAME", "kmch_chatbot")
TZ = ZoneInfo("Asia/Bangkok")

_now_override: datetime | None = None


def now() -> datetime:
    """Current Bangkok time as a naive datetime (the booking rules use naive local time)."""
    return _now_override or datetime.now(TZ).replace(tzinfo=None)


def set_now(value: datetime | None) -> None:
    """Tests only: freeze the clock."""
    global _now_override
    _now_override = value


def connect():
    """Returns (database, mode) where mode is "mongo" or "memory"."""
    mode = os.getenv("CHECKUP_DB", "auto")
    if mode != "memory":
        try:
            client = MongoClient(MONGO_URL, serverSelectionTimeoutMS=800)
            client.admin.command("ping")
            return client[DB_NAME], "mongo"
        except Exception:
            if mode == "mongo":
                raise
    import mongomock
    return mongomock.MongoClient()[DB_NAME], "memory"


def ensure_indexes(db) -> None:
    def idx(coll, keys, **kw):
        try:
            db[coll].create_index(keys, **kw)
        except Exception as e:  # an older index with other options already exists in a real database
            print(f"[checkup] index on {coll} {keys} skipped: {e}")

    idx("patients", [("line_user_id", ASCENDING)], unique=True,
        partialFilterExpression={"line_user_id": {"$type": "string"}}, name="line_user_id_unique")
    idx("screening_sessions", [("token", ASCENDING)], unique=True)
    idx("package_screenings", [("session_token", ASCENDING)])
    idx("checkup_items", [("code", ASCENDING)], unique=True)
    idx("booking_configs", [("service_id", ASCENDING)], unique=True)
    idx("booking_day_overrides", [("service_id", ASCENDING), ("date", ASCENDING)], unique=True)
    # one document per seat ("S01".."S10") or blood-draw quota slot ("B1".."B5"): the unique index is
    # what makes double booking impossible, even when two requests arrive at the same moment
    idx("seat_claims", [("service_id", ASCENDING), ("date", ASCENDING), ("session", ASCENDING),
                        ("slot_key", ASCENDING)], unique=True, name="seat_unique")
    # expires_at is naive Bangkok time used by the rules; the TTL index needs real UTC, so holds also
    # carry expires_utc (cleanup only - the code never trusts the TTL to have run)
    idx("seat_claims", [("expires_utc", ASCENDING)], expireAfterSeconds=0, name="hold_ttl_utc")
    # at most one active (pending_staff / confirmed) booking per patient per service
    idx("appointment_requests", [("patient_id", ASCENDING), ("service_id", ASCENDING)], unique=True,
        partialFilterExpression={"active": True}, name="one_active_booking")
    idx("admins", [("username", ASCENDING)], unique=True)


# ---------- national ID encryption ----------
def _fernet() -> Fernet:
    key = os.getenv("KMCH_ID_KEY")
    if not key:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        f = DATA_DIR / "id.key"
        if not f.exists():
            f.write_bytes(Fernet.generate_key())
            f.chmod(0o600)
        key = f.read_text().strip()
    return Fernet(key.encode() if isinstance(key, str) else key)


def encrypt_id(national_id: str) -> str:
    return _fernet().encrypt(national_id.encode()).decode()


def decrypt_id(token: str) -> str:
    return _fernet().decrypt(token.encode()).decode()


def valid_thai_id(s: str) -> bool:
    """13 digits with the standard check digit."""
    if len(s) != 13 or not s.isdigit():
        return False
    total = sum(int(s[i]) * (13 - i) for i in range(12))
    return (11 - total % 11) % 10 == int(s[12])
