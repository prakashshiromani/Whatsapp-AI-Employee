import asyncio
import os
import sys
import time
from pathlib import Path

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.api.admin import router as admin_router
from app.api.auth import router as auth_router
from app.api.chat import router as chat_router
from app.api.dashboard import router as dashboard_router
from app.api.webhook import router as webhook_router

START_TIME = time.monotonic()

app = FastAPI(title="WhatsApp AI Employee OS", version="1.1")
app.include_router(auth_router)
app.include_router(admin_router)
app.include_router(chat_router)
app.include_router(dashboard_router)
app.include_router(webhook_router)

# M6 Step 2: dashboard CSS/JS (app/static) — sirf static files, koi data nahi
app.mount(
    "/static",
    StaticFiles(directory=str(Path(__file__).resolve().parent / "static")),
    name="static",
)


@app.get("/health")
def health_check() -> dict[str, str | int]:
    """Liveness check without touching the database."""
    uptime_sec = int(time.monotonic() - START_TIME)
    return {
        "status": "ok",
        "version": "1.1",
        "uptime_sec": uptime_sec,
        "commit": os.environ.get("RENDER_GIT_COMMIT", "local")[:12],
    }
