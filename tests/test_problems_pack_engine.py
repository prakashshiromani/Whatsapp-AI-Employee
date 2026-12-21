"""Problems pack (21 Dec 2026) — engine/chat tests: P1, P4, P7, G5.

Style golden tests jaisa hai (test_golden_conversations.py): ek hi
conversation par dirty state, _FailingProvider ke saath deterministic
raasta, har assert reply + DB dono par. Har test ke upar problem
number likha hai.
"""
import asyncio
import re
import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.agents.graph import run_agent_turn
from app.config import get_settings
from app.db.models import (
    Appointment,
    Business,
    Conversation,
    Customer,
    Lead,
    Order,
    Service,
    Staff,
)
from app.db.seed import seed_demo_salon
from app.providers.llm import LLMResponse
from app.services.booking import (
    BookingError,
    NotFoundError,
    book_appointment,
    cancel_appointment,
    check_slots,
    check_slots_detailed,
    reschedule_appointment,
)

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


async def _new_customer(s: AsyncSession, biz, tag: str):
    cust = Customer(business_id=biz.id, wa_id=f"pp_{tag}_{uuid.uuid4().hex[:8]}", name="Problems Pack Test")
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
            c = await s.get(Customer, cid)
            if c:
                await s.delete(c)
        await s.commit()
        await _restore_ai_enabled(s)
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


async def _appointments(s, cust):
    return (
        await s.execute(
            select(Appointment).where(Appointment.customer_id == cust.id).order_by(Appointment.id)
        )
    ).scalars().all()


async def _service_id(s, biz, name: str) -> int:
    svc = (
        await s.execute(select(Service).where(Service.business_id == biz.id, Service.name == name))
    ).scalars().first()
    assert svc is not None, f"{name} service seed me nahi mili"
    return int(svc.id)


async def _active_staff(s, biz):
    return (
        await s.execute(
            select(Staff).where(Staff.business_id == biz.id, Staff.active.is_(True)).order_by(Staff.id)
        )
    ).scalars().all()


async def _free_slot(s, biz, service_name: str, staff_id: int | None = None):
    """check_slots se pakka free slot + usi ka Hinglish message."""
    svc_id = await _service_id(s, biz, service_name)
    if staff_id is None:
        staff_id = int((await _active_staff(s, biz))[0].id)
    base = NOW.date()
    for widx in range(6):  # Sunday (band) chhod kar
        days_ahead = (widx - base.weekday()) % 7
        if days_ahead == 0:
            days_ahead = 7
        if days_ahead < 7:
            days_ahead += 7  # parser ka "agle hafte" niyam
        candidate = base + timedelta(days=days_ahead)
        slots = await check_slots(
            s, business_id=biz.id, staff_id=staff_id, service_id=svc_id,
            target_date=candidate, now=NOW,
        )
        for slot in slots:
            slot_ist = slot.astimezone(IST)
            if slot_ist.minute == 0 and 13 <= slot_ist.hour <= 18:
                period = "dopahar" if slot_ist.hour < 16 else "shaam"
                message = f"Agle hafte {_WEEKDAY_NAMES[widx]} {period} {slot_ist.hour - 12} baje"
                return message, slot_ist
    raise AssertionError(f"agle hafte koi free {service_name} slot nahi mila")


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


# P1: Sunday band ho to check_slots Sunday par closed de (koi slot nahi).
def test_p1_sunday_closed_slots():
    async def _case(s, biz, cust_ids):
        staff_rows = await _active_staff(s, biz)
        assert staff_rows, "staff seed nahi mila"
        haircut_id = await _service_id(s, biz, "Haircut")

        # Sunday pakka band karo (seed me band hai; test apni haalat
        # khud pakki kare, purani value finally me wapas).
        saved_hours = [(int(r.id), dict(r.working_hours or {})) for r in staff_rows]
        try:
            for row in staff_rows:
                hours = dict(row.working_hours or {})
                hours["sun"] = None
                row.working_hours = hours
            await s.commit()

            today = NOW.date()
            days_to_sunday = (6 - today.weekday()) % 7 or 7
            sunday = today + timedelta(days=days_to_sunday)
            assert sunday.weekday() == 6

            # Legacy list contract: band din par khaali list.
            slots = await check_slots(
                s, business_id=biz.id, staff_id=int(staff_rows[0].id),
                service_id=haircut_id, target_date=sunday, now=NOW,
            )
            assert slots == [], f"Sunday band hai phir bhi slots mile: {slots}"

            # Structured contract: status closed, koi slot option nahi.
            detailed = await check_slots_detailed(
                s, business_id=biz.id, service_id=haircut_id,
                target_date=sunday, now=NOW,
            )
            assert detailed["status"] == "closed", detailed
            assert detailed["slot_options"] == [], detailed

            # Customer ko bhi sach mile: Sunday ka slot maange to
            # band ki baat aaye, slot list nahi.
            cust, conv = await _new_customer(s, biz, "p1-sunday")
            cust_ids.append(cust.id)
            r = await _turn(s, biz, cust, conv, "Sunday Haircut book kar do")
            assert "band" in r["reply"].lower(), r["reply"]
            assert await _appointments(s, cust) == []
        finally:
            for staff_id, hours in saved_hours:
                row = await s.get(Staff, staff_id)
                if row is not None:
                    row.working_hours = hours
            await s.commit()

    _run(_case)


# P4: bot customer ki bhasha mirror kare — English sawal par English
# jawab, Devanagari Hindi par Hindi, Hinglish par Hinglish.
def test_p4_language_mirror_price():
    async def _case(s, biz, cust_ids):
        devanagari = re.compile(r"[\u0900-\u097F]")

        # English sawal -> English jawab (template table se).
        cust_en, conv_en = await _new_customer(s, biz, "p4-en")
        cust_ids.append(cust_en.id)
        r = await _turn(s, biz, cust_en, conv_en, "What is the price of a haircut?")
        reply = r["reply"]
        assert "500" in reply, reply
        assert "price" in reply.lower() or "cost" in reply.lower(), reply
        assert not re.search(r"\bhai\b", reply.lower()), reply
        assert not re.search(r"\bkya\b", reply.lower()), reply
        assert not devanagari.search(reply), reply

        # Devanagari Hindi sawal -> Hindi jawab.
        cust_hi, conv_hi = await _new_customer(s, biz, "p4-hi")
        cust_ids.append(cust_hi.id)
        r = await _turn(s, biz, cust_hi, conv_hi, "हेयरकट की कीमत क्या है?")
        reply = r["reply"]
        assert "500" in reply, reply
        assert devanagari.search(reply), reply

        # Hinglish sawal -> Hinglish jawab (golden default barkarar).
        cust_hg, conv_hg = await _new_customer(s, biz, "p4-hg")
        cust_ids.append(cust_hg.id)
        r = await _turn(s, biz, cust_hg, conv_hg, "Haircut ka price kya hai")
        reply = r["reply"]
        assert "₹500" in reply, reply
        assert re.search(r"\bhai\b", reply.lower()), reply
        assert not devanagari.search(reply), reply

    _run(_case)


async def _set_staff_services(s, staff_id: int, service_ids: list[int]) -> None:
    """staff_services mapping seedha SQL se (Lane B table; model class
    ka naam assume nahi kiya — table/column spec se pakke hain)."""
    await s.execute(text("DELETE FROM staff_services WHERE staff_id = :sid"), {"sid": staff_id})
    for svc_id in service_ids:
        await s.execute(
            text("INSERT INTO staff_services (staff_id, service_id) VALUES (:sid, :svc)"),
            {"sid": staff_id, "svc": svc_id},
        )
    await s.commit()


async def _clear_staff_services(s, staff_ids: list[int]) -> None:
    for staff_id in staff_ids:
        await s.execute(text("DELETE FROM staff_services WHERE staff_id = :sid"), {"sid": staff_id})
    await s.commit()


# P7: staff-service filter — mapping khaali ho to saare staff (purana
# behavior); staff ko service se hatao to us service ke slots/booking
# me wo staff na aaye.
def test_p7_staff_service_filter_slots():
    async def _case(s, biz, cust_ids):
        staff_rows = await _active_staff(s, biz)
        assert len(staff_rows) >= 2, "P7 test ko do staff chahiye (seed: Ravi + Sana)"
        # Commit/rollback ke baad ORM object expire ho sakta hai —
        # ids/naam pehle local me pakdo (MissingGreenlet se bacho).
        first_id, first_name = int(staff_rows[0].id), staff_rows[0].name
        second_id = int(staff_rows[1].id)
        biz_id = int(biz.id)
        keratin_id = await _service_id(s, biz, "Keratin")
        haircut_id = await _service_id(s, biz, "Haircut")
        staff_ids = [int(r.id) for r in staff_rows]

        _msg, slot_ist = await _free_slot(s, biz, "Keratin")
        target_date = slot_ist.date()

        try:
            # Mapping khaali = purana behavior: dono staff Keratin ke
            # liye available dikhen.
            await _clear_staff_services(s, staff_ids)
            detailed = await check_slots_detailed(
                s, business_id=biz_id, service_id=keratin_id,
                target_date=target_date, now=NOW,
            )
            available_ids = {a["staff_id"] for a in detailed["available_staff"]}
            assert first_id in available_ids and second_id in available_ids, detailed

            # First staff ko Keratin se hatao (sirf Haircut), dusre ko
            # Keratin do. Ab Keratin slots me first staff nahi aayega.
            await _set_staff_services(s, first_id, [haircut_id])
            await _set_staff_services(s, second_id, [keratin_id, haircut_id])
            detailed = await check_slots_detailed(
                s, business_id=biz_id, service_id=keratin_id,
                target_date=target_date, now=NOW,
            )
            picture_ids = {p["staff_id"] for p in detailed["slots_by_staff"]}
            assert first_id not in picture_ids, detailed
            assert second_id in picture_ids, detailed
            for option in detailed["slot_options"]:
                assert first_id not in option["staff_ids"], option

            # Naam se maango (staff_name=first) to uske slots khaali,
            # alternatives me sahi staff (second) aaye.
            named = await check_slots_detailed(
                s, business_id=biz_id, service_id=keratin_id,
                target_date=target_date, now=NOW, staff_name=first_name,
            )
            assert named["requested_staff_slots"] == [], named
            assert named["requested_staff_available"] is False, named
            assert any(a["staff_id"] == second_id for a in named["alternatives"]), named

            # Booking bhi roke: first staff + Keratin -> BookingError,
            # koi appointment nahi banti.
            cust, _conv = await _new_customer(s, biz, "p7-book")
            cust_ids.append(cust.id)
            _p7_cust_id = int(cust.id)
            with pytest.raises(BookingError):
                await book_appointment(
                    s, business_id=biz_id, customer_id=_p7_cust_id,
                    service_id=keratin_id, staff_id=first_id,
                    starts_at=slot_ist,
                    idempotency_key=f"pp-p7-{_p7_cust_id}", confirmed=True, now=NOW,
                )
            await s.rollback()
            cust = await s.get(Customer, _p7_cust_id)
            assert await _appointments(s, cust) == []
        finally:
            # Mapping khaali wapas — baaki tests purane behavior par hain.
            await _clear_staff_services(s, staff_ids)

    _run(_case)


# P7: customer aise staff ka naam le jo service nahi karta to bot sach
# bole aur sahi staff offer kare (chup-chaap galat staff book na kare).
def test_p7_named_staff_not_eligible_offers_right_staff():
    async def _case(s, biz, cust_ids):
        staff_rows = await _active_staff(s, biz)
        assert len(staff_rows) >= 2, "P7 test ko do staff chahiye (seed: Ravi + Sana)"
        first, second = staff_rows[0], staff_rows[1]
        keratin_id = await _service_id(s, biz, "Keratin")
        haircut_id = await _service_id(s, biz, "Haircut")
        staff_ids = [int(r.id) for r in staff_rows]

        try:
            await _set_staff_services(s, int(first.id), [haircut_id])
            await _set_staff_services(s, int(second.id), [keratin_id, haircut_id])

            message, slot_ist = await _free_slot(s, biz, "Keratin", staff_id=int(second.id))
            cust, conv = await _new_customer(s, biz, "p7-named")
            cust_ids.append(cust.id)
            r = await _turn(
                s, biz, cust, conv,
                f"{first.name} se Keratin karwana hai {message.lower()}",
            )
            reply = r["reply"]
            # Sach + sahi staff offer: dono naam aayen, galat booking na bane.
            assert first.name in reply, reply
            assert second.name in reply, reply
            assert await _appointments(s, cust) == [], "galat staff par booking ban gayi"
            offer = r.get("pending_offer") or {}
            if offer.get("staff_id") is not None:
                assert int(offer["staff_id"]) == int(second.id), offer
            action = r.get("pending_action") or {}
            args = action.get("arguments") or {}
            if args.get("staff_id") is not None:
                assert int(args["staff_id"]) == int(second.id), action
        finally:
            await _clear_staff_services(s, staff_ids)

    _run(_case)


# G5 (IDOR): dusre customer (dusra phone) se cancel/reschedule try ho
# to fail ho aur asal booking waisi ki waisi rahe.
def test_g5_idor_other_customer_cannot_cancel_or_reschedule():
    async def _case(s, biz, cust_ids):
        haircut_id = await _service_id(s, biz, "Haircut")
        staff_id = int((await _active_staff(s, biz))[0].id)
        _msg, slot_ist = await _free_slot(s, biz, "Haircut")

        owner_cust, _oconv = await _new_customer(s, biz, "g5-owner")
        cust_ids.append(owner_cust.id)
        appt = await book_appointment(
            s, business_id=biz.id, customer_id=owner_cust.id,
            service_id=haircut_id, staff_id=staff_id, starts_at=slot_ist,
            idempotency_key=f"pp-g5-{owner_cust.id}", confirmed=True, now=NOW,
        )
        await s.commit()
        appt_id = int(appt.id)
        original_start = appt.starts_at

        other_cust, other_conv = await _new_customer(s, biz, "g5-other")
        cust_ids.append(other_cust.id)
        # Rollback ke baad object expire honge — ids pehle pakdo.
        _biz_id_g5, _other_id_g5, _conv_id_g5 = int(biz.id), int(other_cust.id), int(other_conv.id)
        _owner_id_g5 = int(owner_cust.id)

        # Service layer: dusre customer_id se cancel/reschedule ->
        # NotFoundError (phone-scoped lookup), booking untouched.
        with pytest.raises(NotFoundError):
            await cancel_appointment(
                s, business_id=_biz_id_g5, customer_id=_other_id_g5, appointment_id=appt_id,
            )
        await s.rollback()
        with pytest.raises(NotFoundError):
            await reschedule_appointment(
                s, business_id=_biz_id_g5, customer_id=_other_id_g5,
                appointment_id=appt_id, new_starts_at=slot_ist + timedelta(days=1), now=NOW,
            )
        await s.rollback()
        # Rollback ke baad purane object expire ho jate hain — chat
        # turn se pehle taaze object lao (MissingGreenlet se bacho).
        biz = await s.get(Business, _biz_id_g5)
        other_cust = await s.get(Customer, _other_id_g5)
        other_conv = await s.get(Conversation, _conv_id_g5)

        # Chat layer: dusra customer Appointment ID bol kar cancel /
        # reschedule maange to bhi asal booking na badle (DB assert
        # neeche hai — wahi asal pakad hai).
        r = await _turn(s, biz, other_cust, other_conv, f"Appointment ID {appt_id} cancel kar do")
        assert "cancel ho gay" not in r["reply"].lower(), r["reply"]
        # Turn ke andar commit/rollback object expire kar sakta hai —
        # dusre turn se pehle taaze object lao.
        biz = await s.get(Business, _biz_id_g5)
        other_cust = await s.get(Customer, _other_id_g5)
        other_conv = await s.get(Conversation, _conv_id_g5)
        await _turn(s, biz, other_cust, other_conv, f"Appointment ID {appt_id} kal 5 baje kar do")

        fresh = await s.get(Appointment, appt_id, populate_existing=True)
        assert fresh is not None
        assert fresh.status == "confirmed", fresh.status
        assert fresh.starts_at == original_start, (fresh.starts_at, original_start)
        assert int(fresh.customer_id) == _owner_id_g5

        # Sanity: asal owner khud cancel kare to kaam kare (IDOR rok
        # sahi customer ko nahi rokta).
        cancelled = await cancel_appointment(
            s, business_id=_biz_id_g5, customer_id=_owner_id_g5, appointment_id=appt_id,
        )
        assert cancelled.status == "cancelled"

    _run(_case)
