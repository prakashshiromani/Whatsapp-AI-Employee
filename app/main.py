import asyncio
import os
import sys
import time
from pathlib import Path

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import HTTPException as StarletteHTTPException
from fastapi.responses import JSONResponse, RedirectResponse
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


async def _redrive_pending_once() -> None:
    """Audit-2: restart par atke pending webhook jobs ek baar
    uthao (polling nahi). Test run me band, taaki seeded data par
    asal WhatsApp na chala jaye."""
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return
    try:
        from app.db.connection import AsyncSessionLocal
        from app.worker.jobs import redrive_pending_jobs

        await redrive_pending_jobs(AsyncSessionLocal)
    except Exception as exc:  # startup kabhi na mare
        print(f"startup redrive fail {type(exc).__name__}", flush=True)


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    task = asyncio.create_task(_delivery_sweep_loop())
    redrive_task = asyncio.create_task(_redrive_pending_once())
    try:
        yield
    finally:
        task.cancel()
        redrive_task.cancel()
        for pending in (task, redrive_task):
            try:
                await pending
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


# Audit-fix: global body limit. Upload routes ki apni 10 MB cap hai;
# isse bada body server memory me aane se pehle ruk jayega. Webhook/
# upload ke liye 12 MB, baaki sab ke liye 1 MB kaafi hai.
_BODY_LIMIT_UPLOAD = 12 * 1024 * 1024
_BODY_LIMIT_DEFAULT = 1 * 1024 * 1024
_UPLOAD_PATH_MARKERS = (
    "/documents/upload", "/documents", "/business-pdf", "/logo",
    "/webhook", "/help-bot", "/upload",
)


def _body_limit_for(path: str) -> int:
    if any(marker in path for marker in _UPLOAD_PATH_MARKERS):
        return _BODY_LIMIT_UPLOAD
    return _BODY_LIMIT_DEFAULT


def _error_shape(status_code: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        {"ok": False, "error": {"code": code, "message": message}},
        status_code=status_code,
    )


@app.middleware("http")
async def body_limit_and_csrf(request, call_next):
    # CSRF: SameSite=Lax ke aage ek aur parat — cookie-auth wale
    # dashboard POST par Origin/Referer agar aaye aur host se alag
    # ho to rok do. Header na ho (purana browser/test client) to
    # SameSite hi bachaav hai, kaam nahi todega. Token wala poora
    # CSRF bada badlav hai (har template/form) — baki rakha hai.
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        # Sirf cookie-auth dashboard par; webhook/mobile/admin API
        # apne token/HMAC se surakshit hain, wahan ye check nahi.
        origin = (
            request.headers.get("origin") or ""
            if request.url.path.startswith("/dashboard") else ""
        )
        referer = (
            request.headers.get("referer") or ""
            if request.url.path.startswith("/dashboard") else ""
        )
        host = request.headers.get("host") or ""
        for header_value in (origin, referer):
            if header_value and host:
                from urllib.parse import urlparse

                netloc = urlparse(header_value).netloc
                if netloc and netloc != host:
                    if request.url.path.startswith("/api/mobile/"):
                        return _error_shape(
                            403, "forbidden", "Request sahi nahi hai.")
                    return JSONResponse(
                        {"detail": "Request sahi nahi hai."},
                        status_code=403,
                    )
        length = request.headers.get("content-length")
        if length is not None:
            try:
                size = int(length)
            except ValueError:
                size = 0
            if size > _body_limit_for(request.url.path):
                if request.url.path.startswith("/api/mobile/"):
                    return _error_shape(
                        413, "payload_too_large",
                        "File/request bahut bada hai.")
                return JSONResponse(
                    {"detail": "File/request bahut bada hai."},
                    status_code=413,
                )
    return await call_next(request)


# CSP safe default: dashboard ke maujood inline script/style
# (templates me <script>/onclick/style= hai) isliye script-src/
# style-src me 'unsafe-inline' lazmi hai — bina iske dashboard
# tootega. Baaki sab 'self' band hai: bahar ka script/style/
# font/connect/img nahi chalega. img/media me data:/blob: hai
# kyunki CSS ke data-SVG aur Help Bot photo preview (blob URL)
# wahi use karte hain. form-action jaan-boojh kar nahi lagaya:
# Google connect form POST ke baad accounts.google.com par
# redirect karta hai, form-action 'self' use rok sakta hai.
# Mobile API JSON hai — CSP header wahan be-asar, nuksaan nahi.
_CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; "
    "font-src 'self' data:; "
    "connect-src 'self'; "
    "media-src 'self' data: blob:; "
    "worker-src 'self'; "
    "manifest-src 'self'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "frame-ancestors 'none'"
)


@app.middleware("http")
async def security_headers(request, call_next):
    response = await call_next(request)
    # Dev /docs (Swagger UI) CDN se script/style laata hai; wahan
    # CSP lagaya to docs tootenge. Production me docs band hi
    # hain, isliye ye chhoot sirf local dev ko bachati hai.
    if request.url.path not in ("/docs", "/redoc", "/openapi.json"):
        response.headers.setdefault(
            "Content-Security-Policy", _CONTENT_SECURITY_POLICY
        )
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


# Audit-fix: 404/405/500 par bhi ek jaisa error shape (mobile path
# par mobile shape, baaki par FastAPI jaisa {"detail": ...} par
# andar ki detail/str(exc) kabhi bahar nahi).
async def _http_error_handler(request: Request, exc) -> JSONResponse:
    status_code = getattr(exc, "status_code", 500) or 500
    detail = getattr(exc, "detail", None)
    if status_code >= 500:
        message = "Server par dikkat aayi, dobara try karo."
        code = "server_error"
    elif status_code == 404:
        message = detail if isinstance(detail, str) and detail else "Nahi mila."
        code = "not_found"
    elif status_code == 405:
        message = "Ye raasta is tareeke se nahi chalta."
        code = "method_not_allowed"
    else:
        message = detail if isinstance(detail, str) and detail else "Request sahi nahi hai."
        code = "request_error"
    if request.url.path.startswith("/api/mobile/"):
        return _error_shape(status_code, code, message)
    if isinstance(detail, (dict, list)) and status_code < 500:
        return JSONResponse({"detail": detail}, status_code=status_code)
    return JSONResponse({"detail": message}, status_code=status_code)


async def _unhandled_error_handler(request: Request, exc) -> JSONResponse:
    print(f"unhandled error path={request.url.path} "
          f"error_class={type(exc).__name__}", flush=True)
    if request.url.path.startswith("/api/mobile/"):
        return _error_shape(
            500, "server_error", "Server par dikkat aayi, dobara try karo.")
    return JSONResponse(
        {"detail": "Server par dikkat aayi, dobara try karo."},
        status_code=500,
    )


app.add_exception_handler(StarletteHTTPException, _http_error_handler)
app.add_exception_handler(Exception, _unhandled_error_handler)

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
