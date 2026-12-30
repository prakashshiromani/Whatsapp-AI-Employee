"""Done / Nahi-aaya one-tap (Shivam approved design, 28 Dec 2026).

Booking ka samay khatam hote hi owner ko notification: "ho gayi
ya nahi aaya?" — app notification par hi Done / Nahi aaya one-tap
(NotificationsScreen), web par link Bookings ke needs-update
hisse par le jata hai. Din ke aakhir (raat 9, business timezone)
bachi hui confirmed bookings ki ek list notification.

No-show ka paisa collection me kabhi nahi ginta: collection
queries sirf confirmed+completed gintee hain (mobile/dashboard),
no_show unme hai hi nahi — yahan ka predicate usi niyam ka test
roop hai.

Dedupe: Notification.link hi pehchan hai —
done_check=<appt_id> ek booking ke liye ek baar,
done_day=<date> ek business ke liye din me ek baar.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    Appointment,
    Business,
    Customer,
    Notification,
    Service,
    notify_owners,
)

DAY_END_HOUR = 21
# Pehle deploy par purani bookings ka bomb nahi: sirf pichhle
# 24 ghante me khatam hui booking par done-check jayega.
DONE_CHECK_WINDOW = timedelta(hours=24)


def done_check_link(appt_id: int) -> str:
    return f"/dashboard/bookings?done_check={int(appt_id)}"


def done_day_link(day_iso: str) -> str:
    return f"/dashboard/bookings?done_day={day_iso}"


def collection_counts(status: str) -> bool:
    """Collection me paisa kab ginega: completed (aur beeti
    confirmed, jab tak owner mark na kare). No-show/cancelled
    kabhi nahi."""
    return status in ("confirmed", "completed")


def done_check_due(*, status: str, ends_at: datetime,
                   now: datetime) -> bool:
    if status != "confirmed":
        return False
    end = ends_at if ends_at.tzinfo else ends_at.replace(
        tzinfo=timezone.utc)
    return end <= now <= end + DONE_CHECK_WINDOW


def day_end_due(*, now: datetime, tz_name: str) -> str | None:
    """Business timezone me raat 9 ke baad aaj ki date (ISO),
    warna None. Ek din ek baar dedupe link se hota hai."""
    try:
        tz = ZoneInfo(tz_name or "Asia/Kolkata")
    except Exception:
        tz = ZoneInfo("Asia/Kolkata")
    local = now.astimezone(tz)
    if local.time() >= time(DAY_END_HOUR, 0):
        return local.date().isoformat()
    return None


async def _already_notified(db: AsyncSession, business_id: int,
                            link: str) -> bool:
    row = (
        await db.execute(
            select(Notification.id).where(
                Notification.business_id == business_id,
                Notification.link == link,
            ).limit(1)
        )
    ).first()
    return row is not None


async def sweep_done_checks(db: AsyncSession, *, now: datetime) -> int:
    """Samay khatam hui confirmed bookings par Done/Nahi-aaya
    notification. Commit caller (run_sweep_once) ka pattern:
    yahan commit karke count wapas."""
    rows = (
        await db.execute(
            select(Appointment, Customer, Service)
            .join(Customer, Customer.id == Appointment.customer_id)
            .join(Service, Service.id == Appointment.service_id)
            .where(
                Appointment.status == "confirmed",
                Appointment.ends_at <= now,
                Appointment.ends_at >= now - DONE_CHECK_WINDOW,
            )
            .order_by(Appointment.ends_at.asc())
            .limit(200)
        )
    ).all()
    made = 0
    for appt, cust, svc in rows:
        if str(cust.wa_id or "").startswith("test_admin_"):
            continue
        link = done_check_link(int(appt.id))
        if await _already_notified(db, int(appt.business_id), link):
            continue
        when = appt.starts_at
        body = (
            f"{cust.name or 'Customer'} — {svc.name}"
            + (f", {when:%d %b %I:%M %p}" if when else "")
            + ". Done ya Nahi aaya, ek tap me bata do."
        )
        made += await notify_owners(
            db,
            business_id=int(appt.business_id),
            type="booking",
            title="Booking ho gayi ya nahi aaya?",
            body=body,
            link=link,
        )
    if made:
        await db.commit()
    return made


async def sweep_day_end_lists(db: AsyncSession, *, now: datetime) -> int:
    """Raat 9 ke baad: aaj ki bachi confirmed (samay beet chuka)
    bookings ki ek list notification, har business din me ek."""
    businesses = (await db.execute(select(Business))).scalars().all()
    made = 0
    for biz in businesses:
        day_iso = day_end_due(now=now, tz_name=biz.timezone or "")
        if day_iso is None:
            continue
        link = done_day_link(day_iso)
        if await _already_notified(db, int(biz.id), link):
            continue
        try:
            tz = ZoneInfo(biz.timezone or "Asia/Kolkata")
        except Exception:
            tz = ZoneInfo("Asia/Kolkata")
        local_day = now.astimezone(tz).date()
        day_start = datetime.combine(
            local_day, time.min, tzinfo=tz).astimezone(timezone.utc)
        rows = (
            await db.execute(
                select(Appointment, Customer, Service)
                .join(Customer, Customer.id == Appointment.customer_id)
                .join(Service, Service.id == Appointment.service_id)
                .where(
                    Appointment.business_id == biz.id,
                    Appointment.status == "confirmed",
                    Appointment.starts_at >= day_start,
                    Appointment.ends_at <= now,
                )
                .order_by(Appointment.starts_at.asc())
                .limit(50)
            )
        ).all()
        rows = [r for r in rows
                if not str(r[1].wa_id or "").startswith("test_admin_")]
        if not rows:
            continue
        names = ", ".join(
            f"{c.name or 'Customer'} ({s.name})" for _, c, s in rows[:5])
        if len(rows) > 5:
            names += f" aur {len(rows) - 5} aur"
        made += await notify_owners(
            db,
            business_id=int(biz.id),
            type="booking",
            title=f"Aaj ki {len(rows)} booking bachi hain — Done ya Nahi aaya?",
            body=names + ". Bookings me ek-ek karke mark kar do.",
            link=link,
        )
    if made:
        await db.commit()
    return made
