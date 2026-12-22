"""F7 (matrix finding, 21 Dec 2026): handoff khula ho to bot write nahi karega.

Pehle matrix run me pakda gaya: emergency handoff ke baad bhi bot
discount card deta tha, owner approval banata tha aur cancel par
"Appointment ID nahi mili" bolta tha — conversation human team ke
paas hote hue. Worker WhatsApp par turn rokta hai; ab agent-level
guard bhi hai (supervisor handoff_wait). Emergency aur STOP isse
upar hain; handoff Resolve hote hi aam raasta wapas.
"""
import asyncio
import uuid

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.agents.graph import run_agent_turn
from app.config import get_settings
from app.db.models import (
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
    RateLimitCounter,
)
from app.db.seed import seed_demo_salon


def _engine_session():
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    Session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    return engine, Session


async def _cleanup(Session, cust_ids):
    async with Session() as s:
        for cid in cust_ids:
            await s.execute(delete(Appointment).where(Appointment.customer_id == cid))
            await s.execute(delete(Lead).where(Lead.customer_id == cid))
            await s.execute(delete(Order).where(Order.customer_id == cid))
            conv_ids = (await s.execute(select(Conversation.id).where(
                Conversation.customer_id == cid))).scalars().all()
            for conv_id in conv_ids:
                await s.execute(delete(Handoff).where(Handoff.conversation_id == conv_id))
                await s.execute(delete(Approval).where(Approval.conversation_id == conv_id))
                msg_ids = (await s.execute(select(Message.id).where(
                    Message.conversation_id == conv_id))).scalars().all()
                if msg_ids:
                    await s.execute(delete(Job).where(Job.message_id.in_(msg_ids)))
            c = await s.get(Customer, cid)
            if c:
                await s.delete(c)
        await s.commit()


def test_f7_handoff_open_blocks_writes_until_resolved(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "test-jwt-secret-with-at-least-32-characters")
    get_settings.cache_clear()
    engine, Session = _engine_session()
    cust_ids: list[int] = []

    async def _case():
        async with Session() as s:
            await seed_demo_salon(s)
            await s.execute(delete(RateLimitCounter).where(RateLimitCounter.key.like("login%")))
            await s.commit()
            biz = (await s.execute(select(Business).where(
                Business.wa_phone_number_id == "demo_salon_phone_id"))).scalar_one()
            cust = Customer(business_id=biz.id,
                            wa_id=f"f7_{uuid.uuid4().hex[:10]}", name="F7 Test")
            s.add(cust)
            await s.flush()
            cust_ids.append(cust.id)
            conv = Conversation(customer_id=cust.id, status="bot", is_test=True)
            s.add(conv)
            await s.commit()
            await s.refresh(conv)
            await s.refresh(biz)

            async def turn(msg):
                return await run_agent_turn(
                    s, business=biz, customer_id=cust.id,
                    conversation_id=conv.id, user_message=msg)

            # Handoff kholo (owner se baat ki maang)
            r = await turn("owner se baat karni hai")
            open_h = (await s.execute(select(Handoff).where(
                Handoff.conversation_id == conv.id,
                Handoff.status == "open"))).scalars().all()
            assert open_h, f"handoff nahi bana: {r.get('reply')}"

            # Discount maang: koi approval nahi, koi discount card nahi
            r = await turn("Keratin par 1200 discount do")
            assert "team" in (r.get("reply") or "").lower(), r.get("reply")
            assert "Actual price" not in (r.get("reply") or "")
            apprs = (await s.execute(select(Approval).where(
                Approval.conversation_id == conv.id))).scalars().all()
            assert not apprs, f"handoff ke beech approval bana: {apprs}"

            # Booking maang: koi appointment nahi
            r = await turn("kal 11 baje Haircut book kar do")
            assert "Appointment ID" not in (r.get("reply") or ""), r.get("reply")
            appts = (await s.execute(select(Appointment).where(
                Appointment.customer_id == cust.id))).scalars().all()
            assert not appts, f"handoff ke beech booking bani: {appts}"

            # STOP phir bhi chalta hai
            r = await turn("STOP")
            assert "marketing" in (r.get("reply") or "").lower(), r.get("reply")

            # Handoff resolve -> aam raasta wapas (price jawab milta hai)
            for hrow in open_h:
                hrow.status = "resolved"
            await s.commit()
            r = await turn("Haircut ka price kya hai")
            assert "500" in (r.get("reply") or ""), r.get("reply")

    try:
        asyncio.run(_case())
    finally:
        asyncio.run(_cleanup(Session, cust_ids))
        asyncio.run(engine.dispose())
        get_settings.cache_clear()


def test_f7_partial_unknown_price_handoff_bot_band_nahi(monkeypatch):
    """groupC fail 6/7: unknown_price partial handoff conversation
    pause nahi karta (conv status bot) — agla turn handoff_wait
    par nahi girna chahiye. Pehle guard har open Handoff row par
    bot band kar deta tha: wahi add message dobara bhejne par
    order summary ki jagah "team tak pahunch gayi" aata tha, aur
    price sawal bhi band ho jata tha."""
    monkeypatch.setenv("JWT_SECRET", "test-jwt-secret-with-at-least-32-characters")
    get_settings.cache_clear()
    engine, Session = _engine_session()
    cust_ids: list[int] = []

    async def _case():
        async with Session() as s:
            await seed_demo_salon(s)
            await s.commit()
            biz = (await s.execute(select(Business).where(
                Business.wa_phone_number_id == "demo_salon_phone_id"))).scalar_one()
            cust = Customer(business_id=biz.id,
                            wa_id=f"f7p_{uuid.uuid4().hex[:10]}", name="F7 Partial")
            s.add(cust)
            await s.flush()
            cust_ids.append(cust.id)
            conv = Conversation(customer_id=cust.id, status="bot", is_test=True)
            s.add(conv)
            await s.commit()
            await s.refresh(conv)
            await s.refresh(biz)

            async def turn(msg):
                return await run_agent_turn(
                    s, business=biz, customer_id=cust.id,
                    conversation_id=conv.id, user_message=msg)

            r = await turn("Keratin ke saath balayage bhi add kar do")
            assert "Total: ₹2,500" in (r.get("reply") or ""), r.get("reply")
            open_h = (await s.execute(select(Handoff).where(
                Handoff.conversation_id == conv.id,
                Handoff.reason == "unknown_price",
                Handoff.status == "open"))).scalars().all()
            assert len(open_h) == 1, open_h
            await s.refresh(conv)
            assert conv.status == "bot", conv.status

            # Wahi message dobara: summary dobara, handoff_wait nahi.
            r = await turn("Keratin ke saath balayage bhi add kar do")
            assert "Aapka order ye raha" in (r.get("reply") or ""), r.get("reply")
            assert "team tak pahunch gayi" not in (r.get("reply") or ""), r.get("reply")

            # Price sawal bhi chalta hai (vector degrade wala raasta).
            r = await turn("Haircut ka price kya hai")
            assert "500" in (r.get("reply") or ""), r.get("reply")

    try:
        asyncio.run(_case())
    finally:
        asyncio.run(_cleanup(Session, cust_ids))
        asyncio.run(engine.dispose())
        get_settings.cache_clear()
