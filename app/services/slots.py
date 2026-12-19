"""Slot logic & Hinglish relative date/time parser — pure functions, testable without DB."""
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
_WEEKDAYS = {
    "monday": 0, "mon": 0, "somwar": 0, "somvaar": 0,
    "tuesday": 1, "tue": 1, "mangalwar": 1, "mangalvaar": 1,
    "wednesday": 2, "wed": 2, "budhwar": 2, "budhvaar": 2,
    "thursday": 3, "thu": 3, "guruwar": 3, "guruvaar": 3,
    "friday": 4, "fri": 4, "shukrawar": 4, "shukravaar": 4,
    "saturday": 5, "sat": 5, "shaniwar": 5, "shanivaar": 5,
    "sunday": 6, "sun": 6, "raviwar": 6, "ravivaar": 6,
}


@dataclass(frozen=True)
class ParsedDateTime:
    target_date: date | None
    target_time: time | None
    starts_at: datetime | None
    ambiguous: bool = False
    clarification_prompt: str | None = None


def parse_hinglish_datetime(text: str, now: datetime) -> ParsedDateTime:
    """Parse Hinglish relative date/time phrases like 'kal 1 baje dopahar', 'parso shaam 5 baje'."""
    low = text.lower().strip()
    now_ist = now.astimezone(IST) if now.tzinfo else now.replace(tzinfo=IST)
    base_date = now_ist.date()

    target_date: date | None = None
    ambiguous = False

    if "parso" in low:
        target_date = base_date + timedelta(days=2)
    elif "kal" in low:
        target_date = base_date + timedelta(days=1)
    elif "aaj" in low or "today" in low:
        target_date = base_date
    else:
        is_next_week = "agle hafte" in low or "next week" in low
        for wname, widx in _WEEKDAYS.items():
            if re.search(rf"\b{wname}\b", low):
                days_ahead = (widx - base_date.weekday()) % 7
                if days_ahead == 0:
                    days_ahead = 7
                if is_next_week and days_ahead < 7:
                    days_ahead += 7
                candidate = base_date + timedelta(days=days_ahead)
                if is_next_week:
                    target_date = candidate
                    break
                ambiguous = True
                return ParsedDateTime(
                    target_date=candidate,
                    target_time=None,
                    starts_at=None,
                    ambiguous=True,
                    clarification_prompt=(
                        f"Kya aap aane wale {wname.title()} ({candidate.strftime('%d %b %Y')}) ki baat kar rahe hain? "
                        "Kripya poori date aur time confirm karein."
                    ),
                )

    # Parse hour/minute: e.g. "1 baje dopahar", "shaam 5 baje", "11:30", "13:00"
    target_time: time | None = None
    m = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(?:baje|am|pm)?\b", low)
    if m:
        hour = int(m.group(1))
        minute = int(m.group(2) or 0)
        is_pm = any(k in low for k in ("dopahar", "shaam", "raat", "pm"))
        is_am = any(k in low for k in ("subah", "am"))
        if is_pm and 1 <= hour <= 11:
            hour += 12
        elif not is_am and not is_pm and 1 <= hour <= 7:
            # Salon hours 10:00-19:00: 1..7 without qualifier means afternoon/evening
            hour += 12
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            target_time = time(hour, minute)

    starts_at = (
        datetime.combine(target_date, target_time, tzinfo=IST)
        if target_date and target_time
        else None
    )
    return ParsedDateTime(
        target_date=target_date,
        target_time=target_time,
        starts_at=starts_at,
        ambiguous=ambiguous,
    )


def format_human_date(d: date, now: datetime | None = None) -> str:
    """Format a date into human-friendly Hinglish like 'kal, 20 Dec' or 'parso, 21 Dec'."""
    prefix = ""
    if now is not None:
        now_ist = now.astimezone(IST) if now.tzinfo else now.replace(tzinfo=IST)
        delta_days = (d - now_ist.date()).days
        if delta_days == 0:
            prefix = "aaj, "
        elif delta_days == 1:
            prefix = "kal, "
        elif delta_days == 2:
            prefix = "parso, "
    return f"{prefix}{d.strftime('%d %b').lstrip('0')}"


def format_human_datetime(dt: datetime, now: datetime | None = None) -> str:
    """Format a datetime into human-friendly Hinglish like 'kal, 20 Dec ko dopahar 1 baje'."""
    dt_ist = dt.astimezone(IST) if dt.tzinfo else dt.replace(tzinfo=IST)
    prefix = ""
    if now is not None:
        now_ist = now.astimezone(IST) if now.tzinfo else now.replace(tzinfo=IST)
        delta_days = (dt_ist.date() - now_ist.date()).days
        if delta_days == 0:
            prefix = "aaj, "
        elif delta_days == 1:
            prefix = "kal, "
        elif delta_days == 2:
            prefix = "parso, "

    h = dt_ist.hour
    m = dt_ist.minute
    if h < 12:
        period = "subah"
        h12 = 12 if h == 0 else h
    elif h < 16:
        period = "dopahar"
        h12 = 12 if h == 12 else h - 12
    elif h < 20:
        period = "shaam"
        h12 = h - 12
    else:
        period = "raat"
        h12 = h - 12

    time_str = f"{h12}:{m:02d}" if m else f"{h12}"
    date_str = dt_ist.strftime("%d %b").lstrip("0")
    return f"{prefix}{date_str} ko {period} {time_str} baje"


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
