"""Booking service layer (TRD §7, database.md §5)."""
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Appointment, Business, Service, Staff
from app.services.slots import generate_slots


class BookingError(Exception):
    """Base error for booking operations."""


class SlotTakenError(BookingError):
    """Raised when DB exclusion constraint rejects an overlapping confirmed booking."""


class ConfirmationRequiredError(BookingError):
    """Raised when customer confirmation was not obtained before booking."""


class NotFoundError(BookingError):
    """Raised when a scoped resource does not exist."""


def _day_bounds(
    working_hours: dict[str, list[str] | None],
    target_date: date,
    tz_name: str,
) -> tuple[datetime, datetime] | None:
    day_key = target_date.strftime("%a").lower()[:3]
    window = working_hours.get(day_key)
    if not window or len(window) != 2:
        return None
    tz = ZoneInfo(tz_name)
    start_h, start_m = map(int, window[0].split(":"))
    end_h, end_m = map(int, window[1].split(":"))
    return (
        datetime.combine(target_date, time(start_h, start_m), tzinfo=tz),
        datetime.combine(target_date, time(end_h, end_m), tzinfo=tz),
    )


async def check_slots(
    session: AsyncSession,
    *,
    business_id: int,
    staff_id: int,
    service_id: int,
    target_date: date,
    now: datetime,
) -> list[datetime]:
    """Return available slot start times from DB working hours minus confirmed bookings."""
    business = await session.get(Business, business_id)
    staff = await session.get(Staff, staff_id)
    service = await session.get(Service, service_id)
    if not business or not staff or not service:
        raise NotFoundError("Business, staff, or service not found")
    if staff.business_id != business_id or service.business_id != business_id:
        raise NotFoundError("Staff or service does not belong to business")
    if not service.duration_min:
        raise BookingError("Service does not have a duration")

    bounds = _day_bounds(staff.working_hours, target_date, business.timezone)
    if bounds is None:
        return []
    day_start, day_end = bounds

    booked_rows = await session.execute(
        text(
            """
            SELECT starts_at, ends_at
            FROM appointments
            WHERE staff_id = :staff_id
              AND status = 'confirmed'
              AND tstzrange(starts_at, ends_at) && tstzrange(:day_start, :day_end)
            ORDER BY starts_at
            """
        ),
        {"staff_id": staff_id, "day_start": day_start, "day_end": day_end},
    )
    booked = [(row[0], row[1]) for row in booked_rows.all()]
    return generate_slots(day_start, day_end, service.duration_min, booked, now)


def _validate_slot_time(
    *,
    starts_at: datetime,
    duration_min: int,
    staff: Staff,
    business: Business,
    now: datetime | None,
) -> None:
    """Reject past times and times outside working hours (server-side, LLM-proof)."""
    tz = ZoneInfo(business.timezone)
    start = starts_at if starts_at.tzinfo else starts_at.replace(tzinfo=tz)
    ref_now = now if now is not None else datetime.now(tz)
    if ref_now.tzinfo is None:
        ref_now = ref_now.replace(tzinfo=tz)
    if start <= ref_now:
        raise BookingError("Requested time is in the past")
    bounds = _day_bounds(staff.working_hours, start.date(), business.timezone)
    if bounds is None:
        raise BookingError("Salon is closed on the requested date")
    day_start, day_end = bounds
    if start < day_start or start + timedelta(minutes=duration_min) > day_end:
        raise BookingError("Requested time is outside working hours")


async def book_appointment(
    session: AsyncSession,
    *,
    business_id: int,
    customer_id: int,
    service_id: int,
    staff_id: int,
    starts_at: datetime,
    idempotency_key: str,
    confirmed: bool,
    now: datetime | None = None,
) -> Appointment:
    """Book an appointment atomically; DB exclusion constraint prevents double booking."""
    if not confirmed:
        raise ConfirmationRequiredError("Customer confirmation required before booking")

    existing = (
        await session.execute(
            select(Appointment).where(Appointment.idempotency_key == idempotency_key)
        )
    ).scalar_one_or_none()
    if existing is not None:
        if existing.business_id != business_id or existing.customer_id != customer_id:
            raise BookingError("Idempotency key belongs to another customer")
        # Wahi booking ki retry par purani row wapas (duplicate nahi).
        # Lekin key takra jaye aur purani row cancelled ho ya slot hi
        # alag ho, to nayi booking rukni nahi chahiye — derived key se
        # nayi row banti hai (golden run 1, F1: key me slot ki pehchan
        # na hone se dusri booking purana ID lauta rahi thi).
        def _same_instant(a: datetime, b: datetime) -> bool:
            if a.tzinfo is None:
                a = a.replace(tzinfo=timezone.utc)
            if b.tzinfo is None:
                b = b.replace(tzinfo=timezone.utc)
            return int(a.timestamp()) == int(b.timestamp())

        while existing is not None:
            if (
                existing.status != "cancelled"
                and existing.service_id == service_id
                and existing.staff_id == staff_id
                and _same_instant(existing.starts_at, starts_at)
            ):
                return existing
            idempotency_key = f"{idempotency_key}-r{existing.id}"
            existing = (
                await session.execute(
                    select(Appointment).where(
                        Appointment.idempotency_key == idempotency_key
                    )
                )
            ).scalar_one_or_none()
            if existing is not None and (
                existing.business_id != business_id
                or existing.customer_id != customer_id
            ):
                raise BookingError("Idempotency key belongs to another customer")

    service = await session.get(Service, service_id)
    staff = await session.get(Staff, staff_id)
    business = await session.get(Business, business_id)
    if not service or not staff or not business or service.business_id != business_id or staff.business_id != business_id:
        raise NotFoundError("Service or staff not found for business")
    if not service.duration_min:
        raise BookingError("Service has no duration_min")

    _validate_slot_time(
        starts_at=starts_at,
        duration_min=service.duration_min,
        staff=staff,
        business=business,
        now=now,
    )
    ends_at = starts_at + timedelta(minutes=service.duration_min)
    appt = Appointment(
        business_id=business_id,
        customer_id=customer_id,
        service_id=service_id,
        staff_id=staff_id,
        starts_at=starts_at,
        ends_at=ends_at,
        status="confirmed",
        idempotency_key=idempotency_key,
    )
    session.add(appt)
    try:
        await session.commit()
    except OperationalError as exc:
        await session.rollback()
        if "deadlock" in str(exc.orig).lower():
            raise SlotTakenError("Requested slot is already booked") from exc
        raise
    except IntegrityError as exc:
        await session.rollback()
        err_text = str(exc.orig).lower()
        if "excl_no_double_booking" in err_text or "exclusion" in err_text:
            raise SlotTakenError("Requested slot is already booked") from exc
        if "idempotency_key" in err_text:
            existing_retry = (
                await session.execute(
                    select(Appointment).where(Appointment.idempotency_key == idempotency_key)
                )
            ).scalar_one_or_none()
            if existing_retry is not None:
                return existing_retry
        raise

    # Read-back verify (TRD §7)
    verified = await session.get(Appointment, appt.id)
    if verified is None:
        raise BookingError("Appointment read-back verification failed")
    return verified


async def reschedule_appointment(
    session: AsyncSession,
    *,
    business_id: int,
    customer_id: int,
    appointment_id: int,
    new_starts_at: datetime,
    now: datetime | None = None,
) -> Appointment:
    """Reschedule an appointment belonging to the given customer."""
    appt = (
        await session.execute(
            select(Appointment).where(
                Appointment.id == appointment_id,
                Appointment.business_id == business_id,
                Appointment.customer_id == customer_id,
            )
        )
    ).scalar_one_or_none()
    if appt is None:
        raise NotFoundError("Appointment not found")
    if appt.status != "confirmed":
        raise BookingError("Only confirmed appointments can be rescheduled")

    staff = await session.get(Staff, appt.staff_id)
    business = await session.get(Business, business_id)
    if staff is not None and business is not None:
        _validate_slot_time(
            starts_at=new_starts_at,
            duration_min=int((appt.ends_at - appt.starts_at).total_seconds() // 60),
            staff=staff,
            business=business,
            now=now,
        )
    duration = appt.ends_at - appt.starts_at
    appt.starts_at = new_starts_at
    appt.ends_at = new_starts_at + duration
    try:
        await session.commit()
    except OperationalError as exc:
        await session.rollback()
        if "deadlock" in str(exc.orig).lower():
            raise SlotTakenError("Requested slot is already booked") from exc
        raise
    except IntegrityError as exc:
        await session.rollback()
        if "excl_no_double_booking" in str(exc.orig).lower():
            raise SlotTakenError("New slot is already booked") from exc
        raise
    await session.refresh(appt)
    return appt


async def cancel_appointment(
    session: AsyncSession,
    *,
    business_id: int,
    customer_id: int,
    appointment_id: int,
) -> Appointment:
    """Cancel an appointment belonging to the given customer."""
    appt = (
        await session.execute(
            select(Appointment).where(
                Appointment.id == appointment_id,
                Appointment.business_id == business_id,
                Appointment.customer_id == customer_id,
            )
        )
    ).scalar_one_or_none()
    if appt is None:
        raise NotFoundError("Appointment not found")
    appt.status = "cancelled"
    await session.commit()
    await session.refresh(appt)
    return appt
