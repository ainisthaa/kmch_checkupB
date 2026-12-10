"""FastAPI entry point of the health-checkup booking system.

Run (development):  .venv/bin/python -m uvicorn app.checkup.server:app --port 8010
Spec: specs/checkup_system.md
"""
from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")

from app.checkup import db as dbm  # noqa: E402  (after load_dotenv so env settings apply)
from app.checkup.api import Sessions, router  # noqa: E402
from app.checkup.seed import seed  # noqa: E402


def create_app(database=None, mode: str | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if database is not None:
            app.state.db, app.state.db_mode = database, mode or "memory"
        else:
            app.state.db, app.state.db_mode = dbm.connect()
        dbm.ensure_indexes(app.state.db)
        app.state.service = seed(app.state.db)
        app.state.sessions = Sessions()
        print(f"[checkup] database mode: {app.state.db_mode}")
        yield

    app = FastAPI(title="KMCH health-checkup booking", lifespan=lifespan)
    app.include_router(router)
    origins = [o.strip() for o in os.getenv("CHECKUP_CORS_ORIGINS", "").split(",") if o.strip()]
    if origins:            # only needed when the frontend is served from another origin
        app.add_middleware(CORSMiddleware, allow_origins=origins, allow_credentials=True,
                           allow_methods=["*"], allow_headers=["*"])
    dist = ROOT / "web" / "dist"
    if dist.exists():      # built frontend (npm run build); in development use the Vite dev server
        app.mount("/", StaticFiles(directory=dist, html=True), name="web")
    return app


app = create_app()
