"""M1 Booking integration & 20-parallel concurrency tests (real Postgres)."""
import asyncio
import uuid
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import get_settings
from app.db.models import Appointment, Business, Customer, Service, Staff
from app.db.seed import SEED_SERVICES, SEED_STAFF, seed_demo_salon
from app.security.grounding import grounding_check
from app.services.booking import (
    BookingError,
    ConfirmationRequiredError,
    NotFoundError,
    SlotTakenError,
    book_appointment,
    cancel_appointment,
    check_slots,
    reschedule_appointment,
)
from app.services.slots import parse_hinglish_datetime

IST = ZoneInfo("Asia/Kolkata")


def _make_session_factory():
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    return engine, async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)


async def _get_demo_entities(session: AsyncSession) -> tuple[Business, Service, Staff]:
    await seed_demo_salon(session)
    biz = (
        await session.execute(
            select(Business).where(Business.wa_phone_number_id == "demo_salon_phone_id")
        )
    ).scalar_one()
    svc = (
        await session.execute(
            select(Service).where(Service.business_id == biz.id, Service.name == "Haircut")
        )
    ).scalar_one()
    staff = (
        await session.execute(
            select(Staff).where(Staff.business_id == biz.id, Staff.name == "Ravi")
        )
    ).scalar_one()
    return biz, svc, staff


async def _create_test_customer(session: AsyncSession, business_id: int) -> Customer:
    cust = Customer(
        business_id=business_id,
        wa_id=f"test_{uuid.uuid4().hex[:12]}",
        name="Test Customer",
    )
    session.add(cust)
    await session.commit()
    await session.refresh(cust)
    return cust


def test_seed_is_idempotent():
    async def _run():
        engine, Session = _make_session_factory()
        try:
            async with Session() as s:
                await seed_demo_salon(s)
                biz = (
                    await s.execute(
                        select(Business).where(
                            Business.wa_phone_number_id == "demo_salon_phone_id"
                        )
                    )
                ).scalar_one()

                async def _demo_counts():
                    # Naam sirf demo business ke — global count
                    # shared DB ke dusre businesses (golden category
                    # businesses ke "Mehta" staff jaise leftovers)
                    # se poison ho jata tha (full-suite F5: staff
                    # 3 == 2). Expected seed definitions se banta
                    # hai, stale literal se nahi (Hair Spa judne par
                    # bhi test sach rehta hai). List (set nahi) taaki
                    # duplicate seed row bhi pakdi jaye.
                    svc_names = sorted(
                        row[0]
                        for row in (
                            await s.execute(
                                select(Service.name).where(
                                    Service.business_id == biz.id
                                )
                            )
                        ).all()
                    )
                    staff_names = sorted(
                        row[0]
                        for row in (
                            await s.execute(
                                select(Staff.name).where(
                                    Staff.business_id == biz.id
                                )
                            )
                        ).all()
                    )
                    return svc_names, staff_names

                svc_before, staff_before = await _demo_counts()
                await seed_demo_salon(s)
                biz_count = (
                    await s.execute(
                        select(func.count(Business.id)).where(
                            Business.wa_phone_number_id == "demo_salon_phone_id"
                        )
                    )
                ).scalar_one()
                svc_after, staff_after = await _demo_counts()
                assert biz_count == 1
                # Idempotency exact: dusra seed kuch nahi jodta.
                assert svc_after == svc_before
                assert staff_after == staff_before
                # Seed rows exact definitions se: har seed naam
                # ek hi baar (duplicate nahi, missing nahi). Demo
                # business par koi aur test-row bachi ho to wo is
                # seed sach ko nahi badalti, isliye subset + seed
                # count exact hai, poora set literal nahi.
                seed_svc_names = [name for name, _, _ in SEED_SERVICES]
                assert [n for n in svc_after if n in seed_svc_names] == sorted(
                    seed_svc_names
                )
                assert [n for n in staff_after if n in SEED_STAFF] == sorted(
                    SEED_STAFF
                )
        finally:
            await engine.dispose()

    asyncio.run(_run())


def test_booking_flow_confirmation_and_idempotency():
    async def _run():
        engine, Session = _make_session_factory()
        cust_id = None
        try:
            async with Session() as s:
                biz, svc, staff = await _get_demo_entities(s)
                cust = await _create_test_customer(s, biz.id)
                cust_id = cust.id

                target_day = date(2030, 1, 7)  # Monday
                now = datetime(2030, 1, 7, 9, 0, tzinfo=IST)
                slots = await check_slots(
                    s,
                    business_id=biz.id,
                    staff_id=staff.id,
                    service_id=svc.id,
                    target_date=target_day,
                    now=now,
                )
                assert len(slots) > 0
                slot_10am = slots[0]

                with pytest.raises(ConfirmationRequiredError):
                    await book_appointment(
                        s,
                        business_id=biz.id,
                        customer_id=cust.id,
                        service_id=svc.id,
                        staff_id=staff.id,
                        starts_at=slot_10am,
                        idempotency_key=f"idem-{uuid.uuid4()}",
                        confirmed=False,
                    )

                idem_key = f"idem-{uuid.uuid4()}"
                appt1 = await book_appointment(
                    s,
                    business_id=biz.id,
                    customer_id=cust.id,
                    service_id=svc.id,
                    staff_id=staff.id,
                    starts_at=slot_10am,
                    idempotency_key=idem_key,
                    confirmed=True,
                )
                appt2 = await book_appointment(
                    s,
                    business_id=biz.id,
                    customer_id=cust.id,
                    service_id=svc.id,
                    staff_id=staff.id,
                    starts_at=slot_10am,
                    idempotency_key=idem_key,
                    confirmed=True,
                )
                assert appt1.id == appt2.id

                slots_after = await check_slots(
                    s,
                    business_id=biz.id,
                    staff_id=staff.id,
                    service_id=svc.id,
                    target_date=target_day,
                    now=now,
                )
                assert slot_10am not in slots_after
                assert slot_10am + timedelta(minutes=30) in slots_after
        finally:
            if cust_id is not None:
                async with Session() as s:
                    c = await s.get(Customer, cust_id)
                    if c:
                        await s.delete(c)
                        await s.commit()
            await engine.dispose()

    asyncio.run(_run())


def test_reschedule_and_cancel_scoped_to_customer():
    async def _run():
        engine, Session = _make_session_factory()
        cust1_id = cust2_id = None
        try:
            async with Session() as s:
                biz, svc, staff = await _get_demo_entities(s)
                c1 = await _create_test_customer(s, biz.id)
                c2 = await _create_test_customer(s, biz.id)
                cust1_id, cust2_id = c1.id, c2.id

                slot_a = datetime(2030, 1, 8, 11, 0, tzinfo=IST)
                slot_b = datetime(2030, 1, 8, 12, 0, tzinfo=IST)
                appt = await book_appointment(
                    s,
                    business_id=biz.id,
                    customer_id=c1.id,
                    service_id=svc.id,
                    staff_id=staff.id,
                    starts_at=slot_a,
                    idempotency_key=f"idem-{uuid.uuid4()}",
                    confirmed=True,
                )

                with pytest.raises(NotFoundError):
                    await reschedule_appointment(
                        s,
                        business_id=biz.id,
                        customer_id=c2.id,
                        appointment_id=appt.id,
                        new_starts_at=slot_b,
                    )

                with pytest.raises(NotFoundError):
                    await cancel_appointment(
                        s,
                        business_id=biz.id,
                        customer_id=c2.id,
                        appointment_id=appt.id,
                    )

                rescheduled = await reschedule_appointment(
                    s,
                    business_id=biz.id,
                    customer_id=c1.id,
                    appointment_id=appt.id,
                    new_starts_at=slot_b,
                )
                assert rescheduled.starts_at == slot_b

                cancelled = await cancel_appointment(
                    s,
                    business_id=biz.id,
                    customer_id=c1.id,
                    appointment_id=appt.id,
                )
                assert cancelled.status == "cancelled"
        finally:
            async with Session() as s:
                for cid in (cust1_id, cust2_id):
                    if cid is not None:
                        c = await s.get(Customer, cid)
                        if c:
                            await s.delete(c)
                await s.commit()
            await engine.dispose()

    asyncio.run(_run())


def test_20_parallel_bookings_only_one_succeeds():
    async def _run():
        engine, Session = _make_session_factory()
        cust_id = None
        try:
            async with Session() as s:
                biz, svc, staff = await _get_demo_entities(s)
                cust = await _create_test_customer(s, biz.id)
                cust_id = cust.id
                biz_id, svc_id, staff_id = biz.id, svc.id, staff.id

            target_slot = datetime(2030, 1, 9, 15, 0, tzinfo=IST)

            async def _attempt(i: int) -> str:
                async with Session() as s:
                    try:
                        await book_appointment(
                            s,
                            business_id=biz_id,
                            customer_id=cust_id,
                            service_id=svc_id,
                            staff_id=staff_id,
                            starts_at=target_slot,
                            idempotency_key=f"race-{uuid.uuid4()}-{i}",
                            confirmed=True,
                        )
                        return "success"
                    except SlotTakenError:
                        return "slot_taken"

            results = await asyncio.gather(*[_attempt(i) for i in range(20)])
            assert results.count("success") == 1
            assert results.count("slot_taken") == 19
        finally:
            if cust_id is not None:
                async with Session() as s:
                    c = await s.get(Customer, cust_id)
                    if c:
                        await s.delete(c)
                        await s.commit()
            await engine.dispose()

    asyncio.run(_run())


def test_hinglish_variants_and_ambiguous_weekday():
    now = datetime(2026, 12, 19, 10, 0, tzinfo=IST)

    # 1. "kal 1 baje dopahar" -> 20 Dec 13:00 IST
    p1 = parse_hinglish_datetime("Date kal 1 baje dopahar mai", now)
    assert not p1.ambiguous
    assert p1.target_date == date(2026, 12, 20)
    assert p1.starts_at == datetime(2026, 12, 20, 13, 0, tzinfo=IST)

    # 2. "parso shaam 5 baje" -> 21 Dec 17:00 IST
    p2 = parse_hinglish_datetime("parso shaam 5 baje", now)
    assert not p2.ambiguous
    assert p2.target_date == date(2026, 12, 21)
    assert p2.starts_at == datetime(2026, 12, 21, 17, 0, tzinfo=IST)

    # 3. "aaj 11 baje" -> 19 Dec 11:00 IST
    p3 = parse_hinglish_datetime("aaj 11 baje", now)
    assert not p3.ambiguous
    assert p3.target_date == date(2026, 12, 19)
    assert p3.starts_at == datetime(2026, 12, 19, 11, 0, tzinfo=IST)

    # 4. "kal subah 10 baje" -> 20 Dec 10:00 IST
    p_kal_subah = parse_hinglish_datetime("kal subah 10 baje", now)
    assert not p_kal_subah.ambiguous
    assert p_kal_subah.target_date == date(2026, 12, 20)
    assert p_kal_subah.starts_at == datetime(2026, 12, 20, 10, 0, tzinfo=IST)

    # 5. "agle hafte somvaar 11 baje" -> next week's Monday 11:00 IST
    p_next_mon = parse_hinglish_datetime("agle hafte somvaar 11 baje", now)
    assert not p_next_mon.ambiguous
    assert p_next_mon.target_date is not None
    assert p_next_mon.target_date.weekday() == 0
    assert p_next_mon.target_date > now.date() + timedelta(days=7)

    # 6. "Friday" -> G14 (2026-12-20 scenario pack): weekday ab
    # ambiguous clarification nahi deta — agla occurrence seedha
    # resolve hota hai aur confirm card poori date dikhata hai
    # (slots.py module docstring). now = Sat 19 Dec 2026, isliye
    # agla Friday = 25 Dec 2026. Samay nahi bola gaya, isliye
    # starts_at None rehta hai (time baad me pakka hoga).
    p4 = parse_hinglish_datetime("Friday ko slot hai?", now)
    assert p4.ambiguous is False
    assert p4.clarification_prompt is None
    assert p4.target_date == date(2026, 12, 25)
    assert p4.target_date.weekday() == 4  # Friday
    assert p4.starts_at is None

    # 6b. Weekday + samay -> wahi agla Friday, pakka starts_at.
    p4b = parse_hinglish_datetime("Friday 5 baje slot hai?", now)
    assert p4b.ambiguous is False
    assert p4b.target_date == date(2026, 12, 25)
    assert p4b.starts_at == datetime(2026, 12, 25, 17, 0, tzinfo=IST)


def test_book_rejects_past_closed_and_outside_hours():
    async def _run():
        engine, Session = _make_session_factory()
        cust_id = None
        try:
            async with Session() as s:
                biz, svc, staff = await _get_demo_entities(s)
                cust = await _create_test_customer(s, biz.id)
                cust_id = cust.id
                now = datetime(2030, 1, 7, 9, 0, tzinfo=IST)  # Monday 09:00

                # Past time (same day 08:00 < now)
                with pytest.raises(BookingError):
                    await book_appointment(
                        s,
                        business_id=biz.id,
                        customer_id=cust.id,
                        service_id=svc.id,
                        staff_id=staff.id,
                        starts_at=datetime(2030, 1, 7, 8, 0, tzinfo=IST),
                        idempotency_key=f"idem-{uuid.uuid4()}",
                        confirmed=True,
                        now=now,
                    )

                # Outside working hours (23:00)
                with pytest.raises(BookingError):
                    await book_appointment(
                        s,
                        business_id=biz.id,
                        customer_id=cust.id,
                        service_id=svc.id,
                        staff_id=staff.id,
                        starts_at=datetime(2030, 1, 7, 23, 0, tzinfo=IST),
                        idempotency_key=f"idem-{uuid.uuid4()}",
                        confirmed=True,
                        now=now,
                    )

                # Closed day (Sunday 2030-01-06)
                with pytest.raises(BookingError):
                    await book_appointment(
                        s,
                        business_id=biz.id,
                        customer_id=cust.id,
                        service_id=svc.id,
                        staff_id=staff.id,
                        starts_at=datetime(2030, 1, 6, 11, 0, tzinfo=IST),
                        idempotency_key=f"idem-{uuid.uuid4()}",
                        confirmed=True,
                        now=datetime(2030, 1, 5, 9, 0, tzinfo=IST),
                    )
        finally:
            if cust_id is not None:
                async with Session() as s:
                    c = await s.get(Customer, cust_id)
                    if c:
                        await s.delete(c)
                        await s.commit()
            await engine.dispose()

    asyncio.run(_run())


def test_grounding_negative_invented_price_blocked():
    # Invented price must still block (grounding is not weakened by the facts pack).
    bad = grounding_check("Haircut sirf ₹999 me ho jayega", ["Haircut (₹500) with Ravi"])
    assert bad.ok is False
    assert "999" in bad.invented

    good = grounding_check("Haircut ₹500 ka hai", ["Haircut (₹500) with Ravi"])
    assert good.ok is True
