"""M6 Step 6 DB tests — PC ke local DB par chalte hain.

Pehle migration k1l2m3n4o5p6 lagni chahiye (delivery_queue table
+ reminder_sent/n8n_alert audit type), warna ye tests wahi par
girenge — wahi pehla saboot hoga.

Chalana (PC, local DB; pehle Remove-Item Env:DATABASE_URL):
    python -m pytest tests/test_step6_delivery_core.py tests/test_step6_delivery_db.py -q

Cloud/Neon URL dikhe to skip — tests sirf local DB par.
"""
from __future__ import annotations

import asyncio
import os
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from urllib.parse import urlparse

import pytest

pytestmark = pytest.mark.skipif(
    urlparse(os.environ.get("DATABASE_URL", "")).hostname
    not in (None, "localhost", "127.0.0.1"),
    reason="DB tests sirf local DB par",
)

NOW = datetime(2026, 12, 26, 10, 0, tzinfo=timezone.utc)  # 3:30 PM IST


def _settings(**kw):
    base = dict(
        reminder_lead_hours=3,
        template_dry_run=True,
        wa_reminder_template_name="",
        wa_reminder_template_lang="hi",
        wa_generic_template_name="",
        n8n_webhook_url="",
        n8n_webhook_secret="",
        wa_phone_number_id="",
        wa_access_token="",
    )
    base.update(kw)
    return SimpleNamespace(**base)


class FakeSender:
    def __init__(self):
        self.texts = []
        self.templates = []

    async def send_text(self, to, text):
        self.texts.append((to, text))
        return {"messages": [{"id": f"wamid.fake{len(self.texts)}"}]}

    async def send_template(self, to, name, lang, params):
        self.templates.append((to, name, lang, params))
        return {"messages": [{"id": f"wamid.tpl{len(self.templates)}"}]}


async def _seed(db, *, opted_out=False, window_open=True, starts_in_hours=2):
    """Ek business + customer + booking. (biz, cust, appt) wapas."""
    from app.db.models import (
        Appointment, Business, Conversation, Customer, Service, Staff,
    )

    tag = uuid.uuid4().hex[:8]
    biz = Business(name=f"Step6 Test {tag}", type="salon",
                   timezone="Asia/Kolkata", owner_wa_id="910000000099",
                   settings={"ai": {"reminder": True}})
    db.add(biz)
    await db.flush()
    svc = Service(business_id=biz.id, name="Keratin",
                  price_inr=Decimal("2500"), duration_min=60, status="live")
    staff = Staff(business_id=biz.id, name="Ravi", working_hours={})
    cust = Customer(business_id=biz.id, wa_id=f"9198765{tag[:5]}",
                    name="Test Customer", opted_out=opted_out)
    db.add_all([svc, staff, cust])
    await db.flush()
    conv = Conversation(
        customer_id=cust.id, status="bot",
        last_inbound_at=NOW - timedelta(hours=1 if window_open else 25),
    )
    appt = Appointment(
        business_id=biz.id, customer_id=cust.id, service_id=svc.id,
        staff_id=staff.id,
        starts_at=NOW + timedelta(hours=starts_in_hours),
        ends_at=NOW + timedelta(hours=starts_in_hours, minutes=60),
        status="confirmed", price_inr=2500,
        idempotency_key=f"step6-{tag}",
    )
    db.add_all([conv, appt])
    await db.commit()
    return biz, cust, appt


async def _cleanup(db, biz_ids):
    from sqlalchemy import delete

    from app.db.models import Business

    await db.execute(delete(Business).where(Business.id.in_(biz_ids)))
    await db.commit()



def _run(scenario):
    """Sync wrapper: project me pytest-asyncio nahi hai (Step 5 wala pattern).

    Har test apna asyncio.run chalata hai; aakhir me engine dispose
    zaroori hai warna pool ke connections purane event loop se bandhe
    reh jate hain aur agla test "attached to a different loop" par
    girta hai.
    """

    async def _main():
        try:
            await scenario()
        finally:
            from app.db.connection import engine

            await engine.dispose()

    asyncio.run(_main())


def test_reminder_due_bhejta_hai_duplicate_nahi():
    _run(_scenario_reminder_due_bhejta_hai_duplicate_nahi)


async def _scenario_reminder_due_bhejta_hai_duplicate_nahi():
    from sqlalchemy import func, select

    from app.db.connection import AsyncSessionLocal
    from app.db.models import DeliveryQueue, Message, SecurityEvent
    from app.services.delivery import run_sweep_once

    sender = FakeSender()
    async with AsyncSessionLocal() as db:
        biz, cust, appt = await _seed(db)
        try:
            factory = AsyncSessionLocal
            summary = await run_sweep_once(
                factory, now=NOW, settings=_settings(),
                sender_for=lambda b: sender,
            )
            assert summary["reminders_queued"] >= 1
            assert len(sender.texts) == 1
            assert sender.texts[0][0] == cust.wa_id
            assert "*Keratin*" in sender.texts[0][1]

            rows = (
                await db.execute(
                    select(DeliveryQueue).where(
                        DeliveryQueue.appointment_id == appt.id,
                        DeliveryQueue.kind == "booking_reminder",
                    )
                )
            ).scalars().all()
            assert len(rows) == 1 and rows[0].status == "sent"
            assert rows[0].wa_message_id

            # Dobara sweep: duplicate reminder nahi.
            await run_sweep_once(
                factory, now=NOW, settings=_settings(),
                sender_for=lambda b: sender,
            )
            assert len(sender.texts) == 1
            count = (
                await db.execute(
                    select(func.count(DeliveryQueue.id)).where(
                        DeliveryQueue.appointment_id == appt.id,
                        DeliveryQueue.kind == "booking_reminder",
                    )
                )
            ).scalar_one()
            assert count == 1

            events = (
                await db.execute(
                    select(SecurityEvent).where(
                        SecurityEvent.event_type == "reminder_sent",
                        SecurityEvent.business_id == biz.id,
                    )
                )
            ).scalars().all()
            assert len(events) == 1
            msgs = (
                await db.execute(
                    select(Message).where(Message.direction == "out",
                                          Message.body.like("%reminder%"))
                )
            ).scalars().all()
            assert any(m.wa_message_id for m in msgs)
        finally:
            await _cleanup(db, [biz.id])


def test_opt_out_aur_cancelled_ko_reminder_nahi():
    _run(_scenario_opt_out_aur_cancelled_ko_reminder_nahi)


async def _scenario_opt_out_aur_cancelled_ko_reminder_nahi():
    from sqlalchemy import select

    from app.db.connection import AsyncSessionLocal
    from app.db.models import Appointment, DeliveryQueue
    from app.services.delivery import run_sweep_once

    sender = FakeSender()
    async with AsyncSessionLocal() as db:
        biz1, _c1, appt1 = await _seed(db, opted_out=True)
        biz2, _c2, appt2 = await _seed(db)
        try:
            # Doosri booking queue hone ke baad cancel karo.
            await run_sweep_once(
                AsyncSessionLocal, now=NOW, settings=_settings(),
                sender_for=lambda b: sender,
            )
            # Opt-out wala skip, doosra gaya.
            assert len(sender.texts) == 1
            row1 = (
                await db.execute(
                    select(DeliveryQueue).where(
                        DeliveryQueue.appointment_id == appt1.id)
                )
            ).scalar_one()
            assert row1.status == "skipped"
            assert row1.last_error == "skip_opt_out"

            # Nayi booking, queue ke baad cancel -> process skip.
            biz3, _c3, appt3 = await _seed(db)
            from app.services.delivery import sweep_reminders

            await sweep_reminders(db, now=NOW, settings=_settings())
            appt3_row = await db.get(Appointment, appt3.id)
            appt3_row.status = "cancelled"
            await db.commit()
            before = len(sender.texts)
            await run_sweep_once(
                AsyncSessionLocal, now=NOW, settings=_settings(),
                sender_for=lambda b: sender,
            )
            assert len(sender.texts) == before
            row3 = (
                await db.execute(
                    select(DeliveryQueue).where(
                        DeliveryQueue.appointment_id == appt3.id)
                )
            ).scalar_one()
            assert row3.status == "skipped"
            await _cleanup(db, [biz3.id])
        finally:
            await _cleanup(db, [biz1.id, biz2.id])


def test_window_band_queue_intezaar_phir_template():
    _run(_scenario_window_band_queue_intezaar_phir_template)


async def _scenario_window_band_queue_intezaar_phir_template():
    from sqlalchemy import select

    from app.db.connection import AsyncSessionLocal
    from app.db.models import DeliveryQueue
    from app.services.delivery import run_sweep_once

    sender = FakeSender()
    async with AsyncSessionLocal() as db:
        biz, cust, appt = await _seed(db, window_open=False)
        try:
            # Template configured nahi: message gira nahi, intezaar.
            await run_sweep_once(
                AsyncSessionLocal, now=NOW, settings=_settings(),
                sender_for=lambda b: sender,
            )
            assert sender.texts == [] and sender.templates == []
            row = (
                await db.execute(
                    select(DeliveryQueue).where(
                        DeliveryQueue.appointment_id == appt.id)
                )
            ).scalar_one()
            assert row.status == "awaiting_template"

            # Template lag gaya + dry-run band: agle chakkar me gaya.
            await run_sweep_once(
                AsyncSessionLocal, now=NOW + timedelta(minutes=31),
                settings=_settings(
                    template_dry_run=False,
                    wa_reminder_template_name="booking_reminder_hi",
                ),
                sender_for=lambda b: sender,
            )
            assert len(sender.templates) == 1
            to, name, lang, params = sender.templates[0]
            assert to == cust.wa_id and name == "booking_reminder_hi"
            assert params[1] == "Keratin" and len(params) == 4
            await db.refresh(row)
            assert row.status == "sent"
        finally:
            await _cleanup(db, [biz.id])


def test_template_message_queue_window_khulne_par_jata_hai():
    _run(_scenario_template_message_queue_window_khulne_par_jata_hai)


async def _scenario_template_message_queue_window_khulne_par_jata_hai():
    from sqlalchemy import select

    from app.db.connection import AsyncSessionLocal
    from app.db.models import Conversation, DeliveryQueue
    from app.services.delivery import enqueue_template_message, run_sweep_once

    sender = FakeSender()
    async with AsyncSessionLocal() as db:
        biz, cust, appt = await _seed(db, window_open=False,
                                      starts_in_hours=30)
        try:
            conv = (
                await db.execute(
                    select(Conversation).where(
                        Conversation.customer_id == cust.id)
                )
            ).scalar_one()
            row_id = await enqueue_template_message(
                db, business_id=biz.id, customer_id=cust.id,
                conversation_id=conv.id, body="Aapka jawab taiyaar hai",
                now=NOW,
            )
            await db.commit()
            assert row_id is not None
            # Dobara wahi text: duplicate row nahi.
            again = await enqueue_template_message(
                db, business_id=biz.id, customer_id=cust.id,
                conversation_id=conv.id, body="Aapka jawab taiyaar hai",
                now=NOW,
            )
            await db.commit()
            assert again is None

            await run_sweep_once(
                AsyncSessionLocal, now=NOW, settings=_settings(),
                sender_for=lambda b: sender,
            )
            assert sender.texts == []  # window band, intezaar
            row = await db.get(DeliveryQueue, row_id)
            assert row.status == "awaiting_template"

            # Customer ne message kiya, window khula -> jawab gaya.
            conv.last_inbound_at = NOW + timedelta(minutes=40)
            await db.commit()
            await run_sweep_once(
                AsyncSessionLocal, now=NOW + timedelta(minutes=41),
                settings=_settings(), sender_for=lambda b: sender,
            )
            assert len(sender.texts) == 1
            await db.refresh(row)
            assert row.status == "sent"
        finally:
            await _cleanup(db, [biz.id])


def test_n8n_alert_masked_retry_aur_booking_na_ruke():
    _run(_scenario_n8n_alert_masked_retry_aur_booking_na_ruke)


async def _scenario_n8n_alert_masked_retry_aur_booking_na_ruke():
    from sqlalchemy import select

    from app.db.connection import AsyncSessionLocal
    from app.db.models import DeliveryQueue
    from app.services.delivery import (
        enqueue_n8n_for_appointment, run_sweep_once,
    )

    calls = []

    async def flaky_post(url, payload, secret):
        calls.append((url, payload, secret))
        return 500 if len(calls) == 1 else 200

    async with AsyncSessionLocal() as db:
        biz, cust, appt = await _seed(db, starts_in_hours=30)
        try:
            cfg = _settings(
                n8n_webhook_url="http://localhost:5678/webhook/owner-alert",
                n8n_webhook_secret="test-secret",
            )
            row_id = await enqueue_n8n_for_appointment(
                db, appt.id, settings=cfg, kick=False
            )
            assert row_id is not None
            # Duplicate enqueue: ek hi alert.
            assert await enqueue_n8n_for_appointment(
                db, appt.id, settings=cfg, kick=False
            ) is None

            # Row ki available_at asal ghadi se banti hai, test
            # ki ghadi NOW (26 Dec) hai — dono ek karo warna
            # row due hi nahi hogi aur attempts 0 rahega.
            from sqlalchemy import update as _update

            await db.execute(
                _update(DeliveryQueue)
                .where(DeliveryQueue.id == row_id)
                .values(available_at=NOW))
            await db.commit()
            # Pehli koshish fail (500) -> retry queue, booking pakki.
            await run_sweep_once(
                AsyncSessionLocal, now=NOW, settings=cfg,
                sender_for=lambda b: FakeSender(), http_post=flaky_post,
            )
            row = await db.get(DeliveryQueue, row_id,
                                 populate_existing=True)
            assert row.status == "pending" and row.attempts == 1
            assert cust.wa_id not in str(calls[0][1])
            assert calls[0][1]["customer_phone_masked"].startswith("***")
            assert calls[0][2] == "test-secret"

            # Backoff ke baad doosri koshish safal.
            await run_sweep_once(
                AsyncSessionLocal, now=NOW + timedelta(minutes=2),
                settings=cfg, sender_for=lambda b: FakeSender(),
                http_post=flaky_post,
            )
            await db.refresh(row)
            assert row.status == "sent"

            # Webhook band ho to row hi nahi banti, galti bhi nahi.
            biz2, _c2, appt2 = await _seed(db, starts_in_hours=30)
            assert await enqueue_n8n_for_appointment(
                db, appt2.id, settings=_settings(), kick=False
            ) is None
            count = (
                await db.execute(
                    select(DeliveryQueue).where(
                        DeliveryQueue.appointment_id == appt2.id,
                        DeliveryQueue.kind == "n8n_webhook",
                    )
                )
            ).scalars().all()
            assert count == []
            await _cleanup(db, [biz2.id])
        finally:
            await _cleanup(db, [biz.id])
