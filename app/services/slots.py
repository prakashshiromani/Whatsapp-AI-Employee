"""Slot logic — pure functions testable without a database."""
from datetime import datetime, timedelta


def overlaps(a_start: datetime, a_end: datetime, b_start: datetime, b_end: datetime) -> bool:
    return a_start < b_end and b_start < a_end


def generate_slots(
    day_start: datetime,
    day_end: datetime,
    duration_min: int,
    booked: list[tuple[datetime, datetime]],
    now: datetime,
) -> list[datetime]:
    """Return open slot start times within working hours; never past slots."""
    slots: list[datetime] = []
    cursor = day_start
    step = timedelta(minutes=duration_min)
    while cursor + step <= day_end:
        end = cursor + step
        if cursor > now and not any(overlaps(cursor, end, bs, be) for bs, be in booked):
            slots.append(cursor)
        cursor = end
    return slots
