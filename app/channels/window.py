"""24-hour window guard — block free-form send when customer window is closed."""
from datetime import datetime, timedelta

WINDOW = timedelta(hours=24)


def is_window_open(last_inbound_at: datetime | None, now: datetime) -> bool:
    if last_inbound_at is None:
        return False
    return (now - last_inbound_at) < WINDOW
