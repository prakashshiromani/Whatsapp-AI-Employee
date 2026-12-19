"""FastAPI Jinja2 Admin Dashboard pages (UI v2.5 §3, §5 — server-side HTML, no React)."""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Cookie, Depends, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pwdlib import PasswordHash
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.connection import get_db
from app.db.models import (
    AdminUser,
    Appointment,
    Business,
    Conversation,
    Customer,
    Document,
    Handoff,
    Service,
    Staff,
)
from app.security.jwt_auth import create_token, verify_token
from app.services.reports import get_daily_report

router = APIRouter(prefix="/dashboard", tags=["dashboard"])
_templates = Jinja2Templates(directory=str(Path(__file__).resolve().parents[1] / "templates"))
_password_hash = PasswordHash.recommended()


async def _get_dashboard_admin(
    db: AsyncSession,
    token: str | None,
) -> tuple[AdminUser | None, Business | None]:
    if not token:
        return None, None
    sub = verify_token(token, get_settings().jwt_secret)
    if not sub or not sub.isdigit():
        return None, None
    admin = await db.get(AdminUser, int(sub))
    if admin is None:
        return None, None
    biz = await db.get(Business, admin.business_id)
    return admin, biz


@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request) -> HTMLResponse:
    return _templates.TemplateResponse(
        request, "login.html", {"title": "Admin Login", "admin": None, "business": None, "error": None}
    )


@router.post("/login", response_class=HTMLResponse)
async def login_submit(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    db: AsyncSession = Depends(get_db),
) -> Any:
    admin = (
        await db.execute(select(AdminUser).where(AdminUser.username == username))
    ).scalar_one_or_none()
    if admin is None or not _password_hash.verify(password, admin.password_hash):
        return _templates.TemplateResponse(
            request,
            "login.html",
            {
                "title": "Admin Login",
                "admin": None,
                "business": None,
                "error": "Password galat hai, dobara try karo.",
            },
            status_code=401,
        )
    token = create_token(str(admin.id), get_settings().jwt_secret, ttl_minutes=60)
    resp = RedirectResponse(url="/dashboard", status_code=303)
    resp.set_cookie(key="access_token", value=token, httponly=True, samesite="lax")
    return resp


@router.get("", response_class=HTMLResponse)
async def home_page(
    request: Request,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return RedirectResponse(url="/dashboard/login", status_code=303)

    tz = ZoneInfo(biz.timezone)
    today = datetime.now(tz).date()
    report = await get_daily_report(
        db, business_id=biz.id, report_date=today, timezone_name=biz.timezone
    )
    open_handoffs = (
        await db.execute(
            select(func.count(Handoff.id))
            .join(Conversation, Conversation.id == Handoff.conversation_id)
            .join(Customer, Customer.id == Conversation.customer_id)
            .where(Customer.business_id == biz.id, Handoff.status == "open")
        )
    ).scalar_one()
    live_services = (
        await db.execute(
            select(func.count(Service.id)).where(
                Service.business_id == biz.id, Service.status == "live", Service.active.is_(True)
            )
        )
    ).scalar_one()
    docs_ready = (
        await db.execute(
            select(func.count(Document.id)).where(
                Document.business_id == biz.id, Document.status == "indexed"
            )
        )
    ).scalar_one()
    docs_processing = (
        await db.execute(
            select(func.count(Document.id)).where(
                Document.business_id == biz.id, Document.status == "pending_index"
            )
        )
    ).scalar_one()

    recent_rows = (
        await db.execute(
            select(Appointment, Customer, Service)
            .join(Customer, Customer.id == Appointment.customer_id)
            .join(Service, Service.id == Appointment.service_id)
            .where(Appointment.business_id == biz.id)
            .order_by(Appointment.starts_at.desc())
            .limit(5)
        )
    ).all()
    recent_bookings = [
        {
            "customer_name": cust.name or cust.wa_id,
            "service_name": svc.name,
            "starts_at": appt.starts_at.astimezone(tz).strftime("%d %b, %I:%M %p"),
            "status": appt.status,
        }
        for appt, cust, svc in recent_rows
    ]

    return _templates.TemplateResponse(
        request,
        "home.html",
        {
            "title": "Aaj ka Din",
            "nav": "home",
            "admin": admin,
            "business": biz,
            "bookings_count": report["bookings"]["total"],
            "open_handoffs": open_handoffs,
            "live_services": live_services,
            "docs_ready": docs_ready,
            "docs_processing": docs_processing,
            "ai_cost_inr": report["cost"]["total_inr"],
            "recent_bookings": recent_bookings,
        },
    )


@router.get("/bookings", response_class=HTMLResponse)
async def bookings_page(
    request: Request,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return RedirectResponse(url="/dashboard/login", status_code=303)
    tz = ZoneInfo(biz.timezone)
    rows = (
        await db.execute(
            select(Appointment, Customer, Service, Staff)
            .join(Customer, Customer.id == Appointment.customer_id)
            .join(Service, Service.id == Appointment.service_id)
            .join(Staff, Staff.id == Appointment.staff_id)
            .where(Appointment.business_id == biz.id)
            .order_by(Appointment.starts_at.desc())
            .limit(50)
        )
    ).all()
    appointments = [
        {
            "id": a.id,
            "customer_name": c.name or c.wa_id,
            "customer_wa_id": c.wa_id,
            "service_name": s.name,
            "staff_name": stf.name,
            "starts_at": a.starts_at.astimezone(tz).strftime("%d %b %Y, %I:%M %p"),
            "status": a.status,
        }
        for a, c, s, stf in rows
    ]
    return _templates.TemplateResponse(
        request,
        "bookings.html",
        {"title": "Bookings", "nav": "bookings", "admin": admin, "business": biz, "appointments": appointments},
    )


@router.post("/bookings/{appt_id}/cancel")
async def bookings_cancel(
    appt_id: int,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return RedirectResponse(url="/dashboard/login", status_code=303)
    appt = (
        await db.execute(
            select(Appointment).where(Appointment.id == appt_id, Appointment.business_id == biz.id)
        )
    ).scalar_one_or_none()
    if appt and appt.status == "confirmed":
        appt.status = "cancelled"
        await db.commit()
    return RedirectResponse(url="/dashboard/bookings", status_code=303)


@router.get("/handoffs", response_class=HTMLResponse)
async def handoffs_page(
    request: Request,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return RedirectResponse(url="/dashboard/login", status_code=303)
    rows = (
        await db.execute(
            select(Handoff, Conversation, Customer)
            .join(Conversation, Conversation.id == Handoff.conversation_id)
            .join(Customer, Customer.id == Conversation.customer_id)
            .where(Customer.business_id == biz.id, Handoff.status == "open")
            .order_by(Handoff.created_at.desc())
        )
    ).all()
    handoffs = [
        {
            "id": h.id,
            "customer_name": c.name or c.wa_id,
            "customer_wa_id": c.wa_id,
            "reason": h.reason,
            "summary": h.summary,
        }
        for h, _conv, c in rows
    ]
    return _templates.TemplateResponse(
        request,
        "handoffs.html",
        {"title": "Handoff Queue", "nav": "handoffs", "admin": admin, "business": biz, "handoffs": handoffs},
    )


@router.post("/handoffs/{handoff_id}/resolve")
async def handoffs_resolve_ui(
    handoff_id: int,
    resolution_note: str = Form(default="Resolved from dashboard"),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return RedirectResponse(url="/dashboard/login", status_code=303)
    row = (
        await db.execute(
            select(Handoff, Conversation, Customer)
            .join(Conversation, Conversation.id == Handoff.conversation_id)
            .join(Customer, Customer.id == Conversation.customer_id)
            .where(Handoff.id == handoff_id, Customer.business_id == biz.id)
        )
    ).first()
    if row:
        h, conv, _c = row
        h.status = "resolved"
        h.resolution_note = resolution_note
        h.resolved_at = datetime.now(timezone.utc)
        conv.status = "bot"
        await db.commit()
    return RedirectResponse(url="/dashboard/handoffs", status_code=303)


@router.get("/services", response_class=HTMLResponse)
async def services_page(
    request: Request,
    saved: int = 0,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return RedirectResponse(url="/dashboard/login", status_code=303)
    rows = (
        await db.execute(
            select(Service).where(Service.business_id == biz.id, Service.status == "live").order_by(Service.id)
        )
    ).scalars().all()
    services = [
        {
            "id": s.id,
            "name": s.name,
            "duration_min": s.duration_min,
            "price_inr": f"{s.price_inr:.2f}",
            "effective_price_inr": f"{(s.offer_price_inr if s.offer_price_inr is not None else s.price_inr):.2f}",
        }
        for s in rows
    ]
    return _templates.TemplateResponse(
        request,
        "services.html",
        {
            "title": "Services & Price",
            "nav": "services",
            "admin": admin,
            "business": biz,
            "services": services,
            "message": "Naya price live ho gaya!" if saved else None,
        },
    )


@router.post("/services/{service_id}/price")
async def service_update_price(
    service_id: int,
    price_inr: str = Form(...),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return RedirectResponse(url="/dashboard/login", status_code=303)
    svc = (
        await db.execute(select(Service).where(Service.id == service_id, Service.business_id == biz.id))
    ).scalar_one_or_none()
    if svc:
        try:
            val = Decimal(price_inr.strip())
            if val >= 0:
                svc.price_inr = val
                await db.commit()
        except InvalidOperation:
            pass
    return RedirectResponse(url="/dashboard/services?saved=1", status_code=303)


@router.post("/services/create")
async def service_create_ui(
    name: str = Form(...),
    duration_min: int = Form(...),
    price_inr: str = Form(...),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return RedirectResponse(url="/dashboard/login", status_code=303)
    try:
        val = Decimal(price_inr.strip())
        if val >= 0 and duration_min > 0:
            db.add(
                Service(
                    business_id=biz.id,
                    name=name.strip()[:80],
                    duration_min=duration_min,
                    price_inr=val,
                    status="live",
                    active=True,
                )
            )
            await db.commit()
    except InvalidOperation:
        pass
    return RedirectResponse(url="/dashboard/services?saved=1", status_code=303)


@router.get("/documents", response_class=HTMLResponse)
async def documents_page(
    request: Request,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return RedirectResponse(url="/dashboard/login", status_code=303)
    docs = (
        await db.execute(
            select(Document)
            .where(Document.business_id == biz.id, Document.status != "deleted")
            .order_by(Document.id.desc())
        )
    ).scalars().all()
    return _templates.TemplateResponse(
        request,
        "documents.html",
        {"title": "Documents", "nav": "documents", "admin": admin, "business": biz, "documents": docs},
    )


@router.get("/chat", response_class=HTMLResponse)
async def chat_page(
    request: Request,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return RedirectResponse(url="/dashboard/login", status_code=303)
    return _templates.TemplateResponse(
        request,
        "chat.html",
        {"title": "Test Chat", "nav": "chat", "admin": admin, "business": biz, "token": access_token},
    )
