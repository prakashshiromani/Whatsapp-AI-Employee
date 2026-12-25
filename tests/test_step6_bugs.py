"""Step 6 phone-proof bugs — matrix-first tests (25 Dec 2026).

BUG 1 (state x intent): khula din + slot khatam (no_slots) par bot
"band hai" nahi bolega; asal band din (weekly off / holiday) par hi
band/chhutti bolega. Registry `closed` sirf asal band din par True.

BUG 2: Settings Auto reminder toggle asal DB-backed hai
(settings.ai.reminder, wahi key jo delivery sweep padhta hai),
default ON, stale "Step 6 me aayega" text kahin nahi.

Pure tests VM par chalte hain; DB test sync wrapper style me hai
(project me pytest-asyncio nahi — async def test_ bilkul nahi) aur
sirf local DB par chalta hai.
"""
from __future__ import annotations

import asyncio
import os
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlparse

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


# ---------- BUG 1: wording matrix ----------

def test_slots_khatam_wording_band_nahi_bolti():
    from app.services.lang import t

    line = t(
        "hinglish", "slots_finished_line",
        date="Aaj, Friday 25 December", next="Kal, Saturday 26 December",
        slots="10:00 AM, 10:30 AM",
    )
    assert "slot khatam" in line
    assert "band hai" not in line
    assert "*Aaj, Friday 25 December*" in line  # important word bold
    assert "*Kal, Saturday 26 December*" in line


def test_slots_khatam_wording_english_hindi():
    from app.services.lang import t

    en = t("en", "slots_finished_line", date="Today", next="Tomorrow",
           slots="10:00 AM")
    assert "closed" not in en.lower()
    assert "no times left" in en.lower()
    hi = t("hi", "slots_finished_line", date="आज", next="कल",
           slots="10:00 AM")
    assert "बंद है" not in hi
    assert "स्लॉट" in hi


def test_asal_band_din_wording_waisi_hi():
    from app.services.lang import t

    weekly = t(
        "hinglish", "closed_day_line", date="Sunday 27 December",
        closed_word=t("hinglish", "closed_word"),
        next="Monday 28 December", slots="10:00 AM",
    )
    assert "band hai" in weekly
    holiday = t(
        "hinglish", "closed_day_line", date="Friday 25 December",
        closed_word=t("hinglish", "closed_word_holiday"),
        next="Saturday 26 December", slots="10:00 AM",
    )
    assert "chhutti hai" in holiday


def test_registry_closed_sirf_asal_band_din():
    src = _read("app/tools/registry.py")
    # Purani jad: khaali slots = band din (galat).
    assert '"closed": len(slots) == 0' not in src
    assert '"closed": status == "closed"' in src
    # no_slots alag sach ke roop me aage jata hai, holiday bhi.
    assert '"slots_finished": status == "no_slots"' in src
    assert '"holiday": bool(detail.get("holiday"))' in src


def test_nodes_slots_khatam_par_sach_wali_line():
    src = _read("app/agents/nodes.py")
    assert "_needs_next_day_offer" in src
    assert "slots_finished_line" in src
    # Offer trigger ab sirf closed flag par nirbhar nahi.
    assert 'check.get("closed") and check.get("next_open_slots")' not in src
    assert 'result.get("closed")' not in src


# ---------- BUG 2: reminder toggle ----------

def test_reminder_toggle_default_on_aur_key_wahi():
    from app.services.delivery_core import (
        decide_reminder,
        reminder_enabled_from_settings,
    )

    assert reminder_enabled_from_settings(None) is True
    assert reminder_enabled_from_settings({}) is True
    assert reminder_enabled_from_settings({"ai": {}}) is True
    assert reminder_enabled_from_settings({"ai": {"reminder": True}}) is True
    assert reminder_enabled_from_settings({"ai": {"reminder": False}}) is False

    now = datetime(2026, 12, 26, 10, 0, tzinfo=timezone.utc)
    base = dict(
        now=now, starts_at=now + timedelta(hours=2), lead_hours=3,
        status="confirmed", opted_out=False, window_open=True,
        template_configured=False,
    )
    assert decide_reminder(reminder_enabled=False, **base) == "skip_disabled"
    assert decide_reminder(reminder_enabled=True, **base) == "send_text"


def test_settings_toggle_asal_checkbox_stale_text_nahi():
    html = _read("app/templates/settings.html")
    assert 'name="reminder" value="1"' in html
    # Reminder row ka checkbox disabled nahi hona chahiye.
    at = html.index('name="reminder"')
    tag = html[html.rindex("<input", 0, at):html.index(">", at)]
    assert "disabled" not in tag
    # Hidden preserve-field gaya — asal checkbox hi value bhejega.
    assert '<input type="hidden" name="reminder"' not in html
    # Owner-only pattern ai_enabled jaisa: staff ko badge dikhe.
    assert "is_owner" in html[max(0, at - 200):at]

    i18n = _read("app/i18n.py")
    assert "Step 6 me aayega" not in i18n
    assert "reminders come in Step 6" not in i18n
    assert "Step 6 में आएगा" not in i18n


# ---------- BUG 2: DB proof (local DB, sync wrapper) ----------

pytestmark_db = pytest.mark.skipif(
    urlparse(os.environ.get("DATABASE_URL", "")).hostname
    not in (None, "localhost", "127.0.0.1"),
    reason="DB tests sirf local DB par",
)

NOW = datetime(2026, 12, 26, 10, 0, tzinfo=timezone.utc)


def _settings():
    return SimpleNamespace(
        reminder_lead_hours=3, template_dry_run=True,
        wa_reminder_template_name="", wa_reminder_template_lang="hi",
        wa_generic_template_name="", n8n_webhook_url="",
        n8n_webhook_secret="", wa_phone_number_id="", wa_access_token="",
    )


class _FakeSender:
    def __init__(self):
        self.texts = []

    async def send_text(self, to, text):
        self.texts.append((to, text))
        return {"messages": [{"id": f"wamid.fake{len(self.texts)}"}]}

    async def send_template(self, to, name, lang, params):
        return {"messages": [{"id": "wamid.tpl"}]}


async def _seed(db, *, reminder_on):
    from app.db.models import (
        Appointment, Business, Conversation, Customer, Service, Staff,
    )

    tag = uuid.uuid4().hex[:8]
    biz = Business(
        name=f"Step6 Bugs {tag}", type="salon", timezone="Asia/Kolkata",
        owner_wa_id="910000000099",
        settings={"ai": {"reminder": reminder_on}},
    )
    db.add(biz)
    await db.flush()
    svc = Service(business_id=biz.id, name="Haircut",
                  price_inr=Decimal("500"), duration_min=30, status="live")
    staff = Staff(business_id=biz.id, name="Ravi", working_hours={})
    cust = Customer(business_id=biz.id, wa_id=f"9198765{tag[:5]}",
                    name="Test Customer", opted_out=False)
    db.add_all([svc, staff, cust])
    await db.flush()
    conv = Conversation(customer_id=cust.id, status="bot",
                        last_inbound_at=NOW - timedelta(hours=1))
    appt = Appointment(
        business_id=biz.id, customer_id=cust.id, service_id=svc.id,
        staff_id=staff.id, starts_at=NOW + timedelta(hours=2),
        ends_at=NOW + timedelta(hours=2, minutes=30),
        status="confirmed", price_inr=500,
        idempotency_key=f"step6bugs-{tag}",
    )
    db.add_all([conv, appt])
    await db.commit()
    return biz, appt


def _run(scenario):
    async def _main():
        try:
            await scenario()
        finally:
            from app.db.connection import engine

            await engine.dispose()

    asyncio.run(_main())


@pytestmark_db
def test_toggle_off_par_reminder_nahi_on_par_hota_hai():
    _run(_scenario_toggle)


async def _scenario_toggle():
    from sqlalchemy import delete, select

    from app.db.connection import AsyncSessionLocal
    from app.db.models import Business, DeliveryQueue
    from app.services.delivery import run_sweep_once

    sender = _FakeSender()
    async with AsyncSessionLocal() as db:
        biz_off, appt_off = await _seed(db, reminder_on=False)
        biz_on, appt_on = await _seed(db, reminder_on=True)
        try:
            await run_sweep_once(
                AsyncSessionLocal, now=NOW, settings=_settings(),
                sender_for=lambda b: sender,
            )
            # Sirf ON wale business ka reminder gaya.
            assert len(sender.texts) == 1
            rows_off = (
                await db.execute(
                    select(DeliveryQueue).where(
                        DeliveryQueue.appointment_id == appt_off.id)
                )
            ).scalars().all()
            assert all(r.status != "sent" for r in rows_off)
            row_on = (
                await db.execute(
                    select(DeliveryQueue).where(
                        DeliveryQueue.appointment_id == appt_on.id)
                )
            ).scalar_one()
            assert row_on.status == "sent"
        finally:
            await db.execute(
                delete(Business).where(
                    Business.id.in_([biz_off.id, biz_on.id]))
            )
            await db.commit()
