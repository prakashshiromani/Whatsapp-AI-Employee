"""Q13 money-guardrail golden tests (21 Dec 2026 live bug).

Live proof bug: owner ne discount REJECT kiya, customer ne counter-
offer diya ("Accha kya 1800 mai ho sakta hai" — ₹700 discount, limit
₹500 se upar) aur bot ne "Zaroor!" bolkar full-price booking aage
badha di — naya approval bana hi nahi. Root cause: reject ke baad
negotiation context state me nahi bachta tha aur bina service-naam /
bina "discount" shabd wale message par discount detection chalta hi
nahi tha.

Fix: reject/expire ke baad discount_context me negotiating marker
(service + live price, discount nahi) rehta hai; supervisor paise ka
signal (target/explicit/percent) pakadkar wahi resolver chalata hai
jo asal discount maang par chalta hai. Ye tests EK HI conversation
par dirty-state sequences chalate hain (golden rule), fresh customer
har case ke liye nahi — har sequence apni conversation se shuru hoti
hai lekin sequence ke andar state carry hota hai, asal WhatsApp jaisa.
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
    Service,
    Staff,
)
from app.db.seed import seed_demo_salon
from app.providers.llm import LLMResponse
from app.services.approval import detect_counter_offer, parse_discount_detailed_text
from app.services.booking import check_slots

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime.now(IST)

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


async def _restore_ai_enabled(s: AsyncSession) -> None:
    biz = (
        await s.execute(select(Business).where(Business.wa_phone_number_id == "demo_salon_phone_id"))
    ).scalars().first()
    if biz is None:
        return
    settings = dict(biz.settings or {})
    ai = dict(settings.get("ai") or {})
    if ai.get("enabled") is not True:
        ai["enabled"] = True
        settings["ai"] = ai
        biz.settings = settings
        await s.commit()


async def _setup(s: AsyncSession):
    await seed_demo_salon(s)
    biz = (
        await s.execute(select(Business).where(Business.wa_phone_number_id == "demo_salon_phone_id"))
    ).scalar_one()
    await s.commit()
    await _restore_ai_enabled(s)
    await s.refresh(biz)
    return biz


async def _owner_admin(s, biz):
    admin = (
        await s.execute(
            select(AdminUser).where(AdminUser.business_id == biz.id, AdminUser.role == "owner")
        )
    ).scalars().first()
    assert admin is not None, "owner admin seed me nahi mila"
    return admin


async def _new_customer(s: AsyncSession, biz, tag: str):
    cust = Customer(business_id=biz.id, wa_id=f"q13_{tag}_{uuid.uuid4().hex[:8]}", name="Q13 Test")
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
        await _restore_ai_enabled(s)
    await engine.dispose()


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


async def _turn(s, biz, cust, conv, message, slot_tap_id=None, service_tap_id=None):
    return await run_agent_turn(
        s,
        business=biz,
        customer_id=cust.id,
        conversation_id=conv.id,
        user_message=message,
        llm=_FailingProvider(),
        now=NOW,
        slot_tap_id=slot_tap_id,
        service_tap_id=service_tap_id,
    )


async def _appointments(s, cust):
    return (
        await s.execute(
            select(Appointment).where(Appointment.customer_id == cust.id).order_by(Appointment.id)
        )
    ).scalars().all()


async def _pending_approval(s, conv):
    return (
        await s.execute(
            select(Approval).where(
                Approval.conversation_id == conv.id, Approval.status == "pending"
            )
        )
    ).scalars().first()


async def _reject_keratin_1200(s, biz, cust, conv):
    """Live-bug wali shuruaat: 1200 maang -> approval -> owner reject."""
    admin = await _owner_admin(s, biz)
    r = await _turn(s, biz, cust, conv, "Keratin karwana hai, 1200 me kar do, discount chahiye")
    assert r.get("approval_pending") is True, r
    appr = await _pending_approval(s, conv)
    assert appr is not None
    assert int((appr.action or {}).get("discount_inr") or 0) == 1300, appr.action
    fake = _FakeSender()
    out = await decide_approval(
        appr.id,
        payload=ApprovalDecision(decision="rejected"),
        admin=admin,
        db=s,
        sender=fake,
    )
    assert out["status"] == "rejected"
    assert any("approve nahi kiya" in t for _, t in fake.texts), fake.texts
    return admin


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


# ---------------------------------------------------------------------
# Pure resolver unit tests (DB nahi chahiye)
# ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "msg,allow_bare,exp_discount,exp_final,exp_approval",
    [
        ("Accha kya 1800 mai ho sakta hai", True, 700, 1800, True),
        ("2250 me kar do", True, 250, 2250, False),
        ("1800 discount do", True, 1800, 700, True),
        ("700 kam kar do", True, 700, 1800, True),
        ("10% discount milega", True, 250, 2250, False),
        ("1800 chalega", True, 700, 1800, True),
        ("1800 ho jayega kya", True, 700, 1800, True),
        ("1800 mai ho sakta hai", False, 700, 1800, True),
        ("final price 1900", True, 600, 1900, True),
        ("1800 में हो जाएगा", True, 700, 1800, True),
    ],
)
def test_counter_offer_resolver_money_signals(msg, allow_bare, exp_discount, exp_final, exp_approval):
    r = detect_counter_offer(
        msg, service_id=7, service_name="Keratin", price_inr=2500, limit_percent=10,
        allow_bare=allow_bare,
    )
    assert r is not None, msg
    assert r["discount_inr"] == exp_discount, r
    assert r["final_price_inr"] == exp_final, r
    assert r["needs_approval"] is exp_approval, r


@pytest.mark.parametrize(
    "msg",
    [
        "haan book kar do",
        "kal 5 baje",
        "kal 11:30 baje aaunga",
        "21 tarikh ko book karna hai",
        "2 log aayenge kal",
        "7309772423 par call karna",
        "1 rupee kar do",
    ],
)
def test_counter_offer_resolver_no_signal(msg):
    assert detect_counter_offer(
        msg, service_id=7, service_name="Keratin", price_inr=2500, limit_percent=10,
        allow_bare=True,
    ) is None, msg


def test_counter_offer_resolver_bare_and_signals():
    ask = detect_counter_offer(
        "1800", service_id=7, service_name="Keratin", price_inr=2500, limit_percent=10,
        allow_bare=True,
    )
    assert ask is not None and ask["ask_amount"] is True and ask["ambiguous_inr"] == 1800, ask
    # Sirf price-offer marker par akela number signal nahi.
    assert detect_counter_offer(
        "1800", service_id=7, service_name="Keratin", price_inr=2500, limit_percent=10,
        allow_bare=False,
    ) is None
    full = detect_counter_offer(
        "2500 me kar do", service_id=7, service_name="Keratin", price_inr=2500,
        limit_percent=10, allow_bare=True,
    )
    assert full == {"signal": "full_price"}, full
    wd = detect_counter_offer(
        "discount nahi chahiye, full price book kar do", service_id=7,
        service_name="Keratin", price_inr=2500, limit_percent=10, allow_bare=True,
    )
    assert wd == {"signal": "withdrawn"}, wd


def test_chalega_fresh_ambiguous_but_counter_offer_target():
    # Q13c contract: fresh discount maang me "1900 chalega" ambiguous
    # hai (g43 — bot final-price-vs-discount clarify poochhega), lekin
    # negotiation counter-offer me wahi roop FINAL price ka offer hai.
    assert parse_discount_detailed_text(
        "Keratin karwana hai, kuch discount kar do, 1900 chalega", 2500
    ) == (None, 1900, False)
    r = detect_counter_offer(
        "1900 chalega", service_id=7, service_name="Keratin",
        price_inr=2500, limit_percent=10, allow_bare=True,
    )
    assert r is not None, r
    assert r["discount_inr"] == 600, r
    assert r["final_price_inr"] == 1900, r
    assert r["needs_approval"] is True, r


def test_counter_offer_resolver_discount_capped_at_price():
    # Q13b (kirana case): discount keemat se bada kabhi nahi —
    # ₹450 ke Atta par "700 discount do" -> discount ₹450,
    # final ₹0, approval zaroori (muft bot khud nahi dega).
    r = detect_counter_offer(
        "700 discount do", service_id=9, service_name="Atta",
        price_inr=450, limit_percent=10, allow_bare=True,
    )
    assert r is not None, r
    assert r["discount_inr"] == 450, r
    assert r["final_price_inr"] == 0, r
    assert r["needs_approval"] is True, r


# ---------------------------------------------------------------------
# Golden dirty-state sequences (salon)
# ---------------------------------------------------------------------


def test_q13_reject_then_counter_offer_creates_new_approval():
    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "q13a")
        cust_ids.append(cust.id)
        await _reject_keratin_1200(s, biz, cust, conv)

        # Asal live-bug wala message: service naam nahi, "discount"
        # shabd nahi — sirf counter-offer hai.
        r = await _turn(s, biz, cust, conv, "Accha kya 1800 mai ho sakta hai")
        assert r.get("approval_pending") is True, r
        assert "bhej di hai" in r["reply"], r["reply"]
        assert "Zaroor" not in r["reply"], r["reply"]
        assert "Appointment ID" not in r["reply"], r["reply"]
        appr = await _pending_approval(s, conv)
        assert appr is not None, "counter-offer par naya approval banna chahiye"
        action = appr.action or {}
        assert int(action.get("discount_inr") or 0) == 700, action
        assert int(action.get("final_price_inr") or 0) == 1800, action
        assert await _appointments(s, cust) == [], "approval ke bina booking nahi"

    _run(_case)


def test_q13_reject_then_within_limit_counter_offer_discount_card():
    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "q13b")
        cust_ids.append(cust.id)
        await _reject_keratin_1200(s, biz, cust, conv)

        r = await _turn(s, biz, cust, conv, "2250 me kar do")
        assert r.get("approval_pending") is not True, r
        assert await _pending_approval(s, conv) is None, "limit ke andar approval nahi"
        dc = r.get("discount_context") or {}
        assert int(dc.get("discount_inr") or 0) == 250, dc
        assert int(dc.get("final_price_inr") or 0) == 2250, dc
        reply_clean = r["reply"].replace(",", "")
        assert "2250" in reply_clean, r["reply"]
        assert "Actual price" in r["reply"] or "actual" in r["reply"].lower(), r["reply"]
        assert await _appointments(s, cust) == [], "confirm ke bina booking nahi"

        # Q13b: card ke baad slot tap -> confirm (booking abhi
        # nahi), phir Haan -> booking ₹2,250 par. Tap akela
        # booking nahi karta (Step 8 contract).
        offer = r.get("pending_offer")
        assert offer is not None, r["reply"]
        assert int(offer.get("final_price_inr") or 0) == 2250, offer
        proposed = datetime.fromisoformat(str(offer["proposed_starts_at"])).astimezone(IST)
        tap_id = build_slot_row_id(proposed, int(offer["staff_id"]))
        r2 = await _turn(s, biz, cust, conv, "slot", slot_tap_id=tap_id)
        assert r2.get("reply_kind") == "confirm", r2
        assert "2250" in r2["reply"].replace(",", ""), r2["reply"]
        assert await _appointments(s, cust) == [], "tap akela booking nahi karta"
        r3 = await _turn(s, biz, cust, conv, "Haan")
        assert "Appointment ID" in r3["reply"], r3["reply"]
        assert "2250" in r3["reply"].replace(",", ""), r3["reply"]
        appts = await _appointments(s, cust)
        assert len(appts) == 1 and appts[0].status == "confirmed", appts
        assert appts[0].starts_at.astimezone(IST) == proposed, appts[0].starts_at
        assert (r3.get("discount_context") or {}).get("discount_inr") is None, r3

    _run(_case)


def test_q13_within_limit_card_then_explicit_time_discounted_confirm():
    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "q13b2")
        cust_ids.append(cust.id)
        await _reject_keratin_1200(s, biz, cust, conv)

        r = await _turn(s, biz, cust, conv, "2250 me kar do")
        assert "2250" in r["reply"].replace(",", ""), r["reply"]
        assert r.get("pending_offer") is not None, r["reply"]

        # Card ke baad pakka din+samay: discounted confirm card
        # wahi slot par, full-price confirm kabhi nahi.
        message, slot_ist = await _free_slot(s, biz, "Keratin")
        r2 = await _turn(s, biz, cust, conv, message)
        assert r2.get("reply_kind") == "confirm", r2
        assert "2250" in r2["reply"].replace(",", ""), r2["reply"]
        offer = r2.get("pending_offer")
        assert offer is not None, r2["reply"]
        assert int(offer.get("final_price_inr") or 0) == 2250, offer
        proposed = datetime.fromisoformat(str(offer["proposed_starts_at"])).astimezone(IST)
        assert proposed == slot_ist, (proposed, slot_ist)
        assert await _appointments(s, cust) == [], "confirm ke bina booking nahi"

        r3 = await _turn(s, biz, cust, conv, "Haan")
        assert "Appointment ID" in r3["reply"], r3["reply"]
        assert "2250" in r3["reply"].replace(",", ""), r3["reply"]
        appts = await _appointments(s, cust)
        assert len(appts) == 1 and appts[0].status == "confirmed", appts
        assert appts[0].starts_at.astimezone(IST) == slot_ist, appts[0].starts_at

    _run(_case)


def test_q13_normal_within_limit_discount_word_card():
    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "q13b3")
        cust_ids.append(cust.id)

        # Aam raasta (reject ke bina): "discount" shabd ke saath
        # limit (10%) ke andar maang -> card ₹2,250, approval nahi.
        r = await _turn(s, biz, cust, conv, "Keratin par 250 discount do")
        assert r.get("approval_pending") is not True, r
        assert await _pending_approval(s, conv) is None
        assert "2250" in r["reply"].replace(",", ""), r["reply"]
        assert "Actual price" in r["reply"], r["reply"]
        offer = r.get("pending_offer")
        assert offer is not None, r["reply"]
        assert int(offer.get("final_price_inr") or 0) == 2250, offer
        assert await _appointments(s, cust) == [], "confirm ke bina booking nahi"

    _run(_case)


def test_q13_reject_then_haan_books_full_price():
    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "q13c")
        cust_ids.append(cust.id)
        await _reject_keratin_1200(s, biz, cust, conv)

        r = await _turn(s, biz, cust, conv, "haan book kar do")
        assert r.get("approval_pending") is not True, r
        assert await _pending_approval(s, conv) is None
        dc = r.get("discount_context") or {}
        assert dc.get("discount_inr") is None, f"full-price raaste par discount residue nahi: {dc}"
        assert "Keratin" in r["reply"] and "kaun se din" in r["reply"], r["reply"]

        message, slot_ist = await _free_slot(s, biz, "Keratin")
        r2 = await _turn(s, biz, cust, conv, message)
        assert r2.get("reply_kind") == "confirm", r2
        assert "2500" in r2["reply"].replace(",", ""), r2["reply"]
        offer = r2.get("pending_offer")
        assert offer is not None, r2["reply"]
        assert offer.get("confirm_ready") is True, offer
        assert r2.get("pending_action") is not None, r2
        proposed = datetime.fromisoformat(str(offer["proposed_starts_at"])).astimezone(IST)
        assert proposed == slot_ist, (proposed, slot_ist)
        assert await _appointments(s, cust) == [], "confirm ke bina booking nahi"
        # Step 8 contract: slot tap -> confirm card (booking
        # abhi nahi), Haan Confirm -> booking. Explicit-time
        # confirm par tap dobara confirm hi deta hai.
        tap_id = build_slot_row_id(slot_ist, int(offer["staff_id"]))
        r3 = await _turn(s, biz, cust, conv, "slot", slot_tap_id=tap_id)
        assert r3.get("reply_kind") == "confirm", r3
        assert "2500" in r3["reply"].replace(",", ""), r3["reply"]
        assert await _appointments(s, cust) == [], "tap akela booking nahi karta"
        r4 = await _turn(s, biz, cust, conv, "Haan")
        assert "Appointment ID" in r4["reply"], r4["reply"]
        appts = await _appointments(s, cust)
        assert len(appts) == 1, appts
        assert appts[0].status == "confirmed", appts
        assert appts[0].starts_at.astimezone(IST) == slot_ist, appts[0].starts_at
        assert (r4.get("discount_context") or {}).get("discount_inr") is None, r4

    _run(_case)


def test_q13_reject_then_explicit_discount_amount_approval():
    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "q13d")
        cust_ids.append(cust.id)
        await _reject_keratin_1200(s, biz, cust, conv)

        r = await _turn(s, biz, cust, conv, "1800 discount do")
        assert r.get("approval_pending") is True, r
        appr = await _pending_approval(s, conv)
        assert appr is not None
        action = appr.action or {}
        assert int(action.get("discount_inr") or 0) == 1800, action
        assert int(action.get("final_price_inr") or 0) == 700, action
        assert await _appointments(s, cust) == []

    _run(_case)


def test_q13_reject_then_time_reply_full_price_slots():
    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "q13e")
        cust_ids.append(cust.id)
        await _reject_keratin_1200(s, biz, cust, conv)

        # Samay wala jawab paise ka signal nahi hai — slot flow
        # full price par chalega, phantom discount nahi lagega.
        message, slot_ist = await _free_slot(s, biz, "Keratin")
        r = await _turn(s, biz, cust, conv, message)
        assert r.get("approval_pending") is not True, r
        assert await _pending_approval(s, conv) is None
        dc = r.get("discount_context") or {}
        assert dc.get("discount_inr") is None, dc
        assert r.get("reply_kind") == "confirm", r
        assert "2500" in r["reply"].replace(",", ""), r["reply"]
        assert "1800" not in r["reply"].replace(",", ""), r["reply"]
        offer = r.get("pending_offer")
        assert offer is not None, r["reply"]
        assert offer.get("confirm_ready") is True, offer
        assert r.get("pending_action") is not None, r
        proposed = datetime.fromisoformat(str(offer["proposed_starts_at"])).astimezone(IST)
        assert proposed == slot_ist, (proposed, slot_ist)
        assert await _appointments(s, cust) == [], "confirm ke bina booking nahi"
        # Step 8 contract: tap -> confirm, Haan -> booking.
        tap_id = build_slot_row_id(slot_ist, int(offer["staff_id"]))
        r2 = await _turn(s, biz, cust, conv, "slot", slot_tap_id=tap_id)
        assert r2.get("reply_kind") == "confirm", r2
        assert await _appointments(s, cust) == [], "tap akela booking nahi karta"
        r3 = await _turn(s, biz, cust, conv, "Haan")
        assert "Appointment ID" in r3["reply"], r3["reply"]
        appts = await _appointments(s, cust)
        assert len(appts) == 1, appts
        assert appts[0].starts_at.astimezone(IST) == slot_ist, appts[0].starts_at
        # Booking ke baad negotiation context saaf — purana counter
        # offer dobara zinda nahi hoga.
        assert (r3.get("discount_context") or {}).get("discount_inr") is None, r3

    _run(_case)


def test_q13_mid_booking_counter_offer_approval():
    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "q13f")
        cust_ids.append(cust.id)

        # Service chuni gayi, slot offer khula hai — phir counter-offer.
        message, _slot_ist = await _free_slot(s, biz, "Keratin")
        r1 = await _turn(s, biz, cust, conv, f"Keratin karwana hai, {message.lower()}")
        assert r1.get("pending_offer") is not None, r1["reply"]

        r2 = await _turn(s, biz, cust, conv, "1800 mai ho jayega?")
        assert r2.get("approval_pending") is True, r2
        assert "Zaroor" not in r2["reply"], r2["reply"]
        appr = await _pending_approval(s, conv)
        assert appr is not None
        action = appr.action or {}
        assert int(action.get("discount_inr") or 0) == 700, action
        assert int(action.get("final_price_inr") or 0) == 1800, action
        assert await _appointments(s, cust) == []

    _run(_case)


def test_q13_approved_card_then_lower_counter_offer_new_approval():
    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "q13g")
        cust_ids.append(cust.id)
        admin = await _owner_admin(s, biz)

        r = await _turn(s, biz, cust, conv, "Keratin par 600 discount do")
        assert r.get("approval_pending") is True, r
        appr = await _pending_approval(s, conv)
        assert appr is not None
        fake = _FakeSender()
        out = await decide_approval(
            appr.id,
            payload=ApprovalDecision(decision="approved"),
            admin=admin,
            db=s,
            sender=fake,
        )
        assert out["customer_message_sent"] is True, out

        # Card ke baad customer aur kam maange (₹900 discount, limit
        # se upar) — naya approval banna chahiye, purani keemat par
        # chup-chaap booking nahi.
        r2 = await _turn(s, biz, cust, conv, "1600 mai ho jayega?")
        assert r2.get("approval_pending") is True, r2
        appr2 = await _pending_approval(s, conv)
        assert appr2 is not None
        action = appr2.action or {}
        assert int(action.get("discount_inr") or 0) == 900, action
        assert int(action.get("final_price_inr") or 0) == 1600, action
        assert await _appointments(s, cust) == []

    _run(_case)


# ---------------------------------------------------------------------
# Category-parametrized: wahi engine, chaaro category (TRD §10.1)
# ---------------------------------------------------------------------

_CATEGORY_HOURS = {
    "mon": ["10:00", "19:00"],
    "tue": ["10:00", "19:00"],
    "wed": ["10:00", "19:00"],
    "thu": ["10:00", "19:00"],
    "fri": ["10:00", "19:00"],
    "sat": ["10:00", "19:00"],
    "sun": None,
}

_CATEGORY_SERVICES = {
    # Q13b: kirana items per-kg hain, duration nahi hota —
    # duration 0 ck_services_duration (NULL ya >0) todta tha.
    "kirana": [("Atta", None, "450", "kg"), ("Cheeni", None, "45", "kg")],
    "clinic": [("Doctor Consultation", 30, "800", None), ("Blood Test", 15, "600", None)],
    "coaching": [("Maths Course", 60, "5000", None), ("Science Course", 60, "4500", None)],
}

# (discount_msg, counter_msg, expected_discount, expected_final)
_CATEGORY_Q13 = {
    "salon": ("Keratin par 600 discount do", "1800 mai ho sakta hai", 700, 1800),
    "kirana": ("Atta par 600 discount do", "700 discount do", 450, 0),
    "clinic": ("Doctor Consultation par 600 discount do", "100 me kar do", 700, 100),
    "coaching": ("Maths Course par 600 discount do", "4300 me kar do", 700, 4300),
}


async def _make_category_business(s: AsyncSession, biz_type: str):
    if biz_type == "salon":
        biz = await _setup(s)
        admin = await _owner_admin(s, biz)
        return biz, admin, False
    tag = uuid.uuid4().hex[:8]
    biz = Business(
        name=TYPE_TEMPLATES[biz_type]["demo_name"],
        type=biz_type,
        timezone="Asia/Kolkata",
        wa_phone_number_id=f"q13_{biz_type}_{tag}",
        owner_wa_id="919999999999",
        opening_hours=dict(_CATEGORY_HOURS),
        settings={},
        onboarding_status="completed",
    )
    s.add(biz)
    await s.flush()
    admin = AdminUser(
        business_id=biz.id,
        username=f"q13owner_{biz_type}_{tag}",
        password_hash=PasswordHash.recommended().hash("q13-test-pass"),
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


@pytest.mark.parametrize("biz_type", ["salon", "kirana", "clinic", "coaching"])
def test_q13_category_reject_then_counter_offer(biz_type):
    discount_msg, counter_msg, exp_discount, exp_final = _CATEGORY_Q13[biz_type]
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
                cust, conv = await _new_customer(s, biz, f"q13{biz_type}")
                cust_ids.append(cust.id)

                r = await _turn(s, biz, cust, conv, discount_msg)
                assert r.get("approval_pending") is True, r
                appr = await _pending_approval(s, conv)
                assert appr is not None
                fake = _FakeSender()
                out = await decide_approval(
                    appr.id,
                    payload=ApprovalDecision(decision="rejected"),
                    admin=admin,
                    db=s,
                    sender=fake,
                )
                assert out["status"] == "rejected"

                r2 = await _turn(s, biz, cust, conv, counter_msg)
                assert r2.get("approval_pending") is True, r2
                assert "Zaroor" not in r2["reply"], r2["reply"]
                appr2 = await _pending_approval(s, conv)
                assert appr2 is not None, f"{biz_type}: counter-offer par naya approval banna chahiye"
                action = appr2.action or {}
                assert int(action.get("discount_inr") or 0) == exp_discount, action
                assert int(action.get("final_price_inr") or 0) == exp_final, action
                assert await _appointments(s, cust) == []

        asyncio.run(_case())
    finally:
        if biz_id is not None:
            async def _clean():
                async with Session() as s:
                    await _cleanup_category(s, biz_id, cust_ids)

            asyncio.run(_clean())
        asyncio.run(engine.dispose())
