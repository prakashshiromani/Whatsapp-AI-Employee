"""M6 Step 6 part 2 (IN-02) — subah owner report.

Report app-side sweep subah 9 baje owner ko WhatsApp par bhejta
hai (delivery.py, faisla 25 Dec 2026). Ye token-gated endpoint
manual/n8n se report dekhne ke liye rehta hai:
    GET /api/n8n/daily-report
    Header: X-Report-Token: wa_rpt_...

Suraksha (hack pass, spec-step6-part2.md §5):
- business_id client kabhi nahi deta; token Business.settings
  ke hash se milta hai, identity server inject karta hai.
- Token galat/khaali/revoked = ek hi generic 401 (kaunsa
  business hai, hai bhi ya nahi — kuch nahi khulta).
- Sirf GET, sirf padhna. Phone hamesha masked. Price snapshot
  (appointments.price_inr) se, live service price se nahi.
- Token banana/band karna scripts/report_token.py se (owner PC);
  DB me sirf sha256 hash rehta hai.
"""
from __future__ import annotations

from datetime import date, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.connection import get_db
from app.db.models import (
    Appointment,
    Business,
    Customer,
    Lead,
    Service,
    Staff,
)
from app.services.delivery_core import clean_text, mask_phone
from app.services.report_core import (
    day_bounds_utc,
    report_text,
    today_in_tz,
    token_matches_settings,
)

router = APIRouter(tags=["n8n-report"])


async def _business_for_token(db: AsyncSession, token: str) -> Business:
    """Token se business dhoondho. Demo scale par saare business
    scan hote hain (hash compare constant-time hai); business
    badhein to token hash par index wala raasta spec me note hai."""
    if not token:
        raise HTTPException(status_code=401, detail="Token galat hai")
    businesses = (await db.execute(select(Business))).scalars().all()
    for biz in businesses:
        if token_matches_settings(biz.settings, token):
            return biz
    raise HTTPException(status_code=401, detail="Token galat hai")


@router.get("/api/n8n/daily-report")
async def daily_report(
    x_report_token: str = Header(default=""),
    report_date: date | None = Query(default=None, alias="date"),
    db: AsyncSession = Depends(get_db),
) -> dict:
    biz = await _business_for_token(db, x_report_token.strip())
    return await build_report(db, biz, report_date)


async def build_report(
    db: AsyncSession, biz: Business, report_date: date | None = None,
) -> dict:
    """Ek business ki ek din ki report — endpoint aur subah
    WhatsApp sweep dono yahi bulate hain, taaki number dono jagah
    ek hi sach ho. business_id sirf biz row se, client se kabhi
    nahi (cross-business leak ka raasta band)."""
    tz_name = biz.timezone or "Asia/Kolkata"
    day = report_date or today_in_tz(tz_name)
    start_utc, end_utc = day_bounds_utc(tz_name, day)
    tz = ZoneInfo(tz_name)

    rows = (
        await db.execute(
            select(Appointment, Customer, Service, Staff)
            .join(Customer, Customer.id == Appointment.customer_id)
            .join(Service, Service.id == Appointment.service_id)
            .join(Staff, Staff.id == Appointment.staff_id)
            .where(
                Appointment.business_id == biz.id,
                Appointment.starts_at >= start_utc,
                Appointment.starts_at < end_utc,
                Appointment.status.in_(["confirmed", "completed"]),
            )
            .order_by(Appointment.starts_at.asc())
            .limit(200)
        )
    ).all()
    bookings = []
    expected = 0
    for appt, cust, svc, staff in rows:
        if str(cust.wa_id or "").startswith("test_admin_"):
            continue  # F-5: test chat report me nahi
        price = int(appt.price_inr) if appt.price_inr is not None else 0
        expected += price
        bookings.append({
            "appointment_id": int(appt.id),
            "time_label": appt.starts_at.astimezone(tz).strftime(
                "%I:%M %p").lstrip("0"),
            "customer_name": clean_text(cust.name, 60) or "Customer",
            "customer_phone_masked": mask_phone(cust.wa_id),
            "service_name": clean_text(svc.name, 80),
            "staff_name": clean_text(staff.name, 60),
            "price_inr": price,
            "status": appt.status,
        })

    cancelled = (
        await db.execute(
            select(Appointment.id).where(
                Appointment.business_id == biz.id,
                Appointment.status == "cancelled",
                Appointment.updated_at >= start_utc,
                Appointment.updated_at < end_utc,
            )
        )
    ).scalars().all()

    # Naye lead: kal ke din ki shuru se (subah report kal shaam ke
    # lead bhi dikhaye, warna wo kabhi report me aayenge hi nahi).
    lead_from, _ = day_bounds_utc(tz_name, day - timedelta(days=1))
    lead_rows = (
        await db.execute(
            select(Lead, Customer)
            .join(Customer, Customer.id == Lead.customer_id)
            .where(
                Customer.business_id == biz.id,
                Lead.created_at >= lead_from,
                Lead.created_at < end_utc,
            )
            .order_by(Lead.id.desc())
            .limit(50)
        )
    ).all()
    leads = [
        {
            "lead_id": int(lead.id),
            "customer_name": clean_text(cust.name, 60) or "Customer",
            "customer_phone_masked": mask_phone(cust.wa_id),
            "interest": clean_text(lead.interest, 200),
            "score": lead.score or "warm",
            "stage": lead.stage,
        }
        for lead, cust in lead_rows
        if not str(cust.wa_id or "").startswith("test_admin_")
    ]

    report = {
        "business_id": int(biz.id),
        "business_name": clean_text(biz.name, 80),
        "date": day.isoformat(),
        "date_label": day.strftime("%d %b %Y").lstrip("0"),
        "timezone": tz_name,
        "bookings_today": len(bookings),
        "expected_inr": expected,
        "bookings": bookings,
        "cancelled_today": len(cancelled),
        "new_leads": len(leads),
        "leads": leads,
    }
    report["report_text"] = report_text(report)
    return report
