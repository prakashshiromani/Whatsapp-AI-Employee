"""Golden conversation regression tests (user rule, 2026-12-20 18:14 IST).

Har sequence EK HI conversation/customer par chalti hai (dirty state,
asal WhatsApp jaisa) — har case ke liye fresh customer NAHI. Wajah:
fresh-state point tests pass ho jate the, lekin asal conversation
purana pending state (pending_order / pending_offer / pending_action)
carry karti hai, isliye phone par naye bug dikhte the (18:11 IST:
"Hi" par greeting sawal ke neeche Order confirm buttons).

Har sequence me teen cheez assert hoti hai: reply content,
payload/button type (reply_kind + worker send raasta), aur DB
write/no-write. Niyam: har fix ke handoff se pehle ye file + poora
suite green hona chahiye.
"""
import asyncio
import re
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from pwdlib import PasswordHash

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.agents.graph import run_agent_turn
from app.api.admin import ApprovalDecision, decide_approval
from app.api.dashboard import TYPE_TEMPLATES
from app.channels.whatsapp import build_slot_row_id
from app.config import get_settings
from app.db.models import (
    AdminUser,
    Appointment,
    Approval,
    Business,
    Conversation,
    Customer,
    Job,
    Lead,
    Message,
    Order,
    OrderItem,
    Service,
    Staff,
)
from app.tools.registry import allowed_tools_for_business
from app.db.seed import seed_demo_salon
from app.providers.llm import LLMResponse
from app.services.booking import book_appointment, check_slots
from app.worker.jobs import _send_whatsapp_reply

IST = ZoneInfo("Asia/Kolkata")
# NOW asal clock se (test_m6_approval Fix 1 wala pattern). Fixed purana
# NOW (19 Dec 17:51) rakhne se approval ka expires_at (NOW+24h) decide
# wale asal clock se peeche reh jata tha aur fresh approval bhi 409
# "expire ho gaya" deta tha (golden run 1, F2). Slot wale hisse
# _free_slot se NOW ke relative hain, isliye din/time par nirbhar nahi.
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

    def __init__(self):
        self.texts: list[tuple[str, str]] = []
        self.buttons: list[tuple[str, str, list]] = []
        self.lists: list[tuple[str, str, list]] = []

    async def send_text(self, wa_id, text):
        self.texts.append((wa_id, text))
        return {"ok": True}

    async def send_interactive_buttons(self, wa_id, text, buttons):
        self.buttons.append((wa_id, text, list(buttons)))
        return {"ok": True}

    async def send_list_message(self, wa_id, body, button, sections):
        self.lists.append((wa_id, body, sections))
        return {"ok": True}

    def button_ids(self) -> list[str]:
        return [bid for _, _, btns in self.buttons for bid, _ in btns]


async def _setup(s: AsyncSession):
    await seed_demo_salon(s)
    biz = (
        await s.execute(select(Business).where(Business.wa_phone_number_id == "demo_salon_phone_id"))
    ).scalar_one()
    await s.commit()
    return biz


async def _new_customer(s: AsyncSession, biz, tag: str):
    cust = Customer(business_id=biz.id, wa_id=f"gold_{tag}_{uuid.uuid4().hex[:8]}", name="Golden Test")
    s.add(cust)
    await s.flush()
    conv = Conversation(customer_id=cust.id, status="bot", is_test=True, last_inbound_at=NOW)
    s.add(conv)
    await s.commit()
    await s.refresh(conv)
    return cust, conv


async def _cleanup(engine, Session, cust_ids):
    async with Session() as s:
        for cid in cust_ids:
            await s.execute(delete(Appointment).where(Appointment.customer_id == cid))
            await s.execute(delete(Lead).where(Lead.customer_id == cid))
            await s.execute(delete(Order).where(Order.customer_id == cid))
            conv_ids = (
                await s.execute(select(Conversation.id).where(Conversation.customer_id == cid))
            ).scalars().all()
            for conv_id in conv_ids:
                msg_ids = (
                    await s.execute(select(Message.id).where(Message.conversation_id == conv_id))
                ).scalars().all()
                if msg_ids:
                    await s.execute(delete(Job).where(Job.message_id.in_(msg_ids)))
            c = await s.get(Customer, cid)
            if c:
                await s.delete(c)
        await s.commit()
    await engine.dispose()


async def _turn(s, biz, cust, conv, message, slot_tap_id=None):
    return await run_agent_turn(
        s,
        business=biz,
        customer_id=cust.id,
        conversation_id=conv.id,
        user_message=message,
        llm=_FailingProvider(),
        now=NOW,
        slot_tap_id=slot_tap_id,
    )


async def _send_capture(s, biz, cust, conv, result):
    """Worker wala asal send raasta chalao aur payload pakdo."""
    conv.last_inbound_at = NOW
    await s.commit()
    sender = _FakeSender()
    await _send_whatsapp_reply(
        s,
        sender=sender,
        business_id=biz.id,
        customer=cust,
        conversation=conv,
        reply_text=result["reply"],
        pending_action=result.get("pending_action"),
        pending_offer=result.get("pending_offer"),
        pending_order=result.get("pending_order"),
        reply_kind=result.get("reply_kind"),
        now=NOW,
    )
    return sender


async def _orders(s, cust):
    return (
        await s.execute(
            select(Order).where(Order.customer_id == cust.id).order_by(Order.id)
        )
    ).scalars().all()


async def _appointments(s, cust):
    return (
        await s.execute(
            select(Appointment)
            .where(Appointment.customer_id == cust.id)
            .order_by(Appointment.id)
        )
    ).scalars().all()


def _appt_id_from_reply(reply: str) -> int:
    m = re.search(r"Appointment ID: (\d+)", reply)
    assert m is not None, reply
    return int(m.group(1))


def _assert_approval_fresh(appr) -> None:
    """Approval bante hi expires_at lagbhag now+24h hona chahiye (F2)."""
    exp = appr.expires_at
    assert exp is not None, appr
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)
    remaining = exp - datetime.now(timezone.utc)
    assert remaining > timedelta(hours=23), (exp, remaining)


async def _free_haircut_slot(s, biz):
    """check_slots se pakka free Haircut slot + usi ka Hinglish message.

    "agle hafte <din>" wala slot 7-13 din aage ka hota hai aur
    check_slots se free pakka kiya jata hai — test asal bookings par
    nirbhar nahi rehta.
    """
    svc = (
        await s.execute(
            select(Service).where(Service.business_id == biz.id, Service.name == "Haircut")
        )
    ).scalars().first()
    assert svc is not None, "Haircut service seed me nahi mili"
    staff_id = (
        await s.execute(
            select(Staff.id)
            .where(Staff.business_id == biz.id, Staff.active.is_(True))
            .order_by(Staff.id)
            .limit(1)
        )
    ).scalar_one()
    base = NOW.date()
    for widx in range(6):  # Sunday (band) chhod kar
        days_ahead = (widx - base.weekday()) % 7
        if days_ahead == 0:
            days_ahead = 7
        if days_ahead < 7:
            days_ahead += 7  # parser ka "agle hafte" niyam
        candidate = base + timedelta(days=days_ahead)
        slots = await check_slots(
            s,
            business_id=biz.id,
            staff_id=staff_id,
            service_id=svc.id,
            target_date=candidate,
            now=NOW,
        )
        for slot in slots:
            slot_ist = slot.astimezone(IST)
            if slot_ist.minute == 0 and 13 <= slot_ist.hour <= 18:
                period = "dopahar" if slot_ist.hour < 16 else "shaam"
                message = f"Agle hafte {_WEEKDAY_NAMES[widx]} {period} {slot_ist.hour - 12} baje"
                return message, slot_ist
    raise AssertionError("agle hafte koi free Haircut slot nahi mila")


def _run(coro_fn):
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    Session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    cust_ids: list[int] = []
    try:
        async def _main():
            async with Session() as s:
                biz = await _setup(s)
                await coro_fn(s, biz, cust_ids)

        asyncio.run(_main())
    finally:
        asyncio.run(_cleanup(engine, Session, cust_ids))


def test_g1_hi_greeting_no_order_buttons():
    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "g1")
        cust_ids.append(cust.id)
        r = await _turn(s, biz, cust, conv, "Hi")
        assert CLARIFY_Q in r["reply"], r["reply"]
        assert r.get("reply_kind") is None, r
        assert r.get("pending_order") is None
        sender = await _send_capture(s, biz, cust, conv, r)
        assert len(sender.texts) == 1 and sender.buttons == [] and sender.lists == [], vars(sender)
        assert await _orders(s, cust) == []
        assert await _appointments(s, cust) == []

    _run(_case)


def test_g2_order_later_hi_then_confirm_same_conversation():
    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "g2")
        cust_ids.append(cust.id)

        # 1) Order summary + order buttons.
        r1 = await _turn(s, biz, cust, conv, "Keratin ke saath hair spa bhi add kar do")
        assert "Aapka order ye raha" in r1["reply"], r1["reply"]
        assert "Total: ₹3,399" in r1["reply"], r1["reply"]
        assert r1.get("reply_kind") == "order", r1
        assert r1.get("pending_order") is not None
        sender1 = await _send_capture(s, biz, cust, conv, r1)
        assert sender1.button_ids() == ["order_confirm", "order_later"], vars(sender1)
        assert sender1.lists == []
        assert await _orders(s, cust) == [], "confirm ke bina order nahi"

        # 2) Baad me bataunga: order pending raha, buttons wahi.
        r2 = await _turn(s, biz, cust, conv, "Baad me bataunga")
        assert "Order yahin rakha hai" in r2["reply"], r2["reply"]
        assert r2.get("pending_order") is not None
        assert r2.get("reply_kind") == "order", r2
        assert await _orders(s, cust) == []

        # 3) Hi: greeting saaf, order buttons NAHI (18:11 wala bug),
        #    lekin pending order state me raha.
        r3 = await _turn(s, biz, cust, conv, "Hi")
        assert CLARIFY_Q in r3["reply"], r3["reply"]
        assert r3.get("reply_kind") is None, r3
        assert r3.get("pending_order") is not None, "pending order Hi par mitna nahi chahiye"
        sender3 = await _send_capture(s, biz, cust, conv, r3)
        assert len(sender3.texts) == 1, vars(sender3)
        assert sender3.buttons == [] and sender3.lists == [], vars(sender3)
        assert await _orders(s, cust) == []

        # 4) Order confirm: Order banta hai + slot step.
        r4 = await _turn(s, biz, cust, conv, "Order confirm")
        assert "Order mil gaya hai" in r4["reply"], r4["reply"]
        assert r4.get("pending_order") is None
        assert r4.get("reply_kind") == "slot_list", r4
        orders = await _orders(s, cust)
        assert len(orders) == 1 and float(orders[0].total_inr) == 3399.0, orders
        lead = (
            await s.execute(select(Lead).where(Lead.customer_id == cust.id))
        ).scalar_one()
        assert lead.score == "hot"

    _run(_case)


def test_g3_slot_list_turn_has_no_order_buttons():
    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "g3")
        cust_ids.append(cust.id)
        r1 = await _turn(s, biz, cust, conv, "Keratin ke saath hair spa bhi add kar do")
        assert r1.get("reply_kind") == "order", r1
        r2 = await _turn(s, biz, cust, conv, "Order confirm")
        assert r2.get("reply_kind") == "slot_list", r2
        assert r2.get("pending_order") is None
        sender = await _send_capture(s, biz, cust, conv, r2)
        assert len(sender.lists) == 1, vars(sender)
        assert sender.buttons == [], vars(sender)
        assert "order_confirm" not in sender.button_ids()

    _run(_case)


def test_g4_price_haan_slot_tap_books_same_conversation():
    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "g4")
        cust_ids.append(cust.id)

        # 1) Price: ₹500 + booking offer, koi buttons nahi.
        r1 = await _turn(s, biz, cust, conv, "Haircut ka price kya hai")
        assert "₹500" in r1["reply"], r1["reply"]
        assert "book kar doon" in r1["reply"], r1["reply"]
        assert r1.get("reply_kind") is None, r1
        assert r1.get("pending_action") is None
        marker = r1.get("pending_booking_service")
        assert marker is not None and marker["service_name"] == "Haircut", marker
        assert await _appointments(s, cust) == []

        # 2) Haan: booking aage badhta hai (din-samay sawal), greeting
        #    sawal dobara nahi, booking abhi bhi nahi bani.
        r2 = await _turn(s, biz, cust, conv, "Haan")
        assert r2["intent"] == "booking", r2["reply"]
        assert CLARIFY_Q not in r2["reply"], r2["reply"]
        assert "Haircut" in r2["reply"] and "kaun se din" in r2["reply"], r2["reply"]
        assert r2.get("reply_kind") is None, r2
        assert await _appointments(s, cust) == []

        # 3) Din-samay: pakka free slot par offer (slot list).
        message, slot_ist = await _free_haircut_slot(s, biz)
        r3 = await _turn(s, biz, cust, conv, message)
        assert r3.get("reply_kind") == "slot_list", r3
        offer = r3.get("pending_offer")
        assert offer is not None, r3["reply"]
        proposed = datetime.fromisoformat(str(offer["proposed_starts_at"])).astimezone(IST)
        assert proposed == slot_ist, (proposed, slot_ist)
        assert r3.get("pending_booking_service") is None
        sender3 = await _send_capture(s, biz, cust, conv, r3)
        assert len(sender3.lists) == 1 and sender3.buttons == [], vars(sender3)
        assert await _appointments(s, cust) == [], "tap/confirm ke bina booking nahi"

        # 4) Slot tap: Haan/Nahi confirm jata hai, list dobara nahi.
        tap_id = build_slot_row_id(slot_ist, int(offer["staff_id"]))
        r4 = await _turn(s, biz, cust, conv, slot_ist.strftime("%I:%M %p").lstrip("0"), slot_tap_id=tap_id)
        assert r4.get("reply_kind") == "confirm", r4
        assert r4.get("pending_action") is not None, r4["reply"]
        assert "confirm kar doon" in r4["reply"], r4["reply"]
        sender4 = await _send_capture(s, biz, cust, conv, r4)
        assert sender4.lists == [], vars(sender4)
        assert sender4.button_ids() == ["confirm_yes", "confirm_no"], vars(sender4)
        assert await _appointments(s, cust) == [], "tap akela booking nahi karta"

        # 5) Haan: booking pakki, Appointment ID ke saath.
        r5 = await _turn(s, biz, cust, conv, "Haan")
        assert "Appointment ID" in r5["reply"], r5["reply"]
        assert r5.get("reply_kind") is None, r5
        assert r5.get("pending_action") is None and r5.get("pending_offer") is None
        appts = await _appointments(s, cust)
        assert len(appts) == 1, appts
        assert appts[0].status == "confirmed"
        assert appts[0].starts_at.astimezone(IST) == slot_ist, appts[0].starts_at

    _run(_case)


def test_g5_ipl_scope_reply_no_button_leak():
    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "g5")
        cust_ids.append(cust.id)
        # Pehle price-offer state banao, phir off-topic: marker saaf,
        # scope reply plain text, koi buttons leak nahi.
        r1 = await _turn(s, biz, cust, conv, "Haircut ka price kya hai")
        assert r1.get("pending_booking_service") is not None
        r2 = await _turn(s, biz, cust, conv, "IPL match kab hai")
        assert r2["intent"] == "offtopic", r2["reply"]
        assert "scope me nahi hai" in r2["reply"], r2["reply"]
        assert r2.get("reply_kind") is None, r2
        assert r2.get("pending_booking_service") is None, r2
        sender = await _send_capture(s, biz, cust, conv, r2)
        assert len(sender.texts) == 1 and sender.buttons == [] and sender.lists == [], vars(sender)
        assert await _appointments(s, cust) == []

    _run(_case)


def test_g6_discount_approval_pending_no_order_buttons():
    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "g6")
        cust_ids.append(cust.id)
        r = await _turn(s, biz, cust, conv, "Keratin par 600 discount do")
        assert r.get("approval_pending") is True, r
        assert "bhej di hai" in r["reply"], r["reply"]
        assert r.get("reply_kind") is None, r
        assert r.get("pending_order") is None
        sender = await _send_capture(s, biz, cust, conv, r)
        assert len(sender.texts) == 1 and sender.buttons == [] and sender.lists == [], vars(sender)
        appr = (
            await s.execute(
                select(Approval).where(
                    Approval.conversation_id == conv.id, Approval.status == "pending"
                )
            )
        ).scalars().first()
        assert appr is not None, "approval pending record banna chahiye"
        _assert_approval_fresh(appr)
        assert await _orders(s, cust) == []
        assert await _appointments(s, cust) == [], "approval ke bina discount booking nahi"

    _run(_case)


def test_g7_keratin_info_price_offer_no_forced_booking():
    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "g7")
        cust_ids.append(cust.id)
        r1 = await _turn(s, biz, cust, conv, "keratin kya hota hai")
        assert r1["intent"] == "support", r1["reply"]
        assert "2500" in r1["reply"], r1["reply"]
        assert r1.get("pending_action") is None and r1.get("pending_offer") is None
        assert r1.get("reply_kind") is None, r1
        marker = r1.get("pending_booking_service")
        assert marker is not None and marker["service_name"] == "Keratin", marker
        assert await _appointments(s, cust) == []
        # Offer par Haan: booking ka agla sawal aata hai, lekin booking
        # zabardasti nahi banti (din-samay abhi baki hai).
        r2 = await _turn(s, biz, cust, conv, "Haan")
        assert r2["intent"] == "booking", r2["reply"]
        assert "Keratin" in r2["reply"] and "kaun se din" in r2["reply"], r2["reply"]
        assert await _appointments(s, cust) == []

    _run(_case)


def test_worker_buttons_follow_reply_kind_not_stale_state():
    """Worker payload: buttons reply_kind se, stale pending state se nahi."""

    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "worker")
        cust_ids.append(cust.id)
        conv.last_inbound_at = NOW
        await s.commit()

        stale_order = {"items": [{"service_id": 4, "name": "Keratin", "price_inr": "2500"}], "total_inr": "2500"}
        stale_action = {
            "tool_name": "book_appointment",
            "arguments": {"service_id": 1, "staff_id": 1, "starts_at": "2026-12-21T16:00:00+05:30"},
            "human_summary": "kal 4 baje Haircut",
        }
        offer = {
            "service_id": 1,
            "service_name": "Haircut",
            "price_inr": "500",
            "human_date": "Kal, 21 Dec",
            "slots": ["2026-12-21T16:00:00+05:30", "2026-12-21T17:30:00+05:30"],
            "staff_id": 1,
        }

        async def _send(**kwargs):
            sender = _FakeSender()
            await _send_whatsapp_reply(
                s,
                sender=sender,
                business_id=biz.id,
                customer=cust,
                conversation=conv,
                now=NOW,
                **kwargs,
            )
            return sender

        # W1: greeting + stale pending_order -> plain text (asal bug).
        w1 = await _send(
            reply_text="Aapko appointment book karni hai ya service/price ke baare me jaankari chahiye?",
            pending_action=None,
            pending_order=stale_order,
            reply_kind=None,
        )
        assert len(w1.texts) == 1 and w1.buttons == [] and w1.lists == [], vars(w1)

        # W2: order summary -> order buttons.
        w2 = await _send(
            reply_text="Aapka order ye raha: Total ₹2,500",
            pending_action=None,
            pending_order=stale_order,
            reply_kind="order",
        )
        assert w2.button_ids() == ["order_confirm", "order_later"], vars(w2)
        assert w2.lists == []

        # W3: slot list turn + stale pending_order -> list, order buttons nahi.
        w3 = await _send(
            reply_text="Order mil gaya hai. Ab time pakka kar lete hain",
            pending_action=stale_action,
            pending_offer=offer,
            pending_order=stale_order,
            reply_kind="slot_list",
        )
        assert len(w3.lists) == 1 and w3.buttons == [], vars(w3)

        # W4: confirm turn + pending_offer -> Haan/Nahi, list dobara nahi.
        w4 = await _send(
            reply_text="Kya main kal 4 baje Haircut confirm kar doon?",
            pending_action=stale_action,
            pending_offer=offer,
            reply_kind="confirm",
        )
        assert w4.lists == [], vars(w4)
        assert w4.button_ids() == ["confirm_yes", "confirm_no"], vars(w4)

        # W5: plain reply + stale pending_action -> text, Haan/Nahi leak nahi.
        w5 = await _send(
            reply_text="Haircut ka price ₹500 hai.",
            pending_action=stale_action,
            pending_offer=offer,
            reply_kind=None,
        )
        assert len(w5.texts) == 1 and w5.buttons == [] and w5.lists == [], vars(w5)

    _run(_case)


# ---------------------------------------------------------------------------
# Category-parametrized golden (user chinta 2026-12-20 18:18 IST):
# engine ek hai, category sirf template config hai (TRD §10.1 —
# TYPE_TEMPLATES dashboard.py me, tool allow-list registry.py me).
# Wahi sequences chaaro type par chalti hain: engine asserts (buttons
# leak nahi, state clear, grounding, handoff) har type par same;
# category asserts sirf template farak par (label, tool allow-list,
# business naam, kirana par slot nahi order).
# ---------------------------------------------------------------------------

_CATEGORY_HOURS = {
    "mon": ["10:00", "19:00"],
    "tue": ["10:00", "19:00"],
    "wed": ["10:00", "19:00"],
    "thu": ["10:00", "19:00"],
    "fri": ["10:00", "19:00"],
    "sat": ["10:00", "19:00"],
    "sun": None,
}

# (service/item naam, duration_min ya None, price, unit_label ya None)
_CATEGORY_SERVICES = {
    "kirana": [
        ("Atta", None, "450", "10 kg"),
        ("Cheeni", None, "45", "1 kg"),
        ("Chawal", None, "650", "10 kg"),
    ],
    "clinic": [
        ("Doctor Consultation", 30, "800", None),
        ("Blood Test", 15, "600", None),
        ("X Ray", 20, "1200", None),
    ],
    "coaching": [
        ("Maths Course", 60, "5000", None),
        ("Science Course", 60, "4500", None),
        ("English Course", 60, "4000", None),
    ],
}

_CATEGORY_CFG = {
    "salon": {
        "order_msg": "Keratin ke saath hair spa bhi add kar do",
        "order_total": "3,399",
        "order_first_service": "Keratin",
        "price_msg": "Haircut ka price kya hai",
        "price_text": "₹500",
        "price_service": "Haircut",
        "discount_msg": "Keratin par 600 discount do",
        "discount_service": "Keratin",
        "info_msg": "keratin kya hota hai",
        "info_price": "2500",
        "info_service": "Keratin",
    },
    "kirana": {
        "order_msg": "Atta ke saath cheeni bhi add kar do",
        "order_total": "495",
        "order_first_service": "Atta",
        "price_msg": "Atta ka price kya hai",
        "price_text": "₹450",
        "price_service": "Atta",
        "discount_msg": "Atta par 600 discount do",
        "discount_service": "Atta",
        "info_msg": "atta kya hota hai",
        "info_price": "450",
        "info_service": "Atta",
    },
    "clinic": {
        "order_msg": "Doctor Consultation ke saath blood test bhi add kar do",
        "order_total": "1,400",
        "order_first_service": "Doctor Consultation",
        "price_msg": "Doctor Consultation ka price kya hai",
        "price_text": "₹800",
        "price_service": "Doctor Consultation",
        "discount_msg": "Doctor Consultation par 600 discount do",
        "discount_service": "Doctor Consultation",
        "info_msg": "blood test kya hota hai",
        "info_price": "600",
        "info_service": "Blood Test",
    },
    "coaching": {
        "order_msg": "Maths Course ke saath science course bhi add kar do",
        "order_total": "9,500",
        "order_first_service": "Maths Course",
        "price_msg": "Maths Course ka price kya hai",
        "price_text": "5000",
        "price_service": "Maths Course",
        "discount_msg": "Maths Course par 600 discount do",
        "discount_service": "Maths Course",
        "info_msg": "science course kya hota hai",
        "info_price": "4500",
        "info_service": "Science Course",
    },
}

_BOOKING_TYPES = {"salon", "clinic", "coaching"}


async def _make_category_business(s: AsyncSession, biz_type: str):
    """Type ka demo business template data se banao (salon = seed)."""
    if biz_type == "salon":
        biz = await _setup(s)
        admin = (
            await s.execute(
                select(AdminUser).where(
                    AdminUser.business_id == biz.id, AdminUser.role == "owner"
                )
            )
        ).scalars().first()
        return biz, admin, False
    tag = uuid.uuid4().hex[:8]
    biz = Business(
        name=TYPE_TEMPLATES[biz_type]["demo_name"],
        type=biz_type,
        timezone="Asia/Kolkata",
        wa_phone_number_id=f"gold_{biz_type}_{tag}",
        owner_wa_id="919999999999",
        opening_hours=dict(_CATEGORY_HOURS),
        settings={},
        onboarding_status="completed",
    )
    s.add(biz)
    await s.flush()
    admin = AdminUser(
        business_id=biz.id,
        username=f"goldowner_{biz_type}_{tag}",
        password_hash=PasswordHash.recommended().hash("gold-test-pass"),
        role="owner",
    )
    s.add(admin)
    for name, duration, price, unit in _CATEGORY_SERVICES[biz_type]:
        s.add(
            Service(
                business_id=biz.id,
                name=name,
                duration_min=duration,
                price_inr=Decimal(price),
                unit_label=unit,
                status="live",
                active=True,
            )
        )
    s.add(Staff(business_id=biz.id, name="Mehta", working_hours=dict(_CATEGORY_HOURS), active=True))
    await s.commit()
    await s.refresh(biz)
    await s.refresh(admin)
    return biz, admin, True


async def _cleanup_category(s: AsyncSession, biz_id: int, cust_ids: list[int]):
    for cid in cust_ids:
        await s.execute(delete(Appointment).where(Appointment.customer_id == cid))
        await s.execute(delete(Lead).where(Lead.customer_id == cid))
        await s.execute(delete(Order).where(Order.customer_id == cid))
        conv_ids = (
            await s.execute(select(Conversation.id).where(Conversation.customer_id == cid))
        ).scalars().all()
        for conv_id in conv_ids:
            msg_ids = (
                await s.execute(select(Message.id).where(Message.conversation_id == conv_id))
            ).scalars().all()
            if msg_ids:
                await s.execute(delete(Job).where(Job.message_id.in_(msg_ids)))
        c = await s.get(Customer, cid)
        if c:
            await s.delete(c)
    await s.commit()
    biz = await s.get(Business, biz_id)
    if biz is not None and biz.type != "salon":
        await s.execute(delete(Service).where(Service.business_id == biz_id))
        await s.execute(delete(Staff).where(Staff.business_id == biz_id))
        await s.execute(delete(AdminUser).where(AdminUser.business_id == biz_id))
        await s.delete(biz)
        await s.commit()


async def _free_slot(s, biz, service_name: str):
    svc = (
        await s.execute(
            select(Service).where(Service.business_id == biz.id, Service.name == service_name)
        )
    ).scalars().first()
    assert svc is not None, f"{service_name} seed me nahi mili"
    staff_id = (
        await s.execute(
            select(Staff.id)
            .where(Staff.business_id == biz.id, Staff.active.is_(True))
            .order_by(Staff.id)
            .limit(1)
        )
    ).scalar_one()
    base = NOW.date()
    for widx in range(6):
        days_ahead = (widx - base.weekday()) % 7
        if days_ahead == 0:
            days_ahead = 7
        if days_ahead < 7:
            days_ahead += 7
        candidate = base + timedelta(days=days_ahead)
        slots = await check_slots(
            s,
            business_id=biz.id,
            staff_id=staff_id,
            service_id=svc.id,
            target_date=candidate,
            now=NOW,
        )
        for slot in slots:
            slot_ist = slot.astimezone(IST)
            if slot_ist.minute == 0 and 13 <= slot_ist.hour <= 18:
                period = "dopahar" if slot_ist.hour < 16 else "shaam"
                message = f"Agle hafte {_WEEKDAY_NAMES[widx]} {period} {slot_ist.hour - 12} baje"
                return message, slot_ist
    raise AssertionError(f"agle hafte koi free {service_name} slot nahi mila")


def test_category_templates_and_tool_allowlists():
    """Template farak: label + tool allow-list (TRD §10.1)."""
    expected_labels = {
        "salon": "Bookings",
        "kirana": "Orders",
        "clinic": "Appointments",
        "coaching": "Admissions",
    }
    for biz_type, label in expected_labels.items():
        assert TYPE_TEMPLATES[biz_type]["action_label"] == label, biz_type
        booking_tools = {t["name"] for t in allowed_tools_for_business(biz_type, "booking")}
        support_tools = {t["name"] for t in allowed_tools_for_business(biz_type, "support")}
        assert {"get_live_prices", "search_kb", "request_handoff"} <= support_tools, biz_type
        if biz_type in _BOOKING_TYPES:
            assert {"check_slots", "book_appointment"} <= booking_tools, biz_type
        else:
            # Kirana par slot booking tools hain hi nahi — order
            # deterministic raaste se banta hai.
            assert booking_tools == set(), booking_tools


@pytest.mark.parametrize("biz_type", ["salon", "kirana", "clinic", "coaching"])
def test_category_golden_engine(biz_type):
    cfg = _CATEGORY_CFG[biz_type]
    is_booking = biz_type in _BOOKING_TYPES
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    Session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    cust_ids: list[int] = []
    biz_id = None
    try:
        async def _case():
            nonlocal biz_id
            async with Session() as s:
                biz, admin, _own = await _make_category_business(s, biz_type)
                biz_id = biz.id
                demo_name = TYPE_TEMPLATES[biz_type]["demo_name"]
                assert biz.name == demo_name
                cust, conv = await _new_customer(s, biz, f"cat{biz_type}")
                cust_ids.append(cust.id)

                # 1) Hi: greeting saaf, buttons nahi.
                r = await _turn(s, biz, cust, conv, "Hi")
                assert CLARIFY_Q in r["reply"], r["reply"]
                assert r.get("reply_kind") is None, r
                sender = await _send_capture(s, biz, cust, conv, r)
                assert len(sender.texts) == 1 and sender.buttons == [] and sender.lists == []

                # 2) Order summary: sahi business naam + total + buttons.
                r = await _turn(s, biz, cust, conv, cfg["order_msg"])
                assert demo_name in r["reply"], r["reply"]
                assert f"Total: ₹{cfg['order_total']}" in r["reply"], r["reply"]
                assert r.get("reply_kind") == "order", r
                sender = await _send_capture(s, biz, cust, conv, r)
                assert sender.button_ids() == ["order_confirm", "order_later"], vars(sender)
                assert await _orders(s, cust) == []

                # 3) Baad me bataunga -> Hi: greeting saaf, order pending raha.
                r = await _turn(s, biz, cust, conv, "Baad me bataunga")
                assert r.get("pending_order") is not None
                r = await _turn(s, biz, cust, conv, "Hi")
                assert CLARIFY_Q in r["reply"], r["reply"]
                assert r.get("reply_kind") is None, r
                assert r.get("pending_order") is not None
                sender = await _send_capture(s, biz, cust, conv, r)
                assert sender.buttons == [] and sender.lists == [], vars(sender)
                assert await _orders(s, cust) == []

                # 4) Order confirm: Order banta hai.
                r = await _turn(s, biz, cust, conv, "Order confirm")
                assert "Order mil gaya hai" in r["reply"], r["reply"]
                assert r.get("pending_order") is None
                orders = await _orders(s, cust)
                assert len(orders) == 1, orders
                first_appt_id = None
                if is_booking:
                    # Slot step: list jayegi, order buttons nahi.
                    assert r.get("reply_kind") == "slot_list", r
                    offer = r.get("pending_offer")
                    assert offer is not None, r["reply"]
                    sender = await _send_capture(s, biz, cust, conv, r)
                    assert len(sender.lists) == 1 and sender.buttons == [], vars(sender)
                    # Slot tap -> Haan/Nahi -> booking pakki.
                    proposed = datetime.fromisoformat(str(offer["proposed_starts_at"])).astimezone(IST)
                    tap_id = build_slot_row_id(proposed, int(offer["staff_id"]))
                    r = await _turn(s, biz, cust, conv, "slot", slot_tap_id=tap_id)
                    assert r.get("reply_kind") == "confirm", r
                    r = await _turn(s, biz, cust, conv, "Haan")
                    assert "Appointment ID" in r["reply"], r["reply"]
                    appts = await _appointments(s, cust)
                    assert len(appts) == 1 and appts[0].status == "confirmed", appts
                    first_appt_id = appts[0].id
                    assert _appt_id_from_reply(r["reply"]) == first_appt_id, r["reply"]
                else:
                    # Kirana: slot step nahi, delivery wala sach, koi
                    # appointment nahi banti.
                    assert r.get("reply_kind") is None, r
                    assert r.get("pending_offer") is None
                    assert "delivery pakka karegi" in r["reply"], r["reply"]
                    assert "appointment" not in r["reply"].lower(), r["reply"]
                    sender = await _send_capture(s, biz, cust, conv, r)
                    assert sender.lists == [] and sender.buttons == [], vars(sender)
                    assert await _appointments(s, cust) == []

                # 5) Price -> Haan continuity.
                r = await _turn(s, biz, cust, conv, cfg["price_msg"])
                assert cfg["price_text"] in r["reply"], r["reply"]
                assert r.get("reply_kind") is None, r
                marker = r.get("pending_booking_service")
                assert marker is not None and marker["service_name"] == cfg["price_service"], marker
                if not is_booking:
                    assert "appointment" not in r["reply"].lower(), r["reply"]
                    assert "order kar doon" in r["reply"], r["reply"]
                r = await _turn(s, biz, cust, conv, "Haan")
                if is_booking:
                    assert r["intent"] == "booking", r["reply"]
                    assert cfg["price_service"] in r["reply"] and "kaun se din" in r["reply"], r["reply"]
                    # Free slot -> list -> tap -> confirm -> booking.
                    message, slot_ist = await _free_slot(s, biz, cfg["price_service"])
                    r = await _turn(s, biz, cust, conv, message)
                    assert r.get("reply_kind") == "slot_list", r
                    offer = r.get("pending_offer")
                    assert offer is not None
                    tap_id = build_slot_row_id(slot_ist, int(offer["staff_id"]))
                    r = await _turn(s, biz, cust, conv, "slot", slot_tap_id=tap_id)
                    assert r.get("reply_kind") == "confirm", r
                    r = await _turn(s, biz, cust, conv, "Haan")
                    assert "Appointment ID" in r["reply"], r["reply"]
                    appts = await _appointments(s, cust)
                    assert len(appts) == 2, appts
                    # Dusri booking asal me dusri row hai: ID pehli se
                    # alag, starts_at dusre slot se match (F1 — purana
                    # idempotency key dusri booking par pehli ka ID
                    # lauta raha tha).
                    assert appts[1].id != first_appt_id, appts
                    assert _appt_id_from_reply(r["reply"]) == appts[1].id, r["reply"]
                    assert appts[1].starts_at.astimezone(IST) == slot_ist, (
                        appts[1].starts_at,
                        slot_ist,
                    )
                    # Wahi booking ki retry (same idempotency key)
                    # purani row hi lautaaye — duplicate row nahi.
                    again = await book_appointment(
                        s,
                        business_id=biz.id,
                        customer_id=cust.id,
                        service_id=appts[1].service_id,
                        staff_id=appts[1].staff_id,
                        starts_at=appts[1].starts_at,
                        idempotency_key=appts[1].idempotency_key,
                        confirmed=True,
                        now=NOW,
                    )
                    assert again.id == appts[1].id, again
                    assert len(await _appointments(s, cust)) == 2
                else:
                    # Kirana Haan: ek item ka order summary, slot sawal nahi.
                    assert r.get("reply_kind") == "order", r
                    assert "Aapka order ye raha" in r["reply"], r["reply"]
                    assert "kaun se din" not in r["reply"], r["reply"]
                    r = await _turn(s, biz, cust, conv, "Order confirm")
                    assert "Order mil gaya hai" in r["reply"], r["reply"]
                    orders = await _orders(s, cust)
                    assert len(orders) == 2, orders
                    assert await _appointments(s, cust) == []

                # 6) Off-topic: scope reply sahi business naam ke saath.
                r = await _turn(s, biz, cust, conv, "IPL match kab hai")
                assert r["intent"] == "offtopic", r["reply"]
                assert demo_name in r["reply"], r["reply"]
                assert r.get("reply_kind") is None, r
                assert r.get("pending_booking_service") is None, r

                # 7) Info sawal: live price, zabardasti booking/order nahi.
                orders_before = len(await _orders(s, cust))
                appts_before = len(await _appointments(s, cust))
                r = await _turn(s, biz, cust, conv, cfg["info_msg"])
                assert r["intent"] == "support", r["reply"]
                assert cfg["info_price"] in r["reply"], r["reply"]
                assert r.get("pending_action") is None, r["reply"]
                assert r.get("reply_kind") is None, r
                assert len(await _orders(s, cust)) == orders_before
                assert len(await _appointments(s, cust)) == appts_before

                # 8) Discount: approval pending, buttons leak nahi;
                #    reject par mana + continuity.
                r = await _turn(s, biz, cust, conv, cfg["discount_msg"])
                assert r.get("approval_pending") is True, r
                assert r.get("reply_kind") is None, r
                assert r.get("pending_order") is None
                sender = await _send_capture(s, biz, cust, conv, r)
                assert sender.buttons == [] and sender.lists == [], vars(sender)
                appr = (
                    await s.execute(
                        select(Approval).where(
                            Approval.conversation_id == conv.id, Approval.status == "pending"
                        )
                    )
                ).scalars().first()
                assert appr is not None
                _assert_approval_fresh(appr)
                fake = _FakeSender()
                out = await decide_approval(
                    appr.id,
                    payload=ApprovalDecision(decision="rejected"),
                    admin=admin,
                    db=s,
                    sender=fake,
                )
                assert out["status"] == "rejected"
                assert out["customer_message_sent"] is True, out
                assert any("approve nahi kiya" in t for _, t in fake.texts), fake.texts
                r = await _turn(s, biz, cust, conv, "Haan")
                if is_booking:
                    assert cfg["discount_service"] in r["reply"] and "kaun se din" in r["reply"], r["reply"]
                else:
                    assert r.get("reply_kind") == "order", r
                    assert "Aapka order ye raha" in r["reply"], r["reply"]
                    r = await _turn(s, biz, cust, conv, "Order confirm")
                    orders = await _orders(s, cust)
                    assert float(orders[-1].total_inr) == 450.0, orders[-1].total_inr

        asyncio.run(_case())
    finally:
        if biz_id is not None:
            async def _clean():
                async with Session() as s:
                    await _cleanup_category(s, biz_id, cust_ids)

            asyncio.run(_clean())
        asyncio.run(engine.dispose())


def test_kirana_discount_order_final_price():
    """Kirana discount: within-limit aur approved dono final price par order."""

    async def _case(s, biz, cust_ids):
        biz, admin, _own = await _make_category_business(s, "kirana")
        cust, conv = await _new_customer(s, biz, "kirana-disc")
        cust_ids.append(cust.id)
        try:
            # Within-limit (₹50): seedha final price wala order summary.
            r = await _turn(s, biz, cust, conv, "Atta par 50 discount do")
            assert r.get("reply_kind") == "order", r
            assert "₹400" in r["reply"], r["reply"]
            assert "appointment" not in r["reply"].lower(), r["reply"]
            r = await _turn(s, biz, cust, conv, "Order confirm")
            orders = await _orders(s, cust)
            assert len(orders) == 1 and float(orders[0].total_inr) == 400.0, orders
            items = (
                await s.execute(select(OrderItem).where(OrderItem.order_id == orders[0].id))
            ).scalars().all()
            assert len(items) == 1 and float(items[0].unit_price_inr) == 400.0, items

            # Over-limit (₹600): approval -> approve -> final price summary.
            r = await _turn(s, biz, cust, conv, "Chawal par 600 discount do")
            assert r.get("approval_pending") is True, r
            appr = (
                await s.execute(
                    select(Approval).where(
                        Approval.conversation_id == conv.id, Approval.status == "pending"
                    )
                )
            ).scalars().first()
            assert appr is not None
            _assert_approval_fresh(appr)
            fake = _FakeSender()
            out = await decide_approval(
                appr.id,
                payload=ApprovalDecision(decision="approved"),
                admin=admin,
                db=s,
                sender=fake,
            )
            assert out["customer_message_sent"] is True, out
            # Golden run 2: approved kirana resume par Order buttons
            # aane chahiye, plain text nahi (resume chain me
            # pending_order gayab tha — buttons isiliye nahi bane).
            assert fake.button_ids() == ["order_confirm", "order_later"], vars(fake)
            assert fake.texts == [], vars(fake)
            assert any("₹50" in t for _, t, _ in fake.buttons), fake.buttons
            r = await _turn(s, biz, cust, conv, "Order confirm")
            orders = await _orders(s, cust)
            assert len(orders) == 2, orders
            assert float(orders[-1].total_inr) == 50.0, orders[-1].total_inr
            assert await _appointments(s, cust) == []
        finally:
            await _cleanup_category(s, biz.id, cust_ids)
            cust_ids.clear()

    _run(_case)
