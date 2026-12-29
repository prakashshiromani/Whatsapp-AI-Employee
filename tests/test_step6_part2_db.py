"""M6 Step 6 part 2 DB tests — PC ke local DB par chalte hain.

IN-02 lead alert + subah report endpoint, IN-03/04 booking
created/cancelled/rescheduled sync event queue/dedupe/retry.
Sync wrapper pattern (pytest-asyncio nahi hai):
    python -m pytest tests/test_step6_part2_core.py tests/test_step6_part2_db.py -q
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

NOW = datetime(2026, 12, 27, 4, 0, tzinfo=timezone.utc)  # 9:30 AM IST


def _settings(**kw):
    base = dict(
        reminder_lead_hours=3,
        template_dry_run=True,
        wa_reminder_template_name="",
        wa_reminder_template_lang="hi",
        wa_generic_template_name="",
        n8n_webhook_url="http://localhost:5678/webhook/wa-booking",
        n8n_sync_webhook_url="http://localhost:5678/webhook/booking-sync",
        n8n_lead_webhook_url="http://localhost:5678/webhook/lead-alert",
        n8n_webhook_secret="",
        wa_phone_number_id="",
        wa_access_token="",
        owner_whatsapp_number="",
        wa_owner_template_name="",
        wa_owner_template_lang="hi",
        owner_report_hour=9,
    )
    base.update(kw)
    return SimpleNamespace(**base)


async def _seed(db, *, settings=None):
    from app.db.models import (
        Appointment, Business, Customer, Service, Staff,
    )

    tag = uuid.uuid4().hex[:8]
    biz = Business(name=f"Step6P2 Test {tag}", type="salon",
                   timezone="Asia/Kolkata", owner_wa_id="910000000099",
                   settings=settings or {"ai": {"reminder": True}})
    db.add(biz)
    await db.flush()
    svc = Service(business_id=biz.id, name="Haircut",
                  price_inr=Decimal("500"), duration_min=30,
                  status="live")
    staff = Staff(business_id=biz.id, name="Ravi", working_hours={})
    cust = Customer(business_id=biz.id, wa_id=f"9198{int(tag, 16) % 10**8:08d}",
                    name="Test Customer")
    db.add_all([svc, staff, cust])
    await db.flush()
    appt = Appointment(
        business_id=biz.id, customer_id=cust.id, service_id=svc.id,
        staff_id=staff.id,
        starts_at=NOW + timedelta(hours=5),
        ends_at=NOW + timedelta(hours=5, minutes=30),
        status="confirmed", price_inr=500,
        idempotency_key=f"step6p2-{tag}",
    )
    db.add(appt)
    await db.commit()
    return biz, cust, appt


async def _cleanup(db, biz_ids):
    from sqlalchemy import delete

    from app.db.models import Business

    await db.execute(delete(Business).where(Business.id.in_(biz_ids)))
    await db.commit()


def _run(scenario):
    async def _main():
        try:
            await scenario()
        finally:
            from app.db.connection import engine

            await engine.dispose()

    asyncio.run(_main())


def test_created_do_route_cancel_reschedule_sync_dedupe():
    _run(_scenario_events)


async def _scenario_events():
    from sqlalchemy import select

    from app.db.connection import AsyncSessionLocal
    from app.db.models import DeliveryQueue
    from app.services.delivery import enqueue_n8n_booking_event

    async with AsyncSessionLocal() as db:
        biz, cust, appt = await _seed(db)
        try:
            # M7 Step 7: Sheet/Calendar sync seedha Google se
            # hota hai, n8n sync route band — n8n par sirf
            # owner_alert bacha hai. Google connection is seed
            # me hai hi nahi, isliye Google row bhi nahi banti.
            made = await enqueue_n8n_booking_event(
                db, appt.id, event="booking_created",
                settings=_settings(), kick=False)
            assert len(made) == 1  # sirf owner_alert
            # Dobara: dedupe, nayi row nahi.
            again = await enqueue_n8n_booking_event(
                db, appt.id, event="booking_created",
                settings=_settings(), kick=False)
            assert again == []

            # Reschedule/cancel par n8n row nahi — wo Google
            # mapping update karta hai (test_google_connect).
            made = await enqueue_n8n_booking_event(
                db, appt.id, event="booking_rescheduled",
                old_starts_at=appt.starts_at, settings=_settings(),
                kick=False)
            assert made == []
            made = await enqueue_n8n_booking_event(
                db, appt.id, event="booking_cancelled",
                settings=_settings(), kick=False)
            assert made == []

            rows = (
                await db.execute(
                    select(DeliveryQueue).where(
                        DeliveryQueue.appointment_id == appt.id)
                    .order_by(DeliveryQueue.id.asc())
                )
            ).scalars().all()
            assert len(rows) == 1
            events = [(r.payload["event"], r.payload["route"])
                      for r in rows]
            assert events == [("booking_created", "owner_alert")]
            for r in rows:
                # Poora number alert payload me kahin nahi —
                # sheet_row me bhi masked (Sheet ab Google se
                # seedha sync hoti hai, n8n se nahi).
                assert cust.wa_id not in str(r.payload)
                assert r.payload["customer_phone_masked"].startswith(
                    "***")
                assert r.payload["sheet_row"]["phone"].startswith(
                    "***")
                assert r.payload["sheet_row"]["booking_id"] == appt.id
                assert r.payload["calendar"]["title"].startswith(
                    "Haircut")

            # Webhook band ho to row hi nahi banti (nayi booking
            # par jaancho — purani par dedupe bhi [] deta hai).
            biz2, _c2, appt2 = await _seed(db)
            try:
                off = _settings(n8n_webhook_url="",
                                n8n_sync_webhook_url="",
                                n8n_lead_webhook_url="")
                assert await enqueue_n8n_booking_event(
                    db, appt2.id, event="booking_created",
                    settings=off, kick=False) == []
                rows2 = (
                    await db.execute(
                        select(DeliveryQueue).where(
                            DeliveryQueue.appointment_id == appt2.id)
                    )
                ).scalars().all()
                assert rows2 == []
            finally:
                await _cleanup(db, [biz2.id])
        finally:
            await _cleanup(db, [biz.id])


def test_owner_alert_retry_route_url_par_jata_hai():
    _run(_scenario_retry)


async def _scenario_retry():
    from sqlalchemy import select

    from app.db.connection import AsyncSessionLocal
    from app.db.models import DeliveryQueue
    from app.services.delivery import (
        enqueue_n8n_booking_event, process_queue,
    )

    calls = []

    async def fake_post(url, payload, secret):
        calls.append((url, payload["event"],
                      payload.get("appointment_id")))
        return 500

    async with AsyncSessionLocal() as db:
        biz, _cust, appt = await _seed(db)
        try:
            # Step 7 ke baad n8n par sirf owner_alert jata hai
            # (sync route band); retry usi route ke URL par.
            await enqueue_n8n_booking_event(
                db, appt.id, event="booking_created",
                settings=_settings(), kick=False)
            counts = await process_queue(
                db, now=datetime.now(timezone.utc),
                settings=_settings(),
                sender_for=lambda b: None, http_post=fake_post)
            # Queue me doosri pending rows bhi ho sakti hain —
            # apni booking wala call pakdo.
            mine = [c for c in calls if c[2] == appt.id]
            assert len(mine) == 1
            assert mine[0][0].endswith("/webhook/wa-booking")
            assert mine[0][1] == "booking_created"
            row = (
                await db.execute(
                    select(DeliveryQueue).where(
                        DeliveryQueue.appointment_id == appt.id)
                )
            ).scalar_one()
            # 500 par retry pending, attempts badha — event gira nahi.
            assert row.status == "pending" and row.attempts == 1
            assert counts.get("retry", 0) >= 1
        finally:
            await _cleanup(db, [biz.id])


def test_lead_backstop_alert_dedupe():
    _run(_scenario_lead)


async def _scenario_lead():
    from sqlalchemy import select

    from app.db.connection import AsyncSessionLocal
    from app.db.models import DeliveryQueue, Lead
    from app.services.delivery import sweep_lead_backstop

    async with AsyncSessionLocal() as db:
        biz, cust, _appt = await _seed(db)
        try:
            lead = Lead(customer_id=cust.id, interest="Keratin price",
                        score="hot", stage="new")
            db.add(lead)
            await db.commit()
            made = await sweep_lead_backstop(
                db, now=datetime.now(timezone.utc),
                settings=_settings())
            assert made >= 1
            made2 = await sweep_lead_backstop(
                db, now=datetime.now(timezone.utc),
                settings=_settings())
            rows = (
                await db.execute(
                    select(DeliveryQueue).where(
                        DeliveryQueue.dedupe_key
                        == f"n8n:lead_created:{lead.id}")
                )
            ).scalars().all()
            assert len(rows) == 1
            assert rows[0].payload["route"] == "lead"
            assert cust.wa_id not in str(rows[0].payload)
            # Owner ko WhatsApp alert bhi queue hua, ek hi baar,
            # phone masked (poora number sirf Sheet me jata hai).
            wa_rows = (
                await db.execute(
                    select(DeliveryQueue).where(
                        DeliveryQueue.dedupe_key
                        == f"wa:lead_created:{lead.id}")
                )
            ).scalars().all()
            assert len(wa_rows) == 1
            assert wa_rows[0].kind == "owner_whatsapp"
            assert "*Naya lead!*" in (wa_rows[0].body or "")
            assert cust.wa_id not in (wa_rows[0].body or "")
            # Isi lead ki doosri row nahi bani (dedupe upar pakka);
            # made2 me doosre business ke taaza lead ho sakte hain.
            assert isinstance(made2, int)
        finally:
            await _cleanup(db, [biz.id])


def test_report_endpoint_token_gate_aur_cross_business():
    _run(_scenario_report)


async def _scenario_report():
    from fastapi import HTTPException

    from app.api.report_api import daily_report
    from app.db.connection import AsyncSessionLocal
    from app.services.report_core import generate_token, hash_token

    token = generate_token()
    settings = {"report": {"tokens": [
        {"label": "n8n", "hash": hash_token(token),
         "revoked": False}]}}
    async with AsyncSessionLocal() as db:
        biz, cust, appt = await _seed(db, settings=settings)
        biz2, _c2, _a2 = await _seed(db)
        try:
            # Rate-limit ke liye request lazmi hai (audit-fix);
            # test apna alag IP deta hai taaki doosre tests ki
            # ginati ispar na lage.
            fake_request = SimpleNamespace(
                client=SimpleNamespace(host="10.99.0.7"))
            # Bina token / galat token: generic 401.
            for bad in ("", "wa_rpt_galat"):
                try:
                    await daily_report(
                        fake_request, x_report_token=bad, db=db)
                    raise AssertionError("401 aana chahiye tha")
                except HTTPException as exc:
                    assert exc.status_code == 401
            report = await daily_report(
                fake_request, x_report_token=token,
                report_date=appt.starts_at.date(), db=db)
            assert report["business_id"] == biz.id
            assert report["bookings_today"] == 1
            assert report["expected_inr"] == 500
            assert cust.wa_id not in str(report)
            assert "Subah report" in report["report_text"]
            # Doosre business ki booking is report me nahi.
            assert all(
                b["appointment_id"] == appt.id
                for b in report["bookings"])
        finally:
            await _cleanup(db, [biz.id, biz2.id])


def test_owner_whatsapp_window_aur_number_na_ho():
    _run(_scenario_owner_whatsapp)


async def _scenario_owner_whatsapp():
    from sqlalchemy import select, update

    from app.db.connection import AsyncSessionLocal
    from app.db.models import (
        Conversation, Customer, DeliveryQueue, Lead,
    )
    from app.services.delivery import (
        enqueue_lead_alerts, enqueue_owner_whatsapp, process_queue,
    )

    sent = []

    class FakeSender:
        async def send_text(self, to, body):
            sent.append((to, body))
            return {"ok": True, "messages": [{"id": "wamid.test"}]}

    async def fake_post(url, payload, secret):
        return 200

    async with AsyncSessionLocal() as db:
        biz, cust, _appt = await _seed(db)
        biz2, _c2, _a2 = await _seed(db)
        try:
            lead = Lead(customer_id=cust.id, interest="Keratin",
                        score="hot", stage="new")
            db.add(lead)
            await db.commit()
            # n8n lead webhook band: phir bhi WhatsApp alert bane.
            made = await enqueue_lead_alerts(
                db, lead.id,
                settings=_settings(n8n_lead_webhook_url=""),
                kick=False)
            assert len(made) == 1
            row = await db.get(DeliveryQueue, made[0])
            assert row.kind == "owner_whatsapp"

            # Window band (owner ne kabhi message nahi kiya) +
            # template nahi = awaiting_template, message gira nahi.
            now = datetime.now(timezone.utc)
            await process_queue(
                db, now=now, settings=_settings(),
                sender_for=lambda b: FakeSender(),
                http_post=fake_post)
            await db.refresh(row)
            assert row.status == "awaiting_template"
            assert sent == []

            # Owner ka inbound aate hi window khula: free-form jaye.
            owner_cust = Customer(
                business_id=biz.id, wa_id=biz.owner_wa_id,
                name="Owner")
            db.add(owner_cust)
            await db.flush()
            db.add(Conversation(
                customer_id=owner_cust.id, last_inbound_at=now))
            await db.execute(
                update(DeliveryQueue)
                .where(DeliveryQueue.id == row.id)
                .values(available_at=now - timedelta(minutes=1)))
            await db.commit()
            await process_queue(
                db, now=now, settings=_settings(),
                sender_for=lambda b: FakeSender(),
                http_post=fake_post)
            await db.refresh(row)
            assert row.status == "sent"
            assert sent and sent[0][0] == biz.owner_wa_id
            assert "*Naya lead!*" in sent[0][1]

            # Owner number na ho: queue intezaar, gira nahi.
            biz2.owner_wa_id = ""
            await db.commit()
            rid = await enqueue_owner_whatsapp(
                db, business_id=biz2.id, body="*Subah report* test",
                dedupe_key=f"wa:test-no-number:{biz2.id}",
                payload={"event": "morning_report"},
                owner_number="",
                bell_title="Report ruka hai")
            await db.commit()
            assert rid is not None
            await process_queue(
                db, now=datetime.now(timezone.utc),
                settings=_settings(),
                sender_for=lambda b: FakeSender(),
                http_post=fake_post)
            row2 = await db.get(DeliveryQueue, rid)
            assert row2.status == "pending"
            assert row2.last_error == "owner_number_nahi"
        finally:
            await _cleanup(db, [biz.id, biz2.id])


def test_morning_report_sweep_dedupe_cross_business():
    _run(_scenario_morning_report)


async def _scenario_morning_report():
    from sqlalchemy import select

    from app.db.connection import AsyncSessionLocal
    from app.db.models import DeliveryQueue
    from app.services.delivery import sweep_morning_reports

    async with AsyncSessionLocal() as db:
        biz, _cust, _appt = await _seed(db)
        biz2, _c2, _a2 = await _seed(db)
        try:
            # NOW = 9:30 AM IST, report due hai.
            await sweep_morning_reports(
                db, now=NOW, settings=_settings())
            await sweep_morning_reports(
                db, now=NOW, settings=_settings())
            for mine, other in ((biz, biz2), (biz2, biz)):
                rows = (
                    await db.execute(
                        select(DeliveryQueue).where(
                            DeliveryQueue.dedupe_key
                            == f"wa:morning_report:{mine.id}:2026-12-27")
                    )
                ).scalars().all()
                # Ek din ek report, doosri sweep par duplicate nahi.
                assert len(rows) == 1
                assert rows[0].kind == "owner_whatsapp"
                assert mine.name in (rows[0].body or "")
                assert other.name not in (rows[0].body or "")
            # Subah 9 se pehle report queue nahi hota.
            early = NOW - timedelta(hours=1)  # 8:30 AM IST
            await sweep_morning_reports(
                db, now=early, settings=_settings())
            rows = (
                await db.execute(
                    select(DeliveryQueue).where(
                        DeliveryQueue.dedupe_key
                        == f"wa:morning_report:{biz.id}:2026-12-27")
                )
            ).scalars().all()
            assert len(rows) == 1
        finally:
            await _cleanup(db, [biz.id, biz2.id])


def test_reminder_owner_bheed_me_peeche_nahi():
    _run(_scenario_claim_priority)


async def _scenario_claim_priority():
    """Regression (25 Dec PC fail): subah report + lead alert ki
    bheed (claim limit 20 se zyada purani owner rows) customer
    reminder ko peeche nahi dhakel sakti."""
    from app.db.connection import AsyncSessionLocal
    from app.db.models import Conversation, DeliveryQueue
    from app.services.delivery import enqueue, process_queue
    from app.services.delivery_core import reminder_dedupe_key

    sent = []

    class FakeSender:
        async def send_text(self, to, body):
            sent.append((to, body))
            return {"messages": [{"id": "wamid.prio"}]}

    async def fake_post(url, payload, secret):
        return 200

    async with AsyncSessionLocal() as db:
        biz, cust, appt = await _seed(db)
        try:
            db.add(Conversation(
                customer_id=cust.id,
                last_inbound_at=NOW + timedelta(hours=1)))
            await db.commit()
            # 25 purani owner rows — claim limit se zyada bheed.
            for i in range(25):
                await enqueue(
                    db, business_id=biz.id, kind="owner_whatsapp",
                    dedupe_key=f"wa:prio-bheed:{biz.id}:{i}",
                    body="*Subah report* bheed",
                    payload={"event": "morning_report"},
                    available_at=NOW)
            rid = await enqueue(
                db, business_id=biz.id, kind="booking_reminder",
                dedupe_key=reminder_dedupe_key(appt.id, appt.starts_at),
                appointment_id=appt.id, customer_id=cust.id,
                payload={"lead_hours": 3},
                available_at=NOW + timedelta(hours=2))
            await db.commit()
            await process_queue(
                db, now=NOW + timedelta(hours=2),
                settings=_settings(),
                sender_for=lambda b: FakeSender(),
                http_post=fake_post)
            row = await db.get(DeliveryQueue, rid)
            assert row.status == "sent"
            assert any(to == cust.wa_id for to, _b in sent)
        finally:
            await _cleanup(db, [biz.id])
