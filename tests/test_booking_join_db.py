"""Booking JOIN + error_class guard DB tests — PC ke local DB par.

26 Dec 2026 latency2 matrix crash ka asal proof:
1. book_appointment asal DB par booking banaye (JOIN crash gaya).
2. _log_tool_call db_error / horizon_exceeded / past_date naam ke
   saath bhi tool_calls row likh de (constraint crash gaya), aur
   row me mapped naam (unknown / validation) dikhe.

Koi migration nahi. Chalana (PC, local DB; pehle
Remove-Item Env:DATABASE_URL):
    python -m pytest tests/test_booking_join_core.py tests/test_booking_join_db.py -q

Cloud/Neon URL dikhe to skip — tests sirf local DB par.
Sync wrappers hain, async def test_ ek bhi nahi.
"""
from __future__ import annotations

import asyncio
import os
import uuid
from datetime import datetime, time, timedelta
from decimal import Decimal
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import pytest

pytestmark = pytest.mark.skipif(
    urlparse(os.environ.get("DATABASE_URL", "")).hostname
    not in (None, "localhost", "127.0.0.1"),
    reason="DB tests sirf local DB par",
)

IST = ZoneInfo("Asia/Kolkata")
ALL_DAYS = {
    day: ["00:00", "23:59"]
    for day in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
}


async def _seed(db):
    from app.db.models import Business, Conversation, Customer, Service, Staff

    tag = uuid.uuid4().hex[:8]
    biz = Business(
        name=f"JoinFix Test {tag}", type="salon", timezone="Asia/Kolkata",
        owner_wa_id="910000000098", settings={},
    )
    db.add(biz)
    await db.flush()
    svc = Service(business_id=biz.id, name="Haircut",
                  price_inr=Decimal("500"), duration_min=30, status="live")
    staff = Staff(business_id=biz.id, name="Ravi", working_hours=dict(ALL_DAYS))
    cust = Customer(business_id=biz.id, wa_id=f"9198765{tag[:5]}",
                    name="Test Customer")
    db.add_all([svc, staff, cust])
    await db.flush()
    conv = Conversation(customer_id=cust.id, status="bot")
    db.add(conv)
    await db.commit()
    return biz, svc, staff, cust, conv, tag


async def _cleanup(db, biz_id):
    from sqlalchemy import delete

    from app.db.models import Business

    await db.execute(delete(Business).where(Business.id == biz_id))
    await db.commit()


def _run(scenario):
    """Sync wrapper: project me pytest-asyncio nahi hai."""

    async def _main():
        try:
            await scenario()
        finally:
            from app.db.connection import engine

            await engine.dispose()

    asyncio.run(_main())


def test_book_appointment_join_crash_nahi():
    _run(_scenario_book)


async def _scenario_book():
    from app.db.connection import AsyncSessionLocal
    from app.services.booking import book_appointment

    async with AsyncSessionLocal() as db:
        biz, svc, staff, cust, conv, tag = await _seed(db)
        try:
            now = datetime.now(IST)
            starts = datetime.combine(
                now.date() + timedelta(days=1), time(11, 0), tzinfo=IST
            )
            appt = await book_appointment(
                db,
                business_id=biz.id, customer_id=cust.id,
                service_id=svc.id, staff_id=staff.id,
                starts_at=starts, idempotency_key=f"joinfix-{tag}",
                confirmed=True, now=now,
            )
            assert appt.id is not None
            assert appt.status == "confirmed"
            assert int(appt.price_inr) == 500
        finally:
            await _cleanup(db, biz.id)


def test_log_tool_call_constraint_crash_nahi():
    _run(_scenario_log)


async def _scenario_log():
    from sqlalchemy import select

    from app.db.connection import AsyncSessionLocal
    from app.db.models import ToolCall
    from app.tools.registry import ToolContext, _log_tool_call

    async with AsyncSessionLocal() as db:
        biz, svc, staff, cust, conv, tag = await _seed(db)
        try:
            ctx = ToolContext(
                db=db, business_id=biz.id, business_type="salon",
                customer_id=cust.id, conversation_id=conv.id,
                run_id=f"joinfix-{tag}", now=datetime.now(IST),
            )
            cases = [
                ("db_error", "unknown"),
                ("horizon_exceeded", "validation"),
                ("past_date", "validation"),
                ("unknown", "unknown"),
                ("validation", "validation"),
            ]
            for step, (given, _expected) in enumerate(cases, start=1):
                await _log_tool_call(
                    ctx, step_no=step, tool_name="book_appointment",
                    input_data={}, output_summary="test", status="error",
                    error_class=given, verified=False, latency_ms=1,
                )
            rows = (
                await db.execute(
                    select(ToolCall)
                    .where(ToolCall.run_id == f"joinfix-{tag}")
                    .order_by(ToolCall.step_no)
                )
            ).scalars().all()
            assert [row.error_class for row in rows] == [
                expected for _given, expected in cases
            ]
        finally:
            await _cleanup(db, biz.id)
