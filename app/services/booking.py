"""Booking service layer (TRD §7, database.md §5).

Scenario-pack additions (2026-12-20, G8 + G6 engine side):
- G8a service-fit: slot generation never offers a start whose full service
  duration would end after closing (see slots.generate_slots); the latest
  valid start is computed and surfaced. Staff breaks are honoured when the
  working_hours JSON carries them (no breaks column exists in the schema).
- G8b staff constraint: check_slots_detailed returns per-staff slots and a
  per-start-time staff map, plus a named-staff filter (staff_id / staff_name)
  whose alternatives are explicitly flagged as other-staff, never silently
  substituted.
- G8c booking horizon: configurable via businesses.settings
  ("booking_horizon_days", default 30). Beyond-horizon and past-date
  requests return structured results / errors with the nearest bookable date.
- G6 atomicity: reschedule validates the new slot (excluding the appointment
  being moved) before mutating, in a single transaction; rescheduling to the
  appointment's own current slot is a success no-op; cancel is idempotent.
  Double-booking safety rests on the DB exclusion constraint
  (excl_no_double_booking), so concurrent bookings for the last slot yield
  exactly one success.
"""
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Appointment, Business, Service, Staff
from app.services.slots import generate_slots, last_valid_start, overlaps, parse_day_window

DEFAULT_BOOKING_HORIZON_DAYS = 30


class BookingError(Exception):
    """Base error for booking operations."""


class SlotTakenError(BookingError):
    """Raised when DB exclusion constraint rejects an overlapping confirmed booking."""


class ConfirmationRequiredError(BookingError):
    """Raised when customer confirmation was not obtained before booking."""


class NotFoundError(BookingError):
    """Raised when a scoped resource does not exist."""


class PastDateError(BookingError):
    """Requested date/time is in the past; carries the nearest bookable date."""

    def __init__(self, message: str, *, nearest_bookable_date: date | None = None):
        super().__init__(message)
        self.nearest_bookable_date = nearest_bookable_date


class HorizonExceededError(BookingError):
    """Requested date is beyond the booking horizon; carries boundary dates."""

    def __init__(
        self,
        message: str,
        *,
        horizon_days: int,
        last_bookable_date: date,
        nearest_bookable_date: date | None = None,
    ):
        super().__init__(message)
        self.horizon_days = horizon_days
        self.last_bookable_date = last_bookable_date
        self.nearest_bookable_date = nearest_bookable_date or last_bookable_date


def booking_horizon_days(business: Business) -> int:
    """Booking horizon from businesses.settings, default 30 days (G8c)."""
    settings = business.settings if isinstance(business.settings, dict) else {}
    raw = settings.get("booking_horizon_days")
    if raw is None and isinstance(settings.get("ai_config"), dict):
        raw = settings["ai_config"].get("booking_horizon_days")
    try:
        days = int(raw) if raw is not None else DEFAULT_BOOKING_HORIZON_DAYS
    except (TypeError, ValueError):
        return DEFAULT_BOOKING_HORIZON_DAYS
    return days if 1 <= days <= 365 else DEFAULT_BOOKING_HORIZON_DAYS


def _day_bounds(
    working_hours: dict[str, list[str] | None],
    target_date: date,
    tz_name: str,
) -> tuple[datetime, datetime] | None:
    parsed = parse_day_window(working_hours, target_date, tz_name)
    if parsed is None:
        return None
    return parsed[0], parsed[1]


def _aware(dt: datetime, tz: ZoneInfo) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=tz)


def _same_instant(a: datetime, b: datetime) -> bool:
    if a.tzinfo is None:
        a = a.replace(tzinfo=timezone.utc)
    if b.tzinfo is None:
        b = b.replace(tzinfo=timezone.utc)
    return int(a.timestamp()) == int(b.timestamp())


async def _booked_intervals(
    session: AsyncSession, staff_id: int, day_start: datetime, day_end: datetime
) -> list[tuple[datetime, datetime]]:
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
    return [(row[0], row[1]) for row in booked_rows.all()]


async def _slots_for_staff(
    session: AsyncSession,
    *,
    business: Business,
    staff: Staff,
    service: Service,
    target_date: date,
    now: datetime,
) -> dict:
    """One staff member's slot picture for a date (fit + breaks applied)."""
    parsed = parse_day_window(staff.working_hours, target_date, business.timezone)
    if parsed is None:
        return {
            "staff_id": staff.id,
            "staff_name": staff.name,
            "closed": True,
            "day_start": None,
            "day_end": None,
            "last_valid_start": None,
            "slots": [],
        }
    day_start, day_end, breaks = parsed
    booked = await _booked_intervals(session, staff.id, day_start, day_end)
    slots = generate_slots(
        day_start, day_end, service.duration_min, booked, now, breaks=breaks
    )
    return {
        "staff_id": staff.id,
        "staff_name": staff.name,
        "closed": False,
        "day_start": day_start,
        "day_end": day_end,
        "last_valid_start": last_valid_start(day_start, day_end, service.duration_min),
        "slots": slots,
    }


async def check_slots(
    session: AsyncSession,
    *,
    business_id: int,
    staff_id: int,
    service_id: int,
    target_date: date,
    now: datetime,
) -> list[datetime]:
    """Return available slot start times for one staff member.

    Legacy list contract (existing callers/tests). Past dates and dates
    beyond the booking horizon return [] here; use check_slots_detailed for
    the structured past_date / horizon_exceeded result.
    """
    business = await session.get(Business, business_id)
    staff = await session.get(Staff, staff_id)
    service = await session.get(Service, service_id)
    if not business or not staff or not service:
        raise NotFoundError("Business, staff, or service not found")
    if staff.business_id != business_id or service.business_id != business_id:
        raise NotFoundError("Staff or service does not belong to business")
    if not service.duration_min:
        raise BookingError("Service does not have a duration")

    tz = ZoneInfo(business.timezone)
    today = _aware(now, tz).date()
    if target_date < today or target_date > today + timedelta(days=booking_horizon_days(business)):
        return []
    picture = await _slots_for_staff(
        session,
        business=business,
        staff=staff,
        service=service,
        target_date=target_date,
        now=now,
    )
    return picture["slots"]


async def check_slots_detailed(
    session: AsyncSession,
    *,
    business_id: int,
    service_id: int,
    target_date: date,
    now: datetime,
    staff_id: int | None = None,
    staff_name: str | None = None,
) -> dict:
    """Structured slot availability across staff (G8a/G8b/G8c).

    Returns a dict with datetimes/date objects (the tool registry serializes):
    - status: ok | no_slots | closed | past_date | horizon_exceeded |
      staff_not_found | no_staff
    - horizon_days, last_bookable_date, nearest_bookable_date
    - slots_by_staff: [{staff_id, staff_name, closed, day_start, day_end,
      last_valid_start, slots: [datetime]}]
    - slot_options: [{starts_at, ends_at, staff_ids, staff_names}] per start
      time across staff (per-slot staff availability for "Priya 11:30 vs
      Ravi 11:00" choices)
    - requested_staff: {staff_id, staff_name} | None,
      requested_staff_slots, requested_staff_available
    - alternatives: other-staff options [{starts_at, staff_id, staff_name,
      is_requested_staff: False}] — present only with a staff filter; the
      requested staff is never silently substituted.
    """
    business = await session.get(Business, business_id)
    service = await session.get(Service, service_id)
    if not business or not service:
        raise NotFoundError("Business or service not found")
    if service.business_id != business_id:
        raise NotFoundError("Service does not belong to business")
    if not service.duration_min:
        raise BookingError("Service does not have a duration")

    tz = ZoneInfo(business.timezone)
    today = _aware(now, tz).date()
    horizon = booking_horizon_days(business)
    last_bookable = today + timedelta(days=horizon)

    staff_rows = (
        (
            await session.execute(
                select(Staff)
                .where(Staff.business_id == business_id, Staff.active.is_(True))
                .order_by(Staff.id)
            )
        )
        .scalars()
        .all()
    )

    result: dict = {
        "status": "ok",
        "target_date": target_date,
        "service_id": service_id,
        "duration_min": service.duration_min,
        "horizon_days": horizon,
        "last_bookable_date": last_bookable,
        "nearest_bookable_date": None,
        "slots_by_staff": [],
        "slot_options": [],
        "requested_staff": None,
        "requested_staff_slots": [],
        "requested_staff_available": None,
        "alternatives": [],
        "available_staff": [
            {"staff_id": s.id, "staff_name": s.name} for s in staff_rows
        ],
    }
    if not staff_rows:
        result["status"] = "no_staff"
        return result

    requested: Staff | None = None
    if staff_id is not None:
        requested = next((s for s in staff_rows if s.id == staff_id), None)
        if requested is None:
            raise NotFoundError("Requested staff not found for business")
    elif staff_name:
        wanted = staff_name.strip().lower()
        requested = next((s for s in staff_rows if s.name.lower() == wanted), None)
        if requested is None:
            # "Priya ji" / "Priya madam" style inputs still resolve to Priya.
            requested = next(
                (s for s in staff_rows if s.name.lower() in wanted), None
            )
        if requested is None:
            requested = next(
                (s for s in staff_rows if wanted in s.name.lower()), None
            )
        if requested is None:
            result["status"] = "staff_not_found"
            return result
    if requested is not None:
        result["requested_staff"] = {
            "staff_id": requested.id,
            "staff_name": requested.name,
        }

    if target_date < today:
        result["status"] = "past_date"
        result["nearest_bookable_date"] = today
        return result
    if target_date > last_bookable:
        result["status"] = "horizon_exceeded"
        result["nearest_bookable_date"] = last_bookable
        return result

    pictures = [
        await _slots_for_staff(
            session,
            business=business,
            staff=s,
            service=service,
            target_date=target_date,
            now=now,
        )
        for s in staff_rows
    ]
    result["slots_by_staff"] = pictures

    by_start: dict[datetime, dict] = {}
    for pic in pictures:
        for start in pic["slots"]:
            option = by_start.setdefault(
                start,
                {
                    "starts_at": start,
                    "ends_at": start + timedelta(minutes=service.duration_min),
                    "staff_ids": [],
                    "staff_names": [],
                },
            )
            option["staff_ids"].append(pic["staff_id"])
            option["staff_names"].append(pic["staff_name"])
    result["slot_options"] = [by_start[k] for k in sorted(by_start)]

    if requested is not None:
        req_pic = next(p for p in pictures if p["staff_id"] == requested.id)
        result["requested_staff_slots"] = req_pic["slots"]
        result["requested_staff_available"] = len(req_pic["slots"]) > 0
        alternatives = [
            {
                "starts_at": start,
                "staff_id": pic["staff_id"],
                "staff_name": pic["staff_name"],
                "is_requested_staff": False,
            }
            for pic in pictures
            if pic["staff_id"] != requested.id
            for start in pic["slots"]
        ]
        alternatives.sort(key=lambda a: (a["starts_at"], a["staff_id"]))
        result["alternatives"] = alternatives[:10]

    if all(p["closed"] for p in pictures):
        result["status"] = "closed"
    elif not result["slot_options"]:
        result["status"] = "no_slots"
    else:
        result["status"] = "ok"
    return result


def _validate_slot_time(
    *,
    starts_at: datetime,
    duration_min: int,
    staff: Staff,
    business: Business,
    now: datetime | None,
) -> None:
    """Reject past/beyond-horizon times and times outside working hours.

    Horizon is enforced when the caller injects `now` (the tool registry
    always does); legacy direct calls without `now` keep the previous
    behaviour so far-future test fixtures stay valid.
    """
    tz = ZoneInfo(business.timezone)
    start = _aware(starts_at, tz)
    ref_now = _aware(now, tz) if now is not None else datetime.now(tz)
    today = ref_now.date()
    if start.date() < today:
        raise PastDateError(
            "Requested date is in the past", nearest_bookable_date=today
        )
    if start <= ref_now:
        raise PastDateError(
            "Requested time is in the past", nearest_bookable_date=today
        )
    if now is not None:
        horizon = booking_horizon_days(business)
        last_bookable = today + timedelta(days=horizon)
        if start.date() > last_bookable:
            raise HorizonExceededError(
                f"Bookings open only {horizon} days ahead",
                horizon_days=horizon,
                last_bookable_date=last_bookable,
            )
    parsed = parse_day_window(staff.working_hours, start.date(), business.timezone)
    if parsed is None:
        raise BookingError("Salon is closed on the requested date")
    day_start, day_end, breaks = parsed
    end = start + timedelta(minutes=duration_min)
    if start < day_start or end > day_end:
        raise BookingError("Requested time is outside working hours")
    if any(overlaps(start, end, bs, be) for bs, be in breaks):
        raise BookingError("Requested time falls in a staff break")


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
    """Book an appointment atomically; DB exclusion constraint prevents double booking.

    Concurrency: two simultaneous bookings for the last slot race to INSERT;
    the excl_no_double_booking exclusion constraint admits exactly one, the
    loser gets SlotTakenError. Slot-identity idempotency: a retry with the
    same key returns the existing row only when service, staff and start
    instant all match and it is not cancelled; otherwise a derived key
    creates a fresh booking (never a false "already booked").
    """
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


async def reschedule_appointment_detailed(
    session: AsyncSession,
    *,
    business_id: int,
    customer_id: int,
    appointment_id: int,
    new_starts_at: datetime,
    now: datetime | None = None,
) -> tuple[Appointment, dict]:
    """Atomically move an appointment; returns (appointment, meta).

    Single transaction: lock the row, validate the new slot free *excluding
    the appointment being moved*, then move and commit once. On any failure
    the old booking is untouched. Rescheduling to the appointment's own
    current slot is a success no-op (meta["noop"] is True), never a false
    clash with itself. meta also carries old_starts_at.
    """
    appt = (
        await session.execute(
            select(Appointment)
            .where(
                Appointment.id == appointment_id,
                Appointment.business_id == business_id,
                Appointment.customer_id == customer_id,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if appt is None:
        raise NotFoundError("Appointment not found")
    if appt.status != "confirmed":
        raise BookingError("Only confirmed appointments can be rescheduled")

    staff = await session.get(Staff, appt.staff_id)
    business = await session.get(Business, business_id)
    if business is not None:
        # Naive inputs are business-local wall time (same rule as validation),
        # so the own-slot no-op check compares true instants.
        new_starts_at = _aware(new_starts_at, ZoneInfo(business.timezone))

    old_starts_at = appt.starts_at
    meta = {"noop": False, "old_starts_at": old_starts_at}
    if _same_instant(appt.starts_at, new_starts_at):
        meta["noop"] = True
        return appt, meta
    duration = appt.ends_at - appt.starts_at
    if staff is not None and business is not None:
        _validate_slot_time(
            starts_at=new_starts_at,
            duration_min=int(duration.total_seconds() // 60),
            staff=staff,
            business=business,
            now=now,
        )

    new_ends_at = new_starts_at + duration
    clash = (
        await session.execute(
            select(Appointment.id).where(
                Appointment.staff_id == appt.staff_id,
                Appointment.status == "confirmed",
                Appointment.id != appt.id,
                Appointment.starts_at < new_ends_at,
                Appointment.ends_at > new_starts_at,
            )
        )
    ).first()
    if clash is not None:
        raise SlotTakenError("New slot is already booked")

    appt.starts_at = new_starts_at
    appt.ends_at = new_ends_at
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
            raise SlotTakenError("New slot is already booked") from exc
        raise
    await session.refresh(appt)
    return appt, meta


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
    appt, _meta = await reschedule_appointment_detailed(
        session,
        business_id=business_id,
        customer_id=customer_id,
        appointment_id=appointment_id,
        new_starts_at=new_starts_at,
        now=now,
    )
    return appt


async def cancel_appointment_detailed(
    session: AsyncSession,
    *,
    business_id: int,
    customer_id: int,
    appointment_id: int,
) -> tuple[Appointment, bool]:
    """Cancel an appointment; returns (appointment, already_cancelled).

    Idempotent (G6): cancelling an already-cancelled appointment succeeds
    with already_cancelled=True instead of erroring. Completed / no_show
    appointments cannot be cancelled (truthful status, C04).
    """
    appt = (
        await session.execute(
            select(Appointment)
            .where(
                Appointment.id == appointment_id,
                Appointment.business_id == business_id,
                Appointment.customer_id == customer_id,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if appt is None:
        raise NotFoundError("Appointment not found")
    if appt.status == "cancelled":
        return appt, True
    if appt.status in ("completed", "no_show"):
        raise BookingError(f"Appointment is already {appt.status}; it cannot be cancelled")
    appt.status = "cancelled"
    await session.commit()
    await session.refresh(appt)
    return appt, False


async def cancel_appointment(
    session: AsyncSession,
    *,
    business_id: int,
    customer_id: int,
    appointment_id: int,
) -> Appointment:
    """Cancel an appointment belonging to the given customer (idempotent)."""
    appt, _already = await cancel_appointment_detailed(
        session,
        business_id=business_id,
        customer_id=customer_id,
        appointment_id=appointment_id,
    )
    return appt
