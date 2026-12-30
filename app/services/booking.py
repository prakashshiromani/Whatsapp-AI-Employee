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

Engine pack (2026-12-21, WS-A):
- #1 customer overlap: a customer cannot hold two overlapping confirmed
  appointments in the same business (app-level pre-check +
  excl_no_customer_overlap DB constraint, half-open: touching is fine).
- #2 lead time / #8 buffer / #12 closed dates come from
  businesses.settings["booking"] via _booking_settings: slots are
  offered and validated with the same lead/buffer rules, and a closed
  date offers no slots and accepts no booking.
- #7 fixed 30-min grid in slots.generate_slots (GRID_MIN).
- C-14: inactive service/staff cannot be booked.
- F-7: book_multi_appointment books back-to-back services in one
  transaction (all-or-nothing).

Problems pack (2026-12-21):
- P7 staff-service mapping: slot generation + booking sirf usi
  staff ko milta hai jo wo service karta hai (staff_services
  mapping; mapping khaali/table na ho to saare active staff —
  purana behavior). Naam liya gaya ineligible staff
  requested_staff_eligible=False ke saath sach me aata hai.
- G5 IDOR: cancel/reschedule ka lookup hamesha (id, business_id,
  customer_id) teeno se bandha hai — customer_id server-injected
  identity (wa_id -> Customer row) se aata hai, customer ke bole
  hue Appointment ID se kabhi nahi. Dusre customer ka ID
  NotFoundError deta hai.
"""
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Appointment, Business, Service, Staff
from app.services.slots import (
    apply_staff_service_filter,
    generate_slots,
    last_valid_start,
    overlaps,
    parse_day_window,
)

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


DEFAULT_MIN_LEAD_MINUTES = 30
DEFAULT_BUFFER_MIN = 0


def _booking_settings(biz: Business) -> dict:
    """Booking rules from businesses.settings["booking"] (engine pack).

    Contract (dashboard workstream writes the same shape):
    ``{"min_lead_minutes": int (default 30), "buffer_min": int
    (default 0), "closed_dates": ["YYYY-MM-DD", ...]}``. Missing or
    malformed values fall back to the defaults; invalid closed-date
    entries are dropped so a bad settings row can never crash slot
    checks.
    """
    settings = biz.settings if isinstance(biz.settings, dict) else {}
    raw = settings.get("booking")
    raw = raw if isinstance(raw, dict) else {}

    def _minutes(key: str, default: int) -> int:
        try:
            value = int(raw.get(key, default))
        except (TypeError, ValueError):
            return default
        return value if 0 <= value <= 7 * 24 * 60 else default

    closed_dates: list[str] = []
    raw_closed = raw.get("closed_dates")
    if isinstance(raw_closed, (list, tuple)):
        for entry in raw_closed:
            if not isinstance(entry, str):
                continue
            try:
                closed_dates.append(date.fromisoformat(entry.strip()).isoformat())
            except ValueError:
                continue
    return {
        "min_lead_minutes": _minutes("min_lead_minutes", DEFAULT_MIN_LEAD_MINUTES),
        "buffer_min": _minutes("buffer_min", DEFAULT_BUFFER_MIN),
        "closed_dates": sorted(set(closed_dates)),
    }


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


async def staff_service_mapped_ids(
    session: AsyncSession, *, business_id: int, service_id: int
) -> set[int] | None:
    """Service ke liye mapped staff ids (P7 staff_services), ya None.

    None ka matlab: staff_services table abhi hai hi nahi, ya is
    service ke liye koi mapping row nahi hai — dono me purana
    behavior chalta hai (saare active staff eligible), taaki Lane B
    ki migration se pehle bhi engine sahi chale. Table ho aur
    service ke liye rows hon to sirf wahi staff eligible hain jo
    mapping me hain, is business ke hain aur active hain (mapped
    staff inactive ho jaye to set khaali ho sakta hai — wo sach hai,
    purana behavior nahi).

    Query shape (Lane B contract — table: staff_services(staff_id,
    service_id)):
      SELECT COUNT(*) FROM staff_services WHERE service_id = :sid
      SELECT ss.staff_id FROM staff_services ss
        JOIN staff s ON s.id = ss.staff_id
       WHERE ss.service_id = :sid AND s.business_id = :bid
         AND s.active = true
    Table na ho to to_regclass NULL deta hai aur hum None lauta
    dete hain — koi exception transaction ko kharab nahi karta.
    """
    # Latency pack 2: pehle to_regclass + COUNT + JOIN = 3 Neon
    # chakkar the. Ab ek hi query: table na ho to to_regclass NULL
    # aur baaki hisse chalte hi nahi (CASE guard); mapping khaali
    # ho to total=0 wali ek row; warna har mapped staff ki row.
    try:
        async with session.begin_nested():
            rows = (
                await session.execute(
                    text(
                        """
                        SELECT total, staff_id FROM (
                          SELECT COUNT(*) AS total, NULL::bigint AS staff_id
                          FROM staff_services WHERE service_id = :sid
                          UNION ALL
                          SELECT NULL, ss.staff_id
                          FROM staff_services ss
                          JOIN staff s ON s.id = ss.staff_id
                          WHERE ss.service_id = :sid
                            AND s.business_id = :bid
                            AND s.active = true
                        ) q
                        WHERE to_regclass('staff_services') IS NOT NULL
                        """
                    ),
                    {"sid": int(service_id), "bid": int(business_id)},
                )
            ).all()
    except Exception:
        # Table hai par shape alag/adhura hai — booking engine
        # mapping ke bina bhi chale (purana behavior), crash kabhi
        # nahi. Savepoint rollback se bahari transaction saaf rehta
        # hai.
        return None
    if not rows:
        return None
    total = next((r[0] for r in rows if r[0] is not None), 0)
    if not total:
        return None
    return {int(r[1]) for r in rows if r[1] is not None}


async def staff_eligible_for_service(
    session: AsyncSession, *, business_id: int, staff_id: int, service_id: int
) -> bool:
    """Staff ye service karta hai kya (P7). Mapping na ho to True."""
    mapped = await staff_service_mapped_ids(
        session, business_id=business_id, service_id=service_id
    )
    if mapped is None:
        return True
    return int(staff_id) in mapped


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


async def _booked_intervals_all_staff(
    session: AsyncSession, staff_ids: list[int], day_start: datetime, day_end: datetime
) -> dict[int, list[tuple[datetime, datetime]]]:
    """Latency pack 2: saare staff ke booked interval EK query me.

    Pehle har staff ka alag Neon chakkar tha (3 staff = 3 query).
    Sach wahi hai — confirmed appointments, wahi din-window.
    """
    if not staff_ids:
        return {}
    rows = await session.execute(
        text(
            """
            SELECT staff_id, starts_at, ends_at
            FROM appointments
            WHERE staff_id = ANY(:staff_ids)
              AND status = 'confirmed'
              AND tstzrange(starts_at, ends_at) && tstzrange(:day_start, :day_end)
            ORDER BY staff_id, starts_at
            """
        ),
        {"staff_ids": [int(i) for i in staff_ids], "day_start": day_start, "day_end": day_end},
    )
    out: dict[int, list[tuple[datetime, datetime]]] = {}
    for sid, starts, ends in rows.all():
        out.setdefault(int(sid), []).append((starts, ends))
    return out


async def _slots_for_staff(
    session: AsyncSession,
    *,
    business: Business,
    staff: Staff,
    service: Service,
    target_date: date,
    now: datetime,
    booked: list[tuple[datetime, datetime]] | None = None,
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
    if booked is None:
        booked = await _booked_intervals(session, staff.id, day_start, day_end)
    bset = _booking_settings(business)
    slots = generate_slots(
        day_start,
        day_end,
        service.duration_min,
        booked,
        now,
        breaks=breaks,
        min_lead_minutes=bset["min_lead_minutes"],
        buffer_min=bset["buffer_min"],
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
    # C-14 + audit2: draft/superseded/inactive service bookable
    # nahi — slots bhi nahi, naam/price kahin leak nahi hoga.
    if service.status != "live" or not service.active or not staff.active:
        return []
    # P7: staff ye service karta hi nahi to uske slots bhi nahi
    # (mapping na ho to purana behavior — saare staff eligible).
    if not await staff_eligible_for_service(
        session, business_id=business_id, staff_id=staff_id, service_id=service_id
    ):
        return []

    tz = ZoneInfo(business.timezone)
    today = _aware(now, tz).date()
    if target_date < today or target_date > today + timedelta(days=booking_horizon_days(business)):
        return []
    # #12 holiday: closed date par koi slot nahi.
    if target_date.isoformat() in _booking_settings(business)["closed_dates"]:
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
      staff_not_found | no_staff. A settings closed date (#12) returns
      status "closed" with holiday=True; an inactive service (C-14)
      returns "no_slots".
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
    - P7 staff-service mapping: slots sirf un staff ke bante hain jo
      service karte hain (mapping khaali ho to saare active staff).
      eligible_staff_ids / eligible_staff_names hamesha milte hain;
      available_staff bhi sirf eligible staff hai. Naam liya gaya
      staff service na karta ho to requested_staff_eligible=False,
      requested_staff_slots khaali, aur alternatives me eligible
      staff ke slots — bot sach bolkar sahi staff offer karega,
      chup-chaap switch kabhi nahi.
    """
    # Latency pack 2: business+service ek JOIN query me (2 chakkar -> 1).
    _bs = (
        await session.execute(
            select(Business, Service)
            .join(Service, Service.id == int(service_id))
            .where(Business.id == int(business_id))
        )
    ).first()
    business, service = (_bs[0], _bs[1]) if _bs else (None, None)
    if not business or not service:
        raise NotFoundError("Business or service not found")
    # Audit2 HIGH: dusre business ki ya draft/superseded service
    # is business ke liye hai hi nahi — naam/price/duration leak
    # band, slots bhi kabhi nahi. (Live par inactive service ka
    # purana no_slots jawab neeche waisa hi hai.)
    if service.business_id != business_id or service.status != "live":
        raise NotFoundError("Service not found for business")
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
    # P7: slot generation sirf service karne wale staff ke liye.
    # Naam-resolution phir bhi saare staff par hota hai taaki
    # ineligible naam liya gaya staff "staff_not_found" na bane —
    # sach ye hai ki wo staff hai, par ye service nahi karta.
    mapped_ids = await staff_service_mapped_ids(
        session, business_id=business_id, service_id=service_id
    )
    eligible_ids = apply_staff_service_filter(
        [int(s.id) for s in staff_rows], mapped_ids
    )
    eligible_rows = [s for s in staff_rows if int(s.id) in set(eligible_ids)]

    result: dict = {
        "status": "ok",
        "target_date": target_date,
        "service_id": service_id,
        "duration_min": service.duration_min,
        "horizon_days": horizon,
        "last_bookable_date": last_bookable,
        "nearest_bookable_date": None,
        "holiday": False,
        "slots_by_staff": [],
        "slot_options": [],
        "requested_staff": None,
        "requested_staff_slots": [],
        "requested_staff_available": None,
        "requested_staff_eligible": None,
        "alternatives": [],
        "eligible_staff_ids": eligible_ids,
        "eligible_staff_names": [s.name for s in eligible_rows],
        "available_staff": [
            {"staff_id": s.id, "staff_name": s.name} for s in eligible_rows
        ],
    }
    if not staff_rows:
        result["status"] = "no_staff"
        return result
    if not eligible_rows:
        # Mapping hai par saare mapped staff inactive hain — wajah
        # slot bhara hona nahi, staff na hona hai: no_staff saaf.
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
            # "Sana ji" / "Priya madam" style inputs still resolve —
            # par shabd (token) match se, substring se nahi.
            # Audit-2: substring match me chhota naam ("A", "Pri")
            # kisi bhi bade naam ke andar mil jata tha, isliye
            # unknown staff par staff_not_found ki jagah ok aa
            # sakta tha (order-dependent failure ki jad).
            wanted_tokens = set(wanted.split())
            requested = next(
                (s for s in staff_rows
                 if set(s.name.lower().split()) <= wanted_tokens),
                None,
            )
        if requested is None:
            requested = next(
                (s for s in staff_rows
                 if wanted_tokens <= set(s.name.lower().split())),
                None,
            )
        if requested is None:
            result["status"] = "staff_not_found"
            return result
    if requested is not None:
        result["requested_staff"] = {
            "staff_id": requested.id,
            "staff_name": requested.name,
        }
        # P7: naam liya gaya staff service karta hai ya nahi — ye
        # sach result me saaf jata hai taaki bot jhootha slot na de
        # aur sahi staff offer kare.
        result["requested_staff_eligible"] = int(requested.id) in set(eligible_ids)

    if target_date < today:
        result["status"] = "past_date"
        result["nearest_bookable_date"] = today
        return result
    if target_date > last_bookable:
        result["status"] = "horizon_exceeded"
        result["nearest_bookable_date"] = last_bookable
        return result
    # #12 holiday: closed date par koi slot nahi (booking layer par roka;
    # generate_slots ko holiday ka pata nahi hota).
    if target_date.isoformat() in _booking_settings(business)["closed_dates"]:
        result["status"] = "closed"
        result["holiday"] = True
        return result
    # C-14: inactive service bookable nahi.
    if not service.active:
        result["status"] = "no_slots"
        return result

    # P7: pictures sirf eligible staff ke — ineligible staff ke
    # slots slot_options/alternatives me kahin nahi aayenge.
    # Latency pack 2: booked interval saare eligible staff ke ek
    # query me; din-window pehle khule staff se (sabka window alag
    # ho sakta hai, isliye sabse chauda window lekar har staff ko
    # uske apne hisse diye jate hain — generate_slots window ke
    # bahar ke interval khud nazarandaz karta hai).
    _windows = [
        parse_day_window(s.working_hours, target_date, business.timezone)
        for s in eligible_rows
    ]
    _open = [w for w in _windows if w is not None]
    _booked_map: dict[int, list[tuple[datetime, datetime]]] = {}
    if _open:
        _booked_map = await _booked_intervals_all_staff(
            session,
            [int(s.id) for s in eligible_rows],
            min(w[0] for w in _open),
            max(w[1] for w in _open),
        )
    pictures = [
        await _slots_for_staff(
            session,
            business=business,
            staff=s,
            service=service,
            target_date=target_date,
            now=now,
            booked=_booked_map.get(int(s.id), []),
        )
        for s in eligible_rows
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
        if result["requested_staff_eligible"]:
            req_pic = next(p for p in pictures if p["staff_id"] == requested.id)
            result["requested_staff_slots"] = req_pic["slots"]
            result["requested_staff_available"] = len(req_pic["slots"]) > 0
        else:
            # P7: staff hai par ye service nahi karta — uske slots
            # khaali, alternatives me eligible staff ke slots (neeche
            # wala block pictures se banta hai, jo eligible-only hai).
            result["requested_staff_slots"] = []
            result["requested_staff_available"] = False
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


async def _lock_staff_for_booking(
    session: AsyncSession, staff_ids: list[int]
) -> None:
    """Buffer race band: staff-wise advisory xact lock.

    DB exclusion constraint sirf asal overlap rokta hai; buffer
    (do booking ke beech ka gap) app-level check hai — do
    concurrent booking buffer ke andar dono check pass karke
    insert ho sakti thi. Ek staff ki booking/reschedule
    transaction lock lekar overlap check + insert karegi, dusri
    commit tak rukegi aur phir taaza rows par check karegi.
    Lock transaction ke saath khud chhootta hai. Multi me ids
    sorted order me — deadlock ka raasta band.
    """
    try:
        dialect = session.get_bind().dialect.name
    except Exception:
        return
    if dialect != "postgresql":
        return
    for staff_id in sorted({int(s) for s in staff_ids}):
        await session.execute(
            text("SELECT pg_advisory_xact_lock(:k1, :k2)"),
            {"k1": 20261230, "k2": staff_id},
        )


async def _check_staff_overlap(
    session: AsyncSession,
    *,
    staff_id: int,
    starts_at: datetime,
    ends_at: datetime,
    buffer_min: int = 0,
    exclude_appointment_id: int | None = None,
    message: str = "Requested slot is already booked",
) -> None:
    """Reject when the staff member has a confirmed appointment within
    ``buffer_min`` minutes of [starts_at, ends_at) in either direction
    (engine pack #8). Half-open: with buffer 0, touching is allowed.
    The DB exclusion constraint remains the race-proof backstop.
    """
    buffer = timedelta(minutes=max(0, buffer_min))
    query = select(Appointment.id).where(
        Appointment.staff_id == staff_id,
        Appointment.status == "confirmed",
        Appointment.starts_at < ends_at + buffer,
        Appointment.ends_at > starts_at - buffer,
    )
    if exclude_appointment_id is not None:
        query = query.where(Appointment.id != exclude_appointment_id)
    clash = (await session.execute(query)).first()
    if clash is not None:
        raise SlotTakenError(message)


async def _check_customer_overlap(
    session: AsyncSession,
    *,
    business_id: int,
    customer_id: int,
    starts_at: datetime,
    ends_at: datetime,
    exclude_appointment_id: int | None = None,
) -> None:
    """Reject when the customer already holds a confirmed appointment
    overlapping [starts_at, ends_at) in this business (engine pack
    #1). Half-open: an appointment starting exactly when another
    ends is allowed. The excl_no_customer_overlap DB constraint is
    the race-proof backstop.
    """
    query = select(Appointment.id).where(
        Appointment.business_id == business_id,
        Appointment.customer_id == customer_id,
        Appointment.status == "confirmed",
        Appointment.starts_at < ends_at,
        Appointment.ends_at > starts_at,
    )
    if exclude_appointment_id is not None:
        query = query.where(Appointment.id != exclude_appointment_id)
    clash = (await session.execute(query)).first()
    if clash is not None:
        raise SlotTakenError("Customer already has an appointment at this time")


async def _validate_slot_time(
    session: AsyncSession,
    *,
    starts_at: datetime,
    duration_min: int,
    staff: Staff,
    business: Business,
    now: datetime | None,
    exclude_appointment_id: int | None = None,
    staff_clash_message: str = "Requested slot is already booked",
) -> None:
    """Reject past/too-soon/beyond-horizon/closed-date times and times
    outside working hours, in a staff break, or clashing with the
    staff member's confirmed appointments (buffer included).

    Horizon is enforced when the caller injects `now` (the tool registry
    always does); legacy direct calls without `now` keep the previous
    behaviour so far-future test fixtures stay valid. Lead time (#2)
    is measured from the same reference clock as the past check.
    ``exclude_appointment_id`` lets reschedule ignore the appointment
    being moved.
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
    bset = _booking_settings(business)
    lead = bset["min_lead_minutes"]
    if start < ref_now + timedelta(minutes=lead):
        raise PastDateError(
            f"Requested time is too soon; bookings need at least {lead} minutes lead time",
            nearest_bookable_date=today,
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
    # #12 holiday: closed date par booking bhi nahi banti.
    if start.date().isoformat() in bset["closed_dates"]:
        raise BookingError("Business is closed on the requested date")
    parsed = parse_day_window(staff.working_hours, start.date(), business.timezone)
    if parsed is None:
        raise BookingError("Salon is closed on the requested date")
    day_start, day_end, breaks = parsed
    end = start + timedelta(minutes=duration_min)
    if start < day_start or end > day_end:
        raise BookingError("Requested time is outside working hours")
    if any(overlaps(start, end, bs, be) for bs, be in breaks):
        raise BookingError("Requested time falls in a staff break")
    await _check_staff_overlap(
        session,
        staff_id=staff.id,
        starts_at=start,
        ends_at=end,
        buffer_min=bset["buffer_min"],
        exclude_appointment_id=exclude_appointment_id,
        message=staff_clash_message,
    )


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
    price_inr: int | None = None,
    discount_inr: int | None = None,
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

    # Latency pack 2: service+staff+business ek JOIN query me (3 -> 1).
    _ssb = (
        await session.execute(
            select(Service, Staff, Business)
            .select_from(Service)
            .join(Staff, Staff.id == int(staff_id))
            .join(Business, Business.id == int(business_id))
            .where(Service.id == int(service_id))
        )
    ).first()
    service, staff, business = (_ssb[0], _ssb[1], _ssb[2]) if _ssb else (None, None, None)
    if not service or not staff or not business or service.business_id != business_id or staff.business_id != business_id:
        raise NotFoundError("Service or staff not found for business")
    if not service.duration_min:
        raise BookingError("Service has no duration_min")
    # C-14 + audit2 HIGH: draft/superseded/inactive service par
    # booking kabhi nahi banti (business upar pakka ho chuka hai).
    if service.status != "live" or not service.active:
        raise BookingError("Service is not active")
    if not staff.active:
        raise BookingError("Staff member is not active")
    # P7: jo staff ye service karta hi nahi, uske naam booking
    # kabhi nahi banti — slot generation ka filter akela kaafi
    # nahi, booking par bhi pakki rok hai (LLM/forged args bhi
    # yahin rukenge). Mapping na ho to purana behavior.
    if not await staff_eligible_for_service(
        session, business_id=business_id, staff_id=staff_id, service_id=service_id
    ):
        raise BookingError(
            f"{staff.name} does not offer {service.name}; "
            "book with a staff member who does this service"
        )

    # Buffer race: overlap check + insert ek staff lock ke andar.
    await _lock_staff_for_booking(session, [int(staff_id)])
    await _validate_slot_time(
        session,
        starts_at=starts_at,
        duration_min=service.duration_min,
        staff=staff,
        business=business,
        now=now,
    )
    ends_at = starts_at + timedelta(minutes=service.duration_min)
    # #1: customer ke apne confirmed appointments se takraav par reject
    # (DB constraint race me bhi yahi rokta hai).
    tz = ZoneInfo(business.timezone)
    await _check_customer_overlap(
        session,
        business_id=business_id,
        customer_id=customer_id,
        starts_at=_aware(starts_at, tz),
        ends_at=_aware(ends_at, tz),
    )
    # Q49: charged price ka snapshot yahin (ek hi write point)
    # banta hai. Server se aaya final price sach hai; discount
    # usi se derive hota hai taaki price+discount hamesha live
    # price ke barabar rahe. Snapshot na aaye to live price.
    _live_price = int(
        service.offer_price_inr if service.offer_price_inr is not None else service.price_inr
    )
    if price_inr is not None:
        _snapshot_price = max(0, min(int(price_inr), _live_price))
    elif discount_inr is not None:
        _snapshot_price = max(0, _live_price - max(0, int(discount_inr)))
    else:
        _snapshot_price = _live_price
    _snapshot_discount = _live_price - _snapshot_price
    appt = Appointment(
        business_id=business_id,
        customer_id=customer_id,
        service_id=service_id,
        staff_id=staff_id,
        starts_at=starts_at,
        ends_at=ends_at,
        status="confirmed",
        price_inr=_snapshot_price,
        discount_inr=_snapshot_discount,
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
        if "excl_no_customer_overlap" in err_text:
            raise SlotTakenError(
                "Customer already has an appointment at this time"
            ) from exc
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
    # M6 Step 6: n8n owner alert queue karo. Best-effort hai —
    # webhook band/fail ho to booking waisi hi pakki rehti hai,
    # alert delivery queue se retry hoga.
    try:
        from app.services.delivery import enqueue_n8n_for_appointment

        await enqueue_n8n_for_appointment(session, int(verified.id))
    except Exception as exc:
        print(f"n8n hook fail appt={verified.id} {type(exc).__name__}",
              flush=True)
    return verified


async def book_multi_appointment(
    session: AsyncSession,
    *,
    business_id: int,
    customer_id: int,
    items: list[tuple[int, int]],
    starts_at: datetime,
    idempotency_key: str,
    confirmed: bool,
    now: datetime | None = None,
    total_discount_inr: int = 0,
) -> list[Appointment]:
    """Book back-to-back services in one transaction (F-7).

    ``items`` is [(service_id, staff_id), ...]: the first segment
    starts at ``starts_at`` and each next segment starts exactly when
    the previous one ends. Every validation (active service/staff,
    working hours, breaks, lead time, closed dates, staff overlap
    including buffer, customer overlap) runs before any INSERT, and
    all rows commit together — a failure anywhere books nothing.

    Buffer and overlap checks run against existing DB rows only:
    segments of one multi booking form a single continuous session,
    so no buffer is demanded between them (even when the same staff
    member serves two segments), and the half-open customer-overlap
    rule lets segments touch without clashing.

    Idempotency: segment i uses key ``f"{idempotency_key}-{i}"``. A
    retry whose derived keys all match this exact chain returns the
    existing rows; a key colliding with a different or cancelled
    chain derives a fresh base key (same rule as book_appointment).
    Returns the appointments in item order.
    """
    if not confirmed:
        raise ConfirmationRequiredError("Customer confirmation required before booking")
    items = [(int(service_id), int(staff_id)) for service_id, staff_id in items]
    if not items:
        raise BookingError("At least one service is required")

    business = await session.get(Business, business_id)
    if business is None:
        raise NotFoundError("Business not found")
    tz = ZoneInfo(business.timezone)
    starts_at = _aware(starts_at, tz)

    segments: list[dict] = []
    cursor = starts_at
    for service_id, staff_id in items:
        service = await session.get(Service, service_id)
        staff = await session.get(Staff, staff_id)
        if (
            not service
            or not staff
            or service.business_id != business_id
            or staff.business_id != business_id
        ):
            raise NotFoundError("Service or staff not found for business")
        if not service.duration_min:
            raise BookingError("Service has no duration_min")
        # Audit2 HIGH: har segment live+active isi business ka ho
        # (business upar pakka hai) — draft/superseded segment
        # poori multi booking rokega, kuch book nahi hoga.
        if service.status != "live" or not service.active:
            raise BookingError("Service is not active")
        if not staff.active:
            raise BookingError("Staff member is not active")
        # P7: har segment ka staff us segment ki service karta ho.
        if not await staff_eligible_for_service(
            session,
            business_id=business_id,
            staff_id=staff_id,
            service_id=service_id,
        ):
            raise BookingError(
                f"{staff.name} does not offer {service.name}; "
                "book with a staff member who does this service"
            )
        end = cursor + timedelta(minutes=service.duration_min)
        segments.append(
            {"service": service, "staff": staff, "start": cursor, "end": end}
        )
        cursor = end

    # Idempotency: poori chain match kare to purani rows wapas; warna
    # derived base key se nayi chain (book_appointment wala niyam).
    base_key = idempotency_key
    while True:
        keys = [f"{base_key}-{i}" for i in range(len(segments))]
        rows = (
            (
                await session.execute(
                    select(Appointment)
                    .where(Appointment.idempotency_key.in_(keys))
                    .order_by(Appointment.id)
                )
            )
            .scalars()
            .all()
        )
        if not rows:
            break
        if any(
            r.business_id != business_id or r.customer_id != customer_id for r in rows
        ):
            raise BookingError("Idempotency key belongs to another customer")
        by_key = {r.idempotency_key: r for r in rows}
        if len(rows) == len(segments) and all(
            by_key[keys[i]].status != "cancelled"
            and by_key[keys[i]].service_id == seg["service"].id
            and by_key[keys[i]].staff_id == seg["staff"].id
            and _same_instant(by_key[keys[i]].starts_at, seg["start"])
            for i, seg in enumerate(segments)
        ):
            return [by_key[k] for k in keys]
        base_key = f"{base_key}-r{rows[0].id}"

    # Buffer race: saare segment staff ke lock (sorted order me)
    # overlap validation + insert se pehle.
    await _lock_staff_for_booking(
        session, [int(seg["staff"].id) for seg in segments]
    )
    # Saari validations pehle — ek bhi fail ho to kuch book nahi hota.
    for seg in segments:
        await _validate_slot_time(
            session,
            starts_at=seg["start"],
            duration_min=seg["service"].duration_min,
            staff=seg["staff"],
            business=business,
            now=now,
        )
    await _check_customer_overlap(
        session,
        business_id=business_id,
        customer_id=customer_id,
        starts_at=segments[0]["start"],
        ends_at=segments[-1]["end"],
    )

    # Matrixfix Q49-multi: kul discount har segment par uski
    # live price ke hisaab se baantta hai (aakhri segment par
    # rounding remainder) — har row ka price+discount=live
    # rehta hai aur kul jod card wala final price hi banta hai.
    _seg_prices = [
        int(
            seg["service"].offer_price_inr
            if seg["service"].offer_price_inr is not None
            else seg["service"].price_inr
        )
        for seg in segments
    ]
    _total_live = sum(_seg_prices)
    _total_disc = max(0, min(int(total_discount_inr or 0), _total_live))
    _seg_discounts: list[int] = []
    _allocated = 0
    for _i, _p in enumerate(_seg_prices):
        if _i == len(_seg_prices) - 1:
            _share = _total_disc - _allocated
        elif _total_live > 0:
            _share = (_total_disc * _p) // _total_live
        else:
            _share = 0
        _share = max(0, min(_share, _p))
        _seg_discounts.append(_share)
        _allocated += _share
    appts = [
        Appointment(
            business_id=business_id,
            customer_id=customer_id,
            service_id=seg["service"].id,
            staff_id=seg["staff"].id,
            starts_at=seg["start"],
            ends_at=seg["end"],
            status="confirmed",
            price_inr=_seg_prices[i] - _seg_discounts[i],
            discount_inr=_seg_discounts[i],
            idempotency_key=keys[i],
        )
        for i, seg in enumerate(segments)
    ]
    session.add_all(appts)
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
        if "excl_no_customer_overlap" in err_text:
            raise SlotTakenError(
                "Customer already has an appointment at this time"
            ) from exc
        if "excl_no_double_booking" in err_text or "exclusion" in err_text:
            raise SlotTakenError("Requested slot is already booked") from exc
        if "idempotency_key" in err_text:
            existing_rows = (
                (
                    await session.execute(
                        select(Appointment)
                        .where(Appointment.idempotency_key.in_(keys))
                        .order_by(Appointment.id)
                    )
                )
                .scalars()
                .all()
            )
            if len(existing_rows) == len(keys):
                by_key = {r.idempotency_key: r for r in existing_rows}
                return [by_key[k] for k in keys]
        raise

    # Read-back verify (TRD §7)
    verified: list[Appointment] = []
    for appt in appts:
        row = await session.get(Appointment, appt.id)
        if row is None:
            raise BookingError("Appointment read-back verification failed")
        verified.append(row)
    # M6 Step 6: har segment booking ka n8n alert (best-effort).
    try:
        from app.services.delivery import enqueue_n8n_for_appointment

        for row in verified:
            await enqueue_n8n_for_appointment(session, int(row.id))
    except Exception as exc:
        print(f"n8n hook fail multi {type(exc).__name__}", flush=True)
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
        # Buffer race: nayi booking ke saath ek hi staff lock.
        await _lock_staff_for_booking(session, [int(appt.staff_id)])
        # Staff takraav (buffer samet) _validate_slot_time ke andar
        # check hota hai, is appointment ko chhod kar.
        await _validate_slot_time(
            session,
            starts_at=new_starts_at,
            duration_min=int(duration.total_seconds() // 60),
            staff=staff,
            business=business,
            now=now,
            exclude_appointment_id=appt.id,
            staff_clash_message="New slot is already booked",
        )

    new_ends_at = new_starts_at + duration
    # #1: nayi jagah customer ki dusri booking se na takraye.
    await _check_customer_overlap(
        session,
        business_id=business_id,
        customer_id=customer_id,
        starts_at=new_starts_at,
        ends_at=new_ends_at,
        exclude_appointment_id=appt.id,
    )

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
        if "excl_no_customer_overlap" in err_text:
            raise SlotTakenError(
                "Customer already has an appointment at this time"
            ) from exc
        if "excl_no_double_booking" in err_text or "exclusion" in err_text:
            raise SlotTakenError("New slot is already booked") from exc
        raise
    await session.refresh(appt)
    # M6 Step 6 part 2 (IN-03/04): Sheet/Calendar sync event.
    # Best-effort — sync fail ho to reschedule pakka rehta hai.
    try:
        from app.services.delivery import enqueue_n8n_booking_event

        await enqueue_n8n_booking_event(
            session, int(appt.id), event="booking_rescheduled",
            old_starts_at=old_starts_at,
        )
    except Exception as exc:
        print(f"n8n sync hook fail reschedule {type(exc).__name__}",
              flush=True)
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
    # M6 Step 6 part 2 (IN-03/04): Sheet status update + Calendar
    # event hatane ka sync event. Best-effort, cancel pakka hai.
    try:
        from app.services.delivery import enqueue_n8n_booking_event

        await enqueue_n8n_booking_event(
            session, int(appt.id), event="booking_cancelled")
    except Exception as exc:
        print(f"n8n sync hook fail cancel {type(exc).__name__}",
              flush=True)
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
