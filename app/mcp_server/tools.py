"""M6 Step 5 — MCP tools ka DB hissa.

Nayi business logic nahi hai: wahi models, wahi usool jo dashboard
aur engine use karte hain.
- Har query identity.business_id se bandhi hai (server-injected).
- Services sirf status='live' + active — draft price bahar kabhi nahi
  (Step 4 ka usool yahan bhi).
- Booking price snapshot live service price se banta hai; client
  price/discount de hi nahi sakta (core.validate_args rokta hai).
- Double-booking DB exclusion constraint rokta hai; yahan sirf
  saaf galti me badalte hain.
- Har call SecurityEvent audit likhta hai. event_type 'mcp_tool_call'
  / 'mcp_write' ke liye check-constraint migration chahiye
  (migrations-draft/ dekho) — migration se pehle write gate band rakho.

PC par pakka karna hai: app.db.connection ka session factory naam
(get_db FastAPI dependency hai; yahan async context manager chahiye —
server.py me ek jagah bandha hai, wahi badalna padega agar naam alag
hua).
"""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    Appointment, Business, Customer, Lead, SecurityEvent, Service, Staff,
)
from app.mcp_server.core import (
    Identity, McpError, audit_payload, clean_output_text, mask_wa_id,
)

IST = ZoneInfo("Asia/Kolkata")


def _money(value: Decimal | int | None) -> str | None:
    if value is None:
        return None
    return f"₹{Decimal(value):,.0f}" if Decimal(value) == int(Decimal(value)) \
        else f"₹{Decimal(value):,.2f}"


async def _audit(db: AsyncSession, identity: Identity, tool: str,
                 ok: bool, detail: dict | None = None) -> None:
    spec_write = tool in ("create_booking", "cancel_booking")
    db.add(SecurityEvent(
        business_id=identity.business_id,
        event_type="mcp_write" if spec_write else "mcp_tool_call",
        severity="medium" if spec_write else "low",
        details=audit_payload(identity, tool, ok, detail),
    ))


async def _business(db: AsyncSession, identity: Identity) -> Business:
    biz = await db.get(Business, identity.business_id)
    if biz is None:
        raise McpError("not_found", "Business nahi mila.")
    return biz


# ------------------------------------------------------------------- read

async def business_info(db: AsyncSession, identity: Identity,
                        args: dict) -> dict[str, Any]:
    biz = await _business(db, identity)
    return {"name": clean_output_text(biz.name), "type": biz.type,
            "timezone": biz.timezone}


async def list_services(db: AsyncSession, identity: Identity,
                        args: dict) -> dict[str, Any]:
    rows = (await db.execute(
        select(Service).where(
            Service.business_id == identity.business_id,
            Service.status == "live", Service.active.is_(True),
        ).order_by(Service.name)
    )).scalars().all()
    return {"services": [{
        "id": s.id, "name": clean_output_text(s.name),
        "price": _money(s.offer_price_inr or s.price_inr),
        "list_price": _money(s.price_inr),
        "duration_min": s.duration_min,
    } for s in rows]}


async def list_staff(db: AsyncSession, identity: Identity,
                     args: dict) -> dict[str, Any]:
    rows = (await db.execute(
        select(Staff).where(Staff.business_id == identity.business_id,
                            Staff.active.is_(True)).order_by(Staff.name)
    )).scalars().all()
    return {"staff": [{"id": s.id, "name": clean_output_text(s.name)}
                      for s in rows]}


async def list_bookings(db: AsyncSession, identity: Identity,
                        args: dict) -> dict[str, Any]:
    start = datetime.combine(args["date_from"], time.min, IST)
    end_day = args.get("date_to") or args["date_from"]
    end = datetime.combine(end_day + timedelta(days=1), time.min, IST)
    stmt = (
        select(Appointment, Service, Staff, Customer)
        .join(Service, Appointment.service_id == Service.id)
        .join(Staff, Appointment.staff_id == Staff.id)
        .join(Customer, Appointment.customer_id == Customer.id)
        .where(Appointment.business_id == identity.business_id,
               Appointment.starts_at >= start.astimezone(timezone.utc),
               Appointment.starts_at < end.astimezone(timezone.utc))
        .order_by(Appointment.starts_at).limit(args["limit"])
    )
    if args.get("status"):
        stmt = stmt.where(Appointment.status == args["status"])
    rows = (await db.execute(stmt)).all()
    return {"bookings": [{
        "id": a.id, "service": clean_output_text(svc.name),
        "staff": clean_output_text(st.name),
        "customer": clean_output_text(cu.name),
        "customer_phone": mask_wa_id(cu.wa_id),
        "starts_at_ist": a.starts_at.astimezone(IST).isoformat(),
        "status": a.status,
        "price": _money(a.price_inr if a.price_inr is not None
                        else svc.price_inr),
    } for a, svc, st, cu in rows]}


async def list_leads(db: AsyncSession, identity: Identity,
                     args: dict) -> dict[str, Any]:
    stmt = (
        select(Lead, Customer)
        .join(Customer, Lead.customer_id == Customer.id)
        .where(Customer.business_id == identity.business_id)
        .order_by(Lead.updated_at.desc()).limit(args["limit"])
    )
    if args.get("stage"):
        stmt = stmt.where(Lead.stage == args["stage"])
    rows = (await db.execute(stmt)).all()
    return {"leads": [{
        "id": lead.id, "customer": clean_output_text(cu.name),
        "customer_phone": mask_wa_id(cu.wa_id),
        "interest": clean_output_text(lead.interest),
        "band": lead.score,  # hot/warm/cold hi hai, number nahi
        "stage": lead.stage,
    } for lead, cu in rows]}


async def today_report(db: AsyncSession, identity: Identity,
                       args: dict) -> dict[str, Any]:
    now_ist = datetime.now(IST)
    day_start = datetime.combine(now_ist.date(), time.min, IST)
    day_end = day_start + timedelta(days=1)
    week_end = day_start + timedelta(days=7)
    base = Appointment.business_id == identity.business_id

    async def _count(*where) -> int:
        return int((await db.execute(
            select(func.count(Appointment.id)).where(base, *where)
        )).scalar_one())

    collection = (await db.execute(
        select(func.coalesce(func.sum(Appointment.price_inr), 0)).where(
            base, Appointment.status.in_(("confirmed", "completed")),
            Appointment.starts_at >= day_start.astimezone(timezone.utc),
            Appointment.starts_at < day_end.astimezone(timezone.utc),
        ))).scalar_one()
    return {
        "date_ist": now_ist.date().isoformat(),
        "bookings_today": await _count(
            Appointment.starts_at >= day_start.astimezone(timezone.utc),
            Appointment.starts_at < day_end.astimezone(timezone.utc),
            Appointment.status.in_(("confirmed", "completed"))),
        "collection_today": _money(collection),
        "upcoming_7d": await _count(
            Appointment.status == "confirmed",
            Appointment.starts_at >= day_end.astimezone(timezone.utc),
            Appointment.starts_at < week_end.astimezone(timezone.utc)),
    }


# ------------------------------------------------------------------ write
# Dono write core.authorize ke do gate ke baad hi yahan aate hain.

async def create_booking(db: AsyncSession, identity: Identity,
                         args: dict) -> dict[str, Any]:
    svc = (await db.execute(select(Service).where(
        Service.id == args["service_id"],
        Service.business_id == identity.business_id,
        Service.status == "live", Service.active.is_(True),
    ))).scalar_one_or_none()
    if svc is None:
        raise McpError("not_found", "Service nahi mili ya live nahi hai.")
    staff = (await db.execute(select(Staff).where(
        Staff.id == args["staff_id"],
        Staff.business_id == identity.business_id,
        Staff.active.is_(True),
    ))).scalar_one_or_none()
    if staff is None:
        raise McpError("not_found", "Staff nahi mila.")
    starts_at: datetime = args["starts_at"]
    if starts_at < datetime.now(timezone.utc):
        raise McpError("bad_arg", "Booking beete samay me nahi banti.")
    duration = svc.duration_min or 60
    customer = (await db.execute(select(Customer).where(
        Customer.business_id == identity.business_id,
        Customer.wa_id == args["customer_wa_id"],
    ))).scalar_one_or_none()
    if customer is None:
        customer = Customer(business_id=identity.business_id,
                            wa_id=args["customer_wa_id"],
                            name=args.get("customer_name"))
        db.add(customer)
        await db.flush()
    price = int(svc.offer_price_inr or svc.price_inr)
    appt = Appointment(
        business_id=identity.business_id, customer_id=customer.id,
        service_id=svc.id, staff_id=staff.id, starts_at=starts_at,
        ends_at=starts_at + timedelta(minutes=duration),
        status="confirmed", price_inr=price, discount_inr=0,
        # Idempotency: wahi request_id dobara aaye to DB unique rokega,
        # do booking nahi banegi.
        idempotency_key=f"mcp:{identity.business_id}:{args['request_id']}",
    )
    db.add(appt)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise McpError("conflict",
                       "Ye slot bhara hai ya ye request pehle ho chuki hai.")
    await _audit(db, identity, "create_booking", True,
                 {"appointment_id": appt.id, "service_id": svc.id})
    # Step 7: MCP booking bhi Google sync queue me, usi
    # transaction me (commit caller ka hai).
    from app.services.google_connect import queue_google_sync

    await queue_google_sync(db, int(appt.id), commit=False)
    return {"appointment_id": appt.id, "service": clean_output_text(svc.name),
            "starts_at_ist": starts_at.astimezone(IST).isoformat(),
            "price": _money(price), "status": "confirmed"}


async def cancel_booking(db: AsyncSession, identity: Identity,
                         args: dict) -> dict[str, Any]:
    appt = (await db.execute(select(Appointment).where(
        Appointment.id == args["appointment_id"],
        Appointment.business_id == identity.business_id,
    ))).scalar_one_or_none()
    if appt is None:
        raise McpError("not_found", "Booking nahi mili.")
    if appt.status != "confirmed":
        raise McpError("conflict",
                       f"Booking pehle se {appt.status} hai.")
    appt.status = "cancelled"
    await _audit(db, identity, "cancel_booking", True,
                 {"appointment_id": appt.id})
    from app.services.google_connect import queue_google_sync

    await queue_google_sync(db, int(appt.id),
                            event="booking_cancelled", commit=False)
    return {"appointment_id": appt.id, "status": "cancelled"}


READ_TOOLS = {
    "business_info": business_info, "list_services": list_services,
    "list_staff": list_staff, "list_bookings": list_bookings,
    "list_leads": list_leads, "today_report": today_report,
}
WRITE_TOOLS = {"create_booking": create_booking,
               "cancel_booking": cancel_booking}
