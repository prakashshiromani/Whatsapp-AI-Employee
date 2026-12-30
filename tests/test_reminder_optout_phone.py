"""Reminder marketing nahi: STOP/opt-out par bhi reminder jayega.
Phone display +91 format mobile helper me hai (TS, yahan sirf
reminder faisla test hota hai)."""
from datetime import datetime, timedelta, timezone

from app.services.delivery_core import decide_reminder

NOW = datetime(2026, 12, 31, 0, 0, tzinfo=timezone.utc)


def _decide(**kw):
    base = dict(
        now=NOW,
        starts_at=NOW + timedelta(hours=2),
        lead_hours=3,
        status="confirmed",
        opted_out=False,
        reminder_enabled=True,
        window_open=True,
        template_configured=False,
    )
    base.update(kw)
    return decide_reminder(**base)


def test_opted_out_par_bhi_reminder_jayega():
    assert _decide(opted_out=True) == "send_text"


def test_opted_out_window_band_template():
    assert _decide(opted_out=True, window_open=False,
                   template_configured=True) == "send_template"


def test_reminder_band_ho_to_ab_bhi_band():
    assert _decide(opted_out=True, reminder_enabled=False) == "skip_disabled"


def test_cancelled_booking_par_reminder_nahi():
    assert _decide(opted_out=True, status="cancelled") == "skip_not_confirmed"
