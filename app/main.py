import asyncio
import os
import sys
import time
from pathlib import Path

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.api.admin import router as admin_router
from app.api.auth import router as auth_router
from app.api.chat import router as chat_router
from app.api.dashboard import router as dashboard_router
from app.api.webhook import router as webhook_router

START_TIME = time.monotonic()

# Hardening (21 Dec): production me /docs + /openapi.json band.
# Render par RENDER env hamesha hota hai; local dev me docs khule rehte hain.
_IS_PROD = os.environ.get("APP_ENV", "").lower() in ("production", "prod") or bool(
    os.environ.get("RENDER")
)
app = FastAPI(
    title="WhatsApp AI Employee OS",
    version="1.1",
    docs_url=None if _IS_PROD else "/docs",
    redoc_url=None if _IS_PROD else "/redoc",
    openapi_url=None if _IS_PROD else "/openapi.json",
)


@app.middleware("http")
async def security_headers(request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    # HSTS sirf HTTPS par asar karta hai; local http par browser ise ignore karta hai.
    response.headers.setdefault(
        "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
    )
    return response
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


@app.get("/")
def root_redirect() -> RedirectResponse:
    """P13 (21 Dec): website ka root link 404 nahi dega — dashboard
    par bhejo. Login na ho to wahan login page dikhta hai, login
    ho to Aaj ka Din (adhura onboarding login par wizard par
    jata hai)."""
    return RedirectResponse(url="/dashboard", status_code=303)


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
