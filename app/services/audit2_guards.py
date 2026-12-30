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


# ------------------------------------------------- audit3-C chhutti
# warning chhed: band din par warning pehle se thi, par timing
# CHHOTA karne (10-7 se 10-5) aur staff break lagane par us
# samay ki aane wali booking bina warning ke bahar/break me
# phas jati thi. Teeno raaste (app/web/Help Bot) yahi helpers
# padhte hain — warning pehle, confirm ke baad hi save/apply,
# booking apne aap cancel/reschedule kabhi nahi hoti.

DAY_KEYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def _parse_hhmm(value) -> time | None:
    try:
        hh, mm = str(value).strip().split(":")[:2]
        return time(int(hh), int(mm))
    except (ValueError, TypeError, AttributeError):
        return None


def _window(value) -> tuple[time, time] | None:
    """Ek din ka (open, close) — list/dict dono shape."""
    if isinstance(value, (list, tuple)) and len(value) == 2:
        open_t, close_t = _parse_hhmm(value[0]), _parse_hhmm(value[1])
    elif isinstance(value, dict):
        open_t = _parse_hhmm(value.get("open") or value.get("start"))
        close_t = _parse_hhmm(value.get("close") or value.get("end"))
    else:
        return None
    if open_t is None or close_t is None or close_t <= open_t:
        return None
    return open_t, close_t


def staff_break_window(working_hours) -> tuple[time, time] | None:
    """working_hours["breaks"] ka pehla break (dashboard shape)."""
    breaks = (working_hours or {}).get("breaks") \
        if isinstance(working_hours, dict) else None
    if isinstance(breaks, (list, tuple)) and breaks:
        return _window(breaks[0])
    return None


async def _future_booking_rows(db: AsyncSession, business_id: int,
                               staff_id: int | None = None):
    q = (
        select(Appointment, Customer, Service, Staff)
        .join(Customer, Customer.id == Appointment.customer_id)
        .join(Service, Service.id == Appointment.service_id)
        .join(Staff, Staff.id == Appointment.staff_id)
        .where(Appointment.business_id == business_id,
               Appointment.status == "confirmed",
               Appointment.starts_at >= datetime.now(timezone.utc))
        .order_by(Appointment.starts_at))
    if staff_id is not None:
        q = q.where(Appointment.staff_id == staff_id)
    return (await db.execute(q)).all()


def _local_span(a, tz) -> tuple[str, time, time, bool]:
    """(day_key, start_time, end_time, ends_same_day) local me."""
    start = a.starts_at
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    end = a.ends_at or start
    if end.tzinfo is None:
        end = end.replace(tzinfo=timezone.utc)
    start_l, end_l = start.astimezone(tz), end.astimezone(tz)
    same_day = end_l.date() == start_l.date() or (
        end_l.time() == time.min
        and (end_l.date() - start_l.date()).days == 1)
    # Aadhi raat khatm hone wali booking ka ant din ka aakhir
    # hai, 00:00 nahi — warna band samay se pehle dikhegi.
    end_t = time.max if (same_day and end_l.time() == time.min
                         and end_l.date() != start_l.date()) \
        else end_l.time()
    return (DAY_KEYS[start_l.weekday()], start_l.time(),
            end_t, same_day)


def _hours_impact(rows, tz, old_hours, new_hours):
    """Band/shrink hue dinon me phasne wali booking.

    Sirf wahi booking warning degi jo pehle andar thi aur ab
    bahar hai — pehle se bahar wali (dirty) booking har save
    par shor nahi karegi. Pehle se band din dobara save karne
    par bhi warning nahi (band din wala purana niyam).
    """
    old = old_hours if isinstance(old_hours, dict) else {}
    new = new_hours if isinstance(new_hours, dict) else {}
    days: list[str] = []
    bookings: list[dict] = []
    for a, c, s, st in rows:
        day, start_t, end_t, same_day = _local_span(a, tz)
        old_w, new_w = _window(old.get(day)), _window(new.get(day))
        impact = None
        if new_w is None:
            if old_w is not None or not old:
                impact = "closed"
        elif old_w is not None:
            inside_old = same_day and start_t >= old_w[0] \
                and end_t <= old_w[1]
            outside_new = not same_day or start_t < new_w[0] \
                or end_t > new_w[1]
            if inside_old and outside_new:
                impact = "shrunk"
        if impact:
            if day not in days:
                days.append(day)
            shaped = _shape(a, c, s, st, tz)
            shaped["day"] = day
            shaped["impact"] = impact
            bookings.append(shaped)
    return [d for d in DAY_KEYS if d in days], bookings


async def hours_impact_bookings(
        db: AsyncSession, business_id: int, tz_name: str,
        old_hours, new_hours) -> tuple[list[str], list[dict]]:
    """Dukaan timing band/chhota karne se phasne wali booking."""
    tz = ZoneInfo(tz_name or "Asia/Kolkata")
    rows = await _future_booking_rows(db, business_id)
    return _hours_impact(rows, tz, old_hours, new_hours)


async def staff_hours_impact_bookings(
        db: AsyncSession, business_id: int, tz_name: str,
        staff_id: int, old_working, new_working,
) -> tuple[list[str], list[dict]]:
    """Staff timing chhota/weekly-off se phasne wali booking."""
    tz = ZoneInfo(tz_name or "Asia/Kolkata")
    rows = await _future_booking_rows(db, business_id, staff_id)
    return _hours_impact(rows, tz, old_working, new_working)


async def staff_break_impact_bookings(
        db: AsyncSession, business_id: int, tz_name: str,
        staff_id: int, break_start, break_end,
        old_break: tuple[time, time] | None = None,
) -> list[dict]:
    """Naye break samay me aane wali staff booking.

    Break waisa ka waisa dobara save ho to warning nahi —
    jo booking purane break me bhi phasti thi, wo nayi
    chetaavni nahi hai.
    """
    new_break = _window([break_start, break_end])
    if new_break is None:
        return []
    tz = ZoneInfo(tz_name or "Asia/Kolkata")
    rows = await _future_booking_rows(db, business_id, staff_id)
    bookings: list[dict] = []
    for a, c, s, st in rows:
        day, start_t, end_t, same_day = _local_span(a, tz)
        if not same_day:
            continue
        overlaps_new = start_t < new_break[1] \
            and end_t > new_break[0]
        overlaps_old = old_break is not None \
            and start_t < old_break[1] and end_t > old_break[0]
        if overlaps_new and not overlaps_old:
            shaped = _shape(a, c, s, st, tz)
            shaped["day"] = day
            shaped["impact"] = "break"
            bookings.append(shaped)
    return bookings
