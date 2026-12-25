"""M6 Step 6 pure tests — reminder faisla, template queue, n8n payload.

Bina DB, bina network chalte hain (VM + PC dono):
    python -m pytest tests/test_step6_delivery_core.py -q

Matrix usool: engine state x intent matrix ko ye nahi chhoota —
reminder owner/customer-side scheduled kaam hai, conversation turn
nahi. Isliye iske apne tests hain (dashboard/MCP tests ki tarah).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app.services.delivery_core import (
    backoff_seconds,
    decide_reminder,
    lead_hours_from_settings,
    mask_phone,
    n8n_booking_payload,
    n8n_dedupe_key,
    reminder_dedupe_key,
    reminder_template_params,
    reminder_text,
    sanitize_template_param,
    template_dedupe_key,
    validate_webhook_url,
)

IST = ZoneInfo("Asia/Kolkata")
# 26 Dec 2026, 4:00 PM IST booking.
STARTS = datetime(2026, 12, 26, 16, 0, tzinfo=IST)


def _decide(now, **kw):
    base = dict(
        starts_at=STARTS,
        lead_hours=3,
        status="confirmed",
        opted_out=False,
        reminder_enabled=True,
        window_open=True,
        template_configured=False,
    )
    base.update(kw)
    return decide_reminder(now=now, **base)


def test_reminder_due_teen_ghante_pehle():
    assert _decide(STARTS - timedelta(hours=3)) == "send_text"
    assert _decide(STARTS - timedelta(hours=2, minutes=30)) == "send_text"


def test_reminder_abhi_due_nahi():
    assert _decide(STARTS - timedelta(hours=3, minutes=1)) == "wait"
    assert _decide(STARTS - timedelta(days=2)) == "wait"


def test_reminder_bahut_der_ho_gayi_to_nahi():
    # Booking se 30 minute se kam bacha ho to reminder confirmation
    # ki dohraai lagega — skip, spam nahi.
    assert _decide(STARTS - timedelta(minutes=29)) == "skip_too_late"
    assert _decide(STARTS + timedelta(minutes=5)) == "skip_past"


def test_opt_out_ko_reminder_nahi():
    now = STARTS - timedelta(hours=2)
    assert _decide(now, opted_out=True) == "skip_opt_out"
    # Window band + template ho tab bhi nahi.
    assert _decide(now, opted_out=True, window_open=False,
                   template_configured=True) == "skip_opt_out"


def test_cancelled_booking_ko_reminder_nahi():
    now = STARTS - timedelta(hours=2)
    for status in ("cancelled", "completed", "no_show"):
        assert _decide(now, status=status) == "skip_not_confirmed"


def test_settings_me_reminder_band_to_nahi():
    now = STARTS - timedelta(hours=2)
    assert _decide(now, reminder_enabled=False) == "skip_disabled"


def test_window_band_template_hai_to_template():
    now = STARTS - timedelta(hours=2)
    assert _decide(now, window_open=False,
                   template_configured=True) == "send_template"


def test_window_band_template_nahi_to_queue_intezaar():
    # Jhootha vaada nahi: message gira nahi, queue me intezaar.
    now = STARTS - timedelta(hours=2)
    assert _decide(now, window_open=False,
                   template_configured=False) == "awaiting_template"


def test_timezone_ist_utc_ek_hi_faisla():
    now_ist = STARTS - timedelta(hours=2)
    now_utc = now_ist.astimezone(timezone.utc)
    starts_utc = STARTS.astimezone(timezone.utc)
    assert _decide(now_ist) == _decide(now_utc, starts_at=starts_utc)


def test_lead_hours_settings_se_clamp():
    assert lead_hours_from_settings({}, 3) == 3
    assert lead_hours_from_settings({"reminder": {"lead_hours": 24}}, 3) == 24
    assert lead_hours_from_settings({"reminder": {"lead_hours": 500}}, 3) == 72
    assert lead_hours_from_settings({"reminder": {"lead_hours": 0}}, 3) == 1
    assert lead_hours_from_settings({"reminder": {"lead_hours": "galat"}}, 3) == 3
    assert lead_hours_from_settings(None, 3) == 3


def test_dedupe_key_ek_booking_ek_reminder():
    k1 = reminder_dedupe_key(42, STARTS)
    # Wahi booking, wahi samay (UTC me likha ho tab bhi) = wahi key.
    assert k1 == reminder_dedupe_key(42, STARTS.astimezone(timezone.utc))
    # Reschedule = nayi key, purani queue row stale skip hogi.
    assert k1 != reminder_dedupe_key(42, STARTS + timedelta(hours=1))
    assert k1 != reminder_dedupe_key(43, STARTS)
    assert n8n_dedupe_key(42) == n8n_dedupe_key(42)
    assert template_dedupe_key(7, "hello") == template_dedupe_key(7, "hello")
    assert template_dedupe_key(7, "hello") != template_dedupe_key(7, "bye")


def test_reminder_text_bold_aur_ist_samay():
    text = reminder_text(
        business_name="Glow Salon",
        customer_name="Prakash",
        service_name="Keratin",
        staff_name="Ravi",
        starts_at=STARTS,
        tz_name="Asia/Kolkata",
    )
    assert "*Keratin*" in text
    assert "4:00 PM" in text
    assert "26 Dec" in text
    assert "Glow Salon" in text


def test_template_params_safai():
    params = reminder_template_params(
        customer_name="Prakash\nKumar",
        service_name="Keratin",
        starts_at=STARTS,
        tz_name="Asia/Kolkata",
        business_name="Glow Salon",
    )
    assert len(params) == 4
    assert all("\n" not in p and "\t" not in p for p in params)
    assert sanitize_template_param("a" * 5000).__len__() <= 1024
    assert sanitize_template_param("") == "-"


def test_n8n_payload_phone_masked():
    payload = n8n_booking_payload(
        appointment_id=9,
        business_id=1,
        business_name="Glow Salon",
        customer_name="Prakash",
        customer_wa_id="919876543210",
        service_name="Keratin",
        staff_name="Ravi",
        starts_at=STARTS,
        tz_name="Asia/Kolkata",
        price_inr=2000,
    )
    blob = str(payload)
    assert "919876543210" not in blob
    assert payload["customer_phone_masked"] == "***3210"
    assert payload["event"] == "booking_created"
    assert payload["appointment_id"] == 9
    assert mask_phone("919876543210") == "***3210"


def test_webhook_url_ssrf_rok():
    # n8n local Docker asal istemal hai — localhost chalta hai.
    assert validate_webhook_url("http://localhost:5678/webhook/abc")[0]
    assert validate_webhook_url("https://n8n.example.com/webhook/abc")[0]
    # Cloud metadata kabhi nahi.
    assert not validate_webhook_url("http://169.254.169.254/latest/meta-data")[0]
    assert not validate_webhook_url("http://metadata.google.internal/")[0]
    # Scheme + userinfo wali chaal nahi.
    assert not validate_webhook_url("file:///etc/passwd")[0]
    assert not validate_webhook_url("https://user:pass@example.com/hook")[0]
    assert not validate_webhook_url("")[0]
    assert not validate_webhook_url("not a url")[0]


def test_backoff_badhhta_hai_cap_ke_saath():
    assert backoff_seconds(1) == 60
    assert backoff_seconds(2) == 300
    assert backoff_seconds(3) == 900
    assert backoff_seconds(99) <= 3600
