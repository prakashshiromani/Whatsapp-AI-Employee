import time

from fastapi import FastAPI

START_TIME = time.monotonic()

app = FastAPI(title="WhatsApp AI Employee OS", version="1.1")


@app.get("/health")
def health_check() -> dict[str, str | int]:
    """Liveness check without touching the database."""
    uptime_sec = int(time.monotonic() - START_TIME)
    return {"status": "ok", "version": "1.1", "uptime_sec": uptime_sec}
