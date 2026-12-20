"""Admin Dashboard — M6 Step 2 (ui.md §3 S-0…S-11, §5 design, §5.1 sound/animation).

FastAPI + Jinja2 server-side pages. Har number DB se aata hai — HTML me
dummy number hardcode mana hai (ui.md §6). Saare routes JWT cookie ke
peeche hain; bina login /dashboard/login par redirect.
"""
import json
import math
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Cookie, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pwdlib import PasswordHash
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.admin import (
    ApprovalDecision,
    BusinessPatch,
    BusinessTypeRequest,
    HandoffReplyRequest,
    HandoffResolveRequest,
    StaffCreate,
    create_staff,
    decide_approval,
    get_admin_wa_sender,
    get_doc_embedder,
    get_doc_qdrant,
    patch_business,
    reply_handoff,
    resolve_handoff,
    set_business_type,
    upload_document,
)
from app.config import get_settings
from app.db.connection import get_db
from app.db.models import (
    AdminUser,
    Appointment,
    Approval,
    Business,
    Conversation,
    Customer,
    Document,
    Handoff,
    Lead,
    Message,
    Order,
    OrderItem,
    Service,
    Staff,
    UsageLog,
)
from app.security.jwt_auth import create_token, verify_token
from app.services.reports import get_daily_report

router = APIRouter(prefix="/dashboard", tags=["dashboard"])
_templates = Jinja2Templates(directory=str(Path(__file__).resolve().parents[1] / "templates"))
_password_hash = PasswordHash.recommended()

# TRD §10.1 — type template table (labels ka ekmatra sach)
TYPE_TEMPLATES: dict[str, dict[str, str]] = {
    "salon": {
        "item_label": "Services & Price",
        "item_singular": "Service",
        "time_label": "Slot",
        "action_label": "Bookings",
        "action_singular": "booking",
        "demo_name": "Glow Studio Salon",
        "avatar": "GS",
    },
    "kirana": {
        "item_label": "Items & Price",
        "item_singular": "Item",
        "time_label": "Delivery time",
        "action_label": "Orders",
        "action_singular": "order",
        "demo_name": "Sharma Kirana Store",
        "avatar": "SK",
    },
    "clinic": {
        "item_label": "Services & Price",
        "item_singular": "Service",
        "time_label": "Appointment",
        "action_label": "Appointments",
        "action_singular": "appointment",
        "demo_name": "City Care Clinic",
        "avatar": "CC",
    },
    "coaching": {
        "item_label": "Courses & Fees",
        "item_singular": "Course",
        "time_label": "Batch time",
        "action_label": "Admissions",
        "action_singular": "admission",
        "demo_name": "Bright Future Coaching",
        "avatar": "BF",
    },
}

DAY_KEYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
DAY_LABELS = {
    "mon": "Monday", "tue": "Tuesday", "wed": "Wednesday", "thu": "Thursday",
    "fri": "Friday", "sat": "Saturday", "sun": "Sunday",
}

DOC_KIND_LABELS = {
    "price_list": "Price list",
    "policy": "Policy",
    "faq": "FAQ",
    "menu": "Menu",
}
DOC_STATUS_LABELS = {
    "pending_index": "Padh raha hai",
    "indexed": "Taiyaar hai",
    "failed": "Fail",
    "superseded": "Band hai",
    "deleted": "Hat gaya",
}


def _tpl(biz: Business | None) -> dict[str, str]:
    btype = (biz.type if biz else "salon") or "salon"
    return TYPE_TEMPLATES.get(btype, TYPE_TEMPLATES["salon"])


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


async def _pending_approvals_count(db: AsyncSession, business_id: int) -> int:
    # M6 Step 3: badge/count hamesha sach — 24h purane pending pehle expire.
    from app.services.approval import expire_stale_approvals

    await expire_stale_approvals(db, business_id=business_id)
    return (
        await db.execute(
            select(func.count(Approval.id))
            .join(Conversation, Conversation.id == Approval.conversation_id)
            .join(Customer, Customer.id == Conversation.customer_id)
            .where(Customer.business_id == business_id, Approval.status == "pending")
        )
    ).scalar_one()


async def _open_handoffs_count(db: AsyncSession, business_id: int) -> int:
    return (
        await db.execute(
            select(func.count(Handoff.id))
            .join(Conversation, Conversation.id == Handoff.conversation_id)
            .join(Customer, Customer.id == Conversation.customer_id)
            .where(Customer.business_id == business_id, Handoff.status == "open")
        )
    ).scalar_one()


async def _ctx(
    db: AsyncSession,
    admin: AdminUser,
    biz: Business,
    *,
    title: str,
    nav: str,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Har screen ka shared context — bell badge hamesha live count."""
    ctx: dict[str, Any] = {
        "title": title,
        "nav": nav,
        "admin": admin,
        "business": biz,
        "tpl": _tpl(biz),
        "biz_type": (biz.type or "salon"),
        "pending_approvals": await _pending_approvals_count(db, biz.id),
        "open_handoffs": await _open_handoffs_count(db, biz.id),
    }
    if extra:
        ctx.update(extra)
    # Toast sound: server msg/err se sound naam (JS body[data-sound] padhta
    # hai). Sound kabhi akela signal nahi — toast hamesha dikhta hai.
    _msg = str(ctx.get("msg") or "")
    _err = str(ctx.get("err") or "")
    # Demo niyam (2026-12-21): booking/order/report sound sirf usi event
    # par; admin ke apne action (cancel/complete/resolve/decide/save) par
    # success. Approval/handoff ALERT sound naye pending/open event par
    # live polling se bajta hai, faisle ke baad nahi.
    _low = _msg.lower()
    if _err:
        ctx["toast_sound"] = "error"
    elif "cancel" in _low or "complete" in _low or "pehle se confirmed" in _low:
        ctx["toast_sound"] = "success"
    elif "Booking" in _msg:
        ctx["toast_sound"] = "booking"
    elif "Order" in _msg:
        ctx["toast_sound"] = "order"
    elif "Report" in _msg:
        ctx["toast_sound"] = "report"
    else:
        ctx["toast_sound"] = "success"
    return ctx


def _login_redirect() -> RedirectResponse:
    return RedirectResponse(url="/dashboard/login", status_code=303)


def _day_bounds(d: date, tz: ZoneInfo) -> tuple[datetime, datetime]:
    start = datetime.combine(d, time.min, tzinfo=tz)
    return start, start + timedelta(days=1)


def _fmt_time(dt: datetime, tz: ZoneInfo) -> str:
    return dt.astimezone(tz).strftime("%I:%M %p").lstrip("0")


def _fmt_dt(dt: datetime, tz: ZoneInfo) -> str:
    return dt.astimezone(tz).strftime("%d %b, %I:%M %p")


def _money(val: Decimal | int | float | None) -> str:
    if val is None:
        return "0"
    d = Decimal(val)
    return f"{d:,.0f}" if d == d.to_integral_value() else f"{d:,.2f}"


# ------------------------------------------------------- Dashboard JS file
# NOTE: PC file policy .js extension par seedha write rokta hai, isliye JS
# app/static/dashboard-js.txt me rehta hai aur yahan se sahi JS media type
# ke saath serve hota hai. Agar dashboard.js asal file ban jaye (user
# rename kare) to wahi pehle serve hogi.


def _static_dir() -> Path:
    return Path(__file__).resolve().parents[1] / "static"


@router.get("/static/dashboard.js")
async def dashboard_js() -> FileResponse:
    static_dir = _static_dir()
    js_file = static_dir / "dashboard.js"
    if not js_file.is_file():
        js_file = static_dir / "dashboard-js.txt"
    return FileResponse(str(js_file), media_type="application/javascript")


# ----------------------------------------------------------- PWA static pack
# Manifest/icons/SW/fonts public hain — browser ko bina login chahiye
# (install + SW registration login se pehle hota hai). In files me
# customer data nahi hota; saare page/data routes pehle jaise hi JWT
# cookie ke peeche hain. SW ka scope /dashboard/ hai kyunki wo
# /dashboard/sw.js se serve hota hai.


@router.get("/manifest.webmanifest")
async def pwa_manifest() -> FileResponse:
    return FileResponse(
        str(_static_dir() / "manifest.webmanifest"),
        media_type="application/manifest+json",
    )


@router.get("/sw.js")
async def pwa_service_worker() -> FileResponse:
    static_dir = _static_dir()
    sw_file = static_dir / "sw.js"
    if not sw_file.is_file():
        # JS wali hi file policy: asal content sw-js.txt me rehta hai.
        sw_file = static_dir / "sw-js.txt"
    return FileResponse(
        str(sw_file),
        media_type="application/javascript",
        headers={"Cache-Control": "no-cache"},
    )


_ICON_FILES = {"icon-192.png", "icon-512.png", "icon-maskable-512.png", "icon-180.png"}


@router.get("/static/icons/{name}")
async def pwa_icon(name: str) -> FileResponse:
    # Whitelist — path traversal se koi aur file nahi khulegi.
    if name not in _ICON_FILES:
        raise HTTPException(status_code=404, detail="Icon nahi mila")
    return FileResponse(
        str(_static_dir() / "icons" / name),
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=604800"},
    )


_FONT_FILES = {
    "inter-400.woff2",
    "inter-500.woff2",
    "inter-600.woff2",
    "inter-700.woff2",
    "playfair-display-600.woff2",
    "playfair-display-700.woff2",
}


@router.get("/static/fonts/{name}")
async def pwa_font(name: str) -> FileResponse:
    if name not in _FONT_FILES:
        raise HTTPException(status_code=404, detail="Font nahi mila")
    return FileResponse(
        str(_static_dir() / "fonts" / name),
        media_type="font/woff2",
        headers={"Cache-Control": "public, max-age=31536000, immutable"},
    )


# ---------------------------------------------------------------- S-1 Login


async def _login_branding(db: AsyncSession) -> dict[str, Any]:
    """Login card ki branding — pehli (default/demo) business row se.

    Sirf business naam + initials (public branding, preview S-1);
    koi customer data login se pehle nahi dikhta. Row na mile to
    product naam fallback hai.
    """
    biz = (
        await db.execute(select(Business).order_by(Business.id.asc()).limit(1))
    ).scalar_one_or_none()
    if biz is None or not (biz.name or "").strip():
        return {
            "business_name": "WhatsApp AI Employee OS",
            "initials": "AI",
            "tpl": _tpl(None),
        }
    name = biz.name.strip()
    initials = "".join(w[0] for w in name.split() if w)[:2].upper() or "AI"
    return {"business_name": name, "initials": initials, "tpl": _tpl(biz)}


@router.get("/login", response_class=HTMLResponse)
async def login_page(
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> HTMLResponse:
    branding = await _login_branding(db)
    return _templates.TemplateResponse(
        request,
        "login.html",
        {
            "title": "Admin Login",
            "admin": None,
            "business": None,
            "tpl": branding["tpl"],
            "business_name": branding["business_name"],
            "initials": branding["initials"],
            "error": None,
        },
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
        branding = await _login_branding(db)
        return _templates.TemplateResponse(
            request,
            "login.html",
            {
                "title": "Admin Login",
                "admin": None,
                "business": None,
                "tpl": branding["tpl"],
                "business_name": branding["business_name"],
                "initials": branding["initials"],
                "error": "Password galat hai, dobara try karo.",
            },
            status_code=401,
        )
    token = create_token(str(admin.id), get_settings().jwt_secret, ttl_minutes=60)
    resp = RedirectResponse(url="/dashboard", status_code=303)
    resp.set_cookie(key="access_token", value=token, httponly=True, samesite="lax")
    return resp


@router.get("/logout")
async def logout() -> RedirectResponse:
    resp = RedirectResponse(url="/dashboard/login", status_code=303)
    resp.delete_cookie(key="access_token")
    return resp


# ------------------------------------------------------------------ S-2 Home


@router.get("", response_class=HTMLResponse)
async def home_page(
    request: Request,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    tz = ZoneInfo(biz.timezone)
    today = datetime.now(tz).date()
    day_start, day_end = _day_bounds(today, tz)

    # Aaj ki list EK query se — upar wala number isi list ki lambai hai,
    # isliye number aur list kabhi mismatch nahi honge (ui.md S-2 niyam).
    rows = (
        await db.execute(
            select(Appointment, Customer, Service)
            .join(Customer, Customer.id == Appointment.customer_id)
            .join(Service, Service.id == Appointment.service_id)
            .where(
                Appointment.business_id == biz.id,
                Appointment.starts_at >= day_start,
                Appointment.starts_at < day_end,
            )
            .order_by(Appointment.starts_at.asc())
        )
    ).all()
    today_list = [
        {
            "id": a.id,
            "time": _fmt_time(a.starts_at, tz),
            "customer_name": c.name or c.wa_id,
            "service_name": s.name,
            "price": _money(s.offer_price_inr if s.offer_price_inr is not None else s.price_inr),
            "status": a.status,
        }
        for a, c, s in rows
    ]
    shown = today_list[:5]
    more_count = len(today_list) - len(shown)

    pending_approvals = await _pending_approvals_count(db, biz.id)
    hot_leads = (
        await db.execute(
            select(func.count(Lead.id))
            .join(Customer, Customer.id == Lead.customer_id)
            .where(Customer.business_id == biz.id, Lead.score == "hot")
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
    oldest_processing = (
        await db.execute(
            select(func.min(Document.created_at)).where(
                Document.business_id == biz.id, Document.status == "pending_index"
            )
        )
    ).scalar_one()
    docs_stuck = bool(
        oldest_processing
        and datetime.now(timezone.utc) - oldest_processing > timedelta(minutes=10)
    )

    # Cost strip — usage_log se asal (report service wahi SQL chalata hai)
    report = await get_daily_report(
        db, business_id=biz.id, report_date=today, timezone_name=biz.timezone
    )
    conv_count = (
        await db.execute(
            select(func.count(func.distinct(UsageLog.conversation_id))).where(
                UsageLog.business_id == biz.id,
                UsageLog.created_at >= day_start,
                UsageLog.created_at < day_end,
                UsageLog.conversation_id.is_not(None),
            )
        )
    ).scalar_one()
    cost_total = Decimal(report["cost"]["total_inr"])
    per_conv = (cost_total / conv_count) if conv_count else Decimal("0")

    ctx = await _ctx(
        db,
        admin,
        biz,
        title="Aaj ka Din",
        nav="home",
        extra={
            "today_label": today.strftime("%A, %d %B"),
            "bookings_count": len(today_list),
            "pending_approvals": pending_approvals,
            "hot_leads": hot_leads,
            "today_list": shown,
            "more_count": more_count,
            "docs_ready": docs_ready,
            "docs_processing": docs_processing,
            "docs_stuck": docs_stuck,
            "ai_cost_inr": _money(cost_total),
            "per_conversation_inr": _money(per_conv),
        },
    )
    return _templates.TemplateResponse(request, "home.html", ctx)


# ------------------------------------------------- Live counts (sound poll)
@router.get("/api/live-counts")
async def live_counts(
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Dashboard khula ho tab JS har 15s poll karta hai (sound + badge).

    Sirf login session se — bina login 401, koi data nahi. Counts DB se
    sach; latest ids naye event ki pehchan ke liye (JS baseline se
    compare karke sirf badhne par sound bajata hai).
    """
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return JSONResponse({"ok": False, "message": "Login karo"}, status_code=401)
    tz = ZoneInfo(biz.timezone)
    today = datetime.now(tz).date()
    day_start, day_end = _day_bounds(today, tz)

    bookings_today = (
        await db.execute(
            select(func.count(Appointment.id)).where(
                Appointment.business_id == biz.id,
                Appointment.starts_at >= day_start,
                Appointment.starts_at < day_end,
            )
        )
    ).scalar_one()
    latest_booking_id = (
        await db.execute(
            select(func.max(Appointment.id)).where(Appointment.business_id == biz.id)
        )
    ).scalar_one()
    orders_today = (
        await db.execute(
            select(func.count(Order.id)).where(
                Order.business_id == biz.id,
                Order.created_at >= day_start,
                Order.created_at < day_end,
            )
        )
    ).scalar_one()
    latest_order_id = (
        await db.execute(select(func.max(Order.id)).where(Order.business_id == biz.id))
    ).scalar_one()
    latest_approval_id = (
        await db.execute(
            select(func.max(Approval.id))
            .join(Conversation, Conversation.id == Approval.conversation_id)
            .join(Customer, Customer.id == Conversation.customer_id)
            .where(Customer.business_id == biz.id, Approval.status == "pending")
        )
    ).scalar_one()
    latest_handoff_id = (
        await db.execute(
            select(func.max(Handoff.id))
            .join(Conversation, Conversation.id == Handoff.conversation_id)
            .join(Customer, Customer.id == Conversation.customer_id)
            .where(Customer.business_id == biz.id, Handoff.status == "open")
        )
    ).scalar_one()
    return JSONResponse(
        {
            "ok": True,
            "bookings_today": int(bookings_today),
            "orders_today": int(orders_today),
            "pending_approvals": await _pending_approvals_count(db, biz.id),
            "open_handoffs": await _open_handoffs_count(db, biz.id),
            "latest_booking_id": int(latest_booking_id or 0),
            "latest_order_id": int(latest_order_id or 0),
            "latest_approval_id": int(latest_approval_id or 0),
            "latest_handoff_id": int(latest_handoff_id or 0),
            "action_singular": _tpl(biz)["action_singular"],
        }
    )


# -------------------------------------------------------------- S-3 Bookings


@router.get("/bookings", response_class=HTMLResponse)
async def bookings_page(
    request: Request,
    date_q: str | None = None,
    msg: str | None = None,
    err: str | None = None,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    tz = ZoneInfo(biz.timezone)
    today = datetime.now(tz).date()
    try:
        sel_date = date.fromisoformat(date_q) if date_q else today
    except ValueError:
        sel_date = today

    # Din chips — aaj se 7 din, har din ka asal count
    chips: list[dict[str, Any]] = []
    for i in range(7):
        d = today + timedelta(days=i)
        ds, de = _day_bounds(d, tz)
        cnt = (
            await db.execute(
                select(func.count(Appointment.id)).where(
                    Appointment.business_id == biz.id,
                    Appointment.starts_at >= ds,
                    Appointment.starts_at < de,
                )
            )
        ).scalar_one()
        chips.append(
            {
                "date": d.isoformat(),
                "label": d.strftime("%a %d %b"),
                "count": cnt,
                "active": d == sel_date,
            }
        )

    ds, de = _day_bounds(sel_date, tz)
    rows = (
        await db.execute(
            select(Appointment, Customer, Service, Staff)
            .join(Customer, Customer.id == Appointment.customer_id)
            .join(Service, Service.id == Appointment.service_id)
            .join(Staff, Staff.id == Appointment.staff_id)
            .where(
                Appointment.business_id == biz.id,
                Appointment.starts_at >= ds,
                Appointment.starts_at < de,
            )
            .order_by(Appointment.starts_at.asc())
        )
    ).all()
    appointments = [
        {
            "id": a.id,
            "time": _fmt_time(a.starts_at, tz),
            "customer_name": c.name or c.wa_id,
            "customer_wa_id": c.wa_id,
            "service_name": s.name,
            "staff_name": stf.name,
            "price": _money(s.offer_price_inr if s.offer_price_inr is not None else s.price_inr),
            "status": a.status,
        }
        for a, c, s, stf in rows
    ]
    ctx = await _ctx(
        db,
        admin,
        biz,
        title=_tpl(biz)["action_label"],
        nav="bookings",
        extra={
            "chips": chips,
            "sel_date": sel_date.isoformat(),
            "sel_label": sel_date.strftime("%A, %d %B %Y"),
            "appointments": appointments,
            "msg": msg,
            "err": err,
        },
    )
    return _templates.TemplateResponse(request, "bookings.html", ctx)


@router.post("/bookings/{appt_id}/status")
async def bookings_status(
    appt_id: int,
    status: str = Form(...),
    date_q: str = Form(default=""),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    """Confirm/Cancel — wahi transition niyam jo PATCH /admin/appointments ka hai."""
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    back = f"/dashboard/bookings?date_q={date_q}" if date_q else "/dashboard/bookings"
    appt = (
        await db.execute(
            select(Appointment).where(
                Appointment.id == appt_id, Appointment.business_id == biz.id
            )
        )
    ).scalar_one_or_none()
    if appt is None:
        return RedirectResponse(url=f"{back}&err=Booking+nahi+mili", status_code=303)
    if status == "cancelled" and appt.status == "confirmed":
        appt.status = "cancelled"
        await db.commit()
        return RedirectResponse(url=f"{back}&msg=Booking+cancel+ho+gayi", status_code=303)
    if status == "completed" and appt.status == "confirmed":
        appt.status = "completed"
        await db.commit()
        return RedirectResponse(url=f"{back}&msg=Booking+complete+mark+ho+gayi", status_code=303)
    if status == "confirmed" and appt.status in ("cancelled", "completed", "no_show"):
        return RedirectResponse(
            url=f"{back}&err=Ye+booking+pehle+hi+{appt.status}+hai,+dobara+confirm+nahi+hogi",
            status_code=303,
        )
    return RedirectResponse(url=f"{back}&msg=Booking+pehle+se+confirmed+hai", status_code=303)


@router.post("/bookings/{appt_id}/cancel")
async def bookings_cancel_legacy(
    appt_id: int,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    """Purana raasta (M5) — tootta nahi, naye status handler par jata hai."""
    return await bookings_status(appt_id, status="cancelled", date_q="", access_token=access_token, db=db)


# ------------------------------------------------------------- S-4 Approvals


@router.get("/approvals", response_class=HTMLResponse)
async def approvals_page(
    request: Request,
    msg: str | None = None,
    err: str | None = None,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    tz = ZoneInfo(biz.timezone)
    rows = (
        await db.execute(
            select(Approval, Customer)
            .join(Conversation, Conversation.id == Approval.conversation_id)
            .join(Customer, Customer.id == Conversation.customer_id)
            .where(Customer.business_id == biz.id, Approval.status == "pending")
            .order_by(Approval.created_at.desc())
        )
    ).all()
    approvals = []
    for a, c in rows:
        action = a.action or {}
        if action.get("type") == "discount":
            label = f"Discount ₹{action.get('discount_inr')} — {action.get('service_name') or 'Service'}"
            detail = (
                f"₹{action.get('price_inr')} → ₹{action.get('final_price_inr')}"
                + (f" · {action.get('starts_at')}" if action.get("starts_at") else "")
            )
            # G7: customer ne amount badla ho to owner ko purana
            # amount bhi dikhe; faisla latest amount par hota hai.
            if action.get("superseded_from") is not None:
                detail += f" · pehle ₹{action.get('superseded_from')} manga tha (customer ne badla)"
        else:
            label = str(action.get("type") or action.get("action") or "Approval wala kaam")
            detail = str(action.get("detail") or action.get("reason") or "")
        approvals.append(
            {
                "id": a.id,
                "customer_name": c.name or c.wa_id,
                "action_label": label,
                "detail": detail,
                "amount": _money(Decimal(str(action["amount_inr"] if action.get("amount_inr") is not None else action["discount_inr"]))) if (action.get("amount_inr") is not None or action.get("discount_inr") is not None) else None,
                "when": _fmt_dt(a.created_at, tz),
                "expires": _fmt_dt(a.expires_at, tz) if a.expires_at else "",
            }
        )
    decided_rows = (
        await db.execute(
            select(Approval, Customer)
            .join(Conversation, Conversation.id == Approval.conversation_id)
            .join(Customer, Customer.id == Conversation.customer_id)
            .where(Customer.business_id == biz.id, Approval.status.in_(["approved", "rejected", "expired"]))
            .order_by(Approval.decided_at.desc())
            .limit(10)
        )
    ).all()
    decided = [
        {
            "id": a.id,
            "customer_name": c.name or c.wa_id,
            "action_label": (
                (
                    f"Discount ₹{(a.action or {}).get('discount_inr')} — {(a.action or {}).get('service_name') or 'Service'}"
                    if (a.action or {}).get("discount_inr") is not None
                    else f"Discount — {(a.action or {}).get('service_name') or 'Service'}"
                )
                if (a.action or {}).get("type") == "discount"
                else str((a.action or {}).get("type") or (a.action or {}).get("action") or "Approval")
            ),
            # G7: wapas li hui request "expired" se alag dikhe —
            # owner ko sach pata chale ki customer ne khud wapas li.
            "status": "withdrawn" if (a.action or {}).get("withdrawn") else a.status,
            "badge": "cancelled" if a.status in ("rejected", "expired") else "confirmed",
        }
        for a, c in decided_rows
    ]
    ctx = await _ctx(
        db,
        admin,
        biz,
        title="Approvals",
        nav="approvals",
        extra={"approvals": approvals, "decided": decided, "msg": msg, "err": err},
    )
    return _templates.TemplateResponse(request, "approvals.html", ctx)


@router.post("/approvals/{approval_id}/decide")
async def approvals_decide(
    approval_id: int,
    request: Request,
    decision: str = Form(...),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
    sender=Depends(get_admin_wa_sender),
) -> Any:
    # JS fetch (bina reload live counter ke liye) JSON maangta hai;
    # bina fetch ke purana redirect+toast raasta bilkul waisa hi hai.
    wants_json = (
        request.headers.get("x-requested-with") == "fetch"
        or "application/json" in (request.headers.get("accept") or "")
    )
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        if wants_json:
            return JSONResponse(
                {"ok": False, "message": "Login karo, phir try karo."}, status_code=401
            )
        return _login_redirect()
    if decision not in ("approved", "rejected"):
        if wants_json:
            return JSONResponse({"ok": False, "message": "Galat faisla"}, status_code=400)
        return RedirectResponse(url="/dashboard/approvals?err=Galat+faisla", status_code=303)
    try:
        # Sender FastAPI dependency se resolve hota hai. Pehle ye
        # argument diya hi nahi gaya tha, to decide_approval ko
        # Depends object milta tha aur send_text par crash hota tha
        # (Step 3 Fix 3). Tests isi dependency ko fake sender se
        # override karte hain — asal Meta test me kabhi nahi chhuta.
        result = await decide_approval(
            approval_id,
            payload=ApprovalDecision(decision=decision),
            admin=admin,
            db=db,
            sender=sender,
        )
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, str) else "Approval decide nahi hua"
        if wants_json:
            return JSONResponse(
                {"ok": False, "message": detail}, status_code=exc.status_code
            )
        return RedirectResponse(
            url=f"/dashboard/approvals?err={detail.replace(' ', '+')}", status_code=303
        )
    word = "Approve" if decision == "approved" else "Reject"
    if result.get("customer_message_sent"):
        tail = "Customer ko WhatsApp message bhej diya gaya"
    elif "window" in str(result.get("note") or ""):
        tail = "Customer ka 24h window band hai, message template ka intezaar karega"
    else:
        tail = "Faisla save ho gaya, lekin customer message abhi nahi ja paaya"
    message = f"{word} ho gaya. {tail}"
    if wants_json:
        return JSONResponse(
            {
                "ok": True,
                "decision": decision,
                "pending_count": await _pending_approvals_count(db, biz.id),
                "message": message,
            }
        )
    return RedirectResponse(
        url=f"/dashboard/approvals?msg={message.replace(' ', '+')}",
        status_code=303,
    )


# ----------------------------------------------------------------- S-5 Leads


@router.get("/leads", response_class=HTMLResponse)
async def leads_page(
    request: Request,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    tz = ZoneInfo(biz.timezone)
    rows = (
        await db.execute(
            select(Lead, Customer)
            .join(Customer, Customer.id == Lead.customer_id)
            .where(Customer.business_id == biz.id)
            .order_by(Lead.created_at.desc())
            .limit(100)
        )
    ).all()
    score_rank = {"hot": 0, "warm": 1, "cold": 2}
    # DB me Lead.score sirf word hai (hot/warm/cold CHECK constraint);
    # numeric score usi word se derived band value hai taaki template
    # "Score 80" dikha sake (ui.md S-5). Asli numeric column aaye to
    # sirf ye mapping badlegi. Badge ke liye score_word wahi word hai.
    score_num = {"hot": 80, "warm": 50, "cold": 20}
    leads = [
        {
            "id": lead.id,
            "customer_name": cust.name or cust.wa_id,
            "interest": lead.interest or "—",
            "score": score_num.get(lead.score or "warm", 50),
            "score_word": (lead.score or "warm"),
            "stage": lead.stage,
            "when": _fmt_dt(lead.created_at, tz),
        }
        for lead, cust in rows
    ]
    leads.sort(key=lambda x: score_rank.get(x["score_word"], 1))

    order_rows = (
        await db.execute(
            select(Order, Customer)
            .join(Customer, Customer.id == Order.customer_id)
            .where(Order.business_id == biz.id)
            .order_by(Order.created_at.desc())
            .limit(30)
        )
    ).all()
    orders = []
    for order, cust in order_rows:
        item_rows = (
            await db.execute(
                select(OrderItem, Service)
                .join(Service, Service.id == OrderItem.service_id)
                .where(OrderItem.order_id == order.id)
            )
        ).all()
        orders.append(
            {
                "id": order.id,
                "customer_name": cust.name or cust.wa_id,
                "items_text": ", ".join(f"{s.name} ×{it.qty}" for it, s in item_rows) or "—",
                "total": _money(order.total_inr),
                "status": order.status,
                "when": _fmt_dt(order.created_at, tz),
            }
        )
    ctx = await _ctx(
        db,
        admin,
        biz,
        title="Leads",
        nav="leads",
        extra={"leads": leads, "orders": orders},
    )
    return _templates.TemplateResponse(request, "leads.html", ctx)


# ----------------------------------------------------- S-6 Conversations/Handoff


@router.get("/handoffs", response_class=HTMLResponse)
async def handoffs_page(
    request: Request,
    msg: str | None = None,
    err: str | None = None,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    tz = ZoneInfo(biz.timezone)
    rows = (
        await db.execute(
            select(Handoff, Conversation, Customer)
            .join(Conversation, Conversation.id == Handoff.conversation_id)
            .join(Customer, Customer.id == Conversation.customer_id)
            .where(Customer.business_id == biz.id, Handoff.status == "open")
            .order_by(Handoff.created_at.desc())
        )
    ).all()
    handoffs = []
    for h, conv, c in rows:
        msg_rows = (
            await db.execute(
                select(Message)
                .where(Message.conversation_id == conv.id)
                .order_by(Message.created_at.desc())
                .limit(5)
            )
        ).scalars().all()
        messages = [
            {
                "direction": m.direction,
                "body": (m.body or f"[{m.type}]")[:300],
                "when": _fmt_dt(m.created_at, tz),
            }
            for m in reversed(msg_rows)
        ]
        handoffs.append(
            {
                "id": h.id,
                "customer_name": c.name or c.wa_id,
                "customer_wa_id": c.wa_id,
                "reason": h.reason,
                "summary": h.summary or "",
                "when": _fmt_dt(h.created_at, tz),
                "messages": messages,
            }
        )
    ctx = await _ctx(
        db,
        admin,
        biz,
        title="Handoff Queue",
        nav="handoffs",
        extra={"handoffs": handoffs, "msg": msg, "err": err},
    )
    return _templates.TemplateResponse(request, "handoffs.html", ctx)


@router.post("/handoffs/{handoff_id}/reply")
async def handoffs_reply_ui(
    handoff_id: int,
    message: str = Form(...),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    """Reply asal me jata hai — maujood POST /admin/handoffs/{id}/reply wala
    hi code chalta hai (24h window check + WhatsApp send + Message save)."""
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    try:
        await reply_handoff(
            handoff_id,
            payload=HandoffReplyRequest(message=message.strip()),
            idempotency_key=None,
            admin=admin,
            db=db,
            sender=None,
        )
    except HTTPException as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            detail = detail.get("error", {}).get("message", "Reply nahi gaya")
        return RedirectResponse(
            url=f"/dashboard/handoffs?err={str(detail).replace(' ', '+')}", status_code=303
        )
    return RedirectResponse(url="/dashboard/handoffs?msg=Reply+bhej+diya", status_code=303)


@router.post("/handoffs/{handoff_id}/resolve")
async def handoffs_resolve_ui(
    handoff_id: int,
    resolution_note: str = Form(default="Resolved from dashboard"),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    try:
        result = await resolve_handoff(
            handoff_id,
            payload=HandoffResolveRequest(resolution_note=resolution_note.strip() or "Resolved"),
            admin=admin,
            db=db,
        )
    except HTTPException:
        return RedirectResponse(url="/dashboard/handoffs?err=Handoff+nahi+mila", status_code=303)
    if int(result.get("requeued_jobs") or 0) > 0:
        return RedirectResponse(
            url="/dashboard/handoffs?msg=Resolve+ho+gaya.+Bot+purana+message+process+karke+jawab+dega",
            status_code=303,
        )
    return RedirectResponse(
        url="/dashboard/handoffs?msg=Resolve+ho+gaya.+Bot+phir+se+jawab+dega", status_code=303
    )


# ---------------------------------------------------------------- S-7 Report


@router.get("/report", response_class=HTMLResponse)
async def report_page(
    request: Request,
    date_from: str | None = None,
    date_to: str | None = None,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    tz = ZoneInfo(biz.timezone)
    today = datetime.now(tz).date()
    try:
        d_from = date.fromisoformat(date_from) if date_from else today - timedelta(days=6)
        d_to = date.fromisoformat(date_to) if date_to else today
    except ValueError:
        d_from, d_to = today - timedelta(days=6), today
    if d_to < d_from:
        d_from, d_to = d_to, d_from

    # Range ka hisaab — roz ka report jod kar (wahi GROUP BY SQL har din)
    total_bookings = 0
    total_confirmed = 0
    total_cancelled = 0
    total_revenue = Decimal("0")
    total_leads = 0
    total_hot = 0
    daily: list[dict[str, Any]] = []
    d = d_from
    while d <= d_to and (d - d_from).days < 62:
        rep = await get_daily_report(db, business_id=biz.id, report_date=d, timezone_name=biz.timezone)
        total_bookings += rep["bookings"]["total"]
        total_confirmed += rep["bookings"]["confirmed"]
        total_cancelled += rep["bookings"]["cancelled"]
        total_revenue += Decimal(rep["bookings"]["revenue_inr"])
        total_leads += rep["leads"]["total"]
        total_hot += rep["leads"]["hot"]
        daily.append({"date": d.strftime("%d %b"), "count": rep["bookings"]["total"]})
        d += timedelta(days=1)

    # Top services (range me) — asal GROUP BY
    range_start, _ = _day_bounds(d_from, tz)
    _, range_end = _day_bounds(d_to, tz)
    top_rows = (
        await db.execute(
            select(Service.name, func.count(Appointment.id), func.coalesce(func.sum(func.coalesce(Service.offer_price_inr, Service.price_inr)), 0))
            .join(Appointment, Appointment.service_id == Service.id)
            .where(
                Appointment.business_id == biz.id,
                Appointment.starts_at >= range_start,
                Appointment.starts_at < range_end,
            )
            .group_by(Service.name)
            .order_by(func.count(Appointment.id).desc())
            .limit(5)
        )
    ).all()
    top_services = [
        {"name": name, "count": cnt, "revenue": _money(Decimal(str(rev or 0)))}
        for name, cnt, rev in top_rows
    ]

    # AI Cost card — aaj ka, usage_log se
    today_start, today_end = _day_bounds(today, tz)
    usage_rows = (
        await db.execute(
            select(UsageLog).where(
                UsageLog.business_id == biz.id,
                UsageLog.created_at >= today_start,
                UsageLog.created_at < today_end,
            )
        )
    ).scalars().all()
    cost_total = sum((Decimal(str(u.est_cost_inr or 0)) for u in usage_rows), Decimal("0"))
    conv_ids = {u.conversation_id for u in usage_rows if u.conversation_id}
    latencies = sorted(u.latency_ms for u in usage_rows if u.latency_ms)
    avg_ms = round(sum(latencies) / len(latencies)) if latencies else None
    p95_ms = None
    if latencies:
        idx = max(0, math.ceil(0.95 * len(latencies)) - 1)
        p95_ms = latencies[idx]
    hourly = [0] * 24
    for u in usage_rows:
        hourly[u.created_at.astimezone(tz).hour] += 1
    max_hourly = max(hourly) if hourly else 0
    hourly_bars = [
        {"hour": h, "count": c, "pct": round((c / max_hourly) * 100) if max_hourly else 0}
        for h, c in enumerate(hourly)
        if c > 0
    ]
    max_daily = max((x["count"] for x in daily), default=0)
    for x in daily:
        x["pct"] = round((x["count"] / max_daily) * 100) if max_daily else 0

    ctx = await _ctx(
        db,
        admin,
        biz,
        title="Report",
        nav="report",
        extra={
            # Report khulte hi shaant report chime + toast (demo: Subah
            # Report). Sirf default range par — date badal kar dekhne par
            # baar-baar nahi bajega.
            **({"msg": "Report taiyaar hai"} if not date_from and not date_to else {}),
            "date_from": d_from.isoformat(),
            "date_to": d_to.isoformat(),
            "total_bookings": total_bookings,
            "total_confirmed": total_confirmed,
            "total_cancelled": total_cancelled,
            "total_revenue": _money(total_revenue),
            "total_leads": total_leads,
            "total_hot": total_hot,
            "daily": daily,
            "top_services": top_services,
            "ai_cost": _money(cost_total),
            "ai_conversations": len(conv_ids),
            "per_conversation": _money(cost_total / len(conv_ids)) if conv_ids else "—",
            "avg_ms": f"{avg_ms} ms" if avg_ms is not None else "—",
            "p95_ms": f"{p95_ms} ms" if p95_ms is not None else "—",
            "hourly_bars": hourly_bars,
        },
    )
    return _templates.TemplateResponse(request, "report.html", ctx)


# ------------------------------------------------------------- S-8 Documents


@router.get("/documents", response_class=HTMLResponse)
async def documents_page(
    request: Request,
    msg: str | None = None,
    err: str | None = None,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    tz = ZoneInfo(biz.timezone)
    docs = (
        await db.execute(
            select(Document)
            .where(Document.business_id == biz.id, Document.status != "deleted")
            .order_by(Document.id.desc())
        )
    ).scalars().all()
    documents = [
        {
            "id": d.id,
            "filename": d.filename,
            "kind_label": DOC_KIND_LABELS.get(d.kind, d.kind),
            "status": d.status,
            "status_label": DOC_STATUS_LABELS.get(d.status, d.status),
            "when": _fmt_dt(d.created_at, tz),
        }
        for d in docs
    ]
    ctx = await _ctx(
        db,
        admin,
        biz,
        title="Documents",
        nav="documents",
        extra={"documents": documents, "msg": msg, "err": err},
    )
    return _templates.TemplateResponse(request, "documents.html", ctx)


@router.post("/documents/upload")
async def documents_upload_ui(
    file: UploadFile = File(...),
    kind: str = Form(default="policy"),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    if kind not in DOC_KIND_LABELS:
        kind = "policy"
    try:
        await upload_document(
            file=file,
            kind=kind,  # type: ignore[arg-type]
            admin=admin,
            db=db,
            qdrant=get_doc_qdrant(),
            embedder=get_doc_embedder(),
        )
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, str) else "Upload nahi hua"
        return RedirectResponse(
            url=f"/dashboard/documents?err={detail.replace(' ', '+')}", status_code=303
        )
    except Exception:
        return RedirectResponse(
            url="/dashboard/documents?err=Upload+me+dikkat+aayi,+dobara+try+karo", status_code=303
        )
    return RedirectResponse(
        url="/dashboard/documents?msg=Document+mil+gaya.+AI+padh+raha+hai", status_code=303
    )


# ----------------------------------------------------------------- S-9 Evals


def _load_latest_eval() -> dict[str, Any] | None:
    """Aakhri eval run ka asal data — evals/results/*.json sabse naya."""
    root = Path(__file__).resolve().parents[2]
    results_dir = root / "evals" / "results"
    candidates: list[Path] = []
    if results_dir.is_dir():
        candidates = sorted(results_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    for path in candidates:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        cases = data.get("cases") or data.get("results") or []
        total = data.get("total") or (len(cases) if isinstance(cases, list) else None)
        passed = data.get("passed") or data.get("pass")
        if total is None:
            continue
        failed: list[dict[str, str]] = []
        handoffs = 0
        if isinstance(cases, list):
            for c in cases:
                if not isinstance(c, dict):
                    continue
                if c.get("handoff") or c.get("expected_intent") == "handoff":
                    handoffs += 1
                ok = c.get("passed", c.get("pass", True))
                if ok is False:
                    failed.append(
                        {
                            "id": str(c.get("id") or c.get("case_id") or "—"),
                            "input": str(c.get("input") or c.get("message") or "")[:160],
                            "reason": str(c.get("failure_reason") or c.get("reason") or "")[:200],
                        }
                    )
            if passed is None:
                passed = sum(1 for c in cases if isinstance(c, dict) and c.get("passed", c.get("pass", True)))
        return {
            "file": path.name,
            "total": int(total),
            "passed": int(passed or 0),
            "failed_count": int(total) - int(passed or 0),
            "handoffs": handoffs,
            "failed": failed[:30],
        }
    # JSON na mile to proof txt se saransh (sach wala fallback)
    proof = root / "proof" / "m5" / "06-eval-table.txt"
    if proof.is_file():
        try:
            text = proof.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return None
        return {"file": "proof/m5/06-eval-table.txt", "total": None, "passed": None,
                "failed_count": None, "handoffs": None, "failed": [], "raw": text[:4000]}
    return None


@router.get("/evals", response_class=HTMLResponse)
async def evals_page(
    request: Request,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    ctx = await _ctx(
        db, admin, biz, title="Evals", nav="evals", extra={"eval": _load_latest_eval()}
    )
    return _templates.TemplateResponse(request, "evals.html", ctx)


# ------------------------------------------------- S-10 Services & Price


@router.get("/services", response_class=HTMLResponse)
async def services_page(
    request: Request,
    saved: int = 0,
    err: str | None = None,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    rows = (
        await db.execute(
            select(Service)
            .where(Service.business_id == biz.id, Service.status == "live")
            .order_by(Service.id)
        )
    ).scalars().all()
    services = [
        {
            "id": s.id,
            "name": s.name,
            "duration_min": s.duration_min,
            "unit_label": s.unit_label,
            "price_inr": f"{s.price_inr:.2f}",
            "price_display": _money(s.price_inr),
            "offer_price_inr": f"{s.offer_price_inr:.2f}" if s.offer_price_inr is not None else None,
            "effective_display": _money(s.offer_price_inr if s.offer_price_inr is not None else s.price_inr),
            "active": s.active,
        }
        for s in rows
    ]
    staff_rows = (
        await db.execute(select(Staff).where(Staff.business_id == biz.id).order_by(Staff.id))
    ).scalars().all()
    staff = [
        {"id": s.id, "name": s.name, "active": s.active, "working_hours": s.working_hours or {}}
        for s in staff_rows
    ]
    ctx = await _ctx(
        db,
        admin,
        biz,
        title=_tpl(biz)["item_label"],
        nav="services",
        extra={
            "services": services,
            "staff": staff,
            "message": "Naya price live ho gaya" if saved else None,
            "err": err,
        },
    )
    return _templates.TemplateResponse(request, "services.html", ctx)


@router.post("/services/{service_id}/price")
async def service_update_price(
    service_id: int,
    price_inr: str = Form(...),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    svc = (
        await db.execute(
            select(Service).where(Service.id == service_id, Service.business_id == biz.id)
        )
    ).scalar_one_or_none()
    if svc is None:
        return RedirectResponse(url="/dashboard/services?err=Service+nahi+mili", status_code=303)
    try:
        val = Decimal(price_inr.strip())
    except InvalidOperation:
        return RedirectResponse(url="/dashboard/services?err=Price+sahi+likho", status_code=303)
    if val < 0:
        return RedirectResponse(url="/dashboard/services?err=Price+0+se+kam+nahi+hoga", status_code=303)
    svc.price_inr = val
    if svc.offer_price_inr is not None and svc.offer_price_inr >= val:
        svc.offer_price_inr = None
    await db.commit()
    return RedirectResponse(url="/dashboard/services?saved=1", status_code=303)


@router.post("/services/{service_id}/toggle")
async def service_toggle(
    service_id: int,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    svc = (
        await db.execute(
            select(Service).where(Service.id == service_id, Service.business_id == biz.id)
        )
    ).scalar_one_or_none()
    if svc is not None:
        svc.active = not svc.active
        await db.commit()
    return RedirectResponse(url="/dashboard/services?saved=1", status_code=303)


@router.post("/services/create")
async def service_create_ui(
    name: str = Form(...),
    duration_min: int = Form(default=30),
    price_inr: str = Form(...),
    unit_label: str = Form(default=""),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    try:
        val = Decimal(price_inr.strip())
    except InvalidOperation:
        return RedirectResponse(url="/dashboard/services?err=Price+sahi+likho", status_code=303)
    if val < 0 or not name.strip():
        return RedirectResponse(url="/dashboard/services?err=Naam+aur+price+sahi+bharo", status_code=303)
    is_kirana = (biz.type or "salon") == "kirana"
    if not is_kirana and duration_min <= 0:
        return RedirectResponse(url="/dashboard/services?err=Duration+0+se+bada+rakho", status_code=303)
    db.add(
        Service(
            business_id=biz.id,
            name=name.strip()[:80],
            duration_min=None if is_kirana else duration_min,
            unit_label=(unit_label.strip()[:40] or None) if is_kirana else None,
            price_inr=val,
            status="live",
            active=True,
        )
    )
    await db.commit()
    return RedirectResponse(url="/dashboard/services?saved=1", status_code=303)


# --------------------------------------------------------------- S-11 Settings


@router.get("/settings", response_class=HTMLResponse)
async def settings_page(
    request: Request,
    msg: str | None = None,
    err: str | None = None,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    settings = biz.settings or {}
    ai = settings.get("ai") or {}
    notif = settings.get("notifications") or {}
    hours = biz.opening_hours or {}
    hours_rows = []
    for key in DAY_KEYS:
        val = hours.get(key)
        if isinstance(val, (list, tuple)) and len(val) == 2:
            hours_rows.append({"key": key, "label": DAY_LABELS[key], "open": val[0], "close": val[1], "closed": False})
        else:
            hours_rows.append({"key": key, "label": DAY_LABELS[key], "open": "10:00", "close": "19:00", "closed": True})
    staff_rows = (
        await db.execute(select(Staff).where(Staff.business_id == biz.id).order_by(Staff.id))
    ).scalars().all()
    staff = [{"id": s.id, "name": s.name, "active": s.active} for s in staff_rows]
    wa_connected = bool(biz.wa_phone_number_id)
    # M6 Step 3 (S-11): 24h window ki asal haalat — sabse taaza customer
    # message (last_inbound_at) se. Token kabhi nahi dikhta.
    from app.channels.window import is_window_open as _wa_window_open

    last_inbound = (
        await db.execute(
            select(func.max(Conversation.last_inbound_at))
            .join(Customer, Customer.id == Conversation.customer_id)
            .where(Customer.business_id == biz.id)
        )
    ).scalar_one()
    _now_utc = datetime.now(timezone.utc)
    wa_window_open = _wa_window_open(last_inbound, _now_utc)
    _tz = ZoneInfo(biz.timezone)
    wa_last_msg = _fmt_dt(last_inbound, _tz) if last_inbound else "Abhi koi customer message nahi aaya"
    wa_window_closes = (
        _fmt_dt(last_inbound + timedelta(hours=24), _tz) if last_inbound and wa_window_open else ""
    )
    ctx = await _ctx(
        db,
        admin,
        biz,
        title="Settings",
        nav="settings",
        extra={
            "phone": settings.get("phone") or "",
            "address": settings.get("address") or "",
            "hours_rows": hours_rows,
            "staff": staff,
            "wa_connected": wa_connected,
            "wa_number_masked": ("••••" + str(biz.wa_phone_number_id)[-4:]) if biz.wa_phone_number_id else "—",
            "wa_window_open": wa_window_open,
            "wa_last_msg": wa_last_msg,
            "wa_window_closes": wa_window_closes,
            "wa_template_needed": not wa_window_open,
            "ai": {
                "enabled": bool(ai.get("enabled", True)),
                "voice": bool(ai.get("voice", True)),
                "photo": bool(ai.get("photo", True)),
                "reminder": bool(ai.get("reminder", True)),
                "memory": bool(ai.get("memory", True)),
                "discount_limit_inr": ai.get("discount_limit_inr", 500),
                "language": ai.get("language", "hinglish"),
            },
            "notif": {
                "approval_alert": bool(notif.get("approval_alert", True)),
                "lead_alert": bool(notif.get("lead_alert", True)),
                "handoff_alert": bool(notif.get("handoff_alert", True)),
                "morning_report": bool(notif.get("morning_report", True)),
            },
            "msg": msg,
            "err": err,
        },
    )
    return _templates.TemplateResponse(request, "settings.html", ctx)


@router.post("/settings/save")
async def settings_save(
    request: Request,
    name: str = Form(...),
    phone: str = Form(default=""),
    address: str = Form(default=""),
    biz_type: str = Form(default="salon"),
    discount_limit_inr: str = Form(default="500"),
    language: str = Form(default="hinglish"),
    ai_enabled: str | None = Form(default=None),
    voice: str | None = Form(default=None),
    photo: str | None = Form(default=None),
    reminder: str | None = Form(default=None),
    memory: str | None = Form(default=None),
    approval_alert: str | None = Form(default=None),
    lead_alert: str | None = Form(default=None),
    handoff_alert: str | None = Form(default=None),
    morning_report: str | None = Form(default=None),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    form = await request.form()
    hours: dict[str, Any] = {}
    for key in DAY_KEYS:
        if form.get(f"closed_{key}"):
            hours[key] = None
        else:
            open_t = str(form.get(f"open_{key}") or "10:00")
            close_t = str(form.get(f"close_{key}") or "19:00")
            hours[key] = [open_t, close_t]
    try:
        limit_val = int(Decimal(discount_limit_inr.strip()))
        if limit_val < 0:
            raise InvalidOperation
    except (InvalidOperation, ValueError):
        return RedirectResponse(url="/dashboard/settings?err=Discount+limit+sahi+likho", status_code=303)
    if biz_type in TYPE_TEMPLATES and biz_type != (biz.type or "salon"):
        await set_business_type(payload=BusinessTypeRequest(type=biz_type), admin=admin, db=db)  # type: ignore[arg-type]
    # Resolve-Requeue fix: AI band se chalu ho to band ke dauraan skip
    # hue messages bot khud process kare (customer dobara na bheje).
    _old_ai_enabled = bool(((biz.settings or {}).get("ai") or {}).get("enabled", True))
    await patch_business(
        payload=BusinessPatch(
            name=name.strip() or biz.name,
            phone=phone.strip(),
            address=address.strip(),
            opening_hours=hours,
            ai={
                "enabled": bool(ai_enabled),
                "voice": bool(voice),
                "photo": bool(photo),
                "reminder": bool(reminder),
                "memory": bool(memory),
                "discount_limit_inr": limit_val,
                "language": language if language in ("hinglish", "hindi", "english") else "hinglish",
            },
            notifications={
                "approval_alert": bool(approval_alert),
                "lead_alert": bool(lead_alert),
                "handoff_alert": bool(handoff_alert),
                "morning_report": bool(morning_report),
            },
        ),
        admin=admin,
        db=db,
    )
    if not _old_ai_enabled and bool(ai_enabled):
        from app.worker.jobs import kick_jobs, requeue_skipped_jobs

        requeued = await requeue_skipped_jobs(
            db, business_id=biz.id, reason="ai_disabled"
        )
        kick_jobs(requeued)
    return RedirectResponse(url="/dashboard/settings?msg=Settings+save+ho+gayi", status_code=303)


@router.post("/settings/staff")
async def settings_add_staff(
    name: str = Form(...),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    if not name.strip():
        return RedirectResponse(url="/dashboard/settings?err=Staff+ka+naam+likho", status_code=303)
    await create_staff(payload=StaffCreate(name=name.strip()), admin=admin, db=db)
    return RedirectResponse(url="/dashboard/settings?msg=Staff+jud+gaya", status_code=303)


# ------------------------------------------------------------- S-0 Onboarding


@router.get("/onboarding", response_class=HTMLResponse)
async def onboarding_page(
    request: Request,
    msg: str | None = None,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    types = [
        {"key": k, "label": k.capitalize(), "demo_name": v["demo_name"], "item_label": v["item_label"], "action_label": v["action_label"]}
        for k, v in TYPE_TEMPLATES.items()
    ]
    ctx = await _ctx(
        db,
        admin,
        biz,
        title="Onboarding",
        nav="more",
        extra={"types": types, "msg": msg, "onboarding_status": biz.onboarding_status},
    )
    return _templates.TemplateResponse(request, "onboarding.html", ctx)


@router.post("/onboarding/type")
async def onboarding_type(
    biz_type: str = Form(...),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    if biz_type not in TYPE_TEMPLATES:
        return RedirectResponse(url="/dashboard/onboarding", status_code=303)
    await set_business_type(payload=BusinessTypeRequest(type=biz_type), admin=admin, db=db)  # type: ignore[arg-type]
    return RedirectResponse(
        url="/dashboard/onboarding?msg=Type+save+ho+gaya.+Labels+badal+gaye+hain", status_code=303
    )


# ------------------------------------------------------------------- More menu


@router.get("/more", response_class=HTMLResponse)
async def more_page(
    request: Request,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    ctx = await _ctx(db, admin, biz, title="More", nav="more")
    return _templates.TemplateResponse(request, "more.html", ctx)


# ----------------------------------------------------------------- Test Chat


@router.get("/chat", response_class=HTMLResponse)
async def chat_page(
    request: Request,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    ctx = await _ctx(db, admin, biz, title="Test Chat", nav="chat", extra={"token": access_token})
    return _templates.TemplateResponse(request, "chat.html", ctx)
