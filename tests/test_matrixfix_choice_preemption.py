"""Matrixfix (21 Dec 2026 matrix run): choice states asal maang ko nahi khayenge.

Matrix core run ne pakda:
- addon_choice par explicit ID cancel -> bot din-samay poochhta tha,
  booking cancel hoti hi nahi thi (Q47 contract toota).
- addon_choice par discount -> service add hokar booking aage badh
  jati thi, discount card/approval banta hi nahi tha.
- addon_choice par "Haan" -> context badal kar din-samay sawal
  (Haan choice nahi hai).
- service_picker par "Keratin kya hota hai" -> slot offer (info
  sawal ka jawab nahi, F9).
- service_picker/fresh par "1900 final price" -> service list
  dobara, maang bhool gayi (approval kabhi nahi).
- service_picker par "Baad me bataunga" -> wahi list dobara thopi.
- service_picker par "Hair Spa bhi add kar do" -> single slot offer,
  add-on draft nahi bana.
- Multi-service discount kul total par lagega aur snapshot har
  segment par baant kar kul final price hi dega (Q49-multi).
"""
import asyncio
import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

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
    Service,
    Staff,
)
from app.db.seed import seed_demo_salon
from app.services.booking import book_multi_appointment

IST = ZoneInfo("Asia/Kolkata")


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


async def _new_customer(s, biz, cust_ids, tag):
    cust = Customer(business_id=biz.id,
                    wa_id=f"mxf_{tag}_{uuid.uuid4().hex[:8]}", name="Matrixfix Test")
    s.add(cust)
    await s.flush()
    cust_ids.append(cust.id)
    conv = Conversation(customer_id=cust.id, status="bot", is_test=True)
    s.add(conv)
    await s.commit()
    await s.refresh(conv)

    async def turn(msg):
        return await run_agent_turn(
            s, business=biz, customer_id=cust.id,
            conversation_id=conv.id, user_message=msg)

    return cust, conv, turn


def test_matrixfix_choice_preemption(monkeypatch):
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
            await s.refresh(biz)

            # --- 1) addon_choice par explicit ID cancel (Q47) ---
            cust, conv, turn = await _new_customer(s, biz, cust_ids, "cancel")
            r = await turn("kal dopahar 1 baje Keratin book kar do")
            r = await turn("Haan")
            appt = (await s.execute(select(Appointment).where(
                Appointment.customer_id == cust.id,
                Appointment.status == "confirmed"))).scalars().first()
            assert appt is not None, f"booking nahi bani: {r.get('reply')}"
            r = await turn("Keratin aur Hair Spa book kar do")
            ctx = r.get("pending_booking_context") or {}
            assert ctx.get("kind") == "addon_choice", f"addon state nahi: {r.get('reply')}"
            r = await turn(f"Meri Appointment ID {appt.id} cancel kar do")
            assert r.get("reply_kind") == "confirm", r.get("reply")
            assert f"Appointment ID {appt.id}" in (r.get("reply") or ""), r.get("reply")
            r = await turn("Haan")
            await s.refresh(appt)
            assert appt.status == "cancelled", f"DB cancelled nahi: {appt.status}"

            # --- 2) addon Haan = list waisi hi; Nahi = aage badho ---
            cust, conv, turn = await _new_customer(s, biz, cust_ids, "haan")
            r = await turn("Keratin aur Hair Spa book kar do")
            before_ctx = r.get("pending_booking_context") or {}
            assert before_ctx.get("kind") == "addon_choice"
            r = await turn("Haan")
            assert r.get("reply_kind") == "service_list", r.get("reply")
            after_ctx = r.get("pending_booking_context") or {}
            assert after_ctx.get("kind") == "addon_choice", after_ctx
            assert after_ctx.get("service_ids") == before_ctx.get("service_ids"), after_ctx
            r = await turn("Nahi")
            assert "kaun se din" in (r.get("reply") or ""), r.get("reply")
            assert (r.get("pending_booking_context") or {}).get("kind") != "addon_choice"

            # --- 3) addon discount kul total par (card + approval) ---
            cust, conv, turn = await _new_customer(s, biz, cust_ids, "disc")
            r = await turn("Keratin aur Hair Spa book kar do")
            assert (r.get("pending_booking_context") or {}).get("kind") == "addon_choice"
            r = await turn("Keratin par 300 discount do")
            reply = r.get("reply") or ""
            assert "Actual price" in reply, reply
            assert "3,099" in reply or "3099" in reply, reply
            dc = r.get("discount_context") or {}
            assert len(dc.get("service_ids") or []) == 2, dc
            assert int(dc.get("final_price_inr") or 0) == 3099, dc

            cust, conv, turn = await _new_customer(s, biz, cust_ids, "appr")
            r = await turn("Keratin aur Hair Spa book kar do")
            r = await turn("Keratin par 600 discount do")
            appr = (await s.execute(select(Approval).where(
                Approval.conversation_id == conv.id,
                Approval.status == "pending"))).scalars().first()
            assert appr is not None, f"multi approval nahi bana: {r.get('reply')}"
            assert int((appr.action or {}).get("price_inr") or 0) == 3399, appr.action
            assert int((appr.action or {}).get("final_price_inr") or 0) == 2799, appr.action

            # --- 4) picker: info, deferral, add, final price ---
            cust, conv, turn = await _new_customer(s, biz, cust_ids, "pick")
            r = await turn("kal dopahar 1 baje book kar do")
            assert r.get("reply_kind") == "service_list", r.get("reply")
            r = await turn("Keratin kya hota hai")
            assert r.get("reply_kind") is None, r.get("reply")
            assert "2,500" in (r.get("reply") or "") or "2500" in (r.get("reply") or ""), r.get("reply")
            appts = (await s.execute(select(Appointment).where(
                Appointment.customer_id == cust.id))).scalars().all()
            assert not appts, "info sawal par booking bani"
            r = await turn("Baad me bataunga")
            assert "request yahin rakhi" in (r.get("reply") or ""), r.get("reply")
            assert r.get("reply_kind") is None, r.get("reply")
            r = await turn("Hair Spa bhi add kar do")
            assert r.get("reply_kind") == "service_list", r.get("reply")
            assert (r.get("pending_booking_context") or {}).get("kind") == "addon_choice", r.get("pending_booking_context")

            cust, conv, turn = await _new_customer(s, biz, cust_ids, "final")
            r = await turn("kal dopahar 1 baje book kar do")
            assert r.get("reply_kind") == "service_list", r.get("reply")
            r = await turn("1900 final price me kar do")
            assert r.get("reply_kind") == "service_list", r.get("reply")
            assert (r.get("discount_context") or {}).get("ask_service"), r.get("discount_context")
            r = await turn("Keratin")
            appr = (await s.execute(select(Approval).where(
                Approval.conversation_id == conv.id,
                Approval.status == "pending"))).scalars().first()
            assert appr is not None, f"final price approval nahi bana: {r.get('reply')}"
            assert int((appr.action or {}).get("final_price_inr") or 0) == 1900, appr.action

            # --- 5) multi snapshot: kul discount baant kar ---
            cust, conv, turn = await _new_customer(s, biz, cust_ids, "snap")
            keratin = (await s.execute(select(Service).where(
                Service.business_id == biz.id, Service.name == "Keratin"))).scalar_one()
            spa = (await s.execute(select(Service).where(
                Service.business_id == biz.id, Service.name == "Hair Spa"))).scalar_one()
            staff = (await s.execute(select(Staff).where(
                Staff.business_id == biz.id, Staff.active.is_(True)).order_by(Staff.id))).scalars().first()
            starts = (datetime.now(IST) + timedelta(days=7)).replace(
                hour=11, minute=0, second=0, microsecond=0)
            rows = await book_multi_appointment(
                s,
                business_id=biz.id,
                customer_id=cust.id,
                items=[(int(keratin.id), int(staff.id)), (int(spa.id), int(staff.id))],
                starts_at=starts,
                idempotency_key=f"mxf-snap-{uuid.uuid4().hex[:8]}",
                confirmed=True,
                total_discount_inr=300,
            )
            assert len(rows) == 2
            assert sum(int(r.price_inr or 0) for r in rows) == 3099, [
                (r.price_inr, r.discount_inr) for r in rows]
            assert sum(int(r.discount_inr or 0) for r in rows) == 300
            for row in rows:
                live = 2500 if int(row.service_id) == int(keratin.id) else 899
                assert int(row.price_inr or 0) + int(row.discount_inr or 0) == live

    try:
        asyncio.run(_case())
    finally:
        asyncio.run(_cleanup(Session, cust_ids))
        asyncio.run(engine.dispose())
        get_settings.cache_clear()
