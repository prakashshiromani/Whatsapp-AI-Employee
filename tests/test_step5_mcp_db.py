"""Step 5 DB tests — PC ke local DB par chalte hain.

Harness Step 4 wala pattern: apna business banao, aakhir me cascade
delete. Cloud/Neon URL dikhe to skip — tests sirf local DB par.

Migration j0k1l2m3n4o5 lagi honi chahiye (mcp_write audit event).

Chalana (PC, local DB, Step 4 ke baad):
    python -m pytest tests/test_step5_mcp_core.py tests/test_step5_mcp_db.py -q

"""
from __future__ import annotations

import asyncio
import os
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from urllib.parse import urlparse

import pytest

pytestmark = pytest.mark.skipif(
    urlparse(os.environ.get("DATABASE_URL", "")).hostname
    not in (None, "localhost", "127.0.0.1"),
    reason="DB tests sirf local DB par",
)


def test_mcp_read_write_aur_business_bandish():
    asyncio.run(_scenario())


async def _scenario():
    """Do business: ek ka token doosre ka data na dekhe, na badle."""
    from sqlalchemy import select

    from sqlalchemy.ext.asyncio import (
        AsyncSession, async_sessionmaker, create_async_engine)
    from sqlalchemy.pool import NullPool

    from app.config import get_settings
    from app.db.models import (
        Appointment, Business, Customer, SecurityEvent, Service, Staff,
    )
    from app.mcp_server.core import Identity, McpError
    from app.mcp_server.tools import (
        cancel_booking, create_booking, list_bookings, list_services,
    )

    # Apna NullPool engine, aakhir me isi loop me dispose:
    # global AsyncSessionLocal ka pool pehle loop ke connection
    # pakde rehta tha, loop band hone par "Task pending"
    # RuntimeError aata tha. Baaki DB tests bhi yahi karte hain.
    engine = create_async_engine(
        get_settings().database_url, poolclass=NullPool)
    session_factory = async_sessionmaker(
        bind=engine, class_=AsyncSession, expire_on_commit=False)
    try:
        await _run(session_factory, Business, Service, Staff,
                   Identity, McpError, cancel_booking,
                   create_booking, list_bookings, list_services,
                   SecurityEvent, select)
    finally:
        await engine.dispose()


async def _run(session_factory, Business, Service, Staff, Identity,
               McpError, cancel_booking, create_booking,
               list_bookings, list_services, SecurityEvent, select):
    async with session_factory() as db:
        biz_a = Business(name="MCP Test A", type="salon",
                         owner_wa_id="910000000001")
        biz_b = Business(name="MCP Test B", type="salon",
                         owner_wa_id="910000000002")
        db.add_all([biz_a, biz_b])
        await db.flush()
        svc_a = Service(business_id=biz_a.id, name="Keratin",
                        price_inr=Decimal("2500"), duration_min=120,
                        status="live")
        svc_draft = Service(business_id=biz_a.id, name="Keratin Draft",
                            price_inr=Decimal("2000"), status="draft")
        svc_b = Service(business_id=biz_b.id, name="Haircut",
                        price_inr=Decimal("500"), status="live")
        staff_a = Staff(business_id=biz_a.id, name="Ravi",
                        working_hours={})
        db.add_all([svc_a, svc_draft, svc_b, staff_a])
        await db.flush()
        # Ids locals me pakdo: create_booking ke andar wala rollback
        # (duplicate request_id par) saare objects expire kar deta hai,
        # uske baad svc_a.id jaisa sync access MissingGreenlet deta hai.
        biz_a_id, biz_b_id = biz_a.id, biz_b.id
        svc_a_id, svc_b_id, staff_a_id = svc_a.id, svc_b.id, staff_a.id
        await db.commit()
        id_a = Identity(business_id=biz_a_id,
                        scopes=frozenset({"read", "write"}))
        try:
            services = await list_services(db, id_a, {})
            names = [s["name"] for s in services["services"]]
            assert names == ["Keratin"]  # draft aur doosra business nahi
            assert services["services"][0]["price"] == "₹2,500"

            starts = datetime.now(timezone.utc) + timedelta(days=1)
            made = await create_booking(db, id_a, {
                "service_id": svc_a_id, "staff_id": staff_a_id,
                "customer_wa_id": "919876543210",
                "customer_name": "Test", "starts_at": starts,
                "request_id": "step5-test-1"})
            await db.commit()
            assert made["price"] == "₹2,500"

            # Wahi request_id dobara -> doosri booking nahi
            with pytest.raises(McpError):
                await create_booking(db, id_a, {
                    "service_id": svc_a_id, "staff_id": staff_a_id,
                    "customer_wa_id": "919876543210",
                    "starts_at": starts + timedelta(hours=3),
                    "request_id": "step5-test-1"})
            await db.rollback()

            # Doosre business ki service par booking nahi
            with pytest.raises(McpError):
                await create_booking(db, id_a, {
                    "service_id": svc_b_id, "staff_id": staff_a_id,
                    "customer_wa_id": "919876543210",
                    "starts_at": starts + timedelta(hours=5),
                    "request_id": "step5-test-2"})
            await db.rollback()

            # Booking kal ki hai (starts = now + 1 din), isliye range
            # aaj se 2 din aage tak rakho — sirf date_from doge to
            # list_bookings ek hi din dekhta hai aur list khali aayegi.
            bookings = await list_bookings(db, id_a, {
                "date_from": date.today(),
                "date_to": date.today() + timedelta(days=2),
                "limit": 50})
            assert len(bookings["bookings"]) == 1
            assert bookings["bookings"][0]["customer_phone"] == "****3210"

            cancelled = await cancel_booking(db, id_a, {
                "appointment_id": made["appointment_id"],
                "request_id": "step5-test-3"})
            await db.commit()
            assert cancelled["status"] == "cancelled"

            events = (await db.execute(select(SecurityEvent).where(
                SecurityEvent.business_id == biz_a_id,
                SecurityEvent.event_type == "mcp_write"))).scalars().all()
            assert len(events) == 2  # create + cancel audit
        finally:
            await db.rollback()
            for biz_id in (biz_a_id, biz_b_id):
                row = await db.get(Business, biz_id)
                if row is not None:
                    await db.delete(row)
            await db.commit()
