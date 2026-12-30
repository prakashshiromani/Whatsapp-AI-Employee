"""Midnight / timezone seema — Audit3 hissa D.

"Aaj" hamesha business ke timezone ka din hai, server (UTC) ka
nahi. Raat 12:30 IST par UTC me abhi pichhla din hota hai —
server date se hisaab karne par aaj ki booking/report galat din
me chali jati thi. Har jagah jahan "aaj/ kal" ka hisaab ho, ye
helper use karo (report_core me ye pattern pehle se hai; ye usi
ka saaf, test-hone-wala roop hai naye code ke liye).
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_TZ = "Asia/Kolkata"


def business_tz(tz_name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(tz_name or DEFAULT_TZ)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo(DEFAULT_TZ)


def business_today(tz_name: str | None,
                   now: datetime | None = None) -> date:
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(business_tz(tz_name)).date()


def day_bounds_utc(tz_name: str | None, day: date) -> tuple[datetime, datetime]:
    """Business din ki [shuru, agla din) seema UTC me — DB query
    ke liye. DST wale timezone me din 23/25 ghante ka ho sakta
    hai, ye hisaab wahi sambhalta hai."""
    tz = business_tz(tz_name)
    start = datetime.combine(day, time.min, tzinfo=tz)
    end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=tz)
    return start.astimezone(timezone.utc), end.astimezone(timezone.utc)


def today_bounds_utc(tz_name: str | None,
                     now: datetime | None = None) -> tuple[datetime, datetime]:
    return day_bounds_utc(tz_name, business_today(tz_name, now))
