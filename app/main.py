import time

from fastapi import FastAPI

from app.api.admin import router as admin_router
from app.api.auth import router as auth_router

START_TIME = time.monotonic()

app = FastAPI(title="WhatsApp AI Employee OS", version="1.1")
app.include_router(auth_router)
app.include_router(admin_router)


@app.get("/health")
def health_check() -> dict[str, str | int]:
    """Liveness check without touching the database."""
    uptime_sec = int(time.monotonic() - START_TIME)
    return {"status": "ok", "version": "1.1", "uptime_sec": uptime_sec}
