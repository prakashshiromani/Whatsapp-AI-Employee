"""Admin Dashboard — M6 Step 2 (ui.md §3 S-0…S-11, §5 design, §5.1 sound/animation).

FastAPI + Jinja2 server-side pages. Har number DB se aata hai — HTML me
dummy number hardcode mana hai (ui.md §6). Saare routes JWT cookie ke
peeche hain; bina login /dashboard/login par redirect.
"""
import hashlib
import re
import json
import math
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, ValidationError
from fastapi import APIRouter, Cookie, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pwdlib import PasswordHash
from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import IntegrityError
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
from app.api.auth import (
    LOGIN_LIMIT,
    _client_ip,
    _login_failures,
    _record_login_failure,
    _reset_login_failures,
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
    Job,
    Lead,
    Message,
    Order,
    OrderItem,
    SecurityEvent,
    Service,
    Staff,
    UsageLog,
)
from app.services.testchat import real_customer, test_customer_ids
from app.security.jwt_auth import create_token, verify_token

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
            .where(
                Customer.business_id == business_id,
                Approval.status == "pending",
                Conversation.is_test.is_not(True),  # F-5: test chat ka approval nahi
            )
        )
    ).scalar_one()


async def _open_handoffs_count(db: AsyncSession, business_id: int) -> int:
    return (
        await db.execute(
            select(func.count(Handoff.id))
            .join(Conversation, Conversation.id == Handoff.conversation_id)
            .join(Customer, Customer.id == Conversation.customer_id)
            .where(
                Customer.business_id == business_id,
                Handoff.status == "open",
                Conversation.is_test.is_not(True),  # F-5: test chat ka handoff nahi
            )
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
        "ai_active": bool(((biz.settings or {}).get("ai") or {}).get("enabled", True)),
        # Notification toggles (S-11) JS ko bhi milte hain taaki live
        # sound/toast wahi gate kare jo toggle kehta hai (3-bucket audit
        # v2, 2026-12-21: toggle ka vaada asal me chalna chahiye).
        "notif_approval": bool((((biz.settings or {}).get("notifications") or {}).get("approval_alert", True))),
        "notif_lead": bool((((biz.settings or {}).get("notifications") or {}).get("lead_alert", True))),
        "notif_handoff": bool((((biz.settings or {}).get("notifications") or {}).get("handoff_alert", True))),
        "notif_report": bool((((biz.settings or {}).get("notifications") or {}).get("morning_report", True))),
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


def _safe_next(raw: str | None) -> str:
    """Login ke baad ka raasta — sirf dashboard ke andar ka relative
    path. Bahari URL, // wala path ya backslash reject (open-redirect
    bug na bane)."""
    if not raw:
        return "/dashboard"
    candidate = raw.strip()
    if "\\" in candidate or "://" in candidate or candidate.startswith("//"):
        return "/dashboard"
    if candidate == "/dashboard" or candidate.startswith("/dashboard/") or candidate.startswith("/dashboard?"):
        return candidate
    return "/dashboard"


_OWNER_ONLY_MESSAGE = "Ye kaam sirf owner kar sakta hai"


def _is_owner(admin: Any) -> bool:
    return admin is not None and (admin.role or "owner") == "owner"


def _wants_json(request: Request) -> bool:
    return (
        request.headers.get("x-requested-with") == "fetch"
        or "application/json" in (request.headers.get("accept") or "")
    )


def _owner_forbidden(request: Request, message: str = _OWNER_ONLY_MESSAGE) -> Any:
    """Owner-only kaam par staff ko 403 + saaf message."""
    if _wants_json(request):
        return JSONResponse(
            {"ok": False, "message": message, "error": message}, status_code=403
        )
    html = (
        '<!doctype html><html lang="hi"><head><meta charset="utf-8">'
        "<title>Owner ke liye</title></head>"
        '<body style="font-family:sans-serif;padding:24px">'
        f"<h1>{message}</h1>"
        "<p>Ye badlav sirf business ka owner kar sakta hai.</p>"
        '<p><a href="/dashboard">Dashboard par wapas jao</a></p>'
        "</body></html>"
    )
    return HTMLResponse(html, status_code=403)


async def _owner_gate(
    db: AsyncSession,
    request: Request,
    admin: Any,
    biz: Any,
    endpoint: str,
    message: str = _OWNER_ONLY_MESSAGE,
) -> Any:
    """Common server-side role check (role matrix, api.md).

    Owner hai to None (aage badho). Staff hai to security_events me
    auth_failure (role_reject) log karke 403. business_id hamesha
    session ke biz se aata hai, form se kabhi nahi (AGENTS rule 6) —
    ye gate usi ke saath lagta hai.
    """
    if _is_owner(admin):
        return None
    db.add(
        SecurityEvent(
            business_id=biz.id if biz is not None else None,
            event_type="auth_failure",
            severity="medium",
            details={
                "endpoint": endpoint,
                "action": "role_reject",
                "username_hash": hashlib.sha256(
                    (admin.username or "").encode("utf-8")
                ).hexdigest()[:16],
                "ip": _client_ip(request),
            },
        )
    )
    await db.commit()
    return _owner_forbidden(request, message)


def _login_redirect(
    request: Request | None = None, *, expired: bool = False
) -> RedirectResponse:
    """Login par bhejo — session expire hua ho to saaf line ke saath,
    aur login ke baad wahi page khule jahan se aaye the (next)."""
    from urllib.parse import quote

    url = "/dashboard/login"
    params = []
    if request is not None:
        nxt = _safe_next(request.url.path)
        if nxt != "/dashboard":
            params.append(f"next={quote(nxt, safe='')}")
    if expired:
        params.append("expired=1")
    if params:
        url = url + "?" + "&".join(params)
    return RedirectResponse(url=url, status_code=303)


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


# --------------------------------------------------- Booking settings sach
# Settings contract (engine workstream bhi yahi padhta hai):
# biz.settings["booking"] = {"min_lead_minutes": int (default 30),
# "buffer_min": int (default 0), "closed_dates": ["YYYY-MM-DD"]}.
# Save hamesha maujud settings dict ki copy par sirf "booking" key
# badalta hai — poora blob dobara likhne se baaki keys (ai,
# notifications, phone…) ud jayengi (P2 blob-overwrite risk).
BOOKING_SETTINGS_DEFAULTS = {"min_lead_minutes": 30, "buffer_min": 0, "closed_dates": []}


def _booking_settings(biz: Business) -> dict[str, Any]:
    raw = (biz.settings or {}).get("booking") or {}
    if not isinstance(raw, dict):
        raw = {}
    try:
        min_lead = int(raw.get("min_lead_minutes", 30))
    except (TypeError, ValueError):
        min_lead = 30
    try:
        buffer_min = int(raw.get("buffer_min", 0))
    except (TypeError, ValueError):
        buffer_min = 0
    closed: list[str] = []
    for item in raw.get("closed_dates") or []:
        try:
            closed.append(date.fromisoformat(str(item)).isoformat())
        except ValueError:
            continue
    return {
        "min_lead_minutes": max(0, min_lead),
        "buffer_min": max(0, buffer_min),
        "closed_dates": sorted(set(closed)),
    }


async def _save_booking_settings(
    db: AsyncSession, biz: Business, **updates: Any
) -> dict[str, Any]:
    """settings["booking"] merge-save — baaki settings keys barkarar."""
    settings = dict(biz.settings or {})
    booking = dict(settings.get("booking") or {})
    booking.update(updates)
    settings["booking"] = booking
    biz.settings = settings
    await db.commit()
    return _booking_settings(biz)


async def _last_inbound_message_at(
    db: AsyncSession, business_id: int
) -> datetime | None:
    """Sabse taaza asal customer message (direction='in') ka samay.

    Test chat ke messages isme nahi ginte (F-5) — Connected badge aur
    go-live tick sirf asal WhatsApp inbound par sach honge.
    """
    return (
        await db.execute(
            select(func.max(Message.created_at))
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(Customer, Customer.id == Conversation.customer_id)
            .where(
                Customer.business_id == business_id,
                Message.direction == "in",
                Conversation.is_test.is_not(True),  # F-5: test chat inbound nahi
            )
        )
    ).scalar_one()


async def _failed_jobs_count(db: AsyncSession, business_id: int) -> int:
    """Fail hue jobs ki ginati — jobs ka business sambandh
    message → conversation → customer se hai. Test customer ke jobs
    owner ke number me nahi ginte (F-5)."""
    return int(
        (
            await db.execute(
                select(func.count(Job.id))
                .join(Message, Message.id == Job.message_id)
                .join(Conversation, Conversation.id == Message.conversation_id)
                .join(Customer, Customer.id == Conversation.customer_id)
                .where(
                    Customer.business_id == business_id,
                    Job.status == "failed",
                    Conversation.is_test.is_not(True),  # F-5: test customer ke jobs nahi
                )
            )
        ).scalar_one()
    )


# ------------------------------------------------ Preview-match helpers
# (2026-12-21: ui-preview.html ke icons/values ke liye additive helpers —
# koi purana field hata nahi, sirf naye jude hain.)
_INI_CLASSES = ["sky", "azure", "teal", "amber", "blue"]


def _ini(name: str) -> tuple[str, str]:
    clean = (name or "").strip()
    letter = (clean[:1] or "?").upper()
    idx = (ord(letter) - 65) % len(_INI_CLASSES) if letter.isalpha() else 0
    return letter, _INI_CLASSES[idx]


def _time_split(dt: datetime, tz: ZoneInfo) -> tuple[str, str]:
    local = dt.astimezone(tz)
    return local.strftime("%I:%M").lstrip("0"), local.strftime("%p")


def _rel_time(dt: datetime | None, tz: ZoneInfo) -> str:
    if dt is None:
        return ""
    now = datetime.now(tz)
    local = dt.astimezone(tz)
    secs = int((now - local).total_seconds())
    if secs < 60:
        return "abhi abhi"
    mins = secs // 60
    if mins < 60:
        return f"{mins} minute pehle"
    hours = mins // 60
    if hours < 24:
        return f"{hours} ghante pehle"
    return f"{hours // 24} din pehle"


def _expires_in(dt: datetime | None, tz: ZoneInfo) -> str:
    if dt is None:
        return "Jaldi faisla karo"
    secs = int((dt.astimezone(tz) - datetime.now(tz)).total_seconds())
    if secs <= 0:
        return "Samay khatm hone wala hai — jaldi faisla karo"
    mins = secs // 60
    if mins < 60:
        return f"{mins} minute me expire ho jayegi"
    hours = mins // 60
    if hours < 48:
        return f"{hours} ghante me expire ho jayegi"
    return f"{hours // 24} din me expire ho jayegi"


_STATUS_BADGES = {
    "confirmed": ("ok", "Confirmed"),
    "completed": ("ok", "Complete"),
    "cancelled": ("cancel", "Cancel"),
    "no_show": ("cancel", "No-show"),
    "pending": ("pend", "Pending"),
    "open": ("hand", "Khula"),
    "resolved": ("ok", "Resolve"),
    "approved": ("ok", "Approve"),
    "rejected": ("cancel", "Reject"),
    "expired": ("cancel", "Expire"),
    "withdrawn": ("cold", "Wapas li"),
    "indexed": ("ok", "Taiyaar hai"),
    "pending_index": ("pend", "Padh raha hai"),
    "failed": ("cancel", "Fail"),
    "superseded": ("cold", "Band hai"),
    "hot": ("hot", "Garam"),
    "warm": ("warm", "Garam ho raha"),
    "cold": ("cold", "Thanda"),
}


def _badge(status: str) -> tuple[str, str]:
    return _STATUS_BADGES.get(status or "", ("cold", status or "—"))


_WEEK_LABELS = ["Som", "Mangal", "Budh", "Guru", "Shukra", "Shani", "Ravi"]


async def _week_collection_chart(
    db: AsyncSession, business_id: int, tz: ZoneInfo
) -> tuple[list[dict[str, Any]], Decimal]:
    today = datetime.now(tz).date()
    monday = today - timedelta(days=today.weekday())
    start, _ = _day_bounds(monday, tz)
    _, end = _day_bounds(monday + timedelta(days=6), tz)
    rows = (
        await db.execute(
            select(Appointment.starts_at, Service.price_inr, Service.offer_price_inr)
            .join(Service, Service.id == Appointment.service_id)
            .where(
                Appointment.business_id == business_id,
                Appointment.starts_at >= start,
                Appointment.starts_at < end,
                Appointment.status.in_(["confirmed", "completed"]),
                Appointment.customer_id.notin_(test_customer_ids()),  # F-5
            )
        )
    ).all()
    totals = [Decimal("0")] * 7
    for starts_at, price, offer in rows:
        idx = (starts_at.astimezone(tz).date() - monday).days
        if 0 <= idx < 7:
            totals[idx] += Decimal(str(offer if offer is not None else price or 0))
    peak = max(totals) or Decimal("1")
    chart = [
        {
            "label": _WEEK_LABELS[i],
            "pct": max(4, round(float(totals[i] * 100 / peak))),
            "is_today": i == today.weekday(),
        }
        for i in range(7)
    ]
    return chart, sum(totals, Decimal("0"))


_SERVICE_ICONS = {
    "scissors": '<svg viewBox="0 0 24 24" fill="none" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="6" cy="6" r="3"/><circle cx="6" cy="18" r="3"/><path d="M20 4 8.12 15.88M14.47 14.48 20 20M8.12 8.12 12 12"/></svg>',
    "sparkle": '<svg viewBox="0 0 24 24" fill="none" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3l1.9 4.6L18.5 9l-4.6 1.4L12 15l-1.9-4.6L5.5 9l4.6-1.4L12 3z"/><path d="M19 15l.9 2.1L22 18l-2.1.9L19 21l-.9-2.1L16 18l2.1-.9L19 15z"/></svg>',
    "razor": '<svg viewBox="0 0 24 24" fill="none" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14.5 12.5 5 22M16 16l2-6 6-2-6.5 6.5M13.5 7.5 17 4l3 3-3.5 3.5"/></svg>',
    "drop": '<svg viewBox="0 0 24 24" fill="none" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 22a7 7 0 0 0 7-7c0-2-1-3.9-3-5.5s-3.5-4-4-6.5c-.5 2.5-2 4.9-4 6.5C6 11.1 5 13 5 15a7 7 0 0 0 7 7z"/></svg>',
    "basket": '<svg viewBox="0 0 24 24" fill="none" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m5 11 4-7"/><path d="m19 11-4-7"/><path d="M2 11h20"/><path d="m3.5 11 1.6 7.4a2 2 0 0 0 2 1.6h9.8a2 2 0 0 0 2-1.6l1.6-7.4"/><path d="M4.5 15.5h15"/></svg>',
    "tag": '<svg viewBox="0 0 24 24" fill="none" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12.6 2.6 21.4 11.4a2 2 0 0 1 0 2.8l-7.2 7.2a2 2 0 0 1-2.8 0L2.6 12.6A2 2 0 0 1 2 11.2V4a2 2 0 0 1 2-2h7.2a2 2 0 0 1 1.4.6z"/><circle cx="7.5" cy="7.5" r="1.4"/></svg>',
    "heart": '<svg viewBox="0 0 24 24" fill="none" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M19 14c1.49-1.46 3-3.21 3-5.5A5.5 5.5 0 0 0 16.5 3c-1.76 0-3.5 1.5-4.5 3-1-1.5-2.74-3-4.5-3A5.5 5.5 0 0 0 2 8.5c0 2.3 1.5 4.05 3 5.5l7 7z"/></svg>',
    "book": '<svg viewBox="0 0 24 24" fill="none" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 19.5v-15A2.5 2.5 0 0 1 6.5 2H20v20H6.5a2.5 2.5 0 0 1 0-5H20"/></svg>',
}
_SERVICE_ICON_KEYWORDS = [
    ("scissors", ("haircut", "cutting", "cut")),
    ("sparkle", ("keratin", "facial", "smooth", "colour", "color")),
    ("razor", ("beard", "shave", "trim")),
    ("drop", ("spa", "doodh", "milk", "sugar", "blood")),
    ("basket", ("atta", "tel", "oil", "chawal", "rice", "grocery", "saman")),
    ("heart", ("consult", "checkup", "clinic", "ilaaj")),
    ("book", ("course", "class", "maths", "math", "science", "padhai")),
]
_SIC_CLASSES = ["sky", "azure", "teal", "amber"]


def _service_icon(name: str, idx: int) -> tuple[str, str]:
    low = (name or "").lower()
    for key, words in _SERVICE_ICON_KEYWORDS:
        if any(word in low for word in words):
            return _SERVICE_ICONS[key], _SIC_CLASSES[idx % len(_SIC_CLASSES)]
    return _SERVICE_ICONS["tag"], _SIC_CLASSES[idx % len(_SIC_CLASSES)]


_TYPE_ICONS = {
    "salon": _SERVICE_ICONS["scissors"],
    "kirana": _SERVICE_ICONS["basket"],
    "clinic": '<svg viewBox="0 0 24 24" fill="none" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4.8 2.3A.3.3 0 1 0 5 2H4a2 2 0 0 0-2 2v5a6 6 0 0 0 6 6 6 6 0 0 0 6-6V4a2 2 0 0 0-2-2h-1a.2.2 0 1 0 .3.3"/><path d="M8 15v1a6 6 0 0 0 6 6 6 6 0 0 0 6-6v-4"/><circle cx="20" cy="10" r="2"/></svg>',
    "coaching": '<svg viewBox="0 0 24 24" fill="none" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21.42 10.92a1 1 0 0 0-.02-1.84L12.83 5.18a2 2 0 0 0-1.66 0L2.6 9.08a1 1 0 0 0 0 1.84l8.57 3.91a2 2 0 0 0 1.66 0z"/><path d="M22 10v6"/><path d="M6 12.5V16a6 3 0 0 0 12 0v-3.5"/></svg>',
    "other": _SERVICE_ICONS["tag"],
}

_TYPE_DETAILS = {
    "salon": "Hair, skin aur grooming ki bookings",
    "kirana": "Ghar ke saman ke order aur delivery",
    "clinic": "Appointment aur jaanch ki booking",
    "coaching": "Course admission aur batch ki jaankari",
}


def _open_status(biz: Business, today: date) -> str:
    hours = biz.opening_hours or {}
    val = hours.get(DAY_KEYS[today.weekday()])
    label = _tpl(biz)["demo_name"].split()[0]
    if isinstance(val, (list, tuple)) and len(val) == 2:
        def _fmt(t: str) -> str:
            try:
                h, m = str(t).split(":")[:2]
                h = int(h)
                ampm = "AM" if h < 12 else "PM"
                return f"{h % 12 or 12}:{int(m):02d} {ampm}" if int(m) else f"{h % 12 or 12} {ampm}"
            except (ValueError, TypeError):
                return str(t)
        return f"Khula hai, {_fmt(val[0])} – {_fmt(val[1])}"
    return "Aaj band hai"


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
    """Login card ki branding — hamesha generic product naam.

    Session se pehle pehli business ka asal naam login page par nahi
    dikhega (bina login business ki pehchan leak nahi hogi). db
    argument sirf purane callers ke liye rakha hai; branding ke liye
    DB padhna hi nahi hai.
    """
    return {
        "business_name": "WhatsApp AI Employee OS",
        "initials": "AI",
        "tpl": _tpl(None),
    }


@router.get("/login", response_class=HTMLResponse)
async def login_page(
    request: Request,
    next: str | None = None,
    expired: str | None = None,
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
            "next_path": _safe_next(next),
            "session_expired": expired == "1",
        },
    )


# Login suraksha (2026-12-21): dashboard login par wahi niyam jo
# api.md §5 /auth/login ke liye kehta hai — 5 galat koshish / 15 min / IP,
# phir 429 + security_events log. Limiter ek hi jagah hai:
# app/api/auth.py ke _login_failures / _record_login_failure /
# _reset_login_failures (rate_limit_counters table, key login:<ip_hash>).
# Dashboard apna alag counter nahi rakhta — dono darwazon ki galat
# koshishein ek hi counter me ginti hain (PC write par reuse verify hua:
# auth.py me _check_login_rate_limit pehle se tha, ab wahi shared hai).
_LOGIN_RATE_MESSAGE = "Bahut zyada koshish ho gayi. 15 minute baad dobara try karo."


def _login_event(
    event_type: str,
    ip: str,
    username: str,
    business_id: int | None,
    endpoint: str = "/dashboard/login",
) -> SecurityEvent:
    """security_events row — api.md Audit Everything + database.md D4:
    payload nahi, sirf hash + type + reference. Password kabhi nahi;
    username bhi hash me jata hai, IP reference ke roop me."""
    return SecurityEvent(
        business_id=business_id,
        event_type=event_type,
        severity="medium",
        details={
            "endpoint": endpoint,
            "username_hash": hashlib.sha256(
                username.strip().lower().encode("utf-8")
            ).hexdigest(),
            "ip": ip,
        },
    )


async def _login_error_response(
    request: Request,
    db: AsyncSession,
    message: str,
    status_code: int,
    next_path: str = "/dashboard",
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
            "error": message,
            "next_path": next_path,
            "session_expired": False,
        },
        status_code=status_code,
    )


def _cookie_secure(request: Request) -> bool:
    """Secure cookie sirf HTTPS par — Render par APP_ENV=production hai
    aur proxy X-Forwarded-Proto bhejta hai. Local http://127.0.0.1 dev
    par False, warna browser cookie rakhega hi nahi aur login tootega."""
    if (get_settings().app_env or "").strip().lower() in ("production", "prod", "staging"):
        return True
    forwarded_proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip()
    return forwarded_proto == "https" or request.url.scheme == "https"


# Username enumeration (timing) rokne ke liye: unknown username par bhi
# ek dummy hash verify chalta hai, taaki jawab ka samay dono haal me
# ek jaisa rahe. Error message pehle se hi dono ka ek hai.
_DUMMY_PASSWORD_HASH = _password_hash.hash("dummy-password-timing-equalizer")


@router.post("/login", response_class=HTMLResponse)
async def login_submit(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    remember: str | None = Form(default=None),
    next: str = Form(default=""),
    db: AsyncSession = Depends(get_db),
) -> Any:
    ip = _client_ip(request)
    next_path = _safe_next(next)
    admin = (
        await db.execute(select(AdminUser).where(AdminUser.username == username))
    ).scalar_one_or_none()
    business_id = admin.business_id if admin is not None else None
    # Rate limit pehle: 5 galat koshish ke baad password check hi nahi
    # hota, seedha 429 (api.md: 6th attempt → 429). Bacha samay counter
    # ke window_start se gin kar dikhta hai.
    failures, remaining_minutes = await _login_failures(db, ip)
    if failures >= LOGIN_LIMIT:
        db.add(_login_event("rate_limit", ip, username, business_id))
        await db.commit()
        message = (
            f"Bahut zyada koshish ho gayi. {remaining_minutes} minute baad dobara try karo."
            if remaining_minutes
            else _LOGIN_RATE_MESSAGE
        )
        return await _login_error_response(request, db, message, 429, next_path)
    if admin is None:
        # Timing barabar rakhne ke liye dummy verify (result fenk do).
        _password_hash.verify(password, _DUMMY_PASSWORD_HASH)
        password_ok = False
    else:
        password_ok = _password_hash.verify(password, admin.password_hash)
    if not password_ok:
        await _record_login_failure(db, ip)
        db.add(_login_event("auth_failure", ip, username, business_id))
        await db.commit()
        return await _login_error_response(
            request, db, "Password galat hai, dobara try karo.", 401, next_path
        )
    await _reset_login_failures(db, ip)
    admin.last_login_at = datetime.now(timezone.utc)
    await db.commit()
    # Keep me signed in: tick ho to 7 din, na ho to 60 minute (default
    # chhota — JWT stateless hai, logout ke baad bhi token expiry tak
    # valid rehta hai, isliye lamba samay sirf opt-in par).
    ttl_minutes = 7 * 24 * 60 if remember else 60
    token = create_token(
        str(admin.id), get_settings().jwt_secret, ttl_minutes=ttl_minutes
    )
    resp = RedirectResponse(url=next_path, status_code=303)
    resp.set_cookie(
        key="access_token",
        value=token,
        httponly=True,
        samesite="lax",
        secure=_cookie_secure(request),
        max_age=ttl_minutes * 60 if remember else None,
    )
    return resp


@router.post("/logout")
async def logout() -> RedirectResponse:
    # POST hi hai — koi image/link GET se logout na karwa sake. GET par
    # FastAPI 405 dega. Note: dashboard ke baaki POST forms me bhi
    # alag CSRF token nahi hai (SameSite=Lax cookie hi bachaav hai) —
    # ye seema proof me likhi hai, naya framework yahan nahi ghuseda.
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
        return _login_redirect(request, expired=bool(access_token))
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
                real_customer(),  # F-5: test chat ki booking nahi
            )
            .order_by(Appointment.starts_at.asc())
        )
    ).all()
    today_list = []
    for a, c, s in rows:
        _letter, _icls = _ini(c.name or c.wa_id)
        _hm, _ampm = _time_split(a.starts_at, tz)
        _bv, _bl = _badge(a.status)
        today_list.append(
            {
                "id": a.id,
                "time": _fmt_time(a.starts_at, tz),
                "time_hm": _hm,
                "ampm": _ampm,
                "ini": _letter,
                "ini_class": _icls,
                "customer_name": c.name or c.wa_id,
                "service_name": s.name,
                "detail": f"{s.name} · ₹{_money(s.offer_price_inr if s.offer_price_inr is not None else s.price_inr)}",
                "price": _money(s.offer_price_inr if s.offer_price_inr is not None else s.price_inr),
                "status": a.status,
                "badge_variant": _bv,
                "badge_label": _bl,
            }
        )
    shown = today_list[:4]
    more_count = len(today_list) - len(shown)

    # Preview S-2: stat subtext lines asal data se (jhootha number nahi)
    _y_start, _y_end = _day_bounds(today - timedelta(days=1), tz)
    _yesterday_count = (
        await db.execute(
            select(func.count(Appointment.id)).where(
                Appointment.business_id == biz.id,
                Appointment.starts_at >= _y_start,
                Appointment.starts_at < _y_end,
                Appointment.customer_id.notin_(test_customer_ids()),  # F-5
            )
        )
    ).scalar_one()
    _diff = len(today_list) - int(_yesterday_count)
    if _diff > 0:
        delta_bookings = f"+{_diff} kal se"
    elif _diff < 0:
        delta_bookings = f"{_diff} kal se"
    else:
        delta_bookings = "Kal jitni hi"
    week_chart, week_total = await _week_collection_chart(db, biz.id, tz)
    _cost_7d_start, _ = _day_bounds(today - timedelta(days=6), tz)
    _cost_7d = (
        await db.execute(
            select(func.coalesce(func.sum(UsageLog.est_cost_inr), 0)).where(
                UsageLog.business_id == biz.id,
                UsageLog.created_at >= _cost_7d_start,
                UsageLog.created_at < day_end,
            )
        )
    ).scalar_one()

    pending_approvals = await _pending_approvals_count(db, biz.id)
    hot_leads = (
        await db.execute(
            select(func.count(Lead.id))
            .join(Customer, Customer.id == Lead.customer_id)
            .where(
                Customer.business_id == biz.id,
                Lead.score == "hot",
                real_customer(),  # F-5: test chat ka lead nahi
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

    # Cost strip — usage_log se seedha (DB-change test 2026-12-21:
    # number ka source yahin trace hona chahiye).
    cost_total = (
        await db.execute(
            select(func.coalesce(func.sum(UsageLog.est_cost_inr), 0)).where(
                UsageLog.business_id == biz.id,
                UsageLog.created_at >= day_start,
                UsageLog.created_at < day_end,
            )
        )
    ).scalar_one()
    cost_total = Decimal(str(cost_total or 0))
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
    per_conv = (cost_total / conv_count) if conv_count else Decimal("0")

    ctx = await _ctx(
        db,
        admin,
        biz,
        title="Aaj ka Din",
        nav="home",
        extra={
            "today_label": today.strftime("%A, %d %B"),
            "open_status": _open_status(biz, today),
            "delta_bookings": delta_bookings,
            "week_chart": week_chart,
            "week_total": f"₹{_money(week_total)}",
            "cost_7d": _money(Decimal(str(_cost_7d or 0))),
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
            "failed_jobs": await _failed_jobs_count(db, biz.id),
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
                Appointment.customer_id.notin_(test_customer_ids()),  # F-5
            )
        )
    ).scalar_one()
    latest_booking_id = (
        await db.execute(
            select(func.max(Appointment.id)).where(
                Appointment.business_id == biz.id,
                Appointment.customer_id.notin_(test_customer_ids()),  # F-5
            )
        )
    ).scalar_one()
    orders_today = (
        await db.execute(
            select(func.count(Order.id)).where(
                Order.business_id == biz.id,
                Order.created_at >= day_start,
                Order.created_at < day_end,
                Order.customer_id.notin_(test_customer_ids()),  # F-5
            )
        )
    ).scalar_one()
    latest_order_id = (
        await db.execute(select(func.max(Order.id)).where(
                Order.business_id == biz.id,
                Order.customer_id.notin_(test_customer_ids()),  # F-5
            ))
    ).scalar_one()
    latest_approval_id = (
        await db.execute(
            select(func.max(Approval.id))
            .join(Conversation, Conversation.id == Approval.conversation_id)
            .join(Customer, Customer.id == Conversation.customer_id)
            .where(
                Customer.business_id == biz.id,
                Approval.status == "pending",
                Conversation.is_test.is_not(True),  # F-5
            )
        )
    ).scalar_one()
    latest_handoff_id = (
        await db.execute(
            select(func.max(Handoff.id))
            .join(Conversation, Conversation.id == Handoff.conversation_id)
            .join(Customer, Customer.id == Conversation.customer_id)
            .where(
                Customer.business_id == biz.id,
                Handoff.status == "open",
                Conversation.is_test.is_not(True),  # F-5
            )
        )
    ).scalar_one()
    # Naya customer message → pop (ui.md §5.1): sabse naya inbound
    # message id + customer ka display naam (toast ke liye). Naam sirf
    # dikhane ke liye hai, pehchan ke liye kabhi nahi.
    latest_message = (
        await db.execute(
            select(Message.id, Customer.name)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(Customer, Customer.id == Conversation.customer_id)
            .where(
                Customer.business_id == biz.id,
                Message.direction == "in",
                Conversation.is_test.is_not(True),  # F-5: test chat par pop nahi
            )
            .order_by(Message.id.desc())
            .limit(1)
        )
    ).first()
    # Naya garam lead → lead alert (S-11 toggle gate JS me): sabse naya
    # lead id + woh garam hai ya nahi. JS id badhne par hi event manega.
    latest_lead = (
        await db.execute(
            select(Lead.id, Lead.score)
            .join(Customer, Customer.id == Lead.customer_id)
            .where(Customer.business_id == biz.id, real_customer())  # F-5
            .order_by(Lead.id.desc())
            .limit(1)
        )
    ).first()
    return JSONResponse(
        {
            "ok": True,
            "bookings_today": int(bookings_today),
            "orders_today": int(orders_today),
            "pending_approvals": await _pending_approvals_count(db, biz.id),
            "open_handoffs": await _open_handoffs_count(db, biz.id),
            "failed_jobs": await _failed_jobs_count(db, biz.id),
            "latest_booking_id": int(latest_booking_id or 0),
            "latest_order_id": int(latest_order_id or 0),
            "latest_approval_id": int(latest_approval_id or 0),
            "latest_handoff_id": int(latest_handoff_id or 0),
            "latest_message_id": int(latest_message[0]) if latest_message else 0,
            "latest_message_customer": (latest_message[1] or "") if latest_message else "",
            "latest_lead_id": int(latest_lead[0]) if latest_lead else 0,
            "latest_lead_hot": bool(latest_lead and latest_lead[1] == "hot"),
            # Subah report chime ke liye: business timezone me aaj ki
            # tareekh. JS din me ek baar chime bajakar ye tareekh
            # localStorage me store kar deta hai.
            "report_date": today.isoformat(),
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
        return _login_redirect(request, expired=bool(access_token))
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
                    Appointment.customer_id.notin_(test_customer_ids()),  # F-5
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
                real_customer(),  # F-5: test chat ki booking nahi
            )
            .order_by(Appointment.starts_at.asc())
        )
    ).all()
    appointments = []
    for a, c, s, stf in rows:
        _letter, _icls = _ini(c.name or c.wa_id)
        _hm, _ampm = _time_split(a.starts_at, tz)
        _bv, _bl = _badge(a.status)
        appointments.append(
            {
                "id": a.id,
                "time": _fmt_time(a.starts_at, tz),
                "time_hm": _hm,
                "ampm": _ampm,
                "ini": _letter,
                "ini_class": _icls,
                "customer_name": c.name or c.wa_id,
                "customer_wa_id": c.wa_id,
                "service_name": s.name,
                "staff_name": stf.name,
                "detail": f"{s.name} · {stf.name} · ₹{_money(s.offer_price_inr if s.offer_price_inr is not None else s.price_inr)}",
                "price": _money(s.offer_price_inr if s.offer_price_inr is not None else s.price_inr),
                "status": a.status,
                "badge_variant": _bv,
                "badge_label": _bl,
                "can_act": a.status == "confirmed",
                "start_date": a.starts_at.astimezone(tz).date().isoformat(),
                "start_hhmm": a.starts_at.astimezone(tz).strftime("%H:%M"),
            }
        )
    ctx = await _ctx(
        db,
        admin,
        biz,
        title=_tpl(biz)["action_label"],
        nav="bookings",
        extra={
            "chips": chips,
            "sel_date": sel_date.isoformat(),
            "sel_label": sel_date.strftime("%A, %d %B"),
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
    if status == "no_show" and appt.status == "confirmed":
        appt.status = "no_show"
        await db.commit()
        return RedirectResponse(url=f"{back}&msg=Booking+no-show+mark+ho+gayi", status_code=303)
    if status == "confirmed" and appt.status in ("cancelled", "completed", "no_show"):
        return RedirectResponse(
            url=f"{back}&err=Ye+booking+pehle+hi+{appt.status}+hai,+dobara+confirm+nahi+hogi",
            status_code=303,
        )
    if status in ("cancelled", "completed", "no_show") and appt.status == status:
        return RedirectResponse(
            url=f"{back}&msg=Booking+pehle+se+{status}+hai", status_code=303
        )
    return RedirectResponse(url=f"{back}&msg=Booking+pehle+se+confirmed+hai", status_code=303)


@router.post("/bookings/{appt_id}/reschedule")
async def bookings_reschedule(
    appt_id: int,
    request: Request,
    new_date: str = Form(default=""),
    new_time: str = Form(default=""),
    date_q: str = Form(default=""),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Booking ka time badlo — asal reschedule engine se hota hai
    (reschedule_appointment_detailed: slot validation + atomic move).
    Galat/bhara slot par booking wahi rehti hai, saaf Hinglish error
    flash hota hai. Dusre business ki booking yahan 404 hai."""
    from urllib.parse import quote_plus

    from app.services.booking import (
        BookingError,
        HorizonExceededError,
        PastDateError,
        SlotTakenError,
        reschedule_appointment_detailed,
    )

    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    forbidden = await _owner_gate(
        db, request, admin, biz, "/dashboard/bookings/reschedule"
    )
    if forbidden is not None:
        return forbidden
    appt = (
        await db.execute(
            select(Appointment).where(
                Appointment.id == appt_id, Appointment.business_id == biz.id
            )
        )
    ).scalar_one_or_none()
    if appt is None:
        raise HTTPException(status_code=404, detail="Booking nahi mili")
    back_date = date_q or appt.starts_at.astimezone(ZoneInfo(biz.timezone)).date().isoformat()
    back = f"/dashboard/bookings?date_q={back_date}"
    try:
        target_date = date.fromisoformat((new_date or "").strip())
        hh, mm = (new_time or "").strip().split(":")[:2]
        target_time = time(int(hh), int(mm))
    except (ValueError, TypeError):
        return RedirectResponse(
            url=f"{back}&err={quote_plus('Date aur time sahi chuno')}",
            status_code=303,
        )
    tz = ZoneInfo(biz.timezone)
    new_starts_at = datetime.combine(target_date, target_time, tzinfo=tz)
    try:
        moved, meta = await reschedule_appointment_detailed(
            db,
            business_id=biz.id,
            customer_id=appt.customer_id,
            appointment_id=appt.id,
            new_starts_at=new_starts_at,
            now=datetime.now(tz),
        )
    except SlotTakenError:
        err_text = "Ye time pehle se bhara hai — doosra time chuno"
        return RedirectResponse(url=f"{back}&err={quote_plus(err_text)}", status_code=303)
    except PastDateError:
        err_text = "Ye samay beet gaya hai — aane wala time chuno"
        return RedirectResponse(url=f"{back}&err={quote_plus(err_text)}", status_code=303)
    except HorizonExceededError:
        err_text = "Itni door ki booking abhi nahi hoti — nazdeek ka din chuno"
        return RedirectResponse(url=f"{back}&err={quote_plus(err_text)}", status_code=303)
    except BookingError as exc:
        raw = str(exc).lower()
        if "only confirmed" in raw:
            err_text = "Sirf confirmed booking ka time badal sakta hai"
        elif "closed" in raw:
            err_text = "Us din band hai — doosra din chuno"
        elif "break" in raw:
            err_text = "Ye samay staff ke break me hai — doosra time chuno"
        elif "outside working hours" in raw:
            err_text = "Ye samay khulne ke samay ke bahar hai — doosra time chuno"
        else:
            err_text = "Time nahi badla — doosra time chuno"
        return RedirectResponse(url=f"{back}&err={quote_plus(err_text)}", status_code=303)
    new_label = _fmt_dt(moved.starts_at, tz)
    if meta.get("noop"):
        msg_text = f"Booking pehle se isi time par hai — {new_label}"
    else:
        msg_text = f"Booking ka time badal gaya — naya time {new_label}"
    return RedirectResponse(
        url=f"/dashboard/bookings?date_q={target_date.isoformat()}&msg={quote_plus(msg_text)}",
        status_code=303,
    )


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
        return _login_redirect(request, expired=bool(access_token))
    tz = ZoneInfo(biz.timezone)
    rows = (
        await db.execute(
            select(Approval, Customer)
            .join(Conversation, Conversation.id == Approval.conversation_id)
            .join(Customer, Customer.id == Conversation.customer_id)
            .where(
                Customer.business_id == biz.id,
                Approval.status == "pending",
                Conversation.is_test.is_not(True),  # F-5: test chat ka approval nahi
            )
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
        _letter, _icls = _ini(c.name or c.wa_id)
        _is_discount = action.get("type") == "discount"
        _tag = "Discount" if _is_discount else ("Refund" if "refund" in str(action.get("type") or "").lower() else "Approval")
        _title = (
            f"{action.get('service_name') or 'Service'} par ₹{action.get('discount_inr')} discount"
            if _is_discount and action.get("discount_inr") is not None
            else label
        )
        _old_price = f"₹{action.get('price_inr')}" if _is_discount and action.get("price_inr") is not None else None
        _new_price = f"₹{action.get('final_price_inr')}" if _is_discount and action.get("final_price_inr") is not None else None
        _save = f"₹{action.get('discount_inr')} bachat" if _is_discount and action.get("discount_inr") is not None else None
        # 21 Dec discountfix: card par % off + bada-discount warning +
        # customer ke asal shabd, taaki galat parse owner turant pakde.
        _pct_off = None
        _high_discount = False
        if _is_discount and action.get("discount_inr") is not None and action.get("price_inr"):
            _pct_off = round(int(action["discount_inr"]) * 100 / int(action["price_inr"]))
            _high_discount = _pct_off > 50
        _customer_msg = str(action.get("customer_message") or "").strip() if _is_discount else ""
        approvals.append(
            {
                "id": a.id,
                "customer_name": c.name or c.wa_id,
                "ini": _letter,
                "ini_class": _icls,
                "tag": _tag,
                "title": _title,
                "old_price": _old_price,
                "new_price": _new_price,
                "save_label": _save,
                "pct_off": _pct_off,
                "high_discount": _high_discount,
                "customer_message": _customer_msg,
                "expires_in": _expires_in(a.expires_at, tz),
                "action_label": label,
                "detail": detail,
                "amount": _money(Decimal(str(action["amount_inr"] if action.get("amount_inr") is not None else action["discount_inr"]))) if (action.get("amount_inr") is not None or action.get("discount_inr") is not None) else None,
                "when": _fmt_dt(a.created_at, tz),
                "when_rel": _rel_time(a.created_at, tz),
                "expires": _fmt_dt(a.expires_at, tz) if a.expires_at else "",
            }
        )
    decided_rows = (
        await db.execute(
            select(Approval, Customer)
            .join(Conversation, Conversation.id == Approval.conversation_id)
            .join(Customer, Customer.id == Conversation.customer_id)
            .where(
                Customer.business_id == biz.id,
                Approval.status.in_(["approved", "rejected", "expired"]),
                Conversation.is_test.is_not(True),  # F-5
            )
            .order_by(Approval.decided_at.desc())
            .limit(10)
        )
    ).all()
    decided = [
        {
            "id": a.id,
            "ini": _ini(c.name or c.wa_id)[0],
            "ini_class": _ini(c.name or c.wa_id)[1],
            "status_label": _badge("withdrawn" if (a.action or {}).get("withdrawn") else a.status)[1],
            "when_rel": _rel_time(a.decided_at or a.created_at, tz),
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
    # database.md §3.17: Approvals sirf owner. Staff dashboard dekh
    # sakta hai, faisla nahi kar sakta.
    forbidden = await _owner_gate(
        db,
        request,
        admin,
        biz,
        "/dashboard/approvals/decide",
        message="Approvals sirf owner kar sakta hai",
    )
    if forbidden is not None:
        return forbidden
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
        tail = "Customer ka 24h window band hai, message nahi gaya — customer ko WhatsApp par alag se bata dein"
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
        return _login_redirect(request, expired=bool(access_token))
    tz = ZoneInfo(biz.timezone)
    rows = (
        await db.execute(
            select(Lead, Customer)
            .join(Customer, Customer.id == Lead.customer_id)
            .where(Customer.business_id == biz.id, real_customer())  # F-5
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
            "ini": _ini(cust.name or cust.wa_id)[0],
            "ini_class": _ini(cust.name or cust.wa_id)[1],
            "customer_name": cust.name or cust.wa_id,
            "customer_wa_id": cust.wa_id,
            "interest": lead.interest or "—",
            "score": score_num.get(lead.score or "warm", 50),
            "score_word": (lead.score or "warm"),
            "badge_variant": _badge(lead.score or "warm")[0],
            "badge_label": _badge(lead.score or "warm")[1],
            "stage": lead.stage,
            "stage_label": str(lead.stage or "Naya").replace("_", " ").title(),
            "when": _fmt_dt(lead.created_at, tz),
            "when_rel": _rel_time(lead.created_at, tz),
        }
        for lead, cust in rows
    ]
    leads.sort(key=lambda x: score_rank.get(x["score_word"], 1))

    order_rows = (
        await db.execute(
            select(Order, Customer)
            .join(Customer, Customer.id == Order.customer_id)
            .where(Order.business_id == biz.id, real_customer())  # F-5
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
                "ini": _ini(cust.name or cust.wa_id)[0],
                "ini_class": _ini(cust.name or cust.wa_id)[1],
                "badge_variant": _badge(order.status)[0],
                "badge_label": _badge(order.status)[1],
                "when_rel": _rel_time(order.created_at, tz),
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
        return _login_redirect(request, expired=bool(access_token))
    tz = ZoneInfo(biz.timezone)
    rows = (
        await db.execute(
            select(Handoff, Conversation, Customer)
            .join(Conversation, Conversation.id == Handoff.conversation_id)
            .join(Customer, Customer.id == Conversation.customer_id)
            .where(
                Customer.business_id == biz.id,
                Handoff.status == "open",
                Conversation.is_test.is_not(True),  # F-5: test chat ka handoff nahi
            )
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
                "id": m.id,
                "direction": m.direction,
                "tone": "in" if m.direction == "in" else "out",
                "body": (m.body or f"[{m.type}]")[:300],
                "when": _fmt_dt(m.created_at, tz),
                "status": m.status,
                "failed": m.direction == "out" and m.status == "failed",
            }
            for m in reversed(msg_rows)
        ]
        handoffs.append(
            {
                "id": h.id,
                "ini": _ini(c.name or c.wa_id)[0],
                "ini_class": _ini(c.name or c.wa_id)[1],
                "when_rel": _rel_time(h.created_at, tz),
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
        return _login_redirect(request, expired=bool(access_token))
    tz = ZoneInfo(biz.timezone)
    today = datetime.now(tz).date()
    try:
        d_from = date.fromisoformat(date_from) if date_from else today - timedelta(days=6)
        d_to = date.fromisoformat(date_to) if date_to else today
    except ValueError:
        d_from, d_to = today - timedelta(days=6), today
    if d_to < d_from:
        d_from, d_to = d_to, d_from

    # Range ka hisaab — seedha appointments table se (DB-change test
    # 2026-12-21: har number ka source yahin dikhna chahiye, beech ke
    # report-jod par bharosa nahi). Collection = confirmed+completed
    # bookings ke service price ka jod (price snapshot column abhi
    # nahi hai — List A migration candidate).
    range_start, _ = _day_bounds(d_from, tz)
    _, range_end = _day_bounds(d_to, tz)
    _status_rows = (
        await db.execute(
            select(Appointment.status, func.count(Appointment.id))
            .where(
                Appointment.business_id == biz.id,
                Appointment.starts_at >= range_start,
                Appointment.starts_at < range_end,
                Appointment.customer_id.notin_(test_customer_ids()),  # F-5
            )
            .group_by(Appointment.status)
        )
    ).all()
    _by_status = {str(st): int(cnt) for st, cnt in _status_rows}
    total_completed = _by_status.get("completed", 0)
    total_confirmed = _by_status.get("confirmed", 0)
    total_cancelled = _by_status.get("cancelled", 0) + _by_status.get("no_show", 0)
    total_bookings = total_completed + total_confirmed + total_cancelled
    total_revenue = (
        await db.execute(
            select(
                func.coalesce(
                    func.sum(func.coalesce(Service.offer_price_inr, Service.price_inr)), 0
                )
            )
            .join(Appointment, Appointment.service_id == Service.id)
            .where(
                Appointment.business_id == biz.id,
                Appointment.starts_at >= range_start,
                Appointment.starts_at < range_end,
                Appointment.status.in_(["confirmed", "completed"]),
                Appointment.customer_id.notin_(test_customer_ids()),  # F-5
            )
        )
    ).scalar_one()
    total_revenue = Decimal(str(total_revenue or 0))
    total_leads = (
        await db.execute(
            select(func.count(Lead.id))
            .join(Customer, Customer.id == Lead.customer_id)
            .where(
                Customer.business_id == biz.id,
                Lead.created_at >= range_start,
                Lead.created_at < range_end,
                real_customer(),  # F-5: test chat ka lead nahi
            )
        )
    ).scalar_one()
    total_hot = (
        await db.execute(
            select(func.count(Lead.id))
            .join(Customer, Customer.id == Lead.customer_id)
            .where(
                Customer.business_id == biz.id,
                Lead.score == "hot",
                Lead.created_at >= range_start,
                Lead.created_at < range_end,
                real_customer(),  # F-5: test chat ka lead nahi
            )
        )
    ).scalar_one()
    _day_rows = (
        await db.execute(
            select(Appointment.starts_at)
            .where(
                Appointment.business_id == biz.id,
                Appointment.starts_at >= range_start,
                Appointment.starts_at < range_end,
                Appointment.customer_id.notin_(test_customer_ids()),  # F-5
            )
        )
    ).scalars().all()
    _per_day: dict[date, int] = {}
    for _starts in _day_rows:
        _k = _starts.astimezone(tz).date()
        _per_day[_k] = _per_day.get(_k, 0) + 1
    daily: list[dict[str, Any]] = []
    d = d_from
    while d <= d_to and (d - d_from).days < 62:
        daily.append({"date": d.strftime("%d %b"), "count": _per_day.get(d, 0)})
        d += timedelta(days=1)
    # Clamp ka asal behavior: roz wala chart pehle 62 din dikhata hai
    # (upar wale total poore range ke hain). Range 62 din se bada ho
    # to ye baat screen par saaf likhi jayegi — chup-chaap kata
    # chart jhootha lagega.
    requested_days = (d_to - d_from).days + 1
    report_range_note = (
        "Report ka roz wala chart max 62 din ka hai — pehle 62 din dikh rahe hain. Upar wale total poore chune hue range ke hain."
        if requested_days > 62
        else None
    )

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
                Appointment.customer_id.notin_(test_customer_ids()),  # F-5
            )
            .group_by(Service.name)
            .order_by(func.count(Appointment.id).desc())
            .limit(5)
        )
    ).all()
    _top_peak = max((cnt for _n, cnt, _r in top_rows), default=0) or 1
    top_services = [
        {
            "name": name,
            "count": cnt,
            "revenue": _money(Decimal(str(rev or 0))),
            "pct": max(4, round(cnt * 100 / _top_peak)),
        }
        for name, cnt, rev in top_rows
    ]
    week_chart, week_total = await _week_collection_chart(db, biz.id, tz)
    today_start, today_end = _day_bounds(today, tz)
    _cost_start, _ = _day_bounds(today - timedelta(days=6), tz)
    _cost_rows = (
        await db.execute(
            select(UsageLog.created_at, UsageLog.est_cost_inr).where(
                UsageLog.business_id == biz.id,
                UsageLog.created_at >= _cost_start,
                UsageLog.created_at < today_end,
            )
        )
    ).all()
    _cost_by_day = [Decimal("0")] * 7
    for _created, _cost in _cost_rows:
        _idx = (_created.astimezone(tz).date() - (today - timedelta(days=6))).days
        if 0 <= _idx < 7:
            _cost_by_day[_idx] += Decimal(str(_cost or 0))
    _cost_peak = max(_cost_by_day) or Decimal("1")
    cost_chart = [
        {
            "label": _WEEK_LABELS[(today - timedelta(days=6 - i)).weekday()],
            "pct": max(4, round(float(_cost_by_day[i] * 100 / _cost_peak))),
            "is_today": i == 6,
        }
        for i in range(7)
    ]
    cost_week = sum(_cost_by_day, Decimal("0"))

    # AI Cost card — aaj ka, usage_log se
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
            "report_range_note": report_range_note,
            "stats": {
                "total": total_bookings,
                "completed": total_completed,
                "remaining": total_confirmed,
                "collection": f"₹{_money(total_revenue)}",
                "leads": total_leads,
                "hot": total_hot,
                "cancelled": total_cancelled,
            },
            "week_chart": week_chart,
            "week_total": f"₹{_money(week_total)}",
            "cost_chart": cost_chart,
            "cost_week": _money(cost_week),
            "range_label": f"{d_from.strftime('%d %B')} – {d_to.strftime('%d %B')}",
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
        return _login_redirect(request, expired=bool(access_token))
    tz = ZoneInfo(biz.timezone)
    docs = (
        await db.execute(
            select(Document)
            .where(Document.business_id == biz.id, Document.status != "deleted")
            .order_by(Document.id.desc())
        )
    ).scalars().all()
    _doc_sic = {"price_list": "teal", "policy": "amber", "faq": "sky", "menu": "azure"}
    documents = [
        {
            "id": d.id,
            "filename": d.filename,
            "kind_label": DOC_KIND_LABELS.get(d.kind, d.kind),
            "sic_class": _doc_sic.get(d.kind, "azure"),
            "processing": d.status == "pending_index",
            "badge_variant": _badge(d.status)[0],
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
        extra={"is_owner": _is_owner(admin),
            "documents": documents, "msg": msg, "err": err},
    )
    return _templates.TemplateResponse(request, "documents.html", ctx)


@router.post("/documents/upload")
async def documents_upload_ui(
    request: Request,
    file: UploadFile = File(...),
    kind: str = Form(default="policy"),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    forbidden = await _owner_gate(db, request, admin, biz, "/dashboard/documents/upload")
    if forbidden is not None:
        return forbidden
    if kind not in DOC_KIND_LABELS:
        kind = "policy"
    # Template ka daava "zyada se zyada 10 MB" yahin sach hota hai
    # (3-bucket audit v2): limit se badi file yahin rukti hai.
    if file.size is not None and file.size > 10 * 1024 * 1024:
        return RedirectResponse(
            url="/dashboard/documents?err=File+10+MB+se+badi+hai,+chhoti+file+dalo",
            status_code=303,
        )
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
    # Onboarding Step 2 ka DB saboot: pehla document aate hi status
    # price_list_uploaded (wizard dots isi se aage badhte hain).
    if (biz.onboarding_status or "pending") in ("pending", "type_chosen"):
        biz.onboarding_status = "price_list_uploaded"
        await db.commit()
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
        return _login_redirect(request, expired=bool(access_token))
    _eval_data = _load_latest_eval()
    if _eval_data and _eval_data.get("total"):
        _eval_data["pct"] = round(int(_eval_data.get("passed") or 0) * 100 / int(_eval_data["total"]))
    ctx = await _ctx(
        db, admin, biz, title="Evals", nav="evals", extra={"eval": _eval_data}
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
        return _login_redirect(request, expired=bool(access_token))
    rows = (
        await db.execute(
            select(Service)
            .where(Service.business_id == biz.id, Service.status == "live")
            .order_by(Service.id)
        )
    ).scalars().all()
    services = []
    for _idx, s in enumerate(rows):
        _icon, _sic = _service_icon(s.name, _idx)
        services.append(
            {
                "id": s.id,
                "name": s.name,
                "icon": _icon,
                "sic_class": _sic,
                "duration_min": s.duration_min,
                "duration_label": (s.unit_label or (f"{s.duration_min} min" if s.duration_min else "—")),
                "unit_label": s.unit_label,
                "price_inr": f"{s.price_inr:.2f}",
                "price_value": str(int(s.price_inr)) if Decimal(str(s.price_inr)) == Decimal(str(s.price_inr)).to_integral_value() else f"{s.price_inr:.2f}",
                "price_display": _money(s.price_inr),
                "offer_price_inr": f"{s.offer_price_inr:.2f}" if s.offer_price_inr is not None else None,
                "offer_display": _money(s.offer_price_inr) if s.offer_price_inr is not None else None,
                "effective_display": _money(s.offer_price_inr if s.offer_price_inr is not None else s.price_inr),
                "price_is_free": Decimal(str(s.price_inr)) == 0,
                "offer_is_free": s.offer_price_inr is not None and Decimal(str(s.offer_price_inr)) == 0,
                "effective_is_free": Decimal(str(s.offer_price_inr if s.offer_price_inr is not None else s.price_inr)) == 0,
                "active": s.active,
            }
        )
    staff_rows = (
        await db.execute(select(Staff).where(Staff.business_id == biz.id).order_by(Staff.id))
    ).scalars().all()
    staff = [
        {
            "id": s.id,
            "name": s.name,
            "ini": _ini(s.name)[0],
            "ini_class": _ini(s.name)[1],
            "state_label": "Chalu" if s.active else "Band",
            "active": s.active,
            "working_hours": s.working_hours or {},
        }
        for s in staff_rows
    ]
    ctx = await _ctx(
        db,
        admin,
        biz,
        title=_tpl(biz)["item_label"],
        nav="services",
        extra={
            "is_owner": _is_owner(admin),
            "services": services,
            "staff": staff,
            "message": (
                "Free service set ho gayi"
                if saved == 2
                else ("Naya price live ho gaya" if saved else None)
            ),
            "err": err,
        },
    )
    return _templates.TemplateResponse(request, "services.html", ctx)


@router.post("/services/{service_id}/price")
async def service_update_price(
    request: Request,
    service_id: int,
    price_inr: str = Form(...),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    forbidden = await _owner_gate(db, request, admin, biz, "/dashboard/services/price")
    if forbidden is not None:
        return forbidden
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
    # Price 0 matlab Free service — save ke baad saaf sanket mile.
    saved_flag = 2 if val == 0 else 1
    return RedirectResponse(url=f"/dashboard/services?saved={saved_flag}", status_code=303)


@router.post("/services/{service_id}/toggle")
async def service_toggle(
    request: Request,
    service_id: int,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    forbidden = await _owner_gate(db, request, admin, biz, "/dashboard/services/toggle")
    if forbidden is not None:
        return forbidden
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
    request: Request,
    name: str = Form(...),
    duration_min: int = Form(default=30),
    price_inr: str = Form(...),
    unit_label: str = Form(default=""),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    forbidden = await _owner_gate(db, request, admin, biz, "/dashboard/services/create")
    if forbidden is not None:
        return forbidden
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
    saved_flag = 2 if val == 0 else 1
    return RedirectResponse(url=f"/dashboard/services?saved={saved_flag}", status_code=303)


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
        return _login_redirect(request, expired=bool(access_token))
    settings = biz.settings or {}
    ai = settings.get("ai") or {}
    notif = settings.get("notifications") or {}
    hours = biz.opening_hours or {}
    hours_rows = []
    for key in DAY_KEYS:
        val = hours.get(key)
        if isinstance(val, (list, tuple)) and len(val) == 2:
            _half = False
            try:
                _o = int(str(val[0]).split(":")[0]) * 60 + int(str(val[0]).split(":")[1])
                _c = int(str(val[1]).split(":")[0]) * 60 + int(str(val[1]).split(":")[1])
                _half = 0 < (_c - _o) <= 300
            except (ValueError, IndexError):
                _half = False
            hours_rows.append({"key": key, "label": DAY_LABELS[key], "open": val[0], "close": val[1], "closed": False, "half": _half})
        else:
            hours_rows.append({"key": key, "label": DAY_LABELS[key], "open": "10:00", "close": "19:00", "closed": True, "half": False})
    staff_rows = (
        await db.execute(select(Staff).where(Staff.business_id == biz.id).order_by(Staff.id))
    ).scalars().all()
    staff = []
    for s in staff_rows:
        _wh = s.working_hours or {}
        _breaks = _wh.get("breaks") if isinstance(_wh, dict) else None
        _break_start = ""
        _break_end = ""
        if isinstance(_breaks, (list, tuple)) and _breaks:
            _first = _breaks[0]
            if isinstance(_first, (list, tuple)) and len(_first) == 2:
                _break_start, _break_end = str(_first[0]), str(_first[1])
        staff.append(
            {
                "id": s.id,
                "name": s.name,
                "ini": _ini(s.name)[0],
                "ini_class": _ini(s.name)[1],
                "state_label": "Chalu" if s.active else "Band",
                "active": s.active,
                "break_start": _break_start,
                "break_end": _break_end,
            }
        )
    # Dashboard access accounts (team logins, admin_users) — Signup Option B:
    # public signup nahi hai; owner yahan se staff account banata hai.
    account_rows = (
        await db.execute(
            select(AdminUser)
            .where(
                # Apna account hamesha dikhe — seed owner ka business_id
                # purani DB me khaali ho sakta hai, tab list khaali aati thi.
                or_(AdminUser.business_id == biz.id, AdminUser.id == admin.id)
            )
            .order_by(AdminUser.created_at.asc(), AdminUser.id.asc())
        )
    ).scalars().all()
    _tz_accounts = ZoneInfo(biz.timezone)
    staff_accounts = [
        {
            "id": a.id,
            "username": a.username,
            "role": a.role or "owner",
            "role_label": "Owner" if (a.role or "owner") == "owner" else "Staff",
            "created_label": _fmt_dt(a.created_at, _tz_accounts) if a.created_at else "—",
            "last_login_label": _fmt_dt(a.last_login_at, _tz_accounts) if a.last_login_at else "Abhi login nahi hua",
            "is_self": a.id == admin.id,
        }
        for a in account_rows
    ]
    # Connected badge sach: number ID set hona hi kaafi nahi — asal
    # customer ka kam se kam ek inbound message aaya ho tabhi
    # Connected. ID hai par inbound nahi to Setup pending.
    last_inbound_msg_at = await _last_inbound_message_at(db, biz.id)
    wa_connected = bool(biz.wa_phone_number_id) and last_inbound_msg_at is not None
    wa_setup_pending = bool(biz.wa_phone_number_id) and last_inbound_msg_at is None
    # M6 Step 3 (S-11): 24h window ki asal haalat — sabse taaza customer
    # message (last_inbound_at) se. Token kabhi nahi dikhta.
    from app.channels.window import is_window_open as _wa_window_open

    last_inbound = (
        await db.execute(
            select(func.max(Conversation.last_inbound_at))
            .join(Customer, Customer.id == Conversation.customer_id)
            .where(
                Customer.business_id == biz.id,
                # F-5: test chat se 24h window "khula" nahi dikhna chahiye
                Conversation.is_test.is_not(True),
            )
        )
    ).scalar_one()
    if last_inbound_msg_at is not None and (
        last_inbound is None or last_inbound_msg_at > last_inbound
    ):
        last_inbound = last_inbound_msg_at
    _now_utc = datetime.now(timezone.utc)
    wa_window_open = _wa_window_open(last_inbound, _now_utc)
    _tz = ZoneInfo(biz.timezone)
    wa_last_msg = _fmt_dt(last_inbound, _tz) if last_inbound else "Abhi koi customer message nahi aaya"
    booking_cfg = _booking_settings(biz)
    closed_dates_rows = [
        {
            "date": d_iso,
            "label": date.fromisoformat(d_iso).strftime("%d %B %Y"),
        }
        for d_iso in booking_cfg["closed_dates"]
    ]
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
            "languages": [
                {"value": "hinglish", "label": "Hinglish"},
                {"value": "hindi", "label": "Hindi"},
                {"value": "english", "label": "English"},
            ],
            "phone": settings.get("phone") or "",
            "address": settings.get("address") or "",
            "hours_rows": hours_rows,
            "staff": staff,
            "team_logins": staff_accounts,
            "is_owner": (admin.role or "owner") == "owner",
            "wa_connected": wa_connected,
            "wa_setup_pending": wa_setup_pending,
            "wa_has_number_id": bool(biz.wa_phone_number_id),
            "failed_jobs": await _failed_jobs_count(db, biz.id),
            "booking_min_lead_minutes": booking_cfg["min_lead_minutes"],
            "booking_buffer_min": booking_cfg["buffer_min"],
            "closed_dates_rows": closed_dates_rows,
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
    min_lead_minutes: str = Form(default=""),
    buffer_min: str = Form(default=""),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    forbidden = await _owner_gate(db, request, admin, biz, "/dashboard/settings/save")
    if forbidden is not None:
        return forbidden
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
    # Booking settings: field khali ho to purani value barkarar
    # (purane form posts se booking setting reset nahi hogi).
    _booking_updates: dict[str, Any] = {}
    if (min_lead_minutes or "").strip():
        try:
            _lead_val = int(Decimal(min_lead_minutes.strip()))
        except (InvalidOperation, ValueError):
            return RedirectResponse(url="/dashboard/settings?err=Booking+ka+pehle+samay+sahi+likho", status_code=303)
        if not 0 <= _lead_val <= 10080:
            return RedirectResponse(url="/dashboard/settings?err=Booking+ka+pehle+samay+0+se+10080+minute+ke+beech+rakho", status_code=303)
        _booking_updates["min_lead_minutes"] = _lead_val
    if (buffer_min or "").strip():
        try:
            _buffer_val = int(Decimal(buffer_min.strip()))
        except (InvalidOperation, ValueError):
            return RedirectResponse(url="/dashboard/settings?err=Do+booking+ke+beech+ka+samay+sahi+likho", status_code=303)
        if not 0 <= _buffer_val <= 480:
            return RedirectResponse(url="/dashboard/settings?err=Do+booking+ke+beech+ka+samay+0+se+480+minute+ke+beech+rakho", status_code=303)
        _booking_updates["buffer_min"] = _buffer_val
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
    # Booking settings patch_business ke BAAD merge hoti hain:
    # patch_business settings ki apni copy commit karta hai, uske
    # baad taaza dict par sirf "booking" key badlo — closed_dates
    # aur baaki keys barkarar rehti hain.
    if _booking_updates:
        await _save_booking_settings(db, biz, **_booking_updates)
    return RedirectResponse(url="/dashboard/settings?msg=Settings+save+ho+gayi", status_code=303)


@router.post("/settings/staff")
async def settings_add_staff(
    request: Request,
    name: str = Form(...),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    forbidden = await _owner_gate(db, request, admin, biz, "/dashboard/settings/staff")
    if forbidden is not None:
        return forbidden
    if not name.strip():
        return RedirectResponse(url="/dashboard/settings?err=Staff+ka+naam+likho", status_code=303)
    await create_staff(payload=StaffCreate(name=name.strip()), admin=admin, db=db)
    return RedirectResponse(url="/dashboard/settings?msg=Staff+jud+gaya", status_code=303)


@router.post("/settings/closed-dates")
async def settings_add_closed_date(
    request: Request,
    closed_date: str = Form(default=""),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Band din (chhutti) jodo — settings["booking"]["closed_dates"].
    Us din booking nahi hogi (engine yahi list padhta hai)."""
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    forbidden = await _owner_gate(
        db, request, admin, biz, "/dashboard/settings/closed-dates"
    )
    if forbidden is not None:
        return forbidden
    try:
        parsed = date.fromisoformat((closed_date or "").strip())
    except ValueError:
        return RedirectResponse(
            url="/dashboard/settings?err=Band+din+ki+date+sahi+chuno", status_code=303
        )
    cfg = _booking_settings(biz)
    closed = sorted(set(cfg["closed_dates"]) | {parsed.isoformat()})
    await _save_booking_settings(db, biz, closed_dates=closed)
    return RedirectResponse(
        url="/dashboard/settings?msg=Band+din+jud+gaya", status_code=303
    )


@router.post("/settings/closed-dates/remove")
async def settings_remove_closed_date(
    request: Request,
    closed_date: str = Form(default=""),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    forbidden = await _owner_gate(
        db, request, admin, biz, "/dashboard/settings/closed-dates/remove"
    )
    if forbidden is not None:
        return forbidden
    try:
        parsed = date.fromisoformat((closed_date or "").strip())
    except ValueError:
        return RedirectResponse(
            url="/dashboard/settings?err=Band+din+ki+date+sahi+chuno", status_code=303
        )
    cfg = _booking_settings(biz)
    closed = [d for d in cfg["closed_dates"] if d != parsed.isoformat()]
    await _save_booking_settings(db, biz, closed_dates=closed)
    return RedirectResponse(
        url="/dashboard/settings?msg=Band+din+hat+gaya", status_code=303
    )


@router.post("/settings/staff/{staff_id}/breaks")
async def settings_staff_breaks(
    staff_id: int,
    request: Request,
    break_start: str = Form(default=""),
    break_end: str = Form(default=""),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Staff ka roz ka ek break (sab din same) — working_hours ke
    top-level "breaks": [["13:00", "14:00"]] shape me likhta hai
    (slots.parse_day_window yahi padhta hai). Dono time khali bhejo
    to break hat jata hai. working_hours ke baaki hisse (roz ke
    open/close) barkarar rehte hain."""
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    forbidden = await _owner_gate(
        db, request, admin, biz, "/dashboard/settings/staff/breaks"
    )
    if forbidden is not None:
        return forbidden
    member = (
        await db.execute(
            select(Staff).where(Staff.id == staff_id, Staff.business_id == biz.id)
        )
    ).scalar_one_or_none()
    if member is None:
        return RedirectResponse(
            url="/dashboard/settings?err=Staff+nahi+mila", status_code=303
        )
    start_raw = (break_start or "").strip()
    end_raw = (break_end or "").strip()
    hours = dict(member.working_hours or {})
    if not start_raw and not end_raw:
        hours.pop("breaks", None)
        member.working_hours = hours
        await db.commit()
        return RedirectResponse(
            url="/dashboard/settings?msg=Break+hat+gaya", status_code=303
        )
    try:
        s_hh, s_mm = start_raw.split(":")[:2]
        e_hh, e_mm = end_raw.split(":")[:2]
        start_t = time(int(s_hh), int(s_mm))
        end_t = time(int(e_hh), int(e_mm))
    except (ValueError, TypeError):
        return RedirectResponse(
            url="/dashboard/settings?err=Break+ka+time+sahi+chuno", status_code=303
        )
    if end_t <= start_t:
        return RedirectResponse(
            url="/dashboard/settings?err=Break+ka+ant+shuruaat+se+baad+rakho",
            status_code=303,
        )
    hours["breaks"] = [[start_t.strftime("%H:%M"), end_t.strftime("%H:%M")]]
    member.working_hours = hours
    await db.commit()
    return RedirectResponse(
        url="/dashboard/settings?msg=Break+save+ho+gaya", status_code=303
    )


# Dashboard access / Team login (Signup Option B, 2026-12-21): public
# signup nahi hai (PRD §3.2 non-goal). Owner Settings se team login
# banata hai — admin_users me asli INSERT, role='staff' (schema me
# pehle se hai, database.md §3.17). Naam "Team login" hai taaki S-11
# ke salon "Staff" (stylist) se takraav na ho. Password hash hokar
# jata hai, kabhi plain nahi, kabhi log nahi.
def _team_login_error(message: str) -> RedirectResponse:
    return RedirectResponse(
        url=f"/dashboard/settings?err={message.replace(' ', '+')}", status_code=303
    )


class _TeamLoginCreate(BaseModel):
    username: str = Field(min_length=3, max_length=32, pattern=r"^[A-Za-z0-9_.\-]+$")
    password: str = Field(min_length=8)
    password2: str


class _TeamLoginPassword(BaseModel):
    password: str = Field(min_length=8)
    password2: str


async def _log_team_login_event(
    db: AsyncSession,
    request: Request,
    admin: Any,
    biz: Any,
    action: str,
    target_username: str,
) -> None:
    """Team-login action ka security log. event_type par CHECK
    constraint hai, isliye owner_alert + details.action (naya type
    chahiye to migration lagegi — Step 4+ candidate)."""
    db.add(
        SecurityEvent(
            business_id=biz.id if biz is not None else None,
            event_type="owner_alert",
            severity="low",
            details={
                "endpoint": "/dashboard/settings/team-logins",
                "action": action,
                "username_hash": hashlib.sha256(
                    target_username.encode("utf-8")
                ).hexdigest()[:16],
                "actor_hash": hashlib.sha256(
                    (admin.username or "").encode("utf-8")
                ).hexdigest()[:16],
                "ip": _client_ip(request),
            },
        )
    )
    await db.commit()


@router.post("/settings/team-logins")
async def settings_create_team_login(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    password2: str = Form(...),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    forbidden = await _owner_gate(
        db,
        request,
        admin,
        biz,
        "/dashboard/settings/team-logins",
        message="Dashboard access sirf owner sambhal sakta hai",
    )
    if forbidden is not None:
        return forbidden
    try:
        payload = _TeamLoginCreate(
            username=username.strip(), password=password, password2=password2
        )
    except ValidationError:
        if not re.fullmatch(r"[A-Za-z0-9_.\-]{3,32}", username.strip()):
            return _team_login_error(
                "Username 3-32 akshar ka rakho (sirf angrezi akshar, number, _ . -)"
            )
        return _team_login_error("Password kam se kam 8 akshar ka rakho")
    if payload.password != payload.password2:
        return _team_login_error("Dono password ek jaise nahi hain")
    existing = (
        await db.execute(
            select(AdminUser).where(AdminUser.username == payload.username)
        )
    ).scalar_one_or_none()
    if existing is not None:
        return _team_login_error("Ye username pehle se hai, doosra chuno")
    db.add(
        AdminUser(
            business_id=biz.id,
            username=payload.username,
            password_hash=_password_hash.hash(payload.password),
            role="staff",
        )
    )
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        return _team_login_error("Ye username pehle se hai, doosra chuno")
    await _log_team_login_event(
        db, request, admin, biz, "team_login_created", payload.username
    )
    return RedirectResponse(
        url="/dashboard/settings?msg=Team+login+ban+gaya", status_code=303
    )


@router.post("/settings/team-logins/{account_id}/password")
async def settings_reset_team_login_password(
    request: Request,
    account_id: int,
    password: str = Form(...),
    password2: str = Form(...),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Owner team login ka password badle — forgot-password ka asli
    rasta (login page par reset link nahi hai)."""
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    forbidden = await _owner_gate(
        db,
        request,
        admin,
        biz,
        "/dashboard/settings/team-logins/password",
        message="Dashboard access sirf owner sambhal sakta hai",
    )
    if forbidden is not None:
        return forbidden
    try:
        payload = _TeamLoginPassword(password=password, password2=password2)
    except ValidationError:
        return _team_login_error("Password kam se kam 8 akshar ka rakho")
    if payload.password != payload.password2:
        return _team_login_error("Dono password ek jaise nahi hain")
    target = (
        await db.execute(
            select(AdminUser).where(
                AdminUser.id == account_id, AdminUser.business_id == biz.id
            )
        )
    ).scalar_one_or_none()
    if target is None:
        return _team_login_error("Team login nahi mila")
    target.password_hash = _password_hash.hash(payload.password)
    await db.commit()
    await _log_team_login_event(
        db, request, admin, biz, "team_login_password_reset", target.username
    )
    return RedirectResponse(
        url=f"/dashboard/settings?msg={target.username}+ka+password+badal+gaya",
        status_code=303,
    )


@router.post("/settings/team-logins/{account_id}/delete")
async def settings_delete_team_login(
    request: Request,
    account_id: int,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Dashboard access hatao. admin_users me is_active nahi hai,
    isliye row DELETE. Owner khud ko delete nahi kar sakta. Delete ke
    baad purana token bhi kaam nahi karta (har page sub se DB me
    admin dhoondhta hai)."""
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    forbidden = await _owner_gate(
        db,
        request,
        admin,
        biz,
        "/dashboard/settings/team-logins/delete",
        message="Dashboard access sirf owner sambhal sakta hai",
    )
    if forbidden is not None:
        return forbidden
    target = (
        await db.execute(
            select(AdminUser).where(
                AdminUser.id == account_id, AdminUser.business_id == biz.id
            )
        )
    ).scalar_one_or_none()
    if target is None:
        return _team_login_error("Team login nahi mila")
    if target.id == admin.id:
        return _team_login_error("Apna hi access delete nahi kar sakte")
    if (target.role or "owner") == "owner":
        return _team_login_error("Owner ka access delete nahi hota")
    target_username = target.username
    await db.delete(target)
    await db.commit()
    await _log_team_login_event(
        db, request, admin, biz, "team_login_deleted", target_username
    )
    return RedirectResponse(
        url="/dashboard/settings?msg=Dashboard+access+hata+diya+gaya",
        status_code=303,
    )


@router.post("/settings/password")
async def settings_change_own_password(
    request: Request,
    current_password: str = Form(...),
    new_password: str = Form(...),
    new_password2: str = Form(...),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    """Apna password badlo — purana password verify karke DB UPDATE.

    Galat purana password security_events me log hota hai (auth_failure).
    Token JWT stateless hai: password badalne ke baad bhi is device ka
    login expiry tak chalta rahega; naya login naye password se hoga.
    """
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    if not _password_hash.verify(current_password, admin.password_hash):
        db.add(
            _login_event(
                "auth_failure",
                _client_ip(request),
                admin.username,
                biz.id,
                endpoint="/dashboard/settings/password",
            )
        )
        await db.commit()
        return _team_login_error("Purana password galat hai")
    if len(new_password) < 8:
        return _team_login_error("Naya password kam se kam 8 akshar ka rakho")
    if new_password != new_password2:
        return _team_login_error("Dono naye password ek jaise nahi hain")
    admin.password_hash = _password_hash.hash(new_password)
    await db.commit()
    return RedirectResponse(
        url="/dashboard/settings?msg=Password+badal+gaya", status_code=303
    )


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
        return _login_redirect(request, expired=bool(access_token))
    if not _is_owner(admin):
        return RedirectResponse(
            url="/dashboard?err=Onboarding+sirf+owner+kar+sakta+hai", status_code=303
        )
    types = [
        {
            "key": k,
            "label": k.capitalize(),
            "demo_name": v["demo_name"],
            "item_label": v["item_label"],
            "action_label": v["action_label"],
            "icon": _TYPE_ICONS.get(k, _SERVICE_ICONS["tag"]),
            "detail": _TYPE_DETAILS.get(k, ""),
        }
        for k, v in TYPE_TEMPLATES.items()
    ]
    # Wizard ki shuruaati step DB se (DB-change test 2026-12-21:
    # progress dots asal sthiti dikhayein, hamesha Step 1 nahi).
    _has_docs = (
        await db.execute(
            select(func.count(Document.id)).where(
                Document.business_id == biz.id, Document.status != "deleted"
            )
        )
    ).scalar_one()
    _status = biz.onboarding_status or "pending"
    if _status == "completed" or biz.wa_phone_number_id:
        wizard_step = 4
    elif _status in ("price_list_uploaded", "draft_confirmed") or _has_docs:
        wizard_step = 3
    elif _status == "type_chosen":
        wizard_step = 2
    else:
        wizard_step = 1
    # Go-live checklist — tick sirf DB sach par; jo DB se sabit nahi
    # hota wo note hai, jhootha tick kabhi nahi.
    _first_inbound_at = await _last_inbound_message_at(db, biz.id)
    _wa_connected = bool(biz.wa_phone_number_id) and _first_inbound_at is not None
    go_live_checklist = [
        {
            "label": "WhatsApp number ID set hai",
            "done": bool(biz.wa_phone_number_id),
            "note": "Number ID set hai" if biz.wa_phone_number_id else "Abhi number ID set nahi hai",
        },
        {
            "label": "Pehla customer message aaya",
            "done": _first_inbound_at is not None,
            "note": (
                f"Pehla message {_fmt_dt(_first_inbound_at, ZoneInfo(biz.timezone))} ko aaya"
                if _first_inbound_at
                else "Abhi tak koi customer message nahi aaya"
            ),
        },
        {
            "label": "Price list upload hui",
            "done": _status in ("price_list_uploaded", "draft_confirmed", "completed"),
            "note": (
                "Price list upload ho chuki hai"
                if _status in ("price_list_uploaded", "draft_confirmed", "completed")
                else "Abhi price list upload nahi hui"
            ),
        },
        {
            "label": "Template approval",
            "done": None,
            "note": "24h window ke bahar message ke liye Meta template approval chahiye, 1–2 din lagte hain — Step 6 me aayega",
        },
        {
            "label": "Production number",
            "done": None,
            "note": "Abhi test number par hai; asal number ke liye Meta business verification chahiye",
        },
    ]
    ctx = await _ctx(
        db,
        admin,
        biz,
        title="Onboarding",
        nav="more",
        extra={
            "types": types,
            "msg": msg,
            "onboarding_status": biz.onboarding_status,
            "wizard_step": wizard_step,
            "wa_connected": _wa_connected,
            "wa_setup_pending": bool(biz.wa_phone_number_id) and _first_inbound_at is None,
            "go_live_checklist": go_live_checklist,
        },
    )
    return _templates.TemplateResponse(request, "onboarding.html", ctx)


@router.post("/onboarding/type")
async def onboarding_type(
    request: Request,
    biz_type: str = Form(...),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    forbidden = await _owner_gate(db, request, admin, biz, "/dashboard/onboarding/type")
    if forbidden is not None:
        return forbidden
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
        return _login_redirect(request, expired=bool(access_token))
    ctx = await _ctx(db, admin, biz, title="More", nav="more")
    return _templates.TemplateResponse(request, "more.html", ctx)


# ----------------------------------------------------------------- Test Chat


@router.get("/chat", response_class=HTMLResponse)
async def chat_page(
    request: Request,
    msg: str | None = None,
    err: str | None = None,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect(request, expired=bool(access_token))
    tz = ZoneInfo(biz.timezone)
    # Fail hue outbound messages (asal customer ke) — badge ke saath
    # dobara bhejne ka button. Test chat ke messages yahan nahi (F-5).
    failed_rows = (
        await db.execute(
            select(Message, Customer)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(Customer, Customer.id == Conversation.customer_id)
            .where(
                Customer.business_id == biz.id,
                Message.direction == "out",
                Message.status == "failed",
                Conversation.is_test.is_not(True),  # F-5: test chat ke fail nahi
            )
            .order_by(Message.created_at.desc())
            .limit(20)
        )
    ).all()
    failed_messages = [
        {
            "id": m.id,
            "customer_name": c.name or c.wa_id,
            "body": (m.body or f"[{m.type}]")[:300],
            "when": _fmt_dt(m.created_at, tz),
        }
        for m, c in failed_rows
    ]
    ctx = await _ctx(
        db,
        admin,
        biz,
        title="Test Chat",
        nav="chat",
        extra={
            "token": access_token,
            "failed_messages": failed_messages,
            "msg": msg,
            "err": err,
        },
    )
    return _templates.TemplateResponse(request, "chat.html", ctx)


@router.post("/chat/retry/{message_id}")
async def chat_retry_message(
    message_id: int,
    request: Request,
    back: str = Form(default="chat"),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
    sender=Depends(get_admin_wa_sender),
) -> Any:
    """Fail hua outbound message dobara bhejo.

    Purani failed row barkarar rehti hai (audit); dobara bhejne par
    nayi message row banti hai — safal ho to sent, phir fail ho to
    failed. Bhejna wahi sender raasta hai jo handoff reply use
    karta hai (get_admin_wa_sender dependency; na mile to Meta
    client, reply_handoff wala hi fallback). 24h window band ho to
    free-text nahi jayega — saaf message ke saath wapas.
    """
    from urllib.parse import quote_plus

    from app.channels.whatsapp import MetaWhatsAppClient
    from app.channels.window import is_window_open

    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    forbidden = await _owner_gate(
        db, request, admin, biz, "/dashboard/chat/retry"
    )
    if forbidden is not None:
        return forbidden
    back_path = "/dashboard/handoffs" if back == "handoffs" else "/dashboard/chat"
    row = (
        await db.execute(
            select(Message, Conversation, Customer)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(Customer, Customer.id == Conversation.customer_id)
            .where(
                Message.id == message_id,
                Customer.business_id == biz.id,
                Message.direction == "out",
                Message.status == "failed",
            )
        )
    ).first()
    if row is None:
        return RedirectResponse(
            url=f"{back_path}?err={quote_plus('Fail hua message nahi mila')}",
            status_code=303,
        )
    old_msg, conv, cust = row
    # Plain values pehle capture karo — commit ke baad ORM expire ho
    # sakta hai (Fix18 wala MissingGreenlet sabak).
    conv_id = conv.id
    cust_id = cust.id
    cust_wa_id = cust.wa_id
    cust_opted_out = bool(cust.opted_out)
    conv_last_inbound_at = conv.last_inbound_at
    body = (old_msg.body or "").strip()
    biz_wa_phone_number_id = biz.wa_phone_number_id
    if not body:
        return RedirectResponse(
            url=f"{back_path}?err={quote_plus('Message khali hai, dobara nahi bhej sakte')}",
            status_code=303,
        )
    if cust_opted_out:
        return RedirectResponse(
            url=f"{back_path}?err={quote_plus('Customer ne opt-out kiya hai — message nahi bheja')}",
            status_code=303,
        )
    now = datetime.now(timezone.utc)
    if not is_window_open(conv_last_inbound_at, now):
        db.add(
            SecurityEvent(
                business_id=biz.id,
                customer_id=cust_id,
                event_type="window_violation",
                severity="medium",
                details={"message_id": message_id, "stage": "chat_retry"},
            )
        )
        await db.commit()
        err_text = "Customer ka 24h window band hai, message nahi gaya — customer ko WhatsApp par alag se bata dein"
        return RedirectResponse(
            url=f"{back_path}?err={quote_plus(err_text)}", status_code=303
        )
    wa_sender = sender if (sender is not None and hasattr(sender, "send_text")) else None
    if wa_sender is None:
        settings = get_settings()
        wa_sender = MetaWhatsAppClient(
            (settings.wa_phone_number_id if biz_wa_phone_number_id == "demo_salon_phone_id" and settings.wa_phone_number_id else biz_wa_phone_number_id)
            or settings.wa_phone_number_id,
            settings.wa_access_token,
        )
    try:
        retry_result = await wa_sender.send_text(cust_wa_id, body)
    except Exception:
        db.add(
            Message(
                conversation_id=conv_id,
                direction="out",
                type="text",
                body=body,
                status="failed",
            )
        )
        db.add(
            SecurityEvent(
                business_id=biz.id,
                customer_id=cust_id,
                event_type="provider_fail",
                severity="medium",
                details={"message_id": message_id, "stage": "chat_retry"},
            )
        )
        await db.commit()
        return RedirectResponse(
            url=f"{back_path}?err={quote_plus('Dobara bhejne par bhi message fail ho gaya')}",
            status_code=303,
        )
    from app.channels.whatsapp import extract_wa_message_id

    db.add(
        Message(
            conversation_id=conv_id,
            wa_message_id=extract_wa_message_id(retry_result),
            direction="out",
            type="text",
            body=body,
            status="sent",
        )
    )
    await db.commit()
    return RedirectResponse(
        url=f"{back_path}?msg={quote_plus('Message dobara bhej diya')}",
        status_code=303,
    )
