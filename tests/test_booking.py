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
from app.db.seed import seed_demo_salon
from app.services.booking import (
    ConfirmationRequiredError,
    NotFoundError,
    SlotTakenError,
    book_appointment,
    cancel_appointment,
    check_slots,
    reschedule_appointment,
)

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
                await seed_demo_salon(s)
                biz_count = (
                    await s.execute(
                        select(func.count(Business.id)).where(
                            Business.wa_phone_number_id == "demo_salon_phone_id"
                        )
                    )
                ).scalar_one()
                svc_count = (await s.execute(select(func.count(Service.id)))).scalar_one()
                staff_count = (await s.execute(select(func.count(Staff.id)))).scalar_one()
                assert biz_count == 1
                assert svc_count == 4
                assert staff_count == 2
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
