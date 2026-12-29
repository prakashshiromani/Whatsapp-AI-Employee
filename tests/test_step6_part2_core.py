"""M6 Step 6 part 2 pure tests — IN-02/03/04 event payload, dedupe,
route URL, report token/text. Bina DB/network (VM + PC dono):
    python -m pytest tests/test_step6_part2_core.py -q
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from app.services.delivery_core import (
    decide_owner_whatsapp,
    lead_alert_text,
    n8n_booking_payload,
    n8n_lead_dedupe_key,
    n8n_lead_payload,
    n8n_sync_dedupe_key,
    owner_lead_dedupe_key,
    owner_number_from,
    owner_report_dedupe_key,
    report_due_day,
    validate_webhook_url,
    webhook_url_for_route,
)
from app.services.report_core import (
    day_bounds_utc,
    generate_token,
    hash_token,
    report_text,
    today_in_tz,
    token_matches_settings,
    verify_token,
)

IST = ZoneInfo("Asia/Kolkata")
START = datetime(2026, 12, 27, 17, 0, tzinfo=IST)
PHONE = "919876543210"


def _payload(**kw):
    base = dict(
        appointment_id=42, business_id=1, business_name="Glow Studio",
        customer_name="Prakash", customer_wa_id=PHONE,
        service_name="Haircut", staff_name="Ravi", starts_at=START,
        ends_at=START + timedelta(minutes=30), tz_name="Asia/Kolkata",
        price_inr=500,
    )
    base.update(kw)
    return n8n_booking_payload(**base)


def test_created_payload_sheet_full_phone_calendar_masked():
    # Prakash ka faisla 25 Dec 2026: Sheet me poora number (owner
    # ki apni Sheet, call karna hota hai); baaki har jagah masked.
    p = _payload(event="booking_created", route="sync")
    assert p["event"] == "booking_created" and p["route"] == "sync"
    assert p["customer_phone_masked"] == "***3210"
    row = p["sheet_row"]
    assert row["booking_id"] == 42 and row["customer"] == "Prakash"
    assert row["phone"] == PHONE  # Sheet me poora number
    assert "phone_masked" not in row
    assert row["service"] == "Haircut" and row["staff"] == "Ravi"
    assert row["price_inr"] == 500 and row["status"] == "confirmed"
    # Sheet starts_at din-mahina-saal + samay (Prakash, 26 Dec
    # 2026) — ISO UTC Sheet me padha nahi jata tha. START
    # 27 Dec 2026, 5:00 PM IST hai.
    assert row["starts_at"] == "27-12-2026 05:00 PM"
    assert "+00:00" not in row["starts_at"] and "T" not in row["starts_at"]
    # Calendar ke machine fields ISO hi rehne chahiye.
    assert "T" in p["calendar"]["start"]
    # Poora number sirf sheet_row me hai, payload me aur kahin nahi.
    rest = {k: v for k, v in p.items() if k != "sheet_row"}
    assert PHONE not in str(rest)
    cal = p["calendar"]
    assert cal["title"] == "Haircut — Prakash"
    assert PHONE not in cal["title"]
    assert cal["calendar_event_key"] == "wa-booking-42"
    assert cal["start"] < cal["end"]
    assert PHONE not in cal["description"]
    assert "***3210" in cal["description"]


def test_owner_alert_fields_part1_compatible():
    # Prakash ke wa-booking workflow ke fields wahi rehne chahiye.
    p = _payload()
    for key in ("customer_name", "service_name", "staff_name",
                "starts_label", "customer_phone_masked",
                "appointment_id"):
        assert key in p
    assert p["route"] == "owner_alert"
    # Scope leak rok: alert payload me poora number kahin nahi,
    # sheet_row ka phone bhi masked (poora sirf sync route par).
    assert PHONE not in str(p)
    assert p["sheet_row"]["phone"] == "***3210"


def test_cancelled_and_rescheduled_payload():
    c = _payload(event="booking_cancelled", status="cancelled",
                 route="sync")
    assert c["sheet_row"]["status"] == "cancelled"
    old = START - timedelta(days=1)
    r = _payload(event="booking_rescheduled", route="sync",
                 old_starts_at=old)
    assert r["old_starts_at"] and "old_starts_label" in r
    # Anjaan event/route surakshit default par girta hai.
    x = _payload(event="hack", route="hack")
    assert x["event"] == "booking_created"
    assert x["route"] == "owner_alert"


def test_sync_dedupe_keys():
    assert n8n_sync_dedupe_key("booking_created", 42) == \
        "n8n:sync:booking_created:42"
    assert n8n_sync_dedupe_key("booking_cancelled", 42) == \
        "n8n:sync:booking_cancelled:42"
    a = n8n_sync_dedupe_key("booking_rescheduled", 42, START)
    b = n8n_sync_dedupe_key(
        "booking_rescheduled", 42, START + timedelta(hours=1))
    assert a != b  # har naya samay = ek sync event
    assert n8n_lead_dedupe_key(7) == "n8n:lead_created:7"


def test_route_url_only_from_env_attrs():
    cfg = SimpleNamespace(
        n8n_webhook_url="http://localhost:5678/webhook/wa-booking",
        n8n_sync_webhook_url="http://localhost:5678/webhook/booking-sync",
        n8n_lead_webhook_url="http://localhost:5678/webhook/lead-alert",
    )
    assert webhook_url_for_route(cfg, "sync").endswith("booking-sync")
    assert webhook_url_for_route(cfg, "lead").endswith("lead-alert")
    assert webhook_url_for_route(cfg, "anjaan") == ""
    assert webhook_url_for_route(SimpleNamespace(), "sync") == ""
    # SSRF jaanch wahi purani: metadata host band, localhost chalta.
    assert validate_webhook_url(
        "http://169.254.169.254/latest")[0] is False
    assert validate_webhook_url(
        "http://localhost:5678/webhook/booking-sync")[0] is True


def test_lead_payload_masked_and_capped():
    p = n8n_lead_payload(
        lead_id=7, business_id=1, business_name="Glow Studio",
        customer_name="Prakash", customer_wa_id=PHONE,
        interest="Keratin price " + "x" * 500, score="hot",
        stage="new")
    assert p["event"] == "lead_created" and p["route"] == "lead"
    assert p["customer_phone_masked"] == "***3210"
    assert PHONE not in str(p)
    assert len(p["interest"]) <= 200


def test_report_token_hash_only():
    token = generate_token()
    assert token.startswith("wa_rpt_")
    settings = {"report": {"tokens": [
        {"label": "n8n", "hash": hash_token(token), "revoked": False}]}}
    assert token_matches_settings(settings, token) is True
    assert token_matches_settings(settings, token + "x") is False
    assert token_matches_settings(settings, "") is False
    assert token_matches_settings({}, token) is False
    assert verify_token("wa_mcp_abc", hash_token("wa_mcp_abc")) is False
    settings["report"]["tokens"][0]["revoked"] = True
    assert token_matches_settings(settings, token) is False


def test_day_bounds_ist_not_utc():
    start, end = day_bounds_utc("Asia/Kolkata", date(2026, 12, 27))
    assert start == datetime(2026, 12, 26, 18, 30,
                             tzinfo=timezone.utc)
    assert end - start == timedelta(days=1)
    # IST raat 1 baje = UTC pichhla din; report ka din IST wala.
    now = datetime(2026, 12, 26, 19, 30, tzinfo=timezone.utc)
    assert today_in_tz("Asia/Kolkata", now) == date(2026, 12, 27)


def test_report_text_numbers_from_dict_only():
    text = report_text({
        "business_name": "Glow Studio", "date_label": "27 Dec 2026",
        "bookings_today": 2, "expected_inr": 3000,
        "bookings": [{"time_label": "5:00 PM",
                      "service_name": "Haircut",
                      "customer_name": "Prakash",
                      "staff_name": "Ravi"}],
        "cancelled_today": 1, "new_leads": 1,
        "leads": [{"customer_name": "Aman", "score": "hot",
                   "interest": "Keratin"}],
    })
    assert "*Aaj ki bookings: 2*" in text
    assert "expected ₹3,000" in text
    assert "5:00 PM Haircut — Prakash (Ravi)" in text
    assert "Cancel hui: 1 | Naye lead (kal se): 1" in text
    assert PHONE not in text


def test_owner_whatsapp_faisle():
    # Number settings pehle, env fallback; galat number khaali.
    assert owner_number_from("919876543210", "") == "919876543210"
    assert owner_number_from("", "+91 98765 43210") == "919876543210"
    assert owner_number_from("123", "abc") == ""
    assert owner_number_from(None, None) == ""
    # Reminder wala usool: number nahi / window / template.
    assert decide_owner_whatsapp(
        owner_number="", window_open=True,
        template_configured=True) == "wait_owner_number"
    assert decide_owner_whatsapp(
        owner_number=PHONE, window_open=True,
        template_configured=False) == "send_text"
    assert decide_owner_whatsapp(
        owner_number=PHONE, window_open=False,
        template_configured=True) == "send_template"
    assert decide_owner_whatsapp(
        owner_number=PHONE, window_open=False,
        template_configured=False) == "awaiting_template"
    # Dedupe: ek lead ek alert, ek din ek report.
    assert owner_lead_dedupe_key(7) == "wa:lead_created:7"
    assert owner_report_dedupe_key(1, date(2026, 12, 27)) == \
        "wa:morning_report:1:2026-12-27"


def test_report_subah_9_baje_ist():
    # 8:59 AM IST = 3:29 UTC: abhi nahi. 9:00 AM IST: due.
    assert report_due_day(
        datetime(2026, 12, 27, 3, 29, tzinfo=timezone.utc),
        "Asia/Kolkata") is None
    assert report_due_day(
        datetime(2026, 12, 27, 3, 30, tzinfo=timezone.utc),
        "Asia/Kolkata") == date(2026, 12, 27)
    # Sweep der se chale to bhi usi din ki report (dedupe din se).
    assert report_due_day(
        datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc),
        "Asia/Kolkata") == date(2026, 12, 27)


def test_lead_alert_text_masked_bold():
    text = lead_alert_text(
        business_name="Glow Studio", customer_name="Prakash",
        customer_wa_id=PHONE, interest="Keratin price",
        score="hot", lead_id=7)
    assert "*Naya lead!*" in text and "*Prakash*" in text
    assert "***3210" in text and PHONE not in text


def test_settings_reminder_row_coming_soon_ke_bahar():
    # Reminder/Memory/Voice/Photo chaaro asal chalu toggle hain
    # (audit-fix: voice/photo bhi asal toggle bane) — "Jald aa
    # raha hai" coming-soon section ab hai hi nahi, jhootha
    # disabled/coming claim wapas nahi aana chahiye.
    from pathlib import Path
    html = (Path(__file__).resolve().parents[1]
            / "app" / "templates" / "settings.html").read_text(
                encoding="utf-8")
    reminder = html.index("settings.reminder_title")
    assert html.index('name="ai_enabled"') < reminder
    assert 'name="reminder" value="1"' in html
    assert reminder < html.index("settings.memory_title")
    assert 'name="memory" value="1"' in html
    for key, name in (("settings.voice_title", "voice"),
                      ("settings.photo_title", "photo")):
        assert html.index(key) > reminder
        assert f'name="{name}" value="1"' in html
        assert f'<input type="hidden" name="{name}"' not in html
    assert "coming-soon-head" not in html
    assert "set-row is-coming" not in html
