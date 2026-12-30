"""Audit-2 16-19 guards (30 Dec 2026).

Chhutti/booked-staff band karne se pehle warning, future booking
Done band, duplicate service aur sane limit — teeno raaste
(app/web/Help Bot) yahi sach padhte hain.
"""
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Appointment, Customer, Service, Staff

from app.services.audit2_core import (  # noqa: F401
    MAX_SANE_DURATION_MIN,
    MAX_SANE_PRICE_INR,
    future_done_blocked,
    norm_service_name,
    sane_service_warning,
)


async def bookings_on_date(db: AsyncSession, business_id: int,
                           day: date, tz_name: str) -> list[dict]:
    tz = ZoneInfo(tz_name or "Asia/Kolkata")
    start = datetime.combine(day, time.min, tzinfo=tz)
    end = start + timedelta(days=1)
    rows = (await db.execute(
        select(Appointment, Customer, Service, Staff)
        .join(Customer, Customer.id == Appointment.customer_id)
        .join(Service, Service.id == Appointment.service_id)
        .join(Staff, Staff.id == Appointment.staff_id)
        .where(Appointment.business_id == business_id,
               Appointment.status == "confirmed",
               Appointment.starts_at >= start,
               Appointment.starts_at < end)
        .order_by(Appointment.starts_at))).all()
    return [_shape(a, c, s, st, tz) for a, c, s, st in rows]


async def upcoming_staff_bookings(db: AsyncSession, business_id: int,
                                  staff_id: int,
                                  tz_name: str) -> list[dict]:
    tz = ZoneInfo(tz_name or "Asia/Kolkata")
    rows = (await db.execute(
        select(Appointment, Customer, Service, Staff)
        .join(Customer, Customer.id == Appointment.customer_id)
        .join(Service, Service.id == Appointment.service_id)
        .join(Staff, Staff.id == Appointment.staff_id)
        .where(Appointment.business_id == business_id,
               Appointment.staff_id == staff_id,
               Appointment.status == "confirmed",
               Appointment.starts_at >= datetime.now(timezone.utc))
        .order_by(Appointment.starts_at))).all()
    return [_shape(a, c, s, st, tz) for a, c, s, st in rows]


def _shape(a, c, s, st, tz) -> dict:
    when = a.starts_at
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return {"id": int(a.id), "customer": c.name, "service": s.name,
            "staff": st.name,
            "when": when.astimezone(tz).strftime("%d %b %I:%M %p")}


def booking_list_text(bookings: list[dict], limit: int = 5) -> str:
    bits = [f"{b['customer']} ({b['service']}, {b['when']})"
            for b in bookings[:limit]]
    if len(bookings) > limit:
        bits.append(f"aur {len(bookings) - limit} aur")
    return "; ".join(bits)


async def duplicate_live_service(db: AsyncSession, business_id: int,
                                 name: str,
                                 exclude_id: int | None = None):
    # Collapsed-whitespace norm (audit-2): "Hair  Spa" (double
    # space) aur "hair spa" ek hi service hai. SQL lower(trim())
    # beech ka double space nahi dabata tha, isliye live list
    # Python me norm_service_name se milayi jati hai — wahi sach
    # jo Help Bot/PDF/migration ka hai. Live list chhoti hoti hai.
    wanted = norm_service_name(name)
    if not wanted:
        return None
    q = select(Service).where(
        Service.business_id == business_id,
        Service.status == "live")
    if exclude_id is not None:
        q = q.where(Service.id != exclude_id)
    rows = (await db.execute(q)).scalars().all()
    return next(
        (row for row in rows
         if norm_service_name(row.name) == wanted), None)
