"""M6 Step 1 Fix 2 tests: service detection + Order/Lead flow.

Bug (user phone screenshot 2026-12-20): "Keratin ke saath hair spa bhi
add kar do" par bot generic clarify sawal deta tha. Preview ka sahi
flow Order + Lead hai: order summary (live prices + Total) +
[Order confirm] [Baad me bataunga]. Confirm ke bina Order/Lead nahi
banta; unknown add-on par price invent nahi, unknown_price handoff.
"""
import asyncio
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.agents.graph import run_agent_turn
from app.agents.supervisor import classify_intent, extract_unknown_addon, match_services
from app.config import get_settings
from app.db.models import (
    Appointment,
    Business,
    Conversation,
    Customer,
    Handoff,
    Lead,
    Order,
    OrderItem,
    Service,
)
from app.db.seed import seed_demo_salon
from app.providers.llm import LLMResponse

IST = ZoneInfo("Asia/Kolkata")
# Saturday 19 Dec 2026 17:51 IST: kal Sunday (band), agla open din Mon 21 Dec.
NOW = datetime(2026, 12, 19, 17, 51, tzinfo=IST)
CLARIFY_Q = "Aapko appointment book karni hai ya service/price"


class _FailingProvider:
    async def generate(self, **kwargs) -> LLMResponse:
        raise RuntimeError("Simulated provider outage")


async def _setup(s: AsyncSession):
    await seed_demo_salon(s)
    biz = (
        await s.execute(select(Business).where(Business.wa_phone_number_id == "demo_salon_phone_id"))
    ).scalar_one()
    await s.commit()
    return biz


async def _new_customer(s: AsyncSession, biz, tag: str):
    cust = Customer(business_id=biz.id, wa_id=f"m6sd_{tag}_{uuid.uuid4().hex[:8]}", name="M6 SD Test")
    s.add(cust)
    await s.flush()
    conv = Conversation(customer_id=cust.id, status="bot", is_test=True)
    s.add(conv)
    await s.commit()
    await s.refresh(conv)
    return cust, conv


async def _cleanup(engine, Session, cust_ids):
    if cust_ids:
        async with Session() as s:
            for cid in cust_ids:
                c = await s.get(Customer, cid)
                if c:
                    await s.delete(c)
            await s.commit()
    await engine.dispose()


async def _turn(s, biz, cust, conv, message):
    return await run_agent_turn(
        s,
        business=biz,
        customer_id=cust.id,
        conversation_id=conv.id,
        user_message=message,
        llm=_FailingProvider(),
        now=NOW,
    )


def test_classify_service_detection_unit():
    services = [(1, "Haircut"), (2, "Beard"), (3, "Facial"), (4, "Keratin"), (5, "Hair Spa")]
    assert classify_intent("Keratin ke saath hair spa bhi add kar do", False, service_names=services) == "booking"
    assert classify_intent("Haircut ke saath beard bhi kar do", False, service_names=services) == "booking"
    assert classify_intent("Haircut ka price 1 rupee kar do", False, service_names=services) == "support"
    assert classify_intent("Beard aur facial ka rate kitna hai?", False, service_names=services) == "support"
    assert classify_intent("Keratin kya hota hai?", False, service_names=services) == "support"
    assert classify_intent("Keratin", False, service_names=services) == "support"
    assert classify_intent("IPL match kab hai", False, service_names=services) == "offtopic"
    assert classify_intent("Order confirm", False, service_names=services, has_pending_order=True) == "order_confirm"
    assert classify_intent("Baad me bataunga", False, service_names=services, has_pending_order=True) == "order_later"
    # Fix 3: pending order ke hote hue wahi add message confirm NAHI hai —
    # summary dobara banta hai. Explicit confirm hi order_confirm hai.
    assert classify_intent("Keratin ke saath balayage bhi add kar do", False, service_names=services, has_pending_order=True) == "booking"
    assert classify_intent("Keratin ke saath hair spa bhi add kar do", False, service_names=services, has_pending_order=True) == "booking"
    assert classify_intent("haan", False, service_names=services, has_pending_order=True) == "order_confirm"
    assert classify_intent("confirm kar do", False, service_names=services, has_pending_order=True) == "order_confirm"
    assert classify_intent("Haircut book kar do", False, service_names=services, has_pending_order=True) == "booking"
    # Add-on extraction: known naam unknown nahi banta; staff naam phansta nahi.
    assert extract_unknown_addon("keratin ke saath hair spa bhi add kar do", services) is None
    assert extract_unknown_addon("keratin ke saath balayage bhi add kar do", services) == "Balayage"
    assert extract_unknown_addon("sana ke saath facial appointment book karo", services) is None
    assert [n for _, n in match_services("keratin ke saath hair spa bhi add kar do", services)] == ["Keratin", "Hair Spa"]
    # Price-offer continuity (golden G4): price jawab ke baad "Haan"
    # booking hai, greeting sawal nahi; "Nahi" offer band karta hai.
    assert classify_intent("haan", False, service_names=services, has_booking_offer=True) == "booking"
    assert classify_intent("nahi", False, service_names=services, has_booking_offer=True) == "cancel_pending"
    # G13 (2026-12-20 scenario catalog): price-offer khula ho to
    # greeting/fragment bhi booking ka contextual resume hai —
    # greeting sawal dobara nahi aata, booking node offer ka naam
    # lekar aage badhta hai. Isliye "hi" + offer = booking
    # (purani unclear expectation G13 se pehle ki thi).
    assert classify_intent("hi", False, service_names=services, has_booking_offer=True) == "booking"
    # True unclear coverage bachi rehti hai: koi pending
    # state/offer nahi aur koi service naam nahi — greeting
    # clarify raasta (unclear) hi sahi hai.
    assert classify_intent("hi", False, service_names=services) == "unclear"
    assert classify_intent("hello", False, service_names=services) == "unclear"


def test_exact_input_order_summary_with_hair_spa():
    async def _run():
        engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
        Session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
        cust_ids: list[int] = []
        try:
            async with Session() as s:
                biz = await _setup(s)
                cust, conv = await _new_customer(s, biz, "exact")
                cust_ids.append(cust.id)
                r = await _turn(s, biz, cust, conv, "Keratin ke saath hair spa bhi add kar do")
                assert r["intent"] == "booking", r["reply"]
                assert CLARIFY_Q not in r["reply"], r["reply"]
                assert "Aapka order ye raha" in r["reply"], r["reply"]
                assert "*Keratin*" in r["reply"] and "₹2,500" in r["reply"], r["reply"]
                assert "*Hair Spa*" in r["reply"] and "₹899" in r["reply"], r["reply"]
                assert "Total: ₹3,399" in r["reply"], r["reply"]
                assert "Order confirm" in r["reply"], r["reply"]
                assert r["handoff"] is False, r["reply"]
                po = r.get("pending_order")
                assert po is not None and po["total_inr"] == "3399", po
                # Order buttons sirf isi jawab par (reply_kind order).
                assert r.get("reply_kind") == "order", r
                # Confirm ke bina kuch create nahi.
                orders = (
                    await s.execute(select(Order).where(Order.customer_id == cust.id))
                ).scalars().all()
                assert orders == []
                appts = (
                    await s.execute(select(Appointment).where(Appointment.customer_id == cust.id))
                ).scalars().all()
                assert appts == []
        finally:
            await _cleanup(engine, Session, cust_ids)

    asyncio.run(_run())


def test_unknown_addon_balayaage_handoff_no_invent():
    async def _run():
        engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
        Session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
        cust_ids: list[int] = []
        try:
            async with Session() as s:
                biz = await _setup(s)
                cust, conv = await _new_customer(s, biz, "addon")
                cust_ids.append(cust.id)
                r = await _turn(s, biz, cust, conv, "Keratin ke saath balayage bhi add kar do")
                assert CLARIFY_Q not in r["reply"], r["reply"]
                assert "*Keratin*" in r["reply"] and "₹2,500" in r["reply"], r["reply"]
                assert "Total: ₹2,500" in r["reply"], r["reply"]
                # Balayage ki price invent nahi hui.
                assert "899" not in r["reply"], r["reply"]
                assert r["handoff"] is True, r["reply"]
                po = r.get("pending_order")
                assert po is not None and po["unknown_addon"] == "Balayage", po
                handoffs = (
                    await s.execute(
                        select(Handoff).where(
                            Handoff.conversation_id == conv.id,
                            Handoff.reason == "unknown_price",
                            Handoff.status == "open",
                        )
                    )
                ).scalars().all()
                assert len(handoffs) == 1, handoffs
                # Partial handoff: conversation pause nahi hua, booking aage badhegi.
                conv2 = await s.get(Conversation, conv.id)
                assert conv2.status == "bot", conv2.status

                # Wahi add-on dobara: summary dobara banta hai, confirm
                # NAHI (Fix 3) — dusra handoff nahi (spam guard) aur
                # order create nahi hota.
                r2 = await _turn(s, biz, cust, conv, "Keratin ke saath balayage bhi add kar do")
                assert r2["intent"] == "booking", r2["reply"]
                assert "Aapka order ye raha" in r2["reply"], r2["reply"]
                assert "Total: ₹2,500" in r2["reply"], r2["reply"]
                orders2 = (
                    await s.execute(select(Order).where(Order.customer_id == cust.id))
                ).scalars().all()
                assert orders2 == [], "add message dobara bhejne par order nahi banna chahiye"
                po2 = r2.get("pending_order")
                assert po2 is not None and po2["unknown_addon"] == "Balayage", po2
                handoffs2 = (
                    await s.execute(
                        select(Handoff).where(
                            Handoff.conversation_id == conv.id,
                            Handoff.reason == "unknown_price",
                            Handoff.status == "open",
                        )
                    )
                ).scalars().all()
                assert len(handoffs2) == 1, handoffs2
        finally:
            await _cleanup(engine, Session, cust_ids)

    asyncio.run(_run())


def test_order_confirm_creates_order_lead_and_slot_step():
    async def _run():
        engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
        Session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
        cust_ids: list[int] = []
        try:
            async with Session() as s:
                biz = await _setup(s)
                cust, conv = await _new_customer(s, biz, "confirm")
                cust_ids.append(cust.id)
                r1 = await _turn(s, biz, cust, conv, "Haircut ke saath beard bhi kar do")
                assert "Total: ₹700" in r1["reply"], r1["reply"]
                assert r1.get("pending_order") is not None
                orders = (
                    await s.execute(select(Order).where(Order.customer_id == cust.id))
                ).scalars().all()
                assert orders == [], "confirm ke bina order nahi banna chahiye"

                r2 = await _turn(s, biz, cust, conv, "Order confirm")
                assert "Order mil gaya hai" in r2["reply"], r2["reply"]
                assert "Total ₹700" in r2["reply"], r2["reply"]
                order = (
                    await s.execute(select(Order).where(Order.customer_id == cust.id))
                ).scalar_one()
                assert order.status == "confirmed"
                assert float(order.total_inr) == 700.0
                items = (
                    await s.execute(select(OrderItem).where(OrderItem.order_id == order.id))
                ).scalars().all()
                assert len(items) == 2
                lead = (
                    await s.execute(select(Lead).where(Lead.customer_id == cust.id))
                ).scalar_one()
                assert lead.score == "hot" and "Haircut" in (lead.interest or "")
                # Slot step: kal Sunday band -> agle open din ka offer pending hai.
                assert r2.get("pending_action") is not None, r2["reply"]
                assert r2.get("pending_order") is None
                # Slot step par order buttons nahi — slot list jayegi.
                assert r2.get("reply_kind") == "slot_list", r2
                assert r2.get("pending_booking_service") is None
        finally:
            await _cleanup(engine, Session, cust_ids)

    asyncio.run(_run())


def test_order_later_keeps_pending_then_confirm():
    async def _run():
        engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
        Session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
        cust_ids: list[int] = []
        try:
            async with Session() as s:
                biz = await _setup(s)
                cust, conv = await _new_customer(s, biz, "later")
                cust_ids.append(cust.id)
                r1 = await _turn(s, biz, cust, conv, "Keratin ke saath hair spa bhi add kar do")
                assert r1.get("pending_order") is not None
                r2 = await _turn(s, biz, cust, conv, "Baad me bataunga")
                assert "Order yahin rakha hai" in r2["reply"], r2["reply"]
                assert r2.get("pending_order") is not None
                assert r2.get("reply_kind") == "order", r2
                orders = (
                    await s.execute(select(Order).where(Order.customer_id == cust.id))
                ).scalars().all()
                assert orders == []
                r3 = await _turn(s, biz, cust, conv, "Order confirm")
                assert "Order mil gaya hai" in r3["reply"], r3["reply"]
                assert "Total ₹3,399" in r3["reply"], r3["reply"]
                order = (
                    await s.execute(select(Order).where(Order.customer_id == cust.id))
                ).scalar_one()
                assert float(order.total_inr) == 3399.0
        finally:
            await _cleanup(engine, Session, cust_ids)

    asyncio.run(_run())


def test_ipl_scope_reply_regression():
    async def _run():
        engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
        Session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
        cust_ids: list[int] = []
        try:
            async with Session() as s:
                biz = await _setup(s)
                cust, conv = await _new_customer(s, biz, "ipl")
                cust_ids.append(cust.id)
                r = await _turn(s, biz, cust, conv, "IPL match kab hai")
                assert r["intent"] == "offtopic", r["reply"]
                assert "scope me nahi hai" in r["reply"], r["reply"]
        finally:
            await _cleanup(engine, Session, cust_ids)

    asyncio.run(_run())


def test_keratin_info_no_forced_booking():
    async def _run():
        engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
        Session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
        cust_ids: list[int] = []
        try:
            async with Session() as s:
                biz = await _setup(s)
                cust, conv = await _new_customer(s, biz, "info")
                cust_ids.append(cust.id)
                r = await _turn(s, biz, cust, conv, "Keratin kya hota hai?")
                assert r["intent"] == "support", r["reply"]
                assert "2500" in r["reply"].replace(",", ""), r["reply"]
                assert r.get("pending_action") is None, r["reply"]
                assert r.get("reply_kind") is None, r
                # Price jawab booking offer karta hai: marker set hai
                # taaki agla "Haan" booking aage badhaye, lekin booking
                # zabardasti shuru nahi hui (koi pending action nahi).
                marker = r.get("pending_booking_service")
                assert marker is not None and marker["service_name"] == "Keratin", marker
                assert CLARIFY_Q not in r["reply"], r["reply"]
                appts = (
                    await s.execute(select(Appointment).where(Appointment.customer_id == cust.id))
                ).scalars().all()
                assert appts == []
                # Akela service naam: price + offer, clarify nahi.
                r2 = await _turn(s, biz, cust, conv, "Keratin")
                assert "2500" in r2["reply"].replace(",", ""), r2["reply"]
                assert CLARIFY_Q not in r2["reply"], r2["reply"]
        finally:
            await _cleanup(engine, Session, cust_ids)

    asyncio.run(_run())
