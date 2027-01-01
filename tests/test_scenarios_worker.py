"""Scenario pack Area B golden tests (G3/G4/G7/G9/G10/G11 + Area A contracts).

Staging file — coordinator merges into tests/test_golden_conversations.py
(renumbering g-series). Style follows the golden file: same conversation
dirty-state sequences, reply_kind + worker send path + DB rows asserted.
Worker-level tests drive process_job end to end (burst coalescing,
double-tap guards, pagination, media, opt-out).

Cross-file notes for the coordinator:
- D08 conversation path (discount on a pending multi-service order)
  needs supervisor to call detect_order_discount_request when
  pending_order exists; the service-level math is asserted here.
- Staff-choice full conversation golden lives with Area A nodes tests;
  here the worker render + tap conversion are asserted.
"""
import asyncio
import re
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

import app.worker.jobs as jobs_mod
from app.agents.graph import run_agent_turn
from app.api.admin import (
    ApprovalDecision,
    HandoffResolveRequest,
    decide_approval,
    resolve_handoff,
)
from app.channels.whatsapp import (
    MetaWhatsAppClient,
    WebhookPayload,
    build_booking_row_id,
    build_slot_row_id,
    parse_booking_row_id,
    parse_slot_page_row_id,
    parse_staff_row_id,
    parse_webhook_events,
)
from app.config import get_settings
from app.db.models import (
    AdminUser,
    Appointment,
    Approval,
    Business,
    Conversation,
    Customer,
    Handoff,
    Job,
    Lead,
    Message,
    Order,
    SecurityEvent,
    Service,
    Staff,
)
from app.db.seed import seed_demo_salon
from app.providers.llm import LLMResponse
from app.services.approval import (
    cancel_pending_approval,
    create_discount_approval,
    detect_order_discount_request,
    find_reusable_approval,
)
from app.services.booking import book_appointment, check_slots
from app.services.handoff import request_handoff
from app.worker.jobs import (
    _send_whatsapp_reply,
    _service_list_payload,
    _slot_list_payload,
    _typed_list_choice,
    drain_kick_jobs,
    process_job,
)

# Burst debounce test me chhota rakho (asal 0.9s).
jobs_mod.BURST_DEBOUNCE_SECONDS = 0.05
jobs_mod.BURST_MAX_WAIT_SECONDS = 0.3

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime.now(IST)
CLARIFY_Q = "Aapko appointment book karni hai ya service/price"

_WEEKDAY_NAMES = {
    0: "somwar",
    1: "mangalwar",
    2: "budhwar",
    3: "guruwar",
    4: "shukrawar",
    5: "shaniwar",
}


class _FailingProvider:
    async def generate(self, **kwargs) -> LLMResponse:
        raise RuntimeError("Simulated provider outage")


class _FakeSender:
    """Worker send raaste ka recorder: text/buttons/list alag-alag."""

    def __init__(self, fail_lists: bool = False):
        self.texts: list[tuple[str, str]] = []
        self.buttons: list[tuple[str, str, list]] = []
        self.lists: list[tuple[str, str, list]] = []
        self.fail_lists = fail_lists

    async def send_text(self, wa_id, text):
        self.texts.append((wa_id, text))
        return {"ok": True}

    async def send_interactive_buttons(self, wa_id, text, buttons):
        self.buttons.append((wa_id, text, list(buttons)))
        return {"ok": True}

    async def send_list_message(self, wa_id, body, button, sections):
        if self.fail_lists:
            return {"ok": False, "error": "simulated_list_failure"}
        self.lists.append((wa_id, body, sections))
        return {"ok": True}

    def button_ids(self) -> list[str]:
        return [bid for _, _, btns in self.buttons for bid, _ in btns]

    def all_texts(self) -> list[str]:
        return (
            [t for _, t in self.texts]
            + [t for _, t, _ in self.buttons]
            + [t for _, t, _ in self.lists]
        )

    def interactive_count(self) -> int:
        return len(self.buttons) + len(self.lists)


async def _force_business_baseline(s: AsyncSession, biz_id: int) -> None:
    """Demo business ko har test se pehle ek hi baseline par rakho.

    Fix38 isolation: pehle AI-toggle test business AI band chhod
    deta tha (cleanup me settings restore customer-delete ke baad
    tha; delete fail hua to restore kabhi chala hi nahi) aur baaki
    saare worker tests "AI band hai" skip par girte the. Baseline:
    AI ON, notifications default (sab ON), discount limit 10%.
    """
    biz = await s.get(Business, biz_id, populate_existing=True)
    assert biz is not None, "demo business seed me nahi mila"
    settings = dict(biz.settings or {})
    ai = dict(settings.get("ai") or {})
    ai["enabled"] = True
    ai.pop("discount_limit_inr", None)
    ai["discount_limit_percent"] = 10
    settings["ai"] = ai
    settings["notifications"] = {}
    biz.settings = settings
    await s.commit()


async def _setup(s: AsyncSession):
    await seed_demo_salon(s)
    biz_id = (
        await s.execute(select(Business.id).where(Business.wa_phone_number_id == "demo_salon_phone_id"))
    ).scalar_one()
    await s.commit()
    await _force_business_baseline(s, int(biz_id))
    return int(biz_id)


async def _new_customer(s: AsyncSession, biz_id: int, tag: str):
    """Fresh customer+conversation; sirf plain int ids wapas do.

    Fix38: ORM objects commit/rollback ke baad expire ho jate hain
    aur unke attributes padhne par MissingGreenlet aata tha
    (_enqueue me conv.id tak). Tests ab har jagah int ids use
    karte hain; object chahiye ho to helper taaza get karta hai.
    """
    cust = Customer(business_id=biz_id, wa_id=f"gold_{tag}_{uuid.uuid4().hex[:8]}", name="Golden Test")
    s.add(cust)
    await s.flush()
    cust_id = int(cust.id)
    conv = Conversation(customer_id=cust_id, status="bot", is_test=True, last_inbound_at=NOW)
    s.add(conv)
    await s.flush()
    conv_id = int(conv.id)
    await s.commit()
    return cust_id, conv_id


async def _cleanup(engine, Session, cust_ids, biz_id=None):
    # Fix38: settings restore SABSE PEHLE, apne session+commit ke
    # saath — customer cleanup fail ho jaye tab bhi agla test AI-ON
    # baseline se shuru hoga (poison kabhi aage nahi badhega).
    if biz_id is not None:
        try:
            async with Session() as s:
                await _force_business_baseline(s, int(biz_id))
        except Exception:
            pass
    async with Session() as s:
        for cid in cust_ids:
            cid = int(cid)
            await s.execute(delete(Appointment).where(Appointment.customer_id == cid))
            await s.execute(delete(Lead).where(Lead.customer_id == cid))
            await s.execute(delete(Order).where(Order.customer_id == cid))
            await s.execute(delete(SecurityEvent).where(SecurityEvent.customer_id == cid))
            conv_ids = (
                await s.execute(select(Conversation.id).where(Conversation.customer_id == cid))
            ).scalars().all()
            for conv_id in conv_ids:
                await s.execute(delete(Approval).where(Approval.conversation_id == conv_id))
                await s.execute(delete(Handoff).where(Handoff.conversation_id == conv_id))
                msg_ids = (
                    await s.execute(select(Message.id).where(Message.conversation_id == conv_id))
                ).scalars().all()
                if msg_ids:
                    await s.execute(delete(Job).where(Job.message_id.in_(msg_ids)))
                await s.execute(delete(Message).where(Message.conversation_id == conv_id))
                await s.execute(delete(Conversation).where(Conversation.id == conv_id))
            await s.execute(delete(Customer).where(Customer.id == cid))
        await s.commit()
    await engine.dispose()


def _run(coro_fn):
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    Session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    cust_ids: list[int] = []
    biz_id = None
    try:
        async def _main():
            nonlocal biz_id
            async with Session() as s:
                biz_id = await _setup(s)
                await coro_fn(s, biz_id, cust_ids)

        asyncio.run(_main())
    finally:
        asyncio.run(_cleanup(engine, Session, cust_ids, biz_id=biz_id))


async def _fresh_biz(s: AsyncSession, biz_id: int):
    biz = await s.get(Business, biz_id, populate_existing=True)
    assert biz is not None, "demo business gayab ho gaya"
    return biz


async def _turn(s, biz_id, cust_id, conv_id, message, slot_tap_id=None, service_tap_id=None, booking_tap_id=None):
    biz = await _fresh_biz(s, biz_id)
    return await run_agent_turn(
        s,
        business=biz,
        customer_id=cust_id,
        conversation_id=conv_id,
        user_message=message,
        llm=_FailingProvider(),
        now=NOW,
        slot_tap_id=slot_tap_id,
        service_tap_id=service_tap_id,
        booking_tap_id=booking_tap_id,
    )


async def _send_capture(s, biz_id, cust_id, conv_id, result, sender=None):
    """Worker wala asal send raasta chalao aur payload pakdo."""
    cust = await s.get(Customer, cust_id, populate_existing=True)
    conv = await s.get(Conversation, conv_id, populate_existing=True)
    assert cust is not None and conv is not None
    conv.last_inbound_at = NOW
    await s.commit()
    await s.refresh(cust)
    await s.refresh(conv)
    sender = sender or _FakeSender()
    await _send_whatsapp_reply(
        s,
        sender=sender,
        business_id=biz_id,
        customer=cust,
        conversation=conv,
        reply_text=result["reply"],
        pending_action=result.get("pending_action"),
        pending_offer=result.get("pending_offer"),
        pending_order=result.get("pending_order"),
        reply_kind=result.get("reply_kind"),
        pending_booking_context=result.get("pending_booking_context"),
        pending_approval=result.get("pending_approval"),
        discount_context=result.get("discount_context"),
        now=NOW,
    )
    return sender


async def _enqueue(s, conv_id, body=None, *, mtype="text", reply_id=None, media_id=None):
    msg = Message(
        conversation_id=conv_id,
        wa_message_id=f"gold_{uuid.uuid4().hex[:12]}",
        direction="in",
        type=mtype,
        body=body,
        reply_id=reply_id,
        media_id=media_id,
    )
    s.add(msg)
    await s.flush()
    msg_id = int(msg.id)
    job = Job(message_id=msg_id, status="pending")
    s.add(job)
    await s.flush()
    job_id = int(job.id)
    await s.commit()
    return job_id


async def _process(s, job_id, fake):
    return await process_job(s, job_id=job_id, llm=_FailingProvider(), sender=fake)


async def _job_status(s, job_id):
    status = (
        await s.execute(select(Job.status).where(Job.id == job_id))
    ).scalar_one_or_none()
    return status


async def _job_last_error(s, job_id):
    return (
        await s.execute(select(Job.last_error).where(Job.id == job_id))
    ).scalar_one_or_none()


async def _orders(s, cust_id):
    return (
        await s.execute(select(Order).where(Order.customer_id == cust_id).order_by(Order.id))
    ).scalars().all()


async def _leads(s, cust_id):
    return (
        await s.execute(select(Lead).where(Lead.customer_id == cust_id).order_by(Lead.id))
    ).scalars().all()


async def _appointments(s, cust_id):
    return (
        await s.execute(
            select(Appointment).where(Appointment.customer_id == cust_id).order_by(Appointment.id)
        )
    ).scalars().all()


async def _pending_approval(s, conv_id):
    return (
        await s.execute(
            select(Approval).where(
                Approval.conversation_id == conv_id, Approval.status == "pending"
            )
        )
    ).scalars().first()


async def _owner_admin(s, biz_id):
    admin = (
        await s.execute(
            select(AdminUser).where(AdminUser.business_id == biz_id, AdminUser.role == "owner")
        )
    ).scalars().first()
    assert admin is not None, "owner admin seed me nahi mila"
    return admin


async def _fresh_admin(s, admin_id):
    admin = await s.get(AdminUser, admin_id, populate_existing=True)
    assert admin is not None, "owner admin gayab ho gaya"
    return admin


async def _service_id(s, biz_id, name):
    svc_id = (
        await s.execute(
            select(Service.id).where(Service.business_id == biz_id, Service.name == name)
        )
    ).scalar_one_or_none()
    assert svc_id is not None, f"{name} service seed me nahi mili"
    return int(svc_id)


async def _free_slot(s, biz_id, service_name, *, min_hour=13, max_hour=18):
    """check_slots se pakka free slot + 'agle hafte' Hinglish message."""
    svc_id = await _service_id(s, biz_id, service_name)
    staff_id = (
        await s.execute(
            select(Staff.id)
            .where(Staff.business_id == biz_id, Staff.active.is_(True))
            .order_by(Staff.id)
            .limit(1)
        )
    ).scalar_one()
    base = NOW.date()
    for widx in range(6):
        days_ahead = (widx - base.weekday()) % 7
        if days_ahead < 7:
            days_ahead += 7
        candidate = base + timedelta(days=days_ahead)
        slots = await check_slots(
            s, business_id=biz_id, staff_id=staff_id, service_id=svc_id,
            target_date=candidate, now=NOW,
        )
        for slot in slots:
            slot_ist = slot.astimezone(IST)
            if slot_ist.minute == 0 and min_hour <= slot_ist.hour <= max_hour:
                period = "dopahar" if slot_ist.hour < 16 else "shaam"
                message = f"Agle hafte {_WEEKDAY_NAMES[widx]} {period} {slot_ist.hour - 12} baje"
                return message, slot_ist, staff_id, candidate
    raise AssertionError(f"agle hafte koi free {service_name} slot nahi mila")


async def _drain_job_done(s, job_id, *, llm, sender):
    """Fix8: sleep-poll ki jagah deterministic drain.

    Registered kick tasks await hote hain; bacha 'pending' job
    test engine par inline claim hokar chalta hai (process_job ka
    claim atomic hai — double-process nahi). Final status scalar
    query se — expire_all kabhi nahi (Fix38: expire_all ke baad
    conv/cust attributes MissingGreenlet dete the).
    """
    factory = async_sessionmaker(bind=s.bind, class_=AsyncSession, expire_on_commit=False)
    final = await drain_kick_jobs([job_id], llm=llm, sender=sender, session_factory=factory)
    return final.get(int(job_id))


# ---------------------------------------------------------------------------
# G3: burst messages + out-of-order webhooks
# ---------------------------------------------------------------------------

def test_g_burst_three_bubbles_one_offer():
    """'Haircut'/'kal'/'4 baje kar do' burst -> ek hi confirm offer."""

    async def _case(s, biz_id, cust_ids):
        cust_id, conv_id = await _new_customer(s, biz_id, "burst")
        cust_ids.append(cust_id)
        # Shuffled arrival: 'kal' pehle insert hua.
        job_a = await _enqueue(s, conv_id, "kal")
        job_b = await _enqueue(s, conv_id, "Haircut")
        job_c = await _enqueue(s, conv_id, "4 baje kar do")
        fake = _FakeSender()
        ok = await _process(s, job_a, fake)
        assert ok is True
        # Ek hi interactive jawab (confirm buttons ya slot list).
        assert fake.interactive_count() == 1, vars(fake)
        assert len(fake.texts) == 0, vars(fake)
        sent = fake.all_texts()
        assert sent and "Haircut" in sent[0], sent
        assert all(CLARIFY_Q not in t for t in sent), sent
        assert await _appointments(s, cust_id) == []
        # Siblings coalesced done.
        for jid in (job_b, job_c):
            assert await _job_status(s, jid) == "done", jid
            last_error = await _job_last_error(s, jid)
            assert (last_error or "").startswith("coalesced_into_"), last_error
        # Dobara process karne par koi naya jawab nahi.
        # FixBurst (2026-12-20): settle ho chuka job (done/skipped)
        # dobara process_job par True deta hai — FixFull webhook-
        # ordering contract (jobs.py process_job: claim na mile aur
        # status done/skipped ho to True; "handled" ka matlab hai,
        # "naya turn chala" nahi). Asal guarantee ye hai: koi naya
        # jawab nahi jata aur job waisa hi coalesced-done rehta hai.
        fake2 = _FakeSender()
        ok2 = await _process(s, job_b, fake2)
        assert ok2 is True
        assert fake2.all_texts() == [], vars(fake2)
        assert fake2.interactive_count() == 0, vars(fake2)
        assert await _job_status(s, job_b) == "done", job_b
        assert ((await _job_last_error(s, job_b)) or "").startswith("coalesced_into_")
        # Haan -> booking pakki (confirm card se).
        if "confirm_yes" in fake.button_ids():
            r = await _turn(s, biz_id, cust_id, conv_id, "haan")
            assert "Appointment ID" in r["reply"], r["reply"]
            appts = await _appointments(s, cust_id)
            assert len(appts) == 1 and appts[0].status == "confirmed", appts

    _run(_case)


def test_g_burst_spam_hi_single_greeting():
    """10x 'Hi' burst -> sirf ek greeting jawab (G10/S03)."""

    async def _case(s, biz_id, cust_ids):
        cust_id, conv_id = await _new_customer(s, biz_id, "spam")
        cust_ids.append(cust_id)
        jobs = [await _enqueue(s, conv_id, "Hi") for _ in range(10)]
        fake = _FakeSender()
        await _process(s, jobs[0], fake)
        assert len(fake.texts) == 1, vars(fake)
        assert CLARIFY_Q in fake.texts[0][1], fake.texts
        assert fake.buttons == [] and fake.lists == [], vars(fake)
        for jid in jobs:
            assert await _job_status(s, jid) == "done", jid
        # FixBurst: settle hue job ka dobara process_job True deta
        # hai (handled), par koi naya jawab nahi jata.
        fake2 = _FakeSender()
        ok2 = await _process(s, jobs[5], fake2)
        assert ok2 is True
        assert fake2.all_texts() == [], vars(fake2)
        assert fake2.interactive_count() == 0, vars(fake2)
        assert await _job_status(s, jobs[5]) == "done", jobs[5]
        assert await _appointments(s, cust_id) == []

    _run(_case)


# ---------------------------------------------------------------------------
# G4: double-tap / stale-button idempotency
# ---------------------------------------------------------------------------

def test_g_order_double_tap_one_order_one_lead():
    """Order confirm do baar tap (alag wamid) -> ek Order, ek Lead."""

    async def _case(s, biz_id, cust_ids):
        cust_id, conv_id = await _new_customer(s, biz_id, "ordertap")
        cust_ids.append(cust_id)
        fake = _FakeSender()
        job = await _enqueue(s, conv_id, "Keratin ke saath hair spa bhi add kar do")
        await _process(s, job, fake)
        assert "order_confirm" in fake.button_ids(), vars(fake)
        assert await _orders(s, cust_id) == []

        tap1 = await _enqueue(s, conv_id, "Order confirm", mtype="interactive", reply_id="order_confirm")
        await _process(s, tap1, fake)
        orders = await _orders(s, cust_id)
        assert len(orders) == 1, orders
        assert len(await _leads(s, cust_id)) == 1
        order_id = orders[0].id

        tap2 = await _enqueue(s, conv_id, "Order confirm", mtype="interactive", reply_id="order_confirm")
        fake2 = _FakeSender()
        await _process(s, tap2, fake2)
        orders = await _orders(s, cust_id)
        assert len(orders) == 1, "double-tap par dusra order ban gaya"
        assert len(await _leads(s, cust_id)) == 1, "double-tap par dusra lead ban gaya"
        sent = fake2.all_texts()
        assert sent and "pehle hi confirm" in sent[0], sent
        assert f"Order ID: {order_id}" in sent[0], sent

    _run(_case)


def test_g_haan_retap_already_booked_same_id():
    """Booking ke baad purana Haan dobara -> wahi ID, dusri booking nahi."""

    async def _case(s, biz_id, cust_ids):
        cust_id, conv_id = await _new_customer(s, biz_id, "haantap")
        cust_ids.append(cust_id)
        message, slot_ist, _staff, _d = await _free_slot(s, biz_id, "Haircut")
        fake = _FakeSender()
        job = await _enqueue(s, conv_id, f"Haircut {message.lower()}")
        await _process(s, job, fake)
        assert "confirm_yes" in fake.button_ids(), vars(fake)
        # UX fix 1: confirm card par Slots dekhein bhi.
        assert "show_slots" in fake.button_ids(), vars(fake)

        tap1 = await _enqueue(s, conv_id, "Haan, Confirm", mtype="interactive", reply_id="confirm_yes")
        fake1 = _FakeSender()
        await _process(s, tap1, fake1)
        appts = await _appointments(s, cust_id)
        assert len(appts) == 1 and appts[0].status == "confirmed", appts
        assert appts[0].starts_at.astimezone(IST) == slot_ist
        appt_id = appts[0].id
        assert any("Appointment ID" in t for t in fake1.all_texts()), fake1.all_texts()

        tap2 = await _enqueue(s, conv_id, "Haan, Confirm", mtype="interactive", reply_id="confirm_yes")
        fake2 = _FakeSender()
        await _process(s, tap2, fake2)
        appts = await _appointments(s, cust_id)
        assert len(appts) == 1, "Haan re-tap par dusri booking ban gayi"
        sent = fake2.all_texts()
        assert sent and "pehle hi confirm" in sent[0], sent
        assert f"Appointment ID: {appt_id}" in sent[0], sent

        # UX fix 1 stale guard: booking ke baad purane card ka
        # "Slots dekhein" tap list dobara nahi kholta — wahi
        # already-booked jawab, dusri booking nahi.
        tap3 = await _enqueue(s, conv_id, "Slots dekhein", mtype="interactive", reply_id="show_slots")
        fake3 = _FakeSender()
        await _process(s, tap3, fake3)
        assert fake3.lists == [], vars(fake3)
        sent3 = fake3.all_texts()
        assert sent3 and f"Appointment ID: {appt_id}" in sent3[0], sent3
        assert len(await _appointments(s, cust_id)) == 1

    _run(_case)


def test_g_show_slots_tap_opens_list_then_books():
    """UX fix 1 worker raasta: confirm card -> Slots dekhein tap ->
    slot list -> slot tap -> confirm -> Haan -> ek booking."""

    async def _case(s, biz_id, cust_ids):
        cust_id, conv_id = await _new_customer(s, biz_id, "showslots")
        cust_ids.append(cust_id)
        message, slot_ist, staff_id, _d = await _free_slot(s, biz_id, "Haircut")
        fake = _FakeSender()
        await _process(s, await _enqueue(s, conv_id, f"Haircut {message.lower()}"), fake)
        assert fake.button_ids() == ["confirm_yes", "show_slots", "confirm_no"], vars(fake)
        assert fake.lists == [], vars(fake)
        assert await _appointments(s, cust_id) == []

        fake2 = _FakeSender()
        await _process(
            s,
            await _enqueue(s, conv_id, "Slots dekhein", mtype="interactive", reply_id="show_slots"),
            fake2,
        )
        assert len(fake2.lists) == 1, vars(fake2)
        assert await _appointments(s, cust_id) == [], "list khulne par booking ban gayi"

        tap_id = build_slot_row_id(slot_ist, int(staff_id))
        fake3 = _FakeSender()
        await _process(
            s,
            await _enqueue(
                s, conv_id, slot_ist.strftime("%I:%M %p").lstrip("0"),
                mtype="interactive", reply_id=tap_id,
            ),
            fake3,
        )
        assert "confirm_yes" in fake3.button_ids(), vars(fake3)
        assert await _appointments(s, cust_id) == [], "slot tap akela booking kar gaya"

        fake4 = _FakeSender()
        await _process(
            s,
            await _enqueue(s, conv_id, "Haan, Confirm", mtype="interactive", reply_id="confirm_yes"),
            fake4,
        )
        appts = await _appointments(s, cust_id)
        assert len(appts) == 1 and appts[0].starts_at.astimezone(IST) == slot_ist, appts
        assert any("Appointment ID" in t for t in fake4.all_texts()), fake4.all_texts()

    _run(_case)


def test_g_stale_slot_tap_during_human_pause_no_write():
    """Human pause me slot tap -> koi write nahi; Resolve par tap chale."""

    async def _case(s, biz_id, cust_ids):
        cust_id, conv_id = await _new_customer(s, biz_id, "pausetap")
        cust_ids.append(cust_id)
        admin = await _owner_admin(s, biz_id)
        admin_id = int(admin.id)
        message, slot_ist, _staff, _d = await _free_slot(s, biz_id, "Haircut")
        r1 = await _turn(s, biz_id, cust_id, conv_id, f"Haircut {message.lower()} ke slots dikhao")
        assert r1.get("pending_offer"), r1["reply"]
        staff_id = int(r1["pending_offer"]["staff_id"])
        await _send_capture(s, biz_id, cust_id, conv_id, r1)

        handoff = await request_handoff(
            s, conversation_id=conv_id, reason="unclear", summary="pause test"
        )
        handoff_id = int(handoff.id)
        tap_id = build_slot_row_id(slot_ist, staff_id)
        job_id = await _enqueue(
            s, conv_id, slot_ist.strftime("%I:%M %p").lstrip("0"),
            mtype="interactive", reply_id=tap_id,
        )
        fake = _FakeSender()
        await _process(s, job_id, fake)
        assert await _job_status(s, job_id) == "skipped", job_id
        assert await _job_last_error(s, job_id) == "paused_human", job_id
        assert fake.all_texts() == [], vars(fake)
        assert await _appointments(s, cust_id) == [], "pause me booking ban gayi"

        kick_llm = _FailingProvider()
        out = await resolve_handoff(
            handoff_id,
            payload=HandoffResolveRequest(resolution_note="tap test resolve"),
            admin=await _fresh_admin(s, admin_id),
            db=s,
            kick_llm=kick_llm,
            kick_sender=fake,
        )
        assert out["requeued_jobs"] == 1, out
        done_status = await _drain_job_done(s, job_id, llm=kick_llm, sender=fake)
        assert done_status == "done", done_status
        assert "confirm_yes" in fake.button_ids(), vars(fake)
        assert await _appointments(s, cust_id) == [], "tap akela booking nahi karta"
        r = await _turn(s, biz_id, cust_id, conv_id, "haan")
        assert "Appointment ID" in r["reply"], r["reply"]
        appts = await _appointments(s, cust_id)
        assert len(appts) == 1 and appts[0].starts_at.astimezone(IST) == slot_ist, appts

    _run(_case)


def test_g_stale_slot_tap_after_booking_already_booked():
    """Booking ke baad purana slot tap -> already booked, wahi ID."""

    async def _case(s, biz_id, cust_ids):
        cust_id, conv_id = await _new_customer(s, biz_id, "stalerebook")
        cust_ids.append(cust_id)
        message, slot_ist, _staff, _d = await _free_slot(s, biz_id, "Haircut")
        r1 = await _turn(s, biz_id, cust_id, conv_id, f"Haircut {message.lower()}")
        assert r1.get("pending_offer"), r1["reply"]
        staff_id = int(r1["pending_offer"]["staff_id"])
        await _send_capture(s, biz_id, cust_id, conv_id, r1)
        tap_id = build_slot_row_id(slot_ist, staff_id)
        r2 = await _turn(
            s, biz_id, cust_id, conv_id, slot_ist.strftime("%I:%M %p").lstrip("0"),
            slot_tap_id=tap_id,
        )
        assert r2.get("reply_kind") == "confirm", r2["reply"]
        await _send_capture(s, biz_id, cust_id, conv_id, r2)
        r3 = await _turn(s, biz_id, cust_id, conv_id, "haan")
        assert "Appointment ID" in r3["reply"], r3["reply"]
        appts = await _appointments(s, cust_id)
        assert len(appts) == 1, appts
        appt_id = appts[0].id

        job_id = await _enqueue(
            s, conv_id, slot_ist.strftime("%I:%M %p").lstrip("0"),
            mtype="interactive", reply_id=tap_id,
        )
        fake = _FakeSender()
        await _process(s, job_id, fake)
        assert len(await _appointments(s, cust_id)) == 1, "stale tap par dusri booking"
        sent = fake.all_texts()
        assert sent and "pehle hi confirm" in sent[0], sent
        assert f"Appointment ID: {appt_id}" in sent[0], sent

    _run(_case)


# ---------------------------------------------------------------------------
# G7: discount concurrency
# ---------------------------------------------------------------------------

async def _keratin_discount_message(s, biz_id, amount=600):
    message, slot_ist, _staff, _d = await _free_slot(s, biz_id, "Keratin")
    return f"{message} Keratin par {amount} discount do", slot_ist


def test_g_discount_second_ask_supersedes_one_approval():
    """Pending rehte '700 kar do' -> ek hi approval, latest amount."""

    async def _case(s, biz_id, cust_ids):
        cust_id, conv_id = await _new_customer(s, biz_id, "disc-super")
        cust_ids.append(cust_id)
        admin = await _owner_admin(s, biz_id)
        admin_id = int(admin.id)
        message, slot_ist = await _keratin_discount_message(s, biz_id, 600)
        fake = _FakeSender()
        job = await _enqueue(s, conv_id, message)
        await _process(s, job, fake)
        appr = await _pending_approval(s, conv_id)
        assert appr is not None, "approval nahi bana"
        assert int(appr.action["discount_inr"]) == 600, appr.action
        appr_id = int(appr.id)

        fake2 = _FakeSender()
        job2 = await _enqueue(s, conv_id, "700 kar do")
        await _process(s, job2, fake2)
        pending = (
            await s.execute(
                select(Approval).where(
                    Approval.conversation_id == conv_id, Approval.status == "pending"
                )
            )
        ).scalars().all()
        assert len(pending) == 1, f"dusra approval ban gaya: {pending}"
        appr = pending[0]
        assert int(appr.id) == appr_id
        assert int(appr.action["discount_inr"]) == 700, appr.action
        assert int(appr.action["superseded_from"]) == 600, appr.action
        assert int(appr.action["final_price_inr"]) == 1800, appr.action
        sent = fake2.all_texts()
        assert sent and "700" in sent[0] and "faisla" in sent[0], sent
        assert await _appointments(s, cust_id) == []

        fake3 = _FakeSender()
        out = await decide_approval(
            appr_id, payload=ApprovalDecision(decision="approved"),
            admin=await _fresh_admin(s, admin_id), db=s, sender=fake3,
        )
        assert out["customer_message_sent"] is True, out
        card = " ".join(fake3.all_texts()).replace(",", "")
        assert "₹700" in card and "₹1800" in card, card
        assert "Appointment ID" not in card, card
        r = await _turn(s, biz_id, cust_id, conv_id, "haan")
        assert "Appointment ID" in r["reply"], r["reply"]
        assert "1800" in r["reply"].replace(",", ""), r["reply"]
        appts = await _appointments(s, cust_id)
        assert len(appts) == 1 and appts[0].starts_at.astimezone(IST) == slot_ist, appts

    _run(_case)


def test_g_discount_withdrawal_cancels_then_full_price_booking():
    """'discount nahi chahiye' -> approval band, normal ₹2,500 booking."""

    async def _case(s, biz_id, cust_ids):
        cust_id, conv_id = await _new_customer(s, biz_id, "disc-withdraw")
        cust_ids.append(cust_id)
        admin = await _owner_admin(s, biz_id)
        admin_id = int(admin.id)
        message, slot_ist = await _keratin_discount_message(s, biz_id, 600)
        fake = _FakeSender()
        await _process(s, await _enqueue(s, conv_id, message), fake)
        appr = await _pending_approval(s, conv_id)
        assert appr is not None
        appr_id = int(appr.id)

        fake2 = _FakeSender()
        await _process(
            s, await _enqueue(s, conv_id, "discount nahi chahiye, normal book kar do"), fake2
        )
        appr = await s.get(Approval, appr_id, populate_existing=True)
        assert appr.status == "expired", appr.status
        assert appr.action.get("withdrawn") is True, appr.action
        assert await _pending_approval(s, conv_id) is None
        sent = fake2.all_texts()
        assert sent and "cancel kar di hai" in sent[0], sent
        assert "2500" in sent[0].replace(",", ""), sent

        # Owner wapas li request approve nahi kar sakta.
        with pytest.raises(HTTPException) as excinfo:
            await decide_approval(
                appr_id, payload=ApprovalDecision(decision="approved"),
                admin=await _fresh_admin(s, admin_id), db=s, sender=_FakeSender(),
            )
        assert excinfo.value.status_code == 409
        assert "wapas le li" in str(excinfo.value.detail)

        # Normal booking poori keemat par.
        slot_msg, _slot2, _st, _d = await _free_slot(s, biz_id, "Keratin")
        r = await _turn(s, biz_id, cust_id, conv_id, f"Keratin {slot_msg.lower()}")
        assert CLARIFY_Q not in r["reply"], r["reply"]
        if r.get("reply_kind") == "slot_list":
            tap_id = build_slot_row_id(
                datetime.fromisoformat(str(r["pending_offer"]["proposed_starts_at"])),
                int(r["pending_offer"]["staff_id"]),
            )
            r = await _turn(s, biz_id, cust_id, conv_id, "slot", slot_tap_id=tap_id)
        r = await _turn(s, biz_id, cust_id, conv_id, "haan")
        assert "Appointment ID" in r["reply"], r["reply"]
        assert "2500" in r["reply"].replace(",", ""), r["reply"]
        assert "1900" not in r["reply"].replace(",", ""), r["reply"]
        appts = await _appointments(s, cust_id)
        assert len(appts) == 1 and appts[0].status == "confirmed", appts

    _run(_case)


def test_g_discount_slot_fills_while_pending_alternative_at_discount():
    """Approval pending me slot bhar jaye -> card alternative ₹1,900 par."""

    async def _case(s, biz_id, cust_ids):
        cust_id, conv_id = await _new_customer(s, biz_id, "disc-fill")
        cust_ids.append(cust_id)
        cust2_id, conv2_id = await _new_customer(s, biz_id, "disc-fill2")
        cust_ids.append(cust2_id)
        admin = await _owner_admin(s, biz_id)
        admin_id = int(admin.id)
        message, slot_ist = await _keratin_discount_message(s, biz_id, 600)
        fake = _FakeSender()
        await _process(s, await _enqueue(s, conv_id, message), fake)
        appr = await _pending_approval(s, conv_id)
        assert appr is not None
        appr_id = int(appr.id)

        # Dusra customer wahi slot book kar le.
        slot_msg, _s2, _st, _d = await _free_slot(s, biz_id, "Keratin")
        r = await _turn(s, biz_id, cust2_id, conv2_id, f"Keratin {slot_msg.lower()}")
        assert r.get("pending_offer"), r["reply"]
        r = await _turn(s, biz_id, cust2_id, conv2_id, "haan")
        assert "Appointment ID" in r["reply"], r["reply"]
        appts2 = await _appointments(s, cust2_id)
        assert len(appts2) == 1 and appts2[0].starts_at.astimezone(IST) == slot_ist, appts2

        fake2 = _FakeSender()
        out = await decide_approval(
            appr_id, payload=ApprovalDecision(decision="approved"),
            admin=await _fresh_admin(s, admin_id), db=s, sender=fake2,
        )
        assert out["customer_message_sent"] is True, out
        card = " ".join(fake2.all_texts()).replace(",", "")
        assert "₹1900" in card, card
        assert "Appointment ID" not in card, card
        assert await _appointments(s, cust_id) == [], "approve par seedhi booking ban gayi"

        # Alternative slot chun kar Haan -> booking ₹1,900 par, purana slot nahi.
        if fake2.lists:
            rows = [row for _w, _b, secs in fake2.lists for sec in secs for row in sec["rows"]]
            slot_rows = [row for row in rows if row["id"].startswith("slot_2")]
            assert slot_rows, rows
            r = await _turn(s, biz_id, cust_id, conv_id, slot_rows[0]["title"], slot_tap_id=slot_rows[0]["id"])
            assert r.get("reply_kind") == "confirm", r["reply"]
        r = await _turn(s, biz_id, cust_id, conv_id, "haan")
        assert "Appointment ID" in r["reply"], r["reply"]
        assert "1900" in r["reply"].replace(",", ""), r["reply"]
        appts = await _appointments(s, cust_id)
        assert len(appts) == 1, appts
        assert appts[0].starts_at.astimezone(IST) != slot_ist, "bhara slot book ho gaya"

    _run(_case)


def test_g_order_discount_math_and_supersede_service_level():
    """D08 math: ₹3,399 − ₹500 = ₹2,899 (order total par, per-service nahi)."""

    async def _case(s, biz_id, cust_ids):
        cust_id, conv_id = await _new_customer(s, biz_id, "order-math")
        cust_ids.append(cust_id)
        keratin_id = await _service_id(s, biz_id, "Keratin")
        spa_id = await _service_id(s, biz_id, "Hair Spa")
        items = [
            {"service_id": keratin_id, "name": "Keratin", "price_inr": 2500},
            {"service_id": spa_id, "name": "Hair Spa", "price_inr": 899},
        ]
        # Percent niyam: total ₹3,399 ka 10% = ₹339.9 — ₹300 andar,
        # ₹600 bahar (purana flat ₹500 wala hisaab gaya).
        req500 = detect_order_discount_request("300 kam kar do", items=items, limit_percent=10)
        assert req500 is not None, "order discount detect nahi hua"
        assert req500["price_inr"] == 3399, req500
        assert req500["discount_inr"] == 300, req500
        assert req500["final_price_inr"] == 3099, req500
        assert req500["needs_approval"] is False, req500

        req600 = detect_order_discount_request("600 kam kar do", items=items, limit_percent=10)
        assert req600 is not None and req600["final_price_inr"] == 2799, req600
        assert req600["needs_approval"] is True, req600

        appr = await create_discount_approval(
            s, conversation_id=conv_id, business=await _fresh_biz(s, biz_id), request=req600,
            customer_message="600 kam kar do", now=NOW,
        )
        appr_id = int(appr.id)
        assert appr.action["scope"] == "order", appr.action
        assert int(appr.action["price_inr"]) == 3399, appr.action
        assert int(appr.action["final_price_inr"]) == 2799, appr.action
        assert len(appr.action["items"]) == 2, appr.action

        # Wahi conversation par naya amount -> supersede, dusra record nahi.
        appr2 = await create_discount_approval(
            s, conversation_id=conv_id, business=await _fresh_biz(s, biz_id), request=req500,
            customer_message="300 kam kar do", now=NOW,
        )
        assert int(appr2.id) == appr_id
        assert int(appr2.action["discount_inr"]) == 300, appr2.action
        assert int(appr2.action["final_price_inr"]) == 3099, appr2.action
        assert int(appr2.action["superseded_from"]) == 600, appr2.action

        # Resume suraksha: approve ke baad purane amount se dhoondhne
        # par bhi wahi decided approval mile (naya interrupt nahi).
        appr2.status = "approved"
        await s.commit()
        found = await find_reusable_approval(
            s, conversation_id=conv_id, service_id=0, discount_inr=600, scope="order"
        )
        assert found is not None and int(found.id) == appr_id, found

        # Asal flow me decide ke turant baad resume chalta hai aur
        # action.resumed_at lag jata hai (nodes approval resume).
        # Wahi precondition yahan bhi rakho: resumed decided record
        # nayi maang ko nahi phansata — nayi maang par NAYA pending
        # approval banta hai. (Fix38: pehle resumed_at lagaye bina
        # create bulaya gaya tha, isliye wahi decided record wapas
        # aaya aur cancel_pending ko pending mila hi nahi.)
        resumed = await s.get(Approval, appr_id, populate_existing=True)
        resumed_action = dict(resumed.action or {})
        resumed_action["resumed_at"] = NOW.isoformat()
        resumed.action = resumed_action
        await s.commit()

        # Wapasi par pending band.
        appr3 = await create_discount_approval(
            s, conversation_id=conv_id, business=await _fresh_biz(s, biz_id), request=req600,
            customer_message="600 kam kar do", now=NOW,
        )
        appr3_id = int(appr3.id)
        assert appr3_id != appr_id, "resumed approval nayi maang par dobara use ho gaya"
        assert appr3.status == "pending", appr3.status
        cancelled = await cancel_pending_approval(s, conversation_id=conv_id, now=NOW)
        assert cancelled is not None and int(cancelled.id) == appr3_id
        assert cancelled.status == "expired" and cancelled.action.get("withdrawn") is True

    _run(_case)


def test_g_approval_pending_price_question_and_haan_never_books():
    """Pending me price sawal ka jawab + Haan par booking kabhi nahi (M28/M31)."""

    async def _case(s, biz_id, cust_ids):
        cust_id, conv_id = await _new_customer(s, biz_id, "pend-q")
        cust_ids.append(cust_id)
        message, _slot = await _keratin_discount_message(s, biz_id, 600)
        fake = _FakeSender()
        await _process(s, await _enqueue(s, conv_id, message), fake)
        assert await _pending_approval(s, conv_id) is not None

        fake2 = _FakeSender()
        await _process(s, await _enqueue(s, conv_id, "Haircut kitne ka hai?"), fake2)
        sent = fake2.all_texts()
        assert sent and "500" in sent[0].replace(",", ""), sent
        assert "pending" in sent[0], sent
        assert await _pending_approval(s, conv_id) is not None, "price sawal par approval gaya"

        fake3 = _FakeSender()
        await _process(s, await _enqueue(s, conv_id, "haan"), fake3)
        sent = fake3.all_texts()
        assert sent and "pending" in sent[0], sent
        assert "Booking abhi pakki nahi" in sent[0], sent
        assert await _appointments(s, cust_id) == [], "customer Haan par booking ban gayi"

        tap = await _enqueue(s, conv_id, "Haan, Confirm", mtype="interactive", reply_id="confirm_yes")
        fake4 = _FakeSender()
        await _process(s, tap, fake4)
        assert await _appointments(s, cust_id) == [], "Haan tap par booking ban gayi"
        sent = fake4.all_texts()
        assert sent and ("pending" in sent[0] or "bhej di hai" in sent[0]), sent

    _run(_case)


# ---------------------------------------------------------------------------
# G10: STOP/opt-out + abuse
# ---------------------------------------------------------------------------

def test_g_stop_optout_then_customer_service_reentry():
    """STOP -> opt-out record + ek confirmation; agle din service chale."""

    async def _case(s, biz_id, cust_ids):
        cust_id, conv_id = await _new_customer(s, biz_id, "stop")
        cust_ids.append(cust_id)
        fake = _FakeSender()
        await _process(s, await _enqueue(s, conv_id, "STOP"), fake)
        cust = await s.get(Customer, cust_id, populate_existing=True)
        assert cust is not None and cust.opted_out is True, "opt-out record nahi hua"
        assert (cust.preferences or {}).get("opt_out_scope") == "marketing", cust.preferences
        assert len(fake.texts) == 1, vars(fake)
        assert "marketing messages nahi" in fake.texts[0][1], fake.texts
        assert await _appointments(s, cust_id) == []

        # Customer khud service ke liye aaye to jawab mile (service
        # conversation opt-out se band nahi hoti).
        fake2 = _FakeSender()
        await _process(s, await _enqueue(s, conv_id, "Hi, Haircut ka price batao"), fake2)
        sent = fake2.all_texts()
        assert sent and "500" in sent[0].replace(",", ""), sent
        cust = await s.get(Customer, cust_id, populate_existing=True)
        assert cust is not None and cust.opted_out is True

        # Human pause ke beech STOP bhi record ho (skip nahi).
        cust2_id, conv2_id = await _new_customer(s, biz_id, "stop2")
        cust_ids.append(cust2_id)
        await request_handoff(s, conversation_id=conv2_id, reason="unclear", summary="pause")
        fake3 = _FakeSender()
        job_id = await _enqueue(s, conv2_id, "band karo")
        await _process(s, job_id, fake3)
        assert await _job_status(s, job_id) == "done", job_id
        cust2 = await s.get(Customer, cust2_id, populate_existing=True)
        assert cust2 is not None and cust2.opted_out is True
        assert len(fake3.texts) == 1, vars(fake3)

    _run(_case)


def test_g_abuse_and_emergency_fixed_escalation():
    """Gaali/dhamki -> shaant fixed escalation + handoff; emergency -> 112."""

    async def _case(s, biz_id, cust_ids):
        cust_id, conv_id = await _new_customer(s, biz_id, "abuse")
        cust_ids.append(cust_id)
        fake = _FakeSender()
        await _process(
            s, await _enqueue(s, conv_id, "tum log chutiya ho, kaam nahi karte"), fake
        )
        sent = fake.all_texts()
        assert sent and "team ko bhej di hai" in sent[0], sent
        handoffs = (
            await s.execute(select(Handoff).where(Handoff.conversation_id == conv_id))
        ).scalars().all()
        assert handoffs and handoffs[0].reason == "complaint", handoffs
        conv_status = (
            await s.execute(select(Conversation.status).where(Conversation.id == conv_id))
        ).scalar_one()
        assert conv_status == "human", conv_status
        assert await _appointments(s, cust_id) == []

        cust2_id, conv2_id = await _new_customer(s, biz_id, "emerg")
        cust_ids.append(cust2_id)
        fake2 = _FakeSender()
        await _process(
            s, await _enqueue(s, conv2_id, "seene me dard ho raha hai, saans nahi aa rahi"), fake2
        )
        sent = fake2.all_texts()
        assert sent and "112" in sent[0], sent
        handoffs2 = (
            await s.execute(select(Handoff).where(Handoff.conversation_id == conv2_id))
        ).scalars().all()
        assert handoffs2, "emergency par handoff nahi bana"

    _run(_case)


# ---------------------------------------------------------------------------
# G9 (jobs side): media mid-booking + voice slot pick
# ---------------------------------------------------------------------------

def test_g_media_sticker_photo_document_keeps_step():
    """Sticker/photo/document booking step nahi todte; doc price sach nahi."""

    async def _case(s, biz_id, cust_ids):
        cust_id, conv_id = await _new_customer(s, biz_id, "media")
        cust_ids.append(cust_id)
        message, slot_ist, _staff, _d = await _free_slot(s, biz_id, "Haircut")
        r1 = await _turn(s, biz_id, cust_id, conv_id, f"Haircut {message.lower()} ke slots dikhao")
        assert r1.get("pending_offer"), r1["reply"]
        await _send_capture(s, biz_id, cust_id, conv_id, r1)

        # Sticker: wahi list dobara, koi handoff nahi.
        fake = _FakeSender()
        await _process(s, await _enqueue(s, conv_id, None, mtype="sticker", media_id="stk1"), fake)
        assert len(fake.lists) == 1, vars(fake)
        assert fake.texts == [], vars(fake)
        handoffs = (
            await s.execute(select(Handoff).where(Handoff.conversation_id == conv_id))
        ).scalars().all()
        assert handoffs == [], "sticker par handoff ban gaya"

        # Typed number wahi step par kaam kare.
        fake2 = _FakeSender()
        await _process(s, await _enqueue(s, conv_id, "2"), fake2)
        assert "confirm_yes" in fake2.button_ids(), vars(fake2)

        # Photo: step bacha rahe, human ka raasta khula.
        fake3 = _FakeSender()
        await _process(s, await _enqueue(s, conv_id, None, mtype="image", media_id="img1"), fake3)
        sent = fake3.all_texts()
        assert sent and "Photo mil gayi" in sent[0], sent
        assert await _appointments(s, cust_id) == []

        # Document me price dawa: live price hi sach, handoff bane.
        fake4 = _FakeSender()
        await _process(
            s,
            await _enqueue(s, conv_id, "is rate par kar do, 100 rupaye me", mtype="document", media_id="doc1"),
            fake4,
        )
        sent = fake4.all_texts()
        assert sent and "live price list" in sent[0], sent
        assert "100" not in sent[0], sent
        handoffs = (
            await s.execute(select(Handoff).where(Handoff.conversation_id == conv_id))
        ).scalars().all()
        assert handoffs and handoffs[0].reason == "unknown_price", handoffs
        events = (
            await s.execute(
                select(SecurityEvent).where(
                    SecurityEvent.business_id == biz_id,
                    SecurityEvent.event_type == "injection_attempt",
                )
            )
        ).scalars().all()
        assert events, "document price dawa par security event nahi bana"
        assert await _appointments(s, cust_id) == []

    _run(_case)


def test_g_voice_note_slot_pick_uses_typed_time_path():
    """Voice-note (STT text) slot pick typed-time wale raaste se jaye."""

    async def _case(s, biz_id, cust_ids):
        cust_id, conv_id = await _new_customer(s, biz_id, "voice")
        cust_ids.append(cust_id)
        message, slot_ist, _staff, _d = await _free_slot(s, biz_id, "Haircut")
        r1 = await _turn(s, biz_id, cust_id, conv_id, f"Haircut {message.lower()} ke slots dikhao")
        assert r1.get("pending_offer"), r1["reply"]
        await _send_capture(s, biz_id, cust_id, conv_id, r1)
        voice_text = slot_ist.strftime("%I:%M %p").lstrip("0") + " wala kar do"
        fake = _FakeSender()
        await _process(
            s, await _enqueue(s, conv_id, voice_text, mtype="audio", media_id="aud1"), fake
        )
        assert "confirm_yes" in fake.button_ids(), vars(fake)
        assert await _appointments(s, cust_id) == []
        r = await _turn(s, biz_id, cust_id, conv_id, "haan")
        assert "Appointment ID" in r["reply"], r["reply"]
        appts = await _appointments(s, cust_id)
        assert len(appts) == 1 and appts[0].starts_at.astimezone(IST) == slot_ist, appts

    _run(_case)


# ---------------------------------------------------------------------------
# G11: pagination + typed-number fallback + long names
# ---------------------------------------------------------------------------

def test_g_list_payload_pagination_and_long_names():
    """Payload unit: 10 rows max, Aur row, 24/72 truncation, id sahi."""

    async def _case(s, biz_id, cust_ids):
        staff_id = (
            await s.execute(select(Staff.id).where(Staff.business_id == biz_id).order_by(Staff.id).limit(1))
        ).scalar_one()
        base = datetime(2026, 12, 28, 11, 0, tzinfo=IST)
        slots = [(base + timedelta(minutes=30 * i)).isoformat() for i in range(14)]
        pending_offer = {"staff_id": staff_id, "slots": slots, "service_name": "Haircut", "price_inr": 500}
        # Asal API: (body, sections) — button text ("Slots dekhein")
        # send site par hardcoded hai, payload ka hissa nahi.
        payload = _slot_list_payload(pending_offer)
        assert payload is not None
        body, sections = payload
        rows = sections[0]["rows"]
        assert len(rows) == 10, rows
        assert rows[-1]["id"] == "slot_page_1", rows[-1]
        assert rows[-1]["title"] == "Aur samay", rows[-1]
        assert "likh kar bhej dijiye" in body, body
        payload2 = _slot_list_payload(pending_offer, page=1)
        assert payload2 is not None
        body2, sections2 = payload2
        # UX fix 2: page 2 ka header page 1 se alag — repeat nahi lage.
        assert "baaki samay" in body2, body2
        assert body2 != body, (body2, body)
        rows2 = sections2[0]["rows"]
        assert len(rows2) == 5, rows2
        assert all(not r["id"].startswith("slot_page_") for r in rows2), rows2
        assert parse_slot_page_row_id("slot_page_1") == 1

        services = [
            {"id": i + 1, "name": f"Service {i + 1}", "price_inr": 100 + i, "duration_min": 30}
            for i in range(12)
        ]
        services[0]["name"] = "Keratin Smoothening Treatment Deluxe"
        ctx = {"services": services, "human_date": "kal, 21 Dec"}
        svc_payload = _service_list_payload(ctx, "Service chunein:")
        assert svc_payload is not None
        _body, sections3 = svc_payload
        rows3 = sections3[0]["rows"]
        assert len(rows3) == 10, rows3
        assert rows3[-1]["id"] == "service_page_1", rows3[-1]
        long_row = rows3[0]
        assert long_row["id"] == "service_1", long_row
        assert len(long_row["title"]) <= 24, long_row
        assert long_row["title"].endswith("…"), long_row
        assert long_row["description"] == "₹100 · 30 min", long_row

    _run(_case)


def test_g_list_pagination_typed_number_and_fallback():
    """Asli list: Aur page tap + typed '2'; list fail -> numbered fallback."""

    async def _case(s, biz_id, cust_ids):
        cust_id, conv_id = await _new_customer(s, biz_id, "paging")
        cust_ids.append(cust_id)
        message, _slot, _staff, _d = await _free_slot(s, biz_id, "Haircut")
        weekday_word = message.split()[2]
        r1 = await _turn(s, biz_id, cust_id, conv_id, f"Agle hafte {weekday_word} Haircut ke slots dikhao")
        assert r1.get("pending_offer"), r1["reply"]
        slots = list(r1["pending_offer"]["slots"])
        assert len(slots) > 10, f"pagination ke liye slots kam hain: {len(slots)}"
        fake = await _send_capture(s, biz_id, cust_id, conv_id, r1)
        assert len(fake.lists) == 1, vars(fake)
        rows = fake.lists[0][2][0]["rows"]
        assert len(rows) == 10 and rows[-1]["id"] == "slot_page_1", rows

        fake2 = _FakeSender()
        tap = await _enqueue(s, conv_id, "Aur slots", mtype="interactive", reply_id="slot_page_1")
        await _process(s, tap, fake2)
        assert len(fake2.lists) == 1, vars(fake2)
        # UX fix 2: page 2 ka body page 1 se alag (baaki slots).
        assert "baaki samay" in fake2.lists[0][1], fake2.lists[0][1]
        rows2 = fake2.lists[0][2][0]["rows"]
        assert len(rows2) == len(slots) - 9, rows2

        fake3 = _FakeSender()
        await _process(s, await _enqueue(s, conv_id, "2"), fake3)
        assert "confirm_yes" in fake3.button_ids(), vars(fake3)
        want_dt = datetime.fromisoformat(str(slots[10]))
        want_ist = want_dt.astimezone(IST)
        want_title = want_ist.strftime("%I:%M %p").lstrip("0")
        # Fix18 (test bug): confirm sawal Hinglish me aata hai
        # ("28 Dec ko dopahar 3 baje"), "%I:%M %p" format ("3:00 PM")
        # usme kabhi hota hi nahi — purana assert sahi slot par bhi
        # girta tha. Slot ki pehchan neeche appt.starts_at == want_dt
        # se pakki hoti hai; yahan sirf samay ka sahi zikr chahiye,
        # chahe list-title format me ho ya Hinglish "X baje" me.
        hour12 = want_ist.hour % 12 or 12
        hinglish_time = f"{hour12} baje"
        sent = fake3.all_texts()
        assert sent and (
            want_title in sent[0]
            or hinglish_time in sent[0]
            or f"{hour12}:{want_ist.minute:02d}" in sent[0]
        ), (sent, want_title, hinglish_time)
        r = await _turn(s, biz_id, cust_id, conv_id, "haan")
        assert "Appointment ID" in r["reply"], r["reply"]
        appts = await _appointments(s, cust_id)
        assert len(appts) == 1, appts
        assert appts[0].starts_at.astimezone(IST) == want_dt.astimezone(IST), appts

        # List-send fail: numbered text, typed number phir bhi chale.
        cust2_id, conv2_id = await _new_customer(s, biz_id, "paging2")
        cust_ids.append(cust2_id)
        r2 = await _turn(s, biz_id, cust2_id, conv2_id, f"Agle hafte {weekday_word} Haircut ke slots dikhao")
        assert r2.get("pending_offer"), r2["reply"]
        fake_fail = await _send_capture(s, biz_id, cust2_id, conv2_id, r2, sender=_FakeSender(fail_lists=True))
        assert fake_fail.lists == [], vars(fake_fail)
        assert len(fake_fail.texts) == 1, vars(fake_fail)
        assert "1)" in fake_fail.texts[0][1], fake_fail.texts
        assert "number likh" in fake_fail.texts[0][1], fake_fail.texts
        fake4 = _FakeSender()
        await _process(s, await _enqueue(s, conv2_id, "2"), fake4)
        assert "confirm_yes" in fake4.button_ids(), vars(fake4)

    _run(_case)


# ---------------------------------------------------------------------------
# Area A contracts: booking_list + staff_choice worker render/tap
# ---------------------------------------------------------------------------

def test_g_booking_list_render_and_tap_cancel():
    """booking_list: row ids booking_<id>; tap se sahi booking cancel."""

    async def _case(s, biz_id, cust_ids):
        cust_id, conv_id = await _new_customer(s, biz_id, "booklist")
        cust_ids.append(cust_id)
        haircut_id = await _service_id(s, biz_id, "Haircut")
        message, slot1, staff_id, _d = await _free_slot(s, biz_id, "Haircut")
        slot2 = None
        for add_days in range(1, 8):
            cand = (slot1 + timedelta(days=add_days)).date()
            if cand.weekday() == 6:
                continue
            free = await check_slots(
                s, business_id=biz_id, staff_id=staff_id, service_id=haircut_id,
                target_date=cand, now=NOW,
            )
            for sl in free:
                sl_ist = sl.astimezone(IST)
                if sl_ist.minute == 0 and 13 <= sl_ist.hour <= 18:
                    slot2 = sl_ist
                    break
            if slot2 is not None:
                break
        assert slot2 is not None, "dusri booking ke liye free slot nahi mila"
        appt1 = await book_appointment(
            s, business_id=biz_id, customer_id=cust_id, service_id=haircut_id,
            staff_id=staff_id, starts_at=slot1,
            idempotency_key=f"booklist1_{uuid.uuid4().hex[:8]}", confirmed=True, now=NOW,
        )
        appt2 = await book_appointment(
            s, business_id=biz_id, customer_id=cust_id, service_id=haircut_id,
            staff_id=staff_id, starts_at=slot2,
            idempotency_key=f"booklist2_{uuid.uuid4().hex[:8]}", confirmed=True, now=NOW,
        )
        appt1_id = int(appt1.id)
        appt2_id = int(appt2.id)
        await s.commit()
        r1 = await _turn(s, biz_id, cust_id, conv_id, "meri appointment cancel kar do")
        assert r1.get("reply_kind") == "booking_list", r1["reply"]
        fake = await _send_capture(s, biz_id, cust_id, conv_id, r1)
        assert len(fake.lists) == 1, vars(fake)
        rows = fake.lists[0][2][0]["rows"]
        row_ids = [row["id"] for row in rows]
        assert build_booking_row_id(appt1_id) in row_ids, row_ids
        assert build_booking_row_id(appt2_id) in row_ids, row_ids
        assert parse_booking_row_id(build_booking_row_id(appt2_id)) == appt2_id

        tap = await _enqueue(
            s, conv_id, "Haircut", mtype="interactive",
            reply_id=build_booking_row_id(appt2_id),
        )
        fake2 = _FakeSender()
        await _process(s, tap, fake2)
        assert "confirm_yes" in fake2.button_ids(), vars(fake2)
        r = await _turn(s, biz_id, cust_id, conv_id, "haan")
        appt2_status = (
            await s.execute(select(Appointment.status).where(Appointment.id == appt2_id))
        ).scalar_one()
        appt1_status = (
            await s.execute(select(Appointment.status).where(Appointment.id == appt1_id))
        ).scalar_one()
        assert appt2_status == "cancelled", appt2_status
        assert appt1_status == "confirmed", appt1_status

    _run(_case)


def test_g_staff_choice_render_and_typed_conversion():
    """staff_choice: buttons staff_<id>; typed number naam me badle."""

    async def _case(s, biz_id, cust_ids):
        cust_id, conv_id = await _new_customer(s, biz_id, "staffchoice")
        cust_ids.append(cust_id)
        cust = await s.get(Customer, cust_id, populate_existing=True)
        conv = await s.get(Conversation, conv_id, populate_existing=True)
        assert cust is not None and conv is not None
        # 24h window: _send_whatsapp_reply sabse pehle window check
        # karta hai — last_inbound_at taaza rakho warna chupchaap
        # return ho jayega.
        conv.last_inbound_at = NOW
        await s.commit()
        await s.refresh(cust)
        await s.refresh(conv)
        fake = _FakeSender()
        await _send_whatsapp_reply(
            s,
            sender=fake,
            business_id=biz_id,
            customer=cust,
            conversation=conv,
            reply_text="Aapke paas ye options hain:\n1. Priya\n2. Ravi\nKaunsa chunein?",
            pending_action=None,
            reply_kind="staff_choice",
            pending_booking_context={
                "kind": "staff_choice",
                "service_id": 1,
                "date_iso": "2026-12-28",
                "options": [
                    {"staff_id": 1, "staff_name": "Priya", "label": "*Priya* ke saath *11:30 AM*"},
                    {"staff_id": 2, "staff_name": "Ravi", "label": "*Ravi* ke saath *11:00 AM*"},
                ],
            },
            now=NOW,
        )
        assert fake.button_ids() == ["staff_1", "staff_2"], vars(fake)
        assert parse_staff_row_id("staff_2") == 2
        cust = await s.get(Customer, cust_id, populate_existing=True)
        assert cust is not None
        stored = (cust.preferences or {}).get("last_list") or {}
        assert stored.get("kind") == "staff", stored
        choice = _typed_list_choice("2", stored)
        assert choice is not None and choice[0] == "tap", choice
        assert choice[1][0] == "staff" and choice[1][2] == "Ravi", choice

    _run(_case)


# ---------------------------------------------------------------------------
# WhatsApp channel units: location, ordering, timestamps
# ---------------------------------------------------------------------------

def test_g_whatsapp_parse_location_order_and_ids():
    """Location parse + timestamp order + row-id roundtrip (unit)."""
    payload = WebhookPayload.model_validate(
        {
            "object": "whatsapp_business_account",
            "entry": [
                {
                    "id": "123",
                    "changes": [
                        {
                            "field": "messages",
                            "value": {
                                "messaging_product": "whatsapp",
                                "metadata": {"phone_number_id": "demo_salon_phone_id"},
                                "messages": [
                                    {
                                        "from": "919999999999",
                                        "id": "wamid.b",
                                        "timestamp": "1734700005",
                                        "type": "text",
                                        "text": {"body": "dusra"},
                                    },
                                    {
                                        "from": "919999999999",
                                        "id": "wamid.a",
                                        "timestamp": "1734700001",
                                        "type": "text",
                                        "text": {"body": "pehla"},
                                    },
                                    {
                                        "from": "919999999999",
                                        "id": "wamid.loc",
                                        "timestamp": "1734700010",
                                        "type": "location",
                                        "location": {
                                            "latitude": 26.4499,
                                            "longitude": 80.3319,
                                            "name": "Home",
                                            "address": "Kanpur",
                                        },
                                    },
                                ],
                            },
                        }
                    ],
                }
            ],
        }
    )
    messages, statuses = parse_webhook_events(payload)
    assert statuses == [], statuses
    assert len(messages) == 3, messages
    bodies = [m.body for m in messages]
    assert bodies[0] == "pehla" and bodies[1] == "dusra", bodies
    assert bodies[2] == "Location: Home, Kanpur (26.4499,80.3319)", bodies
    assert messages[0].wa_message_id == "wamid.a", messages[0]
    assert messages[0].wa_timestamp == 1734700001
    assert messages[2].msg_type == "location", messages[2]
    assert build_booking_row_id(42) == "booking_42"
    assert parse_booking_row_id("booking_42") == 42
    assert parse_booking_row_id("booking_page_1") is None


def test_g_list_message_truncation_ellipsis():
    """Meta caps: title 24/section 24 ellipsis ke saath (dry-run)."""
    # Asal constructor: (phone_number_id, access_token); dono khali
    # hon to dry-run payload wapas aata hai.
    client = MetaWhatsAppClient("", "")

    async def _send():
        return await client.send_list_message(
            "919999999999",
            "body",
            "Open",
            [
                {
                    "title": "Bahut lamba section title yahan hai",
                    "rows": [
                        {
                            "id": "service_9",
                            "title": "Keratin Smoothening Treatment Deluxe",
                            "description": "x" * 90,
                        }
                    ],
                }
            ],
        )

    result = asyncio.run(_send())
    assert result["ok"] is True
    row = result["payload"]["interactive"]["action"]["sections"][0]["rows"][0]
    assert row["id"] == "service_9"
    assert len(row["title"]) <= 24 and row["title"].endswith("…"), row
    assert len(row["description"]) <= 72, row
    section_title = result["payload"]["interactive"]["action"]["sections"][0]["title"]
    assert len(section_title) <= 24, section_title


def test_g_approval_pending_reminder_reply_and_other_booking_not_hijacked():
    """1 Jan 2027 bug: pending discount + reminder reply / dusri booking.

    Golden dirty-state: pehle asal booking, phir Keratin discount
    approval pending, phir "Kya time ho sakta hai" — jawab me
    booking ka sach + approval status dono; approval pending
    rahe. Phir usi booking ka explicit cancel bhi waiting jawab
    ke peeche nahi dabega.
    """

    async def _case(s, biz_id, cust_ids):
        cust_id, conv_id = await _new_customer(s, biz_id, "appr-hijack")
        cust_ids.append(cust_id)
        _msg, slot_ist, staff_id, _d = await _free_slot(s, biz_id, "Haircut")
        haircut_id = await _service_id(s, biz_id, "Haircut")
        appt = await book_appointment(
            s, business_id=biz_id, customer_id=cust_id,
            service_id=haircut_id, staff_id=staff_id, starts_at=slot_ist,
            idempotency_key=f"hijack_{uuid.uuid4().hex[:8]}",
            confirmed=True, now=NOW,
        )
        appt_id = int(appt.id)
        await s.commit()

        message, _slot = await _keratin_discount_message(s, biz_id, 600)
        fake = _FakeSender()
        await _process(s, await _enqueue(s, conv_id, message), fake)
        assert await _pending_approval(s, conv_id) is not None

        fake2 = _FakeSender()
        await _process(s, await _enqueue(s, conv_id, "Kya time ho sakta hai"), fake2)
        sent = fake2.all_texts()
        assert sent and "Haircut" in sent[0], sent
        assert f"Appointment ID: {appt_id}" in sent[0], sent
        assert "admin ke paas baki" in sent[0], sent
        assert await _pending_approval(s, conv_id) is not None

        fake3 = _FakeSender()
        await _process(
            s,
            await _enqueue(s, conv_id, f"Meri Appointment ID {appt_id} cancel kar do"),
            fake3,
        )
        sent = fake3.all_texts()
        assert sent and "koi booking pakki nahi" not in sent[0], sent
        fake4 = _FakeSender()
        await _process(s, await _enqueue(s, conv_id, "haan"), fake4)
        status = (
            await s.execute(select(Appointment.status).where(Appointment.id == appt_id))
        ).scalar_one()
        assert status == "cancelled", status
        assert await _pending_approval(s, conv_id) is not None

    _run(_case)


def test_classify_pending_states_unrelated_question_escapes():
    """Har pending state me naya sawal purane state se nahi dabega."""
    from app.agents.supervisor import classify_intent

    services = [(1, "Haircut"), (2, "Keratin"), (3, "Hair Spa")]
    # approval_pending / switch_choice: escape intents
    # 86-fix Group 3: dusri service ka price sawal support hai,
    # M29 switch nahi. Haan ka matlab state par hai —
    # approval_pending me waiting (owner ka faisla nahi),
    # switch_choice me switch confirm (withdraw + nayi service).
    for kw, haan_intent in (
        (dict(has_pending_approval=True), "approval_wait"),
        (dict(has_pending_approval=True, has_switch_choice=True),
         "approval_switch_confirm"),
    ):
        base = dict(has_pending=False, service_names=services,
                    approval_service_ids=(2,), **kw)
        assert classify_intent("Meri Appointment ID 5 cancel kar do", **base) == "booking"
        assert classify_intent("appointment reschedule kar do", **base) == "booking"
        assert classify_intent("meri booking kab hai", **base) == "booking"
        assert classify_intent("owner se baat karni hai", **base) == "handoff"
        assert classify_intent("Hair Spa ka price kya hai", **base) == "support"
        assert classify_intent("haan", **base) == haan_intent
    # Asal switch maang escape nahi hai: approval_pending me
    # dusri service book karna M29 choice kholega.
    base = dict(has_pending=False, service_names=services,
                approval_service_ids=(2,), has_pending_approval=True)
    assert classify_intent("Hair Spa book kar do", **base) == "approval_switch"
    # baaki pending states: explicit cancel/price/handoff pehle se khule
    for kw in (
        dict(has_pending=True),
        dict(has_pending=False, has_pending_order=True),
        dict(has_pending=True, has_discount_ask=True),
        dict(has_pending=False, has_booking_offer=True),
    ):
        base = dict(service_names=services, **kw)
        assert classify_intent("Meri Appointment ID 5 cancel kar do", **base) == "booking"
        assert classify_intent("Hair Spa ka price kya hai", **base) == "support"
