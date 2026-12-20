"""Area C scenario tests: G8 (service-fit / staff constraint / horizon) + G6 atomicity.

Staging file (2026-12-20 scenario pack) — copy into tests/ on the PC after
review. Style follows tests/test_booking.py: real Postgres, seed_demo_salon,
asyncio.run per test, frozen IST clock.

Catalog refs: B13 (service must fit before closing), B15 (named staff),
B16 (booking horizon), C02 (reschedule to own slot), C03 (atomic reschedule),
C04 (cancel truthful status), B12 (concurrent last slot).

Fix38 (2026-12-20): staff/service asserts pin named semantics only (seed
may carry extra roster rows — superset asserts, never exact roster sets),
and every test captures plain-int ids before service calls so a rollback
inside a rejected booking can never lazy-refresh ORM state
(MissingGreenlet).
"""
import asyncio
import uuid
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import get_settings
from app.db.models import Appointment, Business, Conversation, Customer, Service, Staff
from app.db.seed import seed_demo_salon
from app.services.booking import (
    BookingError,
    HorizonExceededError,
    PastDateError,
    SlotTakenError,
    book_appointment,
    cancel_appointment,
    cancel_appointment_detailed,
    check_slots,
    check_slots_detailed,
    reschedule_appointment,
    reschedule_appointment_detailed,
)
from app.services.slots import generate_slots, last_valid_start
from app.tools.registry import ToolContext, execute_tool

IST = ZoneInfo("Asia/Kolkata")
# Monday 21 Dec 2026, 09:00 IST (salon 10:00-19:00 Mon-Sat, Sunday closed).
NOW = datetime(2026, 12, 21, 9, 0, tzinfo=IST)
MONDAY = date(2026, 12, 21)


def _make_session_factory():
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    return engine, async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)


async def _get_demo_entities(session: AsyncSession) -> tuple[Business, dict[str, Service], dict[str, Staff]]:
    await seed_demo_salon(session)
    biz = (
        await session.execute(
            select(Business).where(Business.wa_phone_number_id == "demo_salon_phone_id")
        )
    ).scalar_one()
    services = {
        s.name: s
        for s in (
            await session.execute(select(Service).where(Service.business_id == biz.id))
        ).scalars().all()
    }
    staff = {
        s.name: s
        for s in (
            await session.execute(select(Staff).where(Staff.business_id == biz.id))
        ).scalars().all()
    }
    return biz, services, staff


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


async def _cleanup_customers(engine, customer_ids: list[int]) -> None:
    Session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with Session() as s:
        for cid in customer_ids:
            c = await s.get(Customer, cid)
            if c:
                await s.delete(c)
        await s.commit()


# ---------------------------------------------------------------- G8a fit

def test_g8a_generate_slots_never_offers_start_that_overruns_closing():
    day_start = datetime(2026, 12, 21, 10, 0, tzinfo=IST)
    day_end = datetime(2026, 12, 21, 19, 0, tzinfo=IST)
    # 60-min service, close 19:00 -> last start 18:00, never 18:30.
    slots60 = generate_slots(day_start, day_end, 60, [], NOW)
    assert slots60[-1] == datetime(2026, 12, 21, 18, 0, tzinfo=IST)
    assert datetime(2026, 12, 21, 18, 30, tzinfo=IST) not in slots60
    assert last_valid_start(day_start, day_end, 60) == datetime(2026, 12, 21, 18, 0, tzinfo=IST)
    # 90-min Keratin -> last start 17:30.
    slots90 = generate_slots(day_start, day_end, 90, [], NOW)
    assert slots90[-1] == datetime(2026, 12, 21, 17, 30, tzinfo=IST)
    # Service longer than the whole day -> no slots, no last start.
    assert generate_slots(day_start, day_end, 600, [], NOW) == []
    assert last_valid_start(day_start, day_end, 600) is None
    # Back-to-back is allowed (half-open): 11:00 right after 10:00-11:00.
    booked = [(datetime(2026, 12, 21, 10, 0, tzinfo=IST), datetime(2026, 12, 21, 11, 0, tzinfo=IST))]
    slots = generate_slots(day_start, day_end, 60, booked, NOW)
    assert datetime(2026, 12, 21, 11, 0, tzinfo=IST) in slots
    assert datetime(2026, 12, 21, 10, 0, tzinfo=IST) not in slots
    # Staff break 13:00-14:00 blocks 13:00, allows 14:00.
    breaks = [(datetime(2026, 12, 21, 13, 0, tzinfo=IST), datetime(2026, 12, 21, 14, 0, tzinfo=IST))]
    slots = generate_slots(day_start, day_end, 60, [], NOW, breaks=breaks)
    assert datetime(2026, 12, 21, 13, 0, tzinfo=IST) not in slots
    assert datetime(2026, 12, 21, 14, 0, tzinfo=IST) in slots


def test_g8a_keratin_slots_stop_at_last_valid_start():
    async def _run():
        engine, Session = _make_session_factory()
        try:
            async with Session() as s:
                biz, services, staff = await _get_demo_entities(s)
                keratin = services["Keratin"]  # 90 min
                assert keratin.duration_min == 90
                # Plain ints before any service call: a rejected booking
                # rolls back and expires ORM state (MissingGreenlet).
                biz_id, keratin_id, ravi_id = biz.id, keratin.id, staff["Ravi"].id
                detail = await check_slots_detailed(
                    s, business_id=biz_id, service_id=keratin_id,
                    target_date=MONDAY, now=NOW,
                )
                assert detail["status"] == "ok"
                last_start = datetime(2026, 12, 21, 17, 30, tzinfo=IST)
                for pic in detail["slots_by_staff"]:
                    assert pic["last_valid_start"] == last_start
                    assert all(slot <= last_start for slot in pic["slots"])
                # Legacy list contract obeys the same fit.
                legacy = await check_slots(
                    s, business_id=biz_id, staff_id=ravi_id,
                    service_id=keratin_id, target_date=MONDAY, now=NOW,
                )
                assert legacy and max(legacy) == last_start
                # Booking past the fit boundary is rejected server-side.
                cust = await _create_test_customer(s, biz_id)
                cust_id = cust.id
                with pytest.raises(BookingError):
                    await book_appointment(
                        s, business_id=biz_id, customer_id=cust_id,
                        service_id=keratin_id, staff_id=ravi_id,
                        starts_at=datetime(2026, 12, 21, 18, 0, tzinfo=IST),
                        idempotency_key=f"idem-{uuid.uuid4()}",
                        confirmed=True, now=NOW,
                    )
                await _cleanup_customers(engine, [cust_id])
        finally:
            await engine.dispose()

    asyncio.run(_run())


def test_g8a_staff_breaks_in_working_hours_are_respected():
    async def _run():
        engine, Session = _make_session_factory()
        break_staff_id = None
        try:
            async with Session() as s:
                biz, services, _staff = await _get_demo_entities(s)
                biz_id, haircut_id = biz.id, services["Haircut"].id
                hours = {d: ["10:00", "19:00"] for d in ("mon", "tue", "wed", "thu", "fri", "sat")}
                hours["breaks"] = {"mon": [["13:00", "14:00"]]}
                break_staff = Staff(business_id=biz_id, name="BreakTester", working_hours=hours)
                s.add(break_staff)
                await s.commit()
                await s.refresh(break_staff)
                break_staff_id = break_staff.id

                detail = await check_slots_detailed(
                    s, business_id=biz_id, service_id=haircut_id,
                    target_date=MONDAY, now=NOW, staff_id=break_staff_id,
                )
                slots = detail["requested_staff_slots"]
                assert datetime(2026, 12, 21, 13, 0, tzinfo=IST) not in slots
                assert datetime(2026, 12, 21, 13, 30, tzinfo=IST) not in slots
                assert datetime(2026, 12, 21, 14, 0, tzinfo=IST) in slots
        finally:
            if break_staff_id is not None:
                async with Session() as s:
                    row = await s.get(Staff, break_staff_id)
                    if row:
                        await s.delete(row)
                        await s.commit()
            await engine.dispose()

    asyncio.run(_run())


# ------------------------------------------------------------- G8b staff

def test_g8b_named_staff_filter_flags_other_staff_alternatives():
    async def _run():
        engine, Session = _make_session_factory()
        cust_ids: list[int] = []
        try:
            async with Session() as s:
                biz, services, staff = await _get_demo_entities(s)
                # Plain ints up front: commits/rollbacks inside the service
                # calls below must never trigger a lazy ORM refresh
                # (MissingGreenlet). Seed may carry extra staff/services —
                # this test only pins Ravi/Sana semantics, never the roster.
                biz_id = biz.id
                haircut_id = services["Haircut"].id
                ravi_id, sana_id = staff["Ravi"].id, staff["Sana"].id
                cust = await _create_test_customer(s, biz_id)
                cust_id = cust.id
                cust_ids.append(cust_id)
                # Ravi busy at 11:00, Sana free (B15 shape).
                await book_appointment(
                    s, business_id=biz_id, customer_id=cust_id,
                    service_id=haircut_id, staff_id=ravi_id,
                    starts_at=datetime(2026, 12, 21, 11, 0, tzinfo=IST),
                    idempotency_key=f"idem-{uuid.uuid4()}",
                    confirmed=True, now=NOW,
                )

                detail = await check_slots_detailed(
                    s, business_id=biz_id, service_id=haircut_id,
                    target_date=MONDAY, now=NOW, staff_name="Ravi",
                )
                assert detail["requested_staff"]["staff_id"] == ravi_id
                assert detail["requested_staff"]["staff_name"] == "Ravi"
                assert datetime(2026, 12, 21, 11, 0, tzinfo=IST) not in detail["requested_staff_slots"]
                # Sana 11:00 appears ONLY as a flagged alternative.
                sana_11 = [
                    a for a in detail["alternatives"]
                    if a["staff_id"] == sana_id and a["starts_at"] == datetime(2026, 12, 21, 11, 0, tzinfo=IST)
                ]
                assert len(sana_11) == 1 and sana_11[0]["is_requested_staff"] is False
                # Per-slot staff map: at 11:00 the requested staff (Ravi) is
                # out and Sana is in. Other roster staff may also be free —
                # the semantic pin is Ravi-out / Sana-in, not an exact set.
                opt_11 = next(
                    o for o in detail["slot_options"]
                    if o["starts_at"] == datetime(2026, 12, 21, 11, 0, tzinfo=IST)
                )
                assert "Sana" in opt_11["staff_names"]
                assert "Ravi" not in opt_11["staff_names"]
                # "Sana ji" resolves to Sana.
                detail2 = await check_slots_detailed(
                    s, business_id=biz_id, service_id=haircut_id,
                    target_date=MONDAY, now=NOW, staff_name="Sana ji",
                )
                assert detail2["requested_staff"]["staff_id"] == sana_id
                # Unknown staff name -> structured staff_not_found, no silent pick.
                detail3 = await check_slots_detailed(
                    s, business_id=biz_id, service_id=haircut_id,
                    target_date=MONDAY, now=NOW, staff_name="Priya",
                )
                assert detail3["status"] == "staff_not_found"
                available_names = {a["staff_name"] for a in detail3["available_staff"]}
                assert {"Ravi", "Sana"} <= available_names
                assert "Priya" not in available_names
                # No filter: slot_options carry every staff per start time.
                detail4 = await check_slots_detailed(
                    s, business_id=biz_id, service_id=haircut_id,
                    target_date=MONDAY, now=NOW,
                )
                opt_10 = next(
                    o for o in detail4["slot_options"]
                    if o["starts_at"] == datetime(2026, 12, 21, 10, 0, tzinfo=IST)
                )
                assert {"Ravi", "Sana"} <= set(opt_10["staff_names"])
        finally:
            await _cleanup_customers(engine, cust_ids)
            await engine.dispose()

    asyncio.run(_run())


# ------------------------------------------------------------ G8c horizon

def test_g8c_horizon_and_past_date_are_structured():
    async def _run():
        engine, Session = _make_session_factory()
        cust_ids: list[int] = []
        try:
            async with Session() as s:
                biz, services, staff = await _get_demo_entities(s)
                # Plain ints before the raises blocks: the first rejected
                # booking rolls back, so ORM attrs must not be read after it.
                biz_id = biz.id
                haircut_id, ravi_id = services["Haircut"].id, staff["Ravi"].id
                # Default horizon 30 days: today+45 is beyond it.
                far = MONDAY + timedelta(days=45)
                detail = await check_slots_detailed(
                    s, business_id=biz_id, service_id=haircut_id,
                    target_date=far, now=NOW,
                )
                assert detail["status"] == "horizon_exceeded"
                assert detail["horizon_days"] == 30
                assert detail["nearest_bookable_date"] == MONDAY + timedelta(days=30)
                assert detail["last_bookable_date"] == MONDAY + timedelta(days=30)
                assert detail["slot_options"] == []
                # Past date.
                detail_past = await check_slots_detailed(
                    s, business_id=biz_id, service_id=haircut_id,
                    target_date=MONDAY - timedelta(days=1), now=NOW,
                )
                assert detail_past["status"] == "past_date"
                assert detail_past["nearest_bookable_date"] == MONDAY
                # Writes enforce the same rules with structured errors.
                cust = await _create_test_customer(s, biz_id)
                cust_id = cust.id
                cust_ids.append(cust_id)
                with pytest.raises(HorizonExceededError) as exc_info:
                    await book_appointment(
                        s, business_id=biz_id, customer_id=cust_id,
                        service_id=haircut_id, staff_id=ravi_id,
                        starts_at=datetime.combine(far, datetime.min.time(), tzinfo=IST).replace(hour=11),
                        idempotency_key=f"idem-{uuid.uuid4()}",
                        confirmed=True, now=NOW,
                    )
                assert exc_info.value.horizon_days == 30
                with pytest.raises(PastDateError):
                    await book_appointment(
                        s, business_id=biz_id, customer_id=cust_id,
                        service_id=haircut_id, staff_id=ravi_id,
                        starts_at=datetime(2026, 12, 21, 8, 0, tzinfo=IST),
                        idempotency_key=f"idem-{uuid.uuid4()}",
                        confirmed=True, now=NOW,
                    )
        finally:
            await _cleanup_customers(engine, cust_ids)
            await engine.dispose()

    asyncio.run(_run())


def test_g8c_horizon_is_configurable_from_business_settings():
    async def _run():
        engine, Session = _make_session_factory()
        try:
            async with Session() as s:
                biz, services, _staff = await _get_demo_entities(s)
                biz_id, haircut_id = biz.id, services["Haircut"].id
                original_settings = dict(biz.settings or {})
                try:
                    biz.settings = {**original_settings, "booking_horizon_days": 7}
                    await s.commit()
                    detail = await check_slots_detailed(
                        s, business_id=biz_id, service_id=haircut_id,
                        target_date=MONDAY + timedelta(days=10), now=NOW,
                    )
                    assert detail["status"] == "horizon_exceeded"
                    assert detail["horizon_days"] == 7
                    assert detail["last_bookable_date"] == MONDAY + timedelta(days=7)
                finally:
                    # Re-fetch by plain int: the in-memory biz may be expired
                    # if anything above rolled back (MissingGreenlet guard).
                    fresh_biz = await s.get(Business, biz_id)
                    if fresh_biz is not None:
                        fresh_biz.settings = original_settings
                        await s.commit()
        finally:
            await engine.dispose()

    asyncio.run(_run())


def test_g8_registry_check_slots_surfaces_staff_and_horizon_contract():
    async def _run():
        engine, Session = _make_session_factory()
        cust_ids: list[int] = []
        try:
            async with Session() as s:
                biz, services, staff = await _get_demo_entities(s)
                # Plain values before tool calls (tool runs commit rows;
                # ORM attrs must not be re-read afterwards).
                biz_id, biz_type = biz.id, biz.type
                keratin_id, haircut_id = services["Keratin"].id, services["Haircut"].id
                cust = await _create_test_customer(s, biz_id)
                cust_id = cust.id
                cust_ids.append(cust_id)
                conv = Conversation(customer_id=cust_id)
                s.add(conv)
                await s.commit()
                await s.refresh(conv)
                conv_id = conv.id
                ctx = ToolContext(
                    db=s, business_id=biz_id, business_type=biz_type,
                    customer_id=cust_id, conversation_id=conv_id,
                    run_id=f"run-{uuid.uuid4().hex[:8]}", now=NOW,
                )
                # confirmed=False: read-only tool, same as nodes.py call sites.
                res = await execute_tool(
                    ctx, role="booking", step_no=1, tool_name="check_slots",
                    raw_args={
                        "service_id": keratin_id,
                        "target_date": MONDAY.isoformat(),
                        "staff_name": "Ravi",
                    },
                    confirmed=False,
                )
                assert res["ok"] is True
                assert res["availability_status"] == "ok"
                assert res["requested_staff_name"] == "Ravi"
                assert res["requested_staff_available"] is True
                assert res["human_last_valid_start"] == "5:30 PM"
                assert res["horizon_days"] == 30
                assert res["slot_options"] and "staff_names" in res["slot_options"][0]
                assert all(a["is_requested_staff"] is False for a in res["alternatives"])
                assert "Last Keratin start: 5:30 PM" in res["human_summary"]

                res_far = await execute_tool(
                    ctx, role="booking", step_no=2, tool_name="check_slots",
                    raw_args={
                        "service_id": haircut_id,
                        "target_date": (MONDAY + timedelta(days=60)).isoformat(),
                    },
                    confirmed=False,
                )
                assert res_far["ok"] is True
                assert res_far["availability_status"] == "horizon_exceeded"
                assert res_far["nearest_bookable_date"] == (MONDAY + timedelta(days=30)).isoformat()
                assert "30 days ahead" in res_far["human_summary"]
        finally:
            await _cleanup_customers(engine, cust_ids)
            await engine.dispose()

    asyncio.run(_run())


# ------------------------------------------------------------------ G6

def test_g6_reschedule_to_filled_slot_keeps_old_booking_intact():
    async def _run():
        engine, Session = _make_session_factory()
        cust_ids: list[int] = []
        try:
            async with Session() as s:
                biz, services, staff = await _get_demo_entities(s)
                biz_id = biz.id
                haircut_id, ravi_id = services["Haircut"].id, staff["Ravi"].id
                c1 = await _create_test_customer(s, biz_id)
                c2 = await _create_test_customer(s, biz_id)
                c1_id, c2_id = c1.id, c2.id
                cust_ids += [c1_id, c2_id]
                slot_a = datetime(2026, 12, 22, 11, 0, tzinfo=IST)
                slot_b = datetime(2026, 12, 22, 12, 0, tzinfo=IST)
                appt_a = await book_appointment(
                    s, business_id=biz_id, customer_id=c1_id, service_id=haircut_id,
                    staff_id=ravi_id, starts_at=slot_a,
                    idempotency_key=f"idem-{uuid.uuid4()}", confirmed=True, now=NOW,
                )
                # Plain int before the raises block: SlotTakenError rolls
                # back, after which appt_a.id would lazy-refresh.
                appt_a_id = appt_a.id
                await book_appointment(
                    s, business_id=biz_id, customer_id=c2_id, service_id=haircut_id,
                    staff_id=ravi_id, starts_at=slot_b,
                    idempotency_key=f"idem-{uuid.uuid4()}", confirmed=True, now=NOW,
                )
                # Move A onto B's filled slot -> fails, A untouched (C03).
                with pytest.raises(SlotTakenError):
                    await reschedule_appointment(
                        s, business_id=biz_id, customer_id=c1_id,
                        appointment_id=appt_a_id, new_starts_at=slot_b, now=NOW,
                    )
                read_back = await s.get(Appointment, appt_a_id)
                assert read_back is not None
                assert read_back.status == "confirmed"
                assert read_back.starts_at == slot_a
        finally:
            await _cleanup_customers(engine, cust_ids)
            await engine.dispose()

    asyncio.run(_run())


def test_g6_reschedule_to_own_slot_is_success_noop():
    async def _run():
        engine, Session = _make_session_factory()
        cust_ids: list[int] = []
        try:
            async with Session() as s:
                biz, services, staff = await _get_demo_entities(s)
                biz_id = biz.id
                haircut_id, ravi_id = services["Haircut"].id, staff["Ravi"].id
                cust = await _create_test_customer(s, biz_id)
                cust_id = cust.id
                cust_ids.append(cust_id)
                slot = datetime(2026, 12, 22, 11, 0, tzinfo=IST)
                appt = await book_appointment(
                    s, business_id=biz_id, customer_id=cust_id,
                    service_id=haircut_id, staff_id=ravi_id,
                    starts_at=slot, idempotency_key=f"idem-{uuid.uuid4()}",
                    confirmed=True, now=NOW,
                )
                appt_id = appt.id
                moved, meta = await reschedule_appointment_detailed(
                    s, business_id=biz_id, customer_id=cust_id,
                    appointment_id=appt_id, new_starts_at=slot, now=NOW,
                )
                assert meta["noop"] is True
                assert moved.id == appt_id
                assert moved.status == "confirmed"
                assert moved.starts_at == slot
                # A real move still works afterwards.
                moved2, meta2 = await reschedule_appointment_detailed(
                    s, business_id=biz_id, customer_id=cust_id,
                    appointment_id=appt_id,
                    new_starts_at=datetime(2026, 12, 22, 12, 0, tzinfo=IST), now=NOW,
                )
                assert meta2["noop"] is False
                assert moved2.starts_at == datetime(2026, 12, 22, 12, 0, tzinfo=IST)
        finally:
            await _cleanup_customers(engine, cust_ids)
            await engine.dispose()

    asyncio.run(_run())


def test_g6_double_cancel_is_idempotent():
    async def _run():
        engine, Session = _make_session_factory()
        cust_ids: list[int] = []
        try:
            async with Session() as s:
                biz, services, staff = await _get_demo_entities(s)
                biz_id = biz.id
                haircut_id, ravi_id = services["Haircut"].id, staff["Ravi"].id
                cust = await _create_test_customer(s, biz_id)
                cust_id = cust.id
                cust_ids.append(cust_id)
                appt = await book_appointment(
                    s, business_id=biz_id, customer_id=cust_id,
                    service_id=haircut_id, staff_id=ravi_id,
                    starts_at=datetime(2026, 12, 22, 11, 0, tzinfo=IST),
                    idempotency_key=f"idem-{uuid.uuid4()}", confirmed=True, now=NOW,
                )
                appt_id = appt.id
                first, already1 = await cancel_appointment_detailed(
                    s, business_id=biz_id, customer_id=cust_id, appointment_id=appt_id,
                )
                assert first.status == "cancelled" and already1 is False
                second, already2 = await cancel_appointment_detailed(
                    s, business_id=biz_id, customer_id=cust_id, appointment_id=appt_id,
                )
                assert second.status == "cancelled" and already2 is True
                # Legacy wrapper also succeeds on repeat cancel.
                third = await cancel_appointment(
                    s, business_id=biz_id, customer_id=cust_id, appointment_id=appt_id,
                )
                assert third.status == "cancelled"
                # Completed appointments cannot be cancelled (C04 truthful status).
                appt2 = await book_appointment(
                    s, business_id=biz_id, customer_id=cust_id,
                    service_id=haircut_id, staff_id=ravi_id,
                    starts_at=datetime(2026, 12, 22, 12, 0, tzinfo=IST),
                    idempotency_key=f"idem-{uuid.uuid4()}", confirmed=True, now=NOW,
                )
                appt2_id = appt2.id
                appt2.status = "completed"
                await s.commit()
                with pytest.raises(BookingError):
                    await cancel_appointment(
                        s, business_id=biz_id, customer_id=cust_id, appointment_id=appt2_id,
                    )
        finally:
            await _cleanup_customers(engine, cust_ids)
            await engine.dispose()

    asyncio.run(_run())


def test_g6_concurrent_bookings_for_last_slot_exactly_one_wins():
    async def _run():
        engine, Session = _make_session_factory()
        cust_ids: list[int] = []
        try:
            async with Session() as s:
                biz, services, staff = await _get_demo_entities(s)
                cust = await _create_test_customer(s, biz.id)
                cust_ids.append(cust.id)
                biz_id, svc_id, staff_id, cust_id = biz.id, services["Haircut"].id, staff["Ravi"].id, cust.id
            target_slot = datetime(2026, 12, 23, 15, 0, tzinfo=IST)

            async def _attempt(i: int) -> str:
                async with Session() as s:
                    try:
                        await book_appointment(
                            s, business_id=biz_id, customer_id=cust_id,
                            service_id=svc_id, staff_id=staff_id,
                            starts_at=target_slot,
                            idempotency_key=f"race-{uuid.uuid4()}-{i}",
                            confirmed=True, now=NOW,
                        )
                        return "success"
                    except SlotTakenError:
                        return "slot_taken"

            results = await asyncio.gather(*[_attempt(i) for i in range(10)])
            assert results.count("success") == 1
            assert results.count("slot_taken") == 9
        finally:
            await _cleanup_customers(engine, cust_ids)
            await engine.dispose()

    asyncio.run(_run())


def test_g6_booking_idempotency_keeps_slot_identity():
    async def _run():
        engine, Session = _make_session_factory()
        cust_ids: list[int] = []
        try:
            async with Session() as s:
                biz, services, staff = await _get_demo_entities(s)
                biz_id = biz.id
                haircut_id, ravi_id = services["Haircut"].id, staff["Ravi"].id
                cust = await _create_test_customer(s, biz_id)
                cust_id = cust.id
                cust_ids.append(cust_id)
                key = f"idem-{uuid.uuid4()}"
                slot_a = datetime(2026, 12, 22, 11, 0, tzinfo=IST)
                slot_b = datetime(2026, 12, 22, 12, 0, tzinfo=IST)
                first = await book_appointment(
                    s, business_id=biz_id, customer_id=cust_id,
                    service_id=haircut_id, staff_id=ravi_id,
                    starts_at=slot_a, idempotency_key=key, confirmed=True, now=NOW,
                )
                first_id = first.id
                retry = await book_appointment(
                    s, business_id=biz_id, customer_id=cust_id,
                    service_id=haircut_id, staff_id=ravi_id,
                    starts_at=slot_a, idempotency_key=key, confirmed=True, now=NOW,
                )
                assert retry.id == first_id  # same slot + same key = same booking
                other_slot = await book_appointment(
                    s, business_id=biz_id, customer_id=cust_id,
                    service_id=haircut_id, staff_id=ravi_id,
                    starts_at=slot_b, idempotency_key=key, confirmed=True, now=NOW,
                )
                assert other_slot.id != first_id  # key reuse on another slot books fresh
                assert other_slot.starts_at == slot_b
        finally:
            await _cleanup_customers(engine, cust_ids)
            await engine.dispose()

    asyncio.run(_run())
