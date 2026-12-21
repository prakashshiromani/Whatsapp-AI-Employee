"""Engine pack WS-A tests (2026-12-21): customer overlap, lead time,
fixed grid, buffer, closed dates, C-10 hours sync, C-14 active guard,
F-7 multi booking.

Do hisse hain:
- test_pure_*: sirf app.services.slots (stdlib) — bina DB ke chalte
  hain, VM par bhi.
- test_ec_*: DB tests, golden helpers (_setup/_new_customer/_run/
  _cleanup/_appointments) par — PC par local DB ke saath chalenge.
  Har test apni settings/hours badlav ko restore karta hai taaki
  baaki suite poison na ho.
"""
import copy
from datetime import datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from app.services.slots import GRID_MIN, generate_slots, parse_day_window

IST = ZoneInfo("Asia/Kolkata")


def _dt(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, 22, hour, minute, tzinfo=IST)


# ---------------------------------------------------------------- pure tests


def test_pure_grid_45min_service():
    """#7: 45-min service 30-min grid par offer ho (10:00, 10:30, ...),
    duration-grid (10:00, 10:45) par nahi; fit-check bhi lage."""
    slots = generate_slots(_dt(10), _dt(12), 45, [], _dt(9))
    assert slots == [_dt(10), _dt(10, 30), _dt(11)], slots
    # 11:30 + 45min = 12:15 > 12:00 close — offer nahi hona chahiye.
    assert _dt(11, 30) not in slots


def test_pure_grid_step_is_30():
    slots = generate_slots(_dt(10), _dt(19), 60, [], _dt(9))
    diffs = {(b - a).total_seconds() // 60 for a, b in zip(slots, slots[1:])}
    assert diffs == {GRID_MIN}, diffs
    assert slots[-1] == _dt(18)  # 18:00 + 60min = 19:00 close


def test_pure_lead_time():
    """#2: now+10min wala slot lead 30 par offer na ho; exactly
    now+lead wala ho."""
    slots = generate_slots(_dt(10), _dt(19), 30, [], _dt(9, 50), min_lead_minutes=30)
    assert _dt(10) not in slots  # sirf 10 min baad hai
    assert slots[0] == _dt(10, 30), slots
    slots = generate_slots(_dt(10), _dt(19), 30, [], _dt(10), min_lead_minutes=30)
    assert _dt(10, 30) in slots  # exactly now+lead allowed hai
    assert _dt(10) not in slots


def test_pure_lead_zero_keeps_old_behaviour():
    slots = generate_slots(_dt(10), _dt(12), 30, [], _dt(9, 50))
    assert slots[0] == _dt(10), slots


def test_pure_buffer_both_directions():
    """#8: buffer 10 — booked 11:00-12:00 ke dono taraf chipka slot
    offer na ho, door wala ho."""
    booked = [(_dt(11), _dt(12))]
    slots = generate_slots(_dt(10), _dt(14), 30, booked, _dt(9), buffer_min=10)
    assert _dt(10) in slots  # 10:30 end + 10 buffer = 10:40 <= 11:00
    assert _dt(10, 30) not in slots  # ends 11:00, buffer 11:10 tak jata hai
    assert _dt(12) not in slots  # booked end 12:00 + buffer 12:10
    assert _dt(12, 30) in slots


def test_pure_buffer_zero_allows_back_to_back():
    booked = [(_dt(11), _dt(12))]
    slots = generate_slots(_dt(10), _dt(14), 30, booked, _dt(9), buffer_min=0)
    assert _dt(10, 30) in slots  # touch allowed (half-open)
    assert _dt(12) in slots


def test_pure_breaks_still_excluded():
    breaks = [(_dt(13), _dt(14))]
    slots = generate_slots(_dt(10), _dt(19), 30, [], _dt(9), breaks=breaks)
    assert _dt(13) not in slots
    assert _dt(13, 30) not in slots
    assert _dt(12, 30) in slots  # break se pehle khatm, touch ok
    assert _dt(14) in slots  # break khatm hote hi ok


def test_pure_past_slots_never_offered():
    slots = generate_slots(_dt(10), _dt(19), 30, [], _dt(15, 20))
    assert slots and slots[0] == _dt(15, 30), slots


def test_pure_fit_check_last_start():
    slots = generate_slots(_dt(10), _dt(19), 90, [], _dt(9))
    assert slots[-1] == _dt(17, 30), slots  # 17:30 + 90 = 19:00
    assert _dt(18) not in slots


# ---------------------------------------------------------------- DB helpers


def _future_weekday(days_ahead_min: int = 7):
    """Aaj se kam se kam itne din aage ka Mon-Sat din (Sunday band)."""
    d = datetime.now(IST).date() + timedelta(days=days_ahead_min)
    while d.weekday() == 6:
        d += timedelta(days=1)
    return d


async def _expect_raises(exc_type, coro):
    try:
        await coro
    except exc_type as exc:
        return exc
    raise AssertionError(f"{exc_type.__name__} raise nahi hua")


async def _service_by_name(s, biz, name):
    from sqlalchemy import select

    from app.db.models import Service

    svc = (
        await s.execute(
            select(Service).where(Service.business_id == biz.id, Service.name == name)
        )
    ).scalars().first()
    assert svc is not None, f"{name} service seed me nahi mili"
    return svc


async def _first_staff(s, biz):
    from sqlalchemy import select

    from app.db.models import Staff

    staff = (
        await s.execute(
            select(Staff)
            .where(Staff.business_id == biz.id, Staff.active.is_(True))
            .order_by(Staff.id)
            .limit(1)
        )
    ).scalar_one()
    return staff


async def _set_booking(s, biz, **kw):
    """biz.settings["booking"] badlo; purani settings wapas do (restore ke liye)."""
    old = copy.deepcopy(biz.settings or {})
    settings = dict(biz.settings or {})
    booking = dict(settings.get("booking") or {})
    booking.update(kw)
    settings["booking"] = booking
    biz.settings = settings
    await s.commit()
    await s.refresh(biz)
    return old


async def _restore_settings(s, biz, old):
    biz.settings = old
    await s.commit()
    await s.refresh(biz)


async def _make_staff(s, biz, name, *, active=True):
    from app.db.models import Staff

    staff = Staff(
        business_id=biz.id,
        name=name,
        working_hours=copy.deepcopy(biz.opening_hours or {}),
        active=active,
    )
    s.add(staff)
    await s.commit()
    await s.refresh(staff)
    return staff


async def _make_service(s, biz, name, duration_min, *, active=True):
    from app.db.models import Service

    svc = Service(
        business_id=biz.id,
        name=name,
        duration_min=duration_min,
        price_inr=Decimal("100"),
        status="live",
        active=active,
    )
    s.add(svc)
    await s.commit()
    await s.refresh(svc)
    return svc


async def _drop_temp(s, *, staff_ids=(), service_ids=()):
    from sqlalchemy import delete

    from app.db.models import Appointment, Service, Staff

    if staff_ids:
        await s.execute(delete(Appointment).where(Appointment.staff_id.in_(staff_ids)))
    if service_ids:
        await s.execute(delete(Appointment).where(Appointment.service_id.in_(service_ids)))
    if staff_ids:
        await s.execute(delete(Staff).where(Staff.id.in_(staff_ids)))
    if service_ids:
        await s.execute(delete(Service).where(Service.id.in_(service_ids)))
    await s.commit()


# ---------------------------------------------------------------- DB tests


def test_ec_customer_overlap_rejected():
    """#1: same customer, same time, dusra staff — dusri booking reject;
    touch (ends_at par shuru) allowed."""
    from tests.test_golden_conversations import (
        _appointments,
        _cleanup,
        _new_customer,
        _run,
        _setup,
    )
    from app.services.booking import SlotTakenError, book_appointment, check_slots

    async def _case(s, biz, cust_ids):
        cust, _conv = await _new_customer(s, biz, "ec1")
        cust_ids.append(cust.id)
        svc = await _service_by_name(s, biz, "Haircut")
        staff_a = await _first_staff(s, biz)
        staff_b = await _make_staff(s, biz, "EC Temp B")
        try:
            target = _future_weekday(7)
            now = datetime.combine(target, time(9, 0), tzinfo=IST)
            slots = await check_slots(
                s, business_id=biz.id, staff_id=staff_a.id,
                service_id=svc.id, target_date=target, now=now,
            )
            assert slots, "koi free slot nahi mila"
            start = slots[0]
            first = await book_appointment(
                s, business_id=biz.id, customer_id=cust.id,
                service_id=svc.id, staff_id=staff_a.id, starts_at=start,
                idempotency_key=f"ec1-a-{cust.id}", confirmed=True, now=now,
            )
            assert first.status == "confirmed"
            # Wahi customer, wahi samay, dusra staff -> customer overlap.
            exc = await _expect_raises(
                SlotTakenError,
                book_appointment(
                    s, business_id=biz.id, customer_id=cust.id,
                    service_id=svc.id, staff_id=staff_b.id, starts_at=start,
                    idempotency_key=f"ec1-b-{cust.id}", confirmed=True, now=now,
                ),
            )
            assert "Customer" in str(exc), exc
            # Touch allowed: pehli ke ends_at par dusri booking banti hai.
            second = await book_appointment(
                s, business_id=biz.id, customer_id=cust.id,
                service_id=svc.id, staff_id=staff_a.id,
                starts_at=first.ends_at,
                idempotency_key=f"ec1-c-{cust.id}", confirmed=True, now=now,
            )
            assert second.id != first.id
            assert len(await _appointments(s, cust)) == 2
        finally:
            await _drop_temp(s, staff_ids=[staff_b.id])

    _run(_case)


def test_ec_lead_time_hides_soon_slots():
    """#2: now+10min slot check_slots me nahi; book karne par bhi reject."""
    from tests.test_golden_conversations import (
        _appointments,
        _cleanup,
        _new_customer,
        _run,
        _setup,
    )
    from app.services.booking import PastDateError, book_appointment, check_slots

    async def _case(s, biz, cust_ids):
        cust, _conv = await _new_customer(s, biz, "ec2")
        cust_ids.append(cust.id)
        old = await _set_booking(s, biz, min_lead_minutes=30, buffer_min=0, closed_dates=[])
        try:
            svc = await _service_by_name(s, biz, "Haircut")
            staff = await _first_staff(s, biz)
            target = _future_weekday(3)
            parsed = parse_day_window(staff.working_hours, target, biz.timezone)
            assert parsed is not None, "target din staff band hai"
            day_start = parsed[0]
            now = day_start - timedelta(minutes=10)  # pehla slot now+10min par
            slots = await check_slots(
                s, business_id=biz.id, staff_id=staff.id,
                service_id=svc.id, target_date=target, now=now,
            )
            assert day_start not in slots, slots
            assert day_start + timedelta(minutes=30) in slots, slots
            await _expect_raises(
                PastDateError,
                book_appointment(
                    s, business_id=biz.id, customer_id=cust.id,
                    service_id=svc.id, staff_id=staff.id, starts_at=day_start,
                    idempotency_key=f"ec2-{cust.id}", confirmed=True, now=now,
                ),
            )
            assert await _appointments(s, cust) == []
        finally:
            await _restore_settings(s, biz, old)

    _run(_case)


def test_ec_grid_45min_service_db():
    """#7 (DB): 45-min service ke slots 30-min grid par, fit-check ke saath."""
    from tests.test_golden_conversations import (
        _appointments,
        _cleanup,
        _new_customer,
        _run,
        _setup,
    )
    from app.services.booking import check_slots

    async def _case(s, biz, cust_ids):
        svc = await _make_service(s, biz, "EC 45min", 45)
        try:
            staff = await _first_staff(s, biz)
            target = _future_weekday(7)
            now = datetime.combine(target, time(8, 0), tzinfo=IST)
            parsed = parse_day_window(staff.working_hours, target, biz.timezone)
            assert parsed is not None
            day_end = parsed[1]
            slots = await check_slots(
                s, business_id=biz.id, staff_id=staff.id,
                service_id=svc.id, target_date=target, now=now,
            )
            assert len(slots) >= 3, slots
            diffs = {(b - a) for a, b in zip(slots, slots[1:])}
            assert diffs == {timedelta(minutes=30)}, diffs
            assert slots[-1] + timedelta(minutes=45) <= day_end, slots[-1]
            assert slots[-1] + timedelta(minutes=75) > day_end, slots[-1]
        finally:
            await _drop_temp(s, service_ids=[svc.id])

    _run(_case)


def test_ec_buffer_blocks_back_to_back():
    """#8 (DB): buffer 10 par back-to-back slot offer bhi nahi, book bhi nahi."""
    from tests.test_golden_conversations import (
        _appointments,
        _cleanup,
        _new_customer,
        _run,
        _setup,
    )
    from app.services.booking import SlotTakenError, book_appointment, check_slots

    async def _case(s, biz, cust_ids):
        cust1, _c1 = await _new_customer(s, biz, "ec4a")
        cust2, _c2 = await _new_customer(s, biz, "ec4b")
        cust_ids.extend([cust1.id, cust2.id])
        old = await _set_booking(s, biz, min_lead_minutes=30, buffer_min=10, closed_dates=[])
        try:
            svc = await _service_by_name(s, biz, "Haircut")
            staff = await _first_staff(s, biz)
            target = _future_weekday(7)
            now = datetime.combine(target, time(8, 0), tzinfo=IST)
            slots = await check_slots(
                s, business_id=biz.id, staff_id=staff.id,
                service_id=svc.id, target_date=target, now=now,
            )
            assert len(slots) >= 4, slots
            start = slots[2]
            appt = await book_appointment(
                s, business_id=biz.id, customer_id=cust1.id,
                service_id=svc.id, staff_id=staff.id, starts_at=start,
                idempotency_key=f"ec4-{cust1.id}", confirmed=True, now=now,
            )
            end = appt.ends_at
            slots_after = await check_slots(
                s, business_id=biz.id, staff_id=staff.id,
                service_id=svc.id, target_date=target, now=now,
            )
            # Back-to-back (end par shuru) buffer ki wajah se offer nahi.
            assert end not in slots_after, slots_after
            # Seedha book karne par bhi reject.
            await _expect_raises(
                SlotTakenError,
                book_appointment(
                    s, business_id=biz.id, customer_id=cust2.id,
                    service_id=svc.id, staff_id=staff.id, starts_at=end,
                    idempotency_key=f"ec4-{cust2.id}", confirmed=True, now=now,
                ),
            )
            # Buffer ke baad wala slot book ho jata hai.
            later = [x for x in slots_after if x >= end + timedelta(minutes=10)]
            assert later, slots_after
            ok = await book_appointment(
                s, business_id=biz.id, customer_id=cust2.id,
                service_id=svc.id, staff_id=staff.id, starts_at=later[0],
                idempotency_key=f"ec4-ok-{cust2.id}", confirmed=True, now=now,
            )
            assert ok.status == "confirmed"
        finally:
            await _restore_settings(s, biz, old)

    _run(_case)


def test_ec_closed_date_no_slots():
    """#12: closed_dates wale din slots khaali, detailed status closed,
    booking bhi reject."""
    from tests.test_golden_conversations import (
        _appointments,
        _cleanup,
        _new_customer,
        _run,
        _setup,
    )
    from app.services.booking import (
        BookingError,
        book_appointment,
        check_slots,
        check_slots_detailed,
    )

    async def _case(s, biz, cust_ids):
        cust, _conv = await _new_customer(s, biz, "ec5")
        cust_ids.append(cust.id)
        target = _future_weekday(7)
        old = await _set_booking(
            s, biz, min_lead_minutes=30, buffer_min=0,
            closed_dates=[target.isoformat()],
        )
        try:
            svc = await _service_by_name(s, biz, "Haircut")
            staff = await _first_staff(s, biz)
            now = datetime.combine(target, time(8, 0), tzinfo=IST)
            slots = await check_slots(
                s, business_id=biz.id, staff_id=staff.id,
                service_id=svc.id, target_date=target, now=now,
            )
            assert slots == [], slots
            detailed = await check_slots_detailed(
                s, business_id=biz.id, service_id=svc.id,
                target_date=target, now=now,
            )
            assert detailed["status"] == "closed", detailed
            assert detailed["holiday"] is True, detailed
            assert detailed["slot_options"] == [], detailed
            parsed = parse_day_window(staff.working_hours, target, biz.timezone)
            assert parsed is not None
            exc = await _expect_raises(
                BookingError,
                book_appointment(
                    s, business_id=biz.id, customer_id=cust.id,
                    service_id=svc.id, staff_id=staff.id,
                    starts_at=parsed[0] + timedelta(hours=2),
                    idempotency_key=f"ec5-{cust.id}", confirmed=True, now=now,
                ),
            )
            assert "closed" in str(exc).lower(), exc
            assert await _appointments(s, cust) == []
        finally:
            await _restore_settings(s, biz, old)

    _run(_case)


def test_ec_patch_business_syncs_staff_hours():
    """C-10: patch_business se hours badlo -> staff working_hours sync
    (breaks bache rahein) aur check_slots naye hours se aaye."""
    from sqlalchemy import select

    from tests.test_golden_conversations import (
        _appointments,
        _cleanup,
        _new_customer,
        _run,
        _setup,
    )
    from app.api.admin import BusinessPatch, patch_business
    from app.db.models import AdminUser, Staff
    from app.services.booking import check_slots

    async def _case(s, biz, cust_ids):
        svc = await _service_by_name(s, biz, "Haircut")
        staff = await _first_staff(s, biz)
        target = _future_weekday(7)
        day_key = target.strftime("%a").lower()[:3]
        old_opening = copy.deepcopy(biz.opening_hours or {})
        staff_rows = (
            await s.execute(select(Staff).where(Staff.business_id == biz.id))
        ).scalars().all()
        old_hours = {row.id: copy.deepcopy(row.working_hours) for row in staff_rows}
        try:
            # Staff ke us din dict-shape break lagao (preserve-check ke liye).
            hours = copy.deepcopy(staff.working_hours or {})
            window = hours.get(day_key)
            assert isinstance(window, (list, tuple)) and len(window) == 2, window
            hours[day_key] = {
                "open": window[0],
                "close": window[1],
                "breaks": [["13:00", "14:00"]],
            }
            staff.working_hours = hours
            await s.commit()
            await s.refresh(staff)

            admin = (
                await s.execute(
                    select(AdminUser).where(
                        AdminUser.business_id == biz.id, AdminUser.role == "owner"
                    )
                )
            ).scalars().first()
            assert admin is not None, "owner admin seed me nahi mila"
            new_hours = {d: ["11:00", "18:00"] for d in ("mon", "tue", "wed", "thu", "fri", "sat")}
            new_hours["sun"] = None
            await patch_business(
                payload=BusinessPatch(opening_hours=new_hours), admin=admin, db=s
            )

            await s.refresh(staff)
            synced = staff.working_hours[day_key]
            assert synced["open"] == "11:00" and synced["close"] == "18:00", synced
            assert synced["breaks"] == [["13:00", "14:00"]], synced

            now = datetime.combine(target, time(8, 0), tzinfo=IST)
            slots = await check_slots(
                s, business_id=biz.id, staff_id=staff.id,
                service_id=svc.id, target_date=target, now=now,
            )
            assert slots, "naye hours par slots khaali hain"
            assert slots[0].astimezone(IST).hour >= 11, slots[0]
            assert slots[-1] + timedelta(minutes=svc.duration_min) <= datetime.combine(
                target, time(18, 0), tzinfo=IST
            ), slots[-1]
            slot_times = {(x.astimezone(IST).hour, x.astimezone(IST).minute) for x in slots}
            assert (13, 0) not in slot_times and (13, 30) not in slot_times, slot_times
        finally:
            biz.opening_hours = old_opening
            for row in staff_rows:
                row.working_hours = old_hours[row.id]
            await s.commit()

    _run(_case)


def test_ec_inactive_service_staff_rejected():
    """C-14: inactive service/staff par booking reject; inactive
    service ke slots bhi khaali."""
    from tests.test_golden_conversations import (
        _appointments,
        _cleanup,
        _new_customer,
        _run,
        _setup,
    )
    from app.services.booking import BookingError, book_appointment, check_slots

    async def _case(s, biz, cust_ids):
        cust, _conv = await _new_customer(s, biz, "ec7")
        cust_ids.append(cust.id)
        dead_svc = await _make_service(s, biz, "EC Dead Svc", 30, active=False)
        dead_staff = await _make_staff(s, biz, "EC Dead Staff", active=False)
        try:
            svc = await _service_by_name(s, biz, "Haircut")
            staff = await _first_staff(s, biz)
            target = _future_weekday(7)
            now = datetime.combine(target, time(8, 0), tzinfo=IST)
            parsed = parse_day_window(staff.working_hours, target, biz.timezone)
            assert parsed is not None
            start = parsed[0] + timedelta(hours=2)

            exc = await _expect_raises(
                BookingError,
                book_appointment(
                    s, business_id=biz.id, customer_id=cust.id,
                    service_id=dead_svc.id, staff_id=staff.id, starts_at=start,
                    idempotency_key=f"ec7-a-{cust.id}", confirmed=True, now=now,
                ),
            )
            assert "not active" in str(exc), exc
            exc = await _expect_raises(
                BookingError,
                book_appointment(
                    s, business_id=biz.id, customer_id=cust.id,
                    service_id=svc.id, staff_id=dead_staff.id, starts_at=start,
                    idempotency_key=f"ec7-b-{cust.id}", confirmed=True, now=now,
                ),
            )
            assert "not active" in str(exc), exc
            slots = await check_slots(
                s, business_id=biz.id, staff_id=staff.id,
                service_id=dead_svc.id, target_date=target, now=now,
            )
            assert slots == [], slots
            assert await _appointments(s, cust) == []
        finally:
            await _drop_temp(s, staff_ids=[dead_staff.id], service_ids=[dead_svc.id])

    _run(_case)


def test_ec_multi_booking_back_to_back():
    """F-7: do service ek call me back-to-back; dusra segment bhara ho
    to dono nahi banti (rollback); retry par wahi rows wapas."""
    from tests.test_golden_conversations import (
        _appointments,
        _cleanup,
        _new_customer,
        _run,
        _setup,
    )
    from app.services.booking import (
        SlotTakenError,
        book_appointment,
        book_multi_appointment,
    )

    async def _case(s, biz, cust_ids):
        cust1, _c1 = await _new_customer(s, biz, "ec8a")
        cust2, _c2 = await _new_customer(s, biz, "ec8b")
        cust_ids.extend([cust1.id, cust2.id])
        svc_a = await _make_service(s, biz, "EC Multi A", 30)
        svc_b = await _make_service(s, biz, "EC Multi B", 30)
        staff_a = await _first_staff(s, biz)
        staff_b = await _make_staff(s, biz, "EC Multi Staff")
        try:
            target = _future_weekday(7)
            now = datetime.combine(target, time(8, 0), tzinfo=IST)
            parsed = parse_day_window(staff_a.working_hours, target, biz.timezone)
            assert parsed is not None
            start = parsed[0] + timedelta(hours=1)

            # Dusra segment (start+30, staff_b) pehle se bhar do.
            await book_appointment(
                s, business_id=biz.id, customer_id=cust2.id,
                service_id=svc_b.id, staff_id=staff_b.id,
                starts_at=start + timedelta(minutes=30),
                idempotency_key=f"ec8-block-{cust2.id}", confirmed=True, now=now,
            )
            await _expect_raises(
                SlotTakenError,
                book_multi_appointment(
                    s, business_id=biz.id, customer_id=cust1.id,
                    items=[(svc_a.id, staff_a.id), (svc_b.id, staff_b.id)],
                    starts_at=start,
                    idempotency_key=f"ec8-multi-{cust1.id}",
                    confirmed=True, now=now,
                ),
            )
            # Rollback proof: pehli segment bhi nahi bani.
            assert await _appointments(s, cust1) == []

            # Khali jagah par multi safal: dusri pehli ke ends_at par.
            start2 = start + timedelta(hours=2)
            appts = await book_multi_appointment(
                s, business_id=biz.id, customer_id=cust1.id,
                items=[(svc_a.id, staff_a.id), (svc_b.id, staff_b.id)],
                starts_at=start2,
                idempotency_key=f"ec8-multi-{cust1.id}",
                confirmed=True, now=now,
            )
            assert len(appts) == 2, appts
            assert appts[0].id != appts[1].id
            assert appts[1].starts_at == appts[0].ends_at, appts
            assert appts[0].service_id == svc_a.id and appts[1].service_id == svc_b.id
            assert len(await _appointments(s, cust1)) == 2

            # Retry (same key) -> wahi rows, duplicate nahi.
            again = await book_multi_appointment(
                s, business_id=biz.id, customer_id=cust1.id,
                items=[(svc_a.id, staff_a.id), (svc_b.id, staff_b.id)],
                starts_at=start2,
                idempotency_key=f"ec8-multi-{cust1.id}",
                confirmed=True, now=now,
            )
            assert [a.id for a in again] == [a.id for a in appts], again
            assert len(await _appointments(s, cust1)) == 2
        finally:
            await _drop_temp(
                s, staff_ids=[staff_b.id], service_ids=[svc_a.id, svc_b.id]
            )

    _run(_case)
