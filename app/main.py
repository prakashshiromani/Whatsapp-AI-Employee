import asyncio
import os
import sys
import time
from pathlib import Path

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.api.admin import router as admin_router
from app.api.auth import router as auth_router
from app.api.chat import router as chat_router
from app.api.dashboard import router as dashboard_router
from app.api.flows import router as flows_router
from fastapi.exceptions import RequestValidationError

from app.api.mobile import MobileError, mobile_error_handler, mobile_validation_handler
from app.api.google import router as google_router
from app.api.help_bot import router as help_bot_router
from app.api.mobile import router as mobile_router
from app.api.report_api import router as report_router
from app.api.webhook import router as webhook_router

START_TIME = time.monotonic()

# Hardening (21 Dec): production me /docs + /openapi.json band.
# Render par RENDER env hamesha hota hai; local dev me docs khule rehte hain.
_IS_PROD = os.environ.get("APP_ENV", "").lower() in ("production", "prod") or bool(
    os.environ.get("RENDER")
)
async def _delivery_sweep_loop() -> None:
    """M6 Step 6: har minute delivery queue ka chakkar.

    Reminder due ho to queue+send, n8n alert retry, template
    intezaar wali rows ki dobara jaanch. Render free par process
    sota hai — jaagte hi pehla chakkar chhutey hue reminder pakad
    lega (30 minute se kam bacha ho to core skip karta hai, spam
    nahi). Test run me loop band rehta hai taaki seeded booking
    par asal WhatsApp na chala jaye.
    """
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return
    from app.config import get_settings
    from app.services.delivery import run_sweep_once

    settings = get_settings()
    if not getattr(settings, "delivery_sweep_enabled", True):
        print("delivery sweep band hai (DELIVERY_SWEEP_ENABLED)", flush=True)
        return
    interval = max(15, int(getattr(settings, "delivery_sweep_seconds", 60)))
    await asyncio.sleep(10)
    while True:
        try:
            summary = await run_sweep_once()
            if summary.get("reminders_queued") or summary.get("processed"):
                print(f"delivery sweep {summary}", flush=True)
        except Exception as exc:  # loop kabhi na mare
            print(f"delivery sweep loop fail {type(exc).__name__}", flush=True)
        await asyncio.sleep(interval)


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    task = asyncio.create_task(_delivery_sweep_loop())
    try:
        yield
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


app = FastAPI(
    title="WhatsApp AI Employee OS",
    version="1.1",
    docs_url=None if _IS_PROD else "/docs",
    redoc_url=None if _IS_PROD else "/redoc",
    openapi_url=None if _IS_PROD else "/openapi.json",
    lifespan=_lifespan,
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
app.include_router(report_router)
app.include_router(webhook_router)
# Flows endpoint dormant hai (static Flow, endpoint wired nahi);
# key na ho to 427 deta hai, jhootha active kabhi nahi.
app.include_router(flows_router)
# M7 Step 0: mobile API alag raasta hai, website login nahi chhuega.
app.include_router(mobile_router)
# M7 Step 7: Google OAuth callback (web + mobile ek hi raasta).
app.include_router(google_router)
# M7 Step 7 Help Bot: mobile + web ek hi router/service.
app.include_router(help_bot_router)
# Mobile error handler app par register hote hain (APIRouter par
# exception_handler hota hi nahi). Validation handler ke andar path
# check hai — /api/mobile/ ke bahar website ka default jawab hi jata hai.
app.add_exception_handler(MobileError, mobile_error_handler)
app.add_exception_handler(RequestValidationError, mobile_validation_handler)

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
