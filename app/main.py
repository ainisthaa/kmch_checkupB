"""Single entry point of the KMCH backend.

Run:  python -m uvicorn app.main:app --port 8010

Today the backend has one module (health-checkup booking, app/checkup/). When another part of the
system is added (chat/RAG, vaccine booking, reminders, ...), give it its own package app/<module>/
with its own `router`, and register that router in app/checkup/server.py:create_app (or move
create_app here once there is more than one module). See README.md, "เพิ่มส่วนอื่นในอนาคต".
"""
from app.checkup.server import app  # noqa: F401
