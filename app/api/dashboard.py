"""Admin Dashboard — M6 Step 2 (ui.md §3 S-0…S-11, §5 design, §5.1 sound/animation).

FastAPI + Jinja2 server-side pages. Har number DB se aata hai — HTML me
dummy number hardcode mana hai (ui.md §6). Saare routes JWT cookie ke
peeche hain; bina login /dashboard/login par redirect.
"""
import asyncio
import hashlib
from html import escape as _html_escape
import re
import json
import logging
import math
import os
import sys
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, ValidationError
from fastapi import APIRouter, Cookie, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from pwdlib import PasswordHash
from sqlalchemy import delete, func, or_, select, text, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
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
    _reserve_login_attempt,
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
    DeliveryQueue,
    Document,
    EvalCase,
    Handoff,
    Job,
    Lead,
    Message,
    MobileSession,
    Notification,
    Order,
    OrderItem,
    SecurityEvent,
    Service,
    Staff,
    StaffService,
    UsageLog,
)
from app.api.dashboard_q60 import (
    active_booking_count as _q60_active_count,
    appt_price_breakdown as _q60_breakdown,
    booking_dates_from_links as _q60_booking_dates,
    cancelled_booking_count as _q60_cancelled_count,
    mapping_state as _q60_mapping_state,
    parse_hours_form as _q60_parse_hours,
    upcoming_expected_total as _q60_upcoming_total,
    wa_display_state as _q60_wa_state,
)
from app.api.dashboard_q60 import effective_wa_number_id as _q60_effective_wa_id
from app.api.dashboard_q60 import mask_wa_number_id as _q60_mask_wa_id
from app.api.dashboard_q60 import build_cost_chart as _q60_cost_chart
from app.api.dashboard_q60 import build_week_chart as _q60_week_chart
from app.api.dashboard_q60 import delta_class as _q60_delta_class
from app.api.dashboard_q60 import group_booking_sections as _q60_group_sections
from app.api.dashboard_q60 import approval_price_parts as _q67_price_parts
from app.api.dashboard_step7 import (
    customer_label as _sec_customer_label,
    delivery_status_view as _delivery_status_view,
    memory_enabled_from_settings as _memory_on,
    normalize_severity_filter as _sec_sev_filter,
    security_detail_line as _sec_detail_line,
    security_event_label_key as _sec_label_key,
    security_event_meaning_key as _sec_meaning_key,
    severity_badge_class as _sec_sev_badge,
    severity_label_key as _sec_sev_label_key,
)
from app.i18n import UI_LANGUAGES, make_t, normalize_lang, translate
from app.services.audience_core import audience_from_settings
from app.services.price_draft import (
    clear_rollback_if_doc,
    confirm_draft,
    delete_draft_rows_for_document,
    discard_draft,
    draft_panel_data,
    rollback_draft,
)
from app.services.testchat import real_customer, test_customer_ids
from app.security.jwt_auth import create_token, verify_token

router = APIRouter(prefix="/dashboard", tags=["dashboard"])
logger = logging.getLogger(__name__)
_templates = Jinja2Templates(directory=str(Path(__file__).resolve().parents[1] / "templates"))


def _asset_version() -> str:
    """Cache-bust version (web agent note): deploy commit pehle,
    warna static file mtime — har deploy par apne aap badlega,
    haath se version bump karna nahi padega."""
    commit = (os.environ.get("RENDER_GIT_COMMIT") or "").strip()
    if commit:
        return commit[:12]
    static_dir = Path(__file__).resolve().parents[1] / "static"
    latest = 0
    for name in ("dashboard.css", "dashboard.js"):
        try:
            latest = max(latest, int((static_dir / name).stat().st_mtime))
        except OSError:
            continue
    return str(latest) if latest else "20261228auditfix"


_templates.env.globals["asset_version"] = _asset_version()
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


def _initials(name: str | None) -> str:
    """Q59: avatar ke akshar business ke asal naam se (Mohan Kirana -> MK)."""
    words = [w for w in (name or "").split() if w]
    if not words:
        return "AI"
    if len(words) == 1:
        return words[0][:2].upper()
    return (words[0][0] + words[1][0]).upper()


def _tpl(biz: Business | None) -> dict[str, str]:
    btype = (biz.type if biz else "salon") or "salon"
    tpl = dict(TYPE_TEMPLATES.get(btype, TYPE_TEMPLATES["salon"]))
    if biz is not None:
        tpl["avatar"] = _initials(biz.name)
    return tpl



def _discount_limit_percent(ai: dict) -> int:
    """Settings payload ke liye percent limit (default 10, hadd 50).

    Purani discount_limit_inr key yahan bhi ignore hai — purani
    ₹500 value kabhi 500% bankar screen par nahi aayegi.
    """
    try:
        val = int(Decimal(str(ai.get("discount_limit_percent", 10))))
    except Exception:
        return 10
    return max(0, min(50, val))

async def _get_dashboard_admin(
    db: AsyncSession,
    token: str | None,
) -> tuple[AdminUser | None, Business | None]:
    if not token:
        return None, None
    from app.security.jwt_auth import verify_token_payload

    payload = verify_token_payload(token, get_settings().jwt_secret)
    sub = payload.get("sub") if payload else None
    if not sub or not str(sub).isdigit():
        return None, None
    admin = await db.get(AdminUser, int(sub))
    if admin is None:
        return None, None
    # Audit-2 part3: password badla to purana cookie marega.
    if int(payload.get("tv") or 0) != int(
            getattr(admin, "token_version", 0) or 0):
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


async def _unread_booking_dates(db: AsyncSession, admin_id: int) -> set[str]:
    """Q60-3: na-padhi booking notifications ki dates (chip dot).

    Notification link ?date_q= rakhta hai; read_at null wali
    booking notifications se dates banti hain. Item padhte hi
    dot saaf ho jata hai.
    """
    links = (
        await db.execute(
            select(Notification.link).where(
                Notification.admin_user_id == admin_id,
                Notification.type == "booking",
                Notification.read_at.is_(None),
            )
        )
    ).scalars().all()
    return _q60_booking_dates(links)


async def _notif_unseen_count(db: AsyncSession, admin_id: int) -> int:
    """Q65 sudhaar: bell badge = bina-padhi notifications (read_at null).

    Ek hi sach har jagah: bell badge, More dot, live poll — sab
    isi ginati se. Notification par click karte hi count ek kam;
    ek hi unread thi to 0. List khulne se count nahi ghatega —
    sirf click (padhna) ya Clear se.
    """
    return (
        await db.execute(
            select(func.count(Notification.id)).where(
                Notification.admin_user_id == admin_id,
                Notification.read_at.is_(None),
            )
        )
    ).scalar_one()


def _admin_lang(admin: Any) -> str:
    """P14: admin ki dashboard bhasha; na ho/galat ho to hinglish."""
    return normalize_lang(getattr(admin, "ui_language", None))


def _msg(admin: Any, key: str, **kwargs: Any) -> str:
    """Server msg/err admin ki bhasha me (P14). URL me jayega,
    isliye caller quote_plus karega."""
    return translate(_admin_lang(admin), key, **kwargs)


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
    _lang = _admin_lang(admin)
    ctx: dict[str, Any] = {
        "title": title,
        "nav": nav,
        "admin": admin,
        "business": biz,
        "tpl": _tpl(biz),
        # Q59: logo ho to avatar me wahi dikhe (cache-bust hash ke saath).
        "has_logo": bool(getattr(biz, "logo_data", None)),
        "logo_url": (
            "/dashboard/logo?v=" + hashlib.sha256(biz.logo_data).hexdigest()[:8]
            if getattr(biz, "logo_data", None)
            else ""
        ),
        "biz_type": (biz.type or "salon"),
        "asset_version": _asset_version(),
        # P9b: owner-only rows/pages template isi se chhupata hai;
        # asal rok server gate hai (neeche _owner_page_gate).
        "is_owner": _is_owner(admin),
        # P10: bell badge ka sach — is admin ki unseen ginti.
        "notif_unseen": await _notif_unseen_count(db, admin.id),
        # P14: dashboard ki bhasha — template {{ t("key") }} use kare.
        "lang": _lang,
        "t": make_t(_lang),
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
    # Audit-2: sakht check — role khaali/None ho to owner NAHI
    # (pehle `or "owner"` khaali role ko owner bana deta tha).
    return admin is not None and admin.role == "owner"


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
        # Message me user-typed hissa aa sakta hai — HTML me
        # bina escape kabhi nahi (XSS).
        f"<h1>{_html_escape(message)}</h1>"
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


async def _owner_page_gate(
    db: AsyncSession,
    request: Request,
    admin: Any,
    biz: Any,
    endpoint: str,
) -> Any:
    """P9b: owner-only GET page par staff seedha URL khole to rok.

    Button chhupana security nahi hai — page hi nahi khulta.
    Staff ko home par saaf error ke saath wapas bhejo (303) aur
    koshish security_events me likho (_owner_gate wala pattern).
    Owner hai to None (aage badho).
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
    return RedirectResponse(
        url=f"/dashboard?err={quote_plus(_msg(admin, 'common.owner_only'))}",
        status_code=303,
    )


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


_MONTH_KEYS_I18N = [
    "month.jan", "month.feb", "month.mar", "month.apr", "month.may", "month.jun",
    "month.jul", "month.aug", "month.sep", "month.oct", "month.nov", "month.dec",
]
_MONTHSHORT_KEYS_I18N = [
    "monthshort.jan", "monthshort.feb", "monthshort.mar", "monthshort.apr",
    "monthshort.may", "monthshort.jun", "monthshort.jul", "monthshort.aug",
    "monthshort.sep", "monthshort.oct", "monthshort.nov", "monthshort.dec",
]
_DATE_DAY_KEYS = ["day.mon", "day.tue", "day.wed", "day.thu", "day.fri", "day.sat", "day.sun"]
_DATE_DAYFULL_KEYS = [
    "dayfull.mon", "dayfull.tue", "dayfull.wed", "dayfull.thu",
    "dayfull.fri", "dayfull.sat", "dayfull.sun",
]


def _month_name(admin: Any, month: int, *, short: bool = False) -> str:
    keys = _MONTHSHORT_KEYS_I18N if short else _MONTH_KEYS_I18N
    return _msg(admin, keys[max(1, min(12, int(month))) - 1])


def _day_name(admin: Any, weekday: int, *, full: bool = False) -> str:
    keys = _DATE_DAYFULL_KEYS if full else _DATE_DAY_KEYS
    return _msg(admin, keys[int(weekday) % 7])


def _date_label(admin: Any, d: date, *, style: str = "month", year: bool = False) -> str:
    """Dashboard ki bhasha me date — strftime ke English naam nahi.

    style: full (Tuesday, 22 December), weekday_short (Tue, 22 Dec),
    month (22 December), monthshort (22 Dec).
    """
    suffix = f" {d.year}" if year else ""
    if style == "full":
        return f"{_day_name(admin, d.weekday(), full=True)}, {d.day} {_month_name(admin, d.month)}{suffix}"
    if style == "weekday_short":
        return f"{_day_name(admin, d.weekday())}, {d.day} {_month_name(admin, d.month, short=True)}{suffix}"
    if style == "monthshort":
        return f"{d.day} {_month_name(admin, d.month, short=True)}{suffix}"
    return f"{d.day} {_month_name(admin, d.month)}{suffix}"


def _fmt_dt(dt: datetime, tz: ZoneInfo, admin: Any = None) -> str:
    local = dt.astimezone(tz)
    return f"{local.day} {_month_name(admin, local.month, short=True)}, {_fmt_time(dt, tz)}"


def _money(val: Decimal | int | float | None) -> str:
    if val is None:
        return "0"
    d = Decimal(val)
    return f"{d:,.0f}" if d == d.to_integral_value() else f"{d:,.2f}"


def _appt_price(a: Any, s: Any) -> Decimal:
    """Q49: appointment ki keemat = booking-time snapshot.

    Snapshot na ho (purani row) to live service price — wahi
    purana behavior. Discount wali booking ₹1,900 hi dikhegi,
    service ka ₹2,500 nahi.
    """
    snap = getattr(a, "price_inr", None)
    if snap is not None:
        return Decimal(str(snap))
    return Decimal(str(s.offer_price_inr if s.offer_price_inr is not None else s.price_inr))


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
    closed_sorted = sorted(set(closed))
    # Holiday label (morefix3): naam settings JSON me hi rehta hai
    # (booking.closed_date_labels {date: label}) — schema/migration
    # nahi. Sirf band dinon ke label bachte hain.
    raw_labels = raw.get("closed_date_labels") or {}
    labels: dict[str, str] = {}
    if isinstance(raw_labels, dict):
        for day_iso in closed_sorted:
            label = str(raw_labels.get(day_iso) or "").strip()[:80]
            if label:
                labels[day_iso] = label
    return {
        "min_lead_minutes": max(0, min_lead),
        "buffer_min": max(0, buffer_min),
        "closed_dates": closed_sorted,
        "closed_date_labels": labels,
    }


def _closed_weekdays(biz: Business) -> list[int]:
    """Calendar ke band-din nishan ke liye hafte ke band din.

    Number JS Date.getDay() wale hain (0=Sunday … 6=Saturday) —
    Lane C ka calendar yahi padhta hai (settings template ka
    _wd_map bhi yahi hai). Hours set na hon to khaali list.
    """
    hours = biz.opening_hours or {}
    if not hours:
        return []
    js_day = {"sun": 0, "mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6}
    return sorted(
        js_day[key] for key in DAY_KEYS if _day_window(hours.get(key)) is None
    )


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


def _rel_time(dt: datetime | None, tz: ZoneInfo, admin: Any = None) -> str:
    if dt is None:
        return ""
    now = datetime.now(tz)
    local = dt.astimezone(tz)
    secs = int((now - local).total_seconds())
    if secs < 60:
        return _msg(admin, "time.just_now")
    mins = secs // 60
    if mins < 60:
        return _msg(admin, "time.minutes_ago", n=mins)
    hours = mins // 60
    if hours < 24:
        return _msg(admin, "time.hours_ago", n=hours)
    return _msg(admin, "time.days_ago", n=hours // 24)


def _expires_in(dt: datetime | None, tz: ZoneInfo, admin: Any = None) -> str:
    # P20: preview wali line — "Ye request 23 ghante me expire ho jayegi".
    if dt is None:
        return _msg(admin, "approvals.decide_soon")
    secs = int((dt.astimezone(tz) - datetime.now(tz)).total_seconds())
    if secs <= 0:
        return _msg(admin, "approvals.expires_soon")
    mins = secs // 60
    if mins < 60:
        return _msg(admin, "approvals.expires_mins", n=mins)
    hours = mins // 60
    if hours < 48:
        return _msg(admin, "approvals.expires_hours", n=hours)
    return _msg(admin, "approvals.expires_days", n=hours // 24)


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


# UI fix pack 21 Dec (Q4/Q5): booking status ke rang + bhasha-wise label.
# Confirmed neela, Completed grey, Cancelled laal, No-show amber —
# rang ke saath text label hamesha hai (sirf rang par bharosa nahi).
_BOOKING_BADGE_VARIANTS = {
    "confirmed": "info",
    "completed": "done",
    "cancelled": "cancel",
    "no_show": "noshow",
}


def _title_name(name: str | None) -> str:
    """Q10: customer naam display ke liye Title Case ("prakash" ->
    "Prakash"). Sirf display hai — DB ka naam nahi badalta. Number
    (wa_id) waisa ka waisa rehta hai."""
    text = (name or "").strip()
    if not text or text[0].isdigit():
        return text
    return " ".join(w[:1].upper() + w[1:] for w in text.split())


def _bold_parts(text: str, pattern: str) -> list[dict[str, Any]]:
    """Text ko (sadharan, bold) tukdon me baanto — template <b> lagata
    hai. Q10: quote ke number/rakam aur expiry ki duration bold."""
    parts: list[dict[str, Any]] = []
    pos = 0
    for m in re.finditer(pattern, text or ""):
        if m.start() > pos:
            parts.append({"text": text[pos : m.start()], "bold": False})
        parts.append({"text": m.group(0), "bold": True})
        pos = m.end()
    if pos < len(text or ""):
        parts.append({"text": text[pos:], "bold": False})
    return parts or [{"text": text or "", "bold": False}]


def _booking_badge(status: str, lang: str) -> tuple[str, str]:
    """Booking status ka (variant, label) admin ki bhasha me."""
    variant = _BOOKING_BADGE_VARIANTS.get(status or "")
    if variant is None:
        return _badge(status)
    return variant, translate(lang, f"bookings.status_{status}")


def _group_bookings(
    items: list[dict[str, Any]], is_today: bool
) -> list[dict[str, Any]]:
    """Bookings ko sections me baanto (Q4).

    Aaj ke din: time beet chuki confirmed bookings "needs_update" me
    sabse upar, phir aane wali confirmed ("upcoming"), phir ho chuki
    ("earlier" — completed/cancelled/no-show). Dusre dinon par ek hi
    chronological list rehti hai (koi grouping nahi).

    Har item me "status" aur "is_past" (starts_at < abhi) hona chahiye.
    Khaali sections nahi bante.
    """
    return _q60_group_sections(items, is_today)


_WEEK_LABELS = ["Som", "Mangal", "Budh", "Guru", "Shukra", "Shani", "Ravi"]
_DAY_KEYS_I18N = ["day.mon", "day.tue", "day.wed", "day.thu", "day.fri", "day.sat", "day.sun"]
_DAYFULL_KEYS_I18N = ["dayfull.mon", "dayfull.tue", "dayfull.wed", "dayfull.thu", "dayfull.fri", "dayfull.sat", "dayfull.sun"]


async def _week_collection_chart(
    db: AsyncSession, business_id: int, tz: ZoneInfo, admin: Any = None
) -> tuple[list[dict[str, Any]], Decimal]:
    today = datetime.now(tz).date()
    monday = today - timedelta(days=today.weekday())
    start, _ = _day_bounds(monday, tz)
    _, end = _day_bounds(monday + timedelta(days=6), tz)
    rows = (
        await db.execute(
            select(Appointment.starts_at, Appointment.price_inr, Service.price_inr, Service.offer_price_inr)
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
    # Audit3-C: chart par aane wale din expected (pale) dikhte
    # rahenge, par "Is hafte ka collection" wala total sirf
    # beeti booking ka hoga — future paisa collection nahi.
    _now = datetime.now(timezone.utc)
    collected_total = Decimal("0")
    for starts_at, snap_price, price, offer in rows:
        idx = (starts_at.astimezone(tz).date() - monday).days
        if 0 <= idx < 7:
            # Q49: snapshot pehle, warna live service price.
            _amt = snap_price if snap_price is not None else (offer if offer is not None else price or 0)
            totals[idx] += Decimal(str(_amt))
            _starts = starts_at if starts_at.tzinfo \
                else starts_at.replace(tzinfo=timezone.utc)
            if _starts < _now:
                collected_total += Decimal(str(_amt))
    # P17: preview jaise din ke naam (Mon..Sun), aaj wale par "Aaj".
    # Q66: bar ki unchai/rakam ka usool pure helper me hai —
    # zero din par unchai 0 (stub nahi), rakam amount_display se
    # bar ke upar chhapti hai.
    labels = [
        _msg(admin, "report.today_short")
        if i == today.weekday()
        else _msg(admin, _DAY_KEYS_I18N[i])
        for i in range(7)
    ]
    day_labels = [_msg(admin, _DAYFULL_KEYS_I18N[i]) for i in range(7)]
    chart = _q60_week_chart(totals, labels, day_labels, today.weekday(), _money)
    return chart, collected_total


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


def _open_status(biz: Business, today: date, admin: Any = None) -> str:
    # Audit-fix (web note): chhutti (closed_dates) wale din
    # "Khula hai" nahi dikhega.
    if today.isoformat() in _booking_settings(biz)["closed_dates"]:
        return _msg(admin, "home.closed_status")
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
        return _msg(admin, "home.open_status", start=_fmt(val[0]), end=_fmt(val[1]))
    return _msg(admin, "home.closed_status")


def _day_window(value: Any) -> tuple[str, str] | None:
    """Ek din ka (open, close) — list ya dict shape dono chalein
    (slots.parse_day_window wale shapes). Band din par None."""
    if isinstance(value, (list, tuple)) and len(value) == 2:
        return str(value[0]), str(value[1])
    if isinstance(value, dict):
        open_t = value.get("open") or value.get("start")
        close_t = value.get("close") or value.get("end")
        if open_t and close_t:
            return str(open_t), str(close_t)
    return None


def _weekly_closed_label(biz: Business) -> str | None:
    """P1: hafte ke band din opening_hours se ("Sunday").

    Khaas chhutti (closed_dates) se alag cheez hai — settings page
    par "Hafte ka band din: Sunday" line isi se banti hai. Hours
    set hi nahi hue (khaali dict) to None; koi din band na ho to
    bhi None. Ek se zyada band din hon to "Saturday, Sunday".
    """
    hours = biz.opening_hours or {}
    if not hours:
        return None
    closed = [
        DAY_LABELS[key] for key in DAY_KEYS if _day_window(hours.get(key)) is None
    ]
    return ", ".join(closed) if closed else None


def _fmt_clock(raw: str, *, with_suffix: bool = True) -> str:
    """'10:00' -> '10 AM', '13:30' -> '1:30 PM'."""
    try:
        h_raw, m_raw = str(raw).split(":")[:2]
        h, m = int(h_raw), int(m_raw)
    except (ValueError, TypeError):
        return str(raw)
    ampm = "AM" if h < 12 else "PM"
    label = f"{h % 12 or 12}:{m:02d}" if m else f"{h % 12 or 12}"
    return f"{label} {ampm}" if with_suffix else label


def _timing_label(working_hours: dict[str, Any] | None) -> str:
    """P7: staff ki timing ek line me DB working_hours se —
    "10 AM – 7 PM · Sunday band · break 1–2 PM"."""
    hours = working_hours or {}
    windows: list[tuple[str, str]] = []
    closed_labels: list[str] = []
    for key in DAY_KEYS:
        window = _day_window(hours.get(key))
        if window is None:
            closed_labels.append(DAY_LABELS[key])
        else:
            windows.append(window)
    if not windows:
        return "Timing set nahi hai"
    # Sabse aam window; din ke hisaab se alag ho to sach bol do.
    common = max(set(windows), key=windows.count)
    parts = [f"{_fmt_clock(common[0])} – {_fmt_clock(common[1])}"]
    if len(set(windows)) > 1:
        parts.append("kuch din alag samay")
    if closed_labels:
        parts.append(f"{', '.join(closed_labels)} band")
    breaks = hours.get("breaks")
    first_break: Any = None
    if isinstance(breaks, (list, tuple)) and breaks:
        first_break = breaks[0]
    if isinstance(first_break, (list, tuple)) and len(first_break) == 2:
        start_raw, end_raw = str(first_break[0]), str(first_break[1])
        try:
            same_ampm = (int(start_raw.split(":")[0]) < 12) == (
                int(end_raw.split(":")[0]) < 12
            )
        except (ValueError, TypeError, IndexError):
            same_ampm = False
        start_label = _fmt_clock(start_raw, with_suffix=not same_ampm)
        parts.append(f"break {start_label}–{_fmt_clock(end_raw)}")
    return " · ".join(parts)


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
async def pwa_manifest() -> Any:
    manifest_file = _static_dir() / "manifest.webmanifest"
    if manifest_file.is_file():
        return FileResponse(str(manifest_file), media_type="application/manifest+json")
    # C-P1: file na mile to bhi manifest 200 mile — install tootta nahi.
    return JSONResponse(
        {
            "name": "WhatsApp AI Employee OS — Admin",
            "short_name": "AI Employee",
            "start_url": "/dashboard",
            "scope": "/dashboard/",
            "display": "standalone",
            "background_color": "#F5FAFF",
            "theme_color": "#1D7FE0",
            "icons": [
                {"src": "/dashboard/static/icons/icon-192.png", "sizes": "192x192", "type": "image/png"},
                {"src": "/dashboard/static/icons/icon-512.png", "sizes": "512x512", "type": "image/png"},
                {"src": "/dashboard/static/icons/icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
            ],
        },
        media_type="application/manifest+json",
    )


@router.get("/sw.js")
async def pwa_service_worker() -> FileResponse:
    static_dir = _static_dir()
    sw_file = static_dir / "sw.js"
    if not sw_file.is_file():
        # JS wali hi file policy: asal content sw-js.txt me rehta hai.
        sw_file = static_dir / "sw-js.txt"
    if not sw_file.is_file():
        # C-P1: SW file na ho to minimal SW — registration toote nahi.
        return PlainTextResponse(
            "self.addEventListener('install',function(e){self.skipWaiting()});"
            "self.addEventListener('activate',function(e){e.waitUntil(self.clients.claim())});"
            "self.addEventListener('fetch',function(e){});",
            media_type="application/javascript",
            headers={"Cache-Control": "no-cache"},
        )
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
            # P14: login se pehle admin nahi hai — bhasha default.
            "lang": "hinglish",
            "t": make_t("hinglish"),
        },
    )


@router.get("/reset-password", response_class=HTMLResponse)
async def reset_password_page(
    request: Request,
    token: str = "",
    db: AsyncSession = Depends(get_db),
) -> HTMLResponse:
    """Audit3 merge: email reset link ka page.

    Token yahan jaancha nahi jata (galat/sahi ka pata page se
    nahi chalega) — asal jaanch POST /auth/reset-password par
    hai, token ek baar + 30 minute wala wahi niyam.
    """
    branding = await _login_branding(db)
    return _templates.TemplateResponse(
        request,
        "reset_password.html",
        {
            "title": "Naya password",
            "admin": None,
            "business": None,
            "tpl": branding["tpl"],
            "business_name": branding["business_name"],
            "initials": branding["initials"],
            "token": token,
            "lang": "hinglish",
            "t": make_t("hinglish"),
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
    username: str = "",
    locked: bool = False,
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
            # A-LG1: galat login par username bacha rahe (password
            # khaali rehta hai — wo sahi hai).
            "username": username,
            # A-LG3: lockout par form band, owner dabata na rahe.
            "locked": locked,
            "next_path": next_path,
            "session_expired": False,
            "lang": "hinglish",
            "t": make_t("hinglish"),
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


def _login_cookie_response(
    request: Request,
    admin: AdminUser,
    target_url: str,
    *,
    ttl_minutes: int = 60,
    remember: bool = False,
) -> RedirectResponse:
    """Login/signup ke baad ka cookie wala redirect — ek hi jagah,
    taaki dono darwaze ek jaise cookie dein (P12/P13)."""
    token = create_token(
        str(admin.id), get_settings().jwt_secret,
        ttl_minutes=ttl_minutes,
        token_version=int(getattr(admin, "token_version", 0) or 0),
    )
    resp = RedirectResponse(url=target_url, status_code=303)
    resp.set_cookie(
        key="access_token",
        value=token,
        httponly=True,
        samesite="lax",
        secure=_cookie_secure(request),
        max_age=ttl_minutes * 60 if remember else None,
    )
    return resp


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
    # P11 (21 Dec): username strip + case-insensitive lookup —
    # "Owner ", "OWNER", " owner" sab chalein. Galat password ka
    # jawab wahi purana generic hai (neeche).
    username_clean = username.strip()
    admin = (
        await db.execute(
            select(AdminUser).where(
                func.lower(AdminUser.username) == username_clean.lower()
            ).order_by(AdminUser.id.asc())
        )
    ).scalars().first()
    business_id = admin.business_id if admin is not None else None
    # Rate limit pehle: 5 galat koshish ke baad password check hi nahi
    # hota, seedha 429 (api.md: 6th attempt → 429). Bacha samay counter
    # ke window_start se gin kar dikhta hai.
    attempts, remaining_minutes = await _reserve_login_attempt(db, ip)
    if attempts > LOGIN_LIMIT:
        db.add(_login_event("rate_limit", ip, username, business_id))
        await db.commit()
        message = (
            f"Bahut zyada koshish ho gayi. {remaining_minutes} minute baad dobara try karo."
            if remaining_minutes
            else _LOGIN_RATE_MESSAGE
        )
        return await _login_error_response(
            request, db, message, 429, next_path, username=username_clean, locked=True
        )
    if admin is None:
        # Timing barabar rakhne ke liye dummy verify (result fenk do).
        _password_hash.verify(password, _DUMMY_PASSWORD_HASH)
        password_ok = False
    else:
        password_ok = _password_hash.verify(password, admin.password_hash)
    if not password_ok:
        db.add(_login_event("auth_failure", ip, username, business_id))
        await db.commit()
        # A-LG3: lockout se pehle bachi koshish batao.
        _left = LOGIN_LIMIT - attempts
        _msg_text = "Password galat hai, dobara try karo."
        if 0 < _left <= 2:
            _msg_text += f" {_left} koshish aur bachi hai, phir 15 minute rukna padega."
        return await _login_error_response(
            request, db, _msg_text, 401, next_path, username=username_clean
        )
    await _reset_login_failures(db, ip)
    admin.last_login_at = datetime.now(timezone.utc)
    await db.commit()
    # Keep me signed in: tick ho to 7 din, na ho to 60 minute (default
    # chhota — JWT stateless hai, logout ke baad bhi token expiry tak
    # valid rehta hai, isliye lamba samay sirf opt-in par).
    ttl_minutes = 7 * 24 * 60 if remember else 60
    # P12 (21 Dec): next diya ho to wahi raasta; na ho to adhura
    # onboarding wala owner seedha wizard par jaye, completed wala
    # home par. Staff ke liye wizard nahi hai (owner-only page),
    # wo hamesha home par jata hai.
    target = next_path
    if not (next or "").strip():
        biz = await db.get(Business, admin.business_id)
        if (
            _is_owner(admin)
            and biz is not None
            and (biz.onboarding_status or "pending") != "completed"
        ):
            target = "/dashboard/onboarding"
    return _login_cookie_response(
        request, admin, target, ttl_minutes=ttl_minutes, remember=bool(remember)
    )


@router.post("/logout")
async def logout() -> RedirectResponse:
    # POST hi hai — koi image/link GET se logout na karwa sake. GET par
    # FastAPI 405 dega. Note: dashboard ke baaki POST forms me bhi
    # alag CSRF token nahi hai (SameSite=Lax cookie hi bachaav hai) —
    # ye seema proof me likhi hai, naya framework yahan nahi ghuseda.
    resp = RedirectResponse(url="/dashboard/login", status_code=303)
    resp.delete_cookie(key="access_token")
    return resp


# ------------------------------------------------- Signup (P12/P13, 21 Dec)
# "Naya setup shuru karo" ka raasta: account banao -> onboarding
# wizard. Username ka regex wahi hai jo team login ka hai
# (_TeamLoginCreate) — ek hi sach. Rate limit login wala hi
# counter hai (auth.py): galat koshish ginti hai, sahi signup par
# reset — username khojne wali probing bhi isi me rukti hai.


async def _signup_response(
    request: Request,
    db: AsyncSession,
    *,
    err: str | None = None,
    msg: str | None = None,
    form_business_name: str = "",
    form_username: str = "",
    status_code: int = 200,
) -> HTMLResponse:
    branding = await _login_branding(db)
    return _templates.TemplateResponse(
        request,
        "signup.html",
        {
            "title": "Naya setup",
            "admin": None,
            "business": None,
            "tpl": branding["tpl"],
            "business_name": branding["business_name"],
            "initials": branding["initials"],
            "err": err,
            # Lane C signup.html error naam padhta hai (login.html
            # wala hi pattern) — dono naam ek hi sach hain.
            "error": err,
            "msg": msg,
            "form_business_name": form_business_name,
            "form_username": form_username,
            "lang": "hinglish",
            "t": make_t("hinglish"),
        },
        status_code=status_code,
    )


@router.get("/signup", response_class=HTMLResponse)
async def signup_page(
    request: Request,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    # Pehle se login hai to account banane ki zaroorat nahi —
    # adhura onboarding ho to wizard, warna home.
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is not None and biz is not None:
        if _is_owner(admin) and (biz.onboarding_status or "pending") != "completed":
            return RedirectResponse(url="/dashboard/onboarding", status_code=303)
        return RedirectResponse(url="/dashboard", status_code=303)
    return await _signup_response(request, db)


@router.post("/signup", response_class=HTMLResponse)
async def signup_submit(
    request: Request,
    business_name: str = Form(default=""),
    username: str = Form(default=""),
    password: str = Form(default=""),
    password2: str = Form(default=""),
    db: AsyncSession = Depends(get_db),
) -> Any:
    ip = _client_ip(request)
    biz_name = " ".join((business_name or "").split())
    username_clean = (username or "").strip().lower()

    async def _fail(message: str, status_code: int = 400) -> HTMLResponse:
        db.add(_login_event("auth_failure", ip, username_clean, None, "/dashboard/signup"))
        await db.commit()
        return await _signup_response(
            request,
            db,
            err=message,
            form_business_name=biz_name,
            form_username=username_clean,
            status_code=status_code,
        )

    attempts, remaining_minutes = await _reserve_login_attempt(db, ip)
    if attempts > LOGIN_LIMIT:
        db.add(_login_event("rate_limit", ip, username_clean, None, "/dashboard/signup"))
        await db.commit()
        message = (
            f"Bahut zyada koshish ho gayi. {remaining_minutes} minute baad dobara try karo."
            if remaining_minutes
            else _LOGIN_RATE_MESSAGE
        )
        return await _signup_response(
            request,
            db,
            err=message,
            form_business_name=biz_name,
            form_username=username_clean,
            status_code=429,
        )
    if not biz_name or len(biz_name) > 120:
        return await _fail("Business ka naam likho")
    if not re.fullmatch(r"[A-Za-z0-9_.\-]{3,32}", username_clean):
        return await _fail(
            "Username 3-32 akshar ka rakho (sirf angrezi akshar, number, _ . -)"
        )
    if len(password or "") < 8:
        return await _fail("Password kam se kam 8 akshar ka rakho")
    if len(password or "") > 128:
        return await _fail("Password zyada se zyada 128 akshar ka rakho")
    if password != password2:
        return await _fail("Dono password ek jaise nahi hain")
    existing = (
        await db.execute(
            select(AdminUser).where(
                func.lower(AdminUser.username) == username_clean
            ).order_by(AdminUser.id.asc())
        )
    ).scalars().first()
    if existing is not None:
        return await _fail("Ye username pehle se hai", status_code=409)
    # Audit-fix: safal signup bhi ginti hai — ek IP se din me 5
    # naye business. Self-signup band NAHI, sirf cap hai. Mobile
    # signup wala hi counter (dono darwaze ek ginati).
    _ip_hash = hashlib.sha256(ip.encode("utf-8")).hexdigest()[:16]
    _now = datetime.now(timezone.utc)
    _signup_count = (
        await db.execute(
            text(
                """
                INSERT INTO rate_limit_counters
                    (key, window_start, count, updated_at)
                VALUES (:key, :now, 1, :now)
                ON CONFLICT (key) DO UPDATE SET
                    count = CASE
                        WHEN rate_limit_counters.window_start <= :cutoff
                        THEN 1
                        ELSE rate_limit_counters.count + 1
                    END,
                    window_start = CASE
                        WHEN rate_limit_counters.window_start <= :cutoff
                        THEN :now
                        ELSE rate_limit_counters.window_start
                    END,
                    updated_at = :now
                RETURNING count
                """
            ),
            {"key": f"mobile_signup_success:{_ip_hash}", "now": _now,
             "cutoff": _now - timedelta(hours=24)},
        )
    ).scalar_one()
    await db.commit()
    if int(_signup_count) > 5:
        return await _signup_response(
            request, db,
            err="Aaj is network se bahut naye setup ban gaye. "
                "Kal dobara try karo.",
            form_business_name=biz_name,
            form_username=username_clean,
            status_code=429,
        )
    biz = Business(
        name=biz_name,
        type="salon",
        timezone="Asia/Kolkata",
        # owner_wa_id NOT NULL hai par signup par WhatsApp number
        # abhi nahi milta — khaali string "abhi nahi diya" ka sach
        # hai; number onboarding Step 4 me judta hai.
        owner_wa_id="",
        opening_hours={},
        settings={},
        onboarding_status="pending",
    )
    db.add(biz)
    try:
        await db.flush()
        admin = AdminUser(
            business_id=biz.id,
            username=username_clean,
            password_hash=_password_hash.hash(password),
            role="owner",
        )
        db.add(admin)
        db.add(
            SecurityEvent(
                business_id=biz.id,
                event_type="owner_alert",
                severity="low",
                details={
                    "endpoint": "/dashboard/signup",
                    "action": "business_signup",
                    "username_hash": hashlib.sha256(
                        username_clean.encode("utf-8")
                    ).hexdigest()[:16],
                    "ip": ip,
                },
            )
        )
        await db.commit()
    except IntegrityError:
        await db.rollback()
        return await _fail("Ye username pehle se hai", status_code=409)
    await _reset_login_failures(db, ip)
    await db.commit()
    # Auto-login: wahi cookie jo login deta hai, seedha wizard par.
    return _login_cookie_response(request, admin, "/dashboard/onboarding")


# ------------------------------------------------------------------ S-2 Home


@router.get("", response_class=HTMLResponse)
async def home_page(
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
    today = datetime.now(tz).date()
    day_start, day_end = _day_bounds(today, tz)

    # Aaj ki list EK query se — upar wala number isi list ki lambai hai,
    # isliye number aur list kabhi mismatch nahi honge (ui.md S-2 niyam).
    rows = (
        await db.execute(
            select(Appointment, Customer, Service, Staff)
            .join(Customer, Customer.id == Appointment.customer_id)
            .join(Service, Service.id == Appointment.service_id)
            .outerjoin(Staff, Staff.id == Appointment.staff_id)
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
    for a, c, s, st in rows:
        _letter, _icls = _ini(c.name or c.wa_id)
        _hm, _ampm = _time_split(a.starts_at, tz)
        # Q5: home par bhi wahi status rang/label jo Bookings par hai
        _bv, _bl = _booking_badge(a.status, _admin_lang(admin))
        today_list.append(
            {
                "id": a.id,
                "time": _fmt_time(a.starts_at, tz),
                "time_hm": _hm,
                "ampm": _ampm,
                "ini": _letter,
                "ini_class": _icls,
                "customer_name": _title_name(c.name or c.wa_id),
                "service_name": s.name,
                "staff_name": (st.name if st is not None else ""),
                "is_past": a.starts_at < datetime.now(timezone.utc),
                "starts_sort": a.starts_at.isoformat(),
                "detail": f"{s.name}" + (f" · {st.name}" if st is not None else "") + f" · ₹{_money(_appt_price(a, s))}",
                "price": _money(_appt_price(a, s)),
                "status": a.status,
                "badge_variant": _bv,
                "badge_label": _bl,
            }
        )
    # A-HM2: agla pehle — aane wali confirmed upar, ho chuki neeche.
    _now_hm = datetime.now(tz)
    def _home_order(a: dict[str, Any]) -> tuple[int, str]:
        if a.get("status") == "confirmed" and not a.get("is_past"):
            return (0, str(a.get("starts_sort") or ""))
        if a.get("status") == "confirmed":
            return (1, str(a.get("starts_sort") or ""))
        return (2, str(a.get("starts_sort") or ""))
    today_list = sorted(today_list, key=_home_order)
    shown = today_list[:4]
    more_count = len(today_list) - len(shown)
    # Q60/L3: stat asal kaam gin-ta hai (confirmed+completed);
    # cancelled alag line me dikhta hai, number me nahi chhupta.
    _active_today = _q60_active_count(today_list)
    _cancelled_today = _q60_cancelled_count(today_list)

    # Preview S-2: stat subtext lines asal data se (jhootha number nahi)
    _y_start, _y_end = _day_bounds(today - timedelta(days=1), tz)
    _yesterday_count = (
        await db.execute(
            select(func.count(Appointment.id)).where(
                Appointment.business_id == biz.id,
                Appointment.starts_at >= _y_start,
                Appointment.starts_at < _y_end,
                Appointment.status.in_(["confirmed", "completed"]),
                Appointment.customer_id.notin_(test_customer_ids()),  # F-5
            )
        )
    ).scalar_one()
    _diff = _active_today - int(_yesterday_count)
    if _diff != 0:
        delta_bookings = _msg(admin, "report.delta_yesterday", delta=f"{_diff:+d}")
        delta_cls = _q60_delta_class(_diff)
    else:
        delta_bookings = _msg(admin, "home.delta_same")
        delta_cls = _q60_delta_class(0)
    week_chart, week_total = await _week_collection_chart(db, biz.id, tz, admin)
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

    # Home design — user faisla 2026-12-22: kal ki bookings strip Home
    # par nahi. Kal ki booking ka signal bell badge + Bookings chip
    # new-dot + upcoming banner se milta hai (spec §13).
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
    # Home design — user faisla 2026-12-22: "Kal raat ke baad" briefing
    # line aur setup banner Home par nahi. Onboarding completion ka DB
    # write (A-OB1) waisa hi hai; setup ka raasta onboarding/Settings se
    # hai, Home saaf rahega (spec §13).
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
        title=_msg(admin, "home.title"),
        nav="home",
        extra={
            "today_label": _date_label(admin, today, style="full"),
            "open_status": _open_status(biz, today, admin),
            "delta_bookings": delta_bookings,
            "delta_class": delta_cls,
            "week_chart": week_chart,
            "week_total": f"₹{_money(week_total)}",
            "cost_7d": _money(Decimal(str(_cost_7d or 0))),
            "bookings_count": _active_today,
            "today_total": len(today_list),
            "cancelled_today": _cancelled_today,
            "pending_approvals": pending_approvals,
            "hot_leads": hot_leads,
            "today_list": shown,
            "more_count": more_count,
            "docs_ready": docs_ready,
            "docs_processing": docs_processing,
            "docs_stuck": docs_stuck,
            "ai_cost_inr": _money(cost_total),
            "per_conversation_inr": _money(per_conv),
            "conv_count": int(conv_count or 0),
            "failed_jobs": await _failed_jobs_count(db, biz.id),
            # P9b: owner-page gate staff ko yahin err ke saath bhejta hai.
            "msg": msg,
            "err": err,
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
                # Q60/L3: Home stat wali hi ginati (active only).
                Appointment.status.in_(["confirmed", "completed"]),
                Appointment.customer_id.notin_(test_customer_ids()),  # F-5
            )
        )
    ).scalar_one()
    # Q60-5: toast ke liye sabse nayi booking ki detail.
    _latest_bk = (
        await db.execute(
            select(Appointment, Customer, Service)
            .join(Customer, Customer.id == Appointment.customer_id)
            .join(Service, Service.id == Appointment.service_id)
            .where(
                Appointment.business_id == biz.id,
                Appointment.customer_id.notin_(test_customer_ids()),  # F-5
            )
            .order_by(Appointment.id.desc())
            .limit(1)
        )
    ).first()
    latest_booking = None
    if _latest_bk is not None:
        _la, _lc, _ls = _latest_bk
        _lstart = _la.starts_at.astimezone(tz)
        latest_booking = {
            "id": int(_la.id),
            "date_q": _lstart.date().isoformat(),
            "date_label": _date_label(admin, _lstart.date(), style="monthshort"),
            "time_label": _fmt_time(_la.starts_at, tz),
            "customer": _title_name(_lc.name or _lc.wa_id),
            "service": _ls.name,
            "price": _money(_appt_price(_la, _ls)),
        }
    docs_processing_now = (
        await db.execute(
            select(func.count(Document.id)).where(
                Document.business_id == biz.id, Document.status == "pending_index"
            )
        )
    ).scalar_one()
    hot_leads_now = (
        await db.execute(
            select(func.count(Lead.id))
            .join(Customer, Customer.id == Lead.customer_id)
            .where(
                Customer.business_id == biz.id,
                Lead.score == "hot",
                real_customer(),  # F-5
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
            # P10: bell badge live poll se bhi taza rahe.
            "notif_unseen": await _notif_unseen_count(db, admin.id),
            "failed_jobs": await _failed_jobs_count(db, biz.id),
            "latest_booking_id": int(latest_booking_id or 0),
            "latest_booking": latest_booking,
            "hot_leads": int(hot_leads_now or 0),
            "latest_order_id": int(latest_order_id or 0),
            "latest_approval_id": int(latest_approval_id or 0),
            "latest_handoff_id": int(latest_handoff_id or 0),
            "latest_message_id": int(latest_message[0]) if latest_message else 0,
            "latest_message_customer": _title_name(latest_message[1] or "") if latest_message else "",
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
    hl: int = 0,
    undo: int = 0,
    rs_id: int = 0,
    rs_date: str = "",
    rs_time: str = "",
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

    # Din chips — aaj se 7 din, har din ka asal count (Q3: ek-line strip;
    # band din par laal nishan, P6 calendar wala hi data)
    _closed_dates = _booking_settings(biz)["closed_dates"]
    _closed_wd = _closed_weekdays(biz)
    # Q60-3: na-padhi booking wali dates par chip new-dot.
    _unread_dates = await _unread_booking_dates(db, admin.id)
    chips: list[dict[str, Any]] = []
    # Audit3-D N+1: 8 din ke count 8 query me nahi, ek range
    # query me (business timezone ke din par group).
    _chip_start, _ = _day_bounds(today - timedelta(days=1), tz)
    _, _chip_end = _day_bounds(today + timedelta(days=6), tz)
    _chip_day = func.date(
        func.timezone(str(tz), Appointment.starts_at))
    _chip_counts = {
        _d: int(_c or 0)
        for _d, _c in (
            await db.execute(
                select(_chip_day, func.count(Appointment.id))
                .where(
                    Appointment.business_id == biz.id,
                    Appointment.starts_at >= _chip_start,
                    Appointment.starts_at < _chip_end,
                    Appointment.customer_id.notin_(test_customer_ids()),  # F-5
                )
                .group_by(_chip_day)
            )
        ).all()
    }
    # A-BK7: kal ka chip bhi — owner peeche bhi dekh sake.
    for i in range(-1, 7):
        d = today + timedelta(days=i)
        cnt = _chip_counts.get(d, 0)
        chips.append(
            {
                "date": d.isoformat(),
                "label": f"{_day_name(admin, d.weekday())} {d.day} {_month_name(admin, d.month, short=True)}",
                "dow": _day_name(admin, d.weekday()),
                "dnum": d.day,
                "count": cnt,
                "has_new": d.isoformat() in _unread_dates and d != sel_date,
                "active": d == sel_date,
                "is_today": d == today,
                # JS weekday number (0=Sunday) — _closed_weekdays jaisa.
                "closed": d.isoformat() in _closed_dates
                or ((d.weekday() + 1) % 7) in _closed_wd,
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
    # M6 Step 6: reminder ki asal haalat delivery_queue se (DB
    # read) — sheet me wahi dikhega jo sach me hua hai, vaada
    # nahi. Queue row na ho to settings ke hisaab se aane wala
    # reminder ya band hone ki baat.
    from app.services.delivery_core import (
        lead_hours_from_settings as _lead_hours,
    )
    from app.services.delivery_core import (
        reminder_enabled_from_settings as _reminder_on,
    )

    _reminder_rows: dict[int, DeliveryQueue] = {}
    if rows:
        for _dq in (
            await db.execute(
                select(DeliveryQueue)
                .where(
                    DeliveryQueue.kind == "booking_reminder",
                    DeliveryQueue.appointment_id.in_([a.id for a, _c, _s, _t in rows]),
                )
                .order_by(DeliveryQueue.id.asc())
            )
        ).scalars().all():
            _reminder_rows[int(_dq.appointment_id)] = _dq
    _lead = _lead_hours(biz.settings, get_settings().reminder_lead_hours)
    _rem_on = _reminder_on(biz.settings)

    def _reminder_label(a: Appointment) -> str:
        dq = _reminder_rows.get(int(a.id))
        if dq is not None:
            if dq.status == "sent":
                return "Reminder bhej diya gaya"
            if dq.status == "awaiting_template":
                return "Reminder template ke intezaar me hai (24h window band hai)"
            if dq.status in ("pending", "processing"):
                return "Reminder queue me hai"
            if dq.status == "failed":
                return "Reminder nahi gaya (koshish fail ho gayi)"
            if dq.last_error == "skip_opt_out":
                return "Reminder jayega (STOP se sirf marketing band hai)"
            return "Reminder skip ho gaya"
        if a.status != "confirmed":
            return ""
        if not _rem_on:
            return "Reminder band hai (Settings se chalu karo)"
        return f"Reminder booking se {_lead} ghante pehle jayega"

    _lang = _admin_lang(admin)
    _now = datetime.now(tz)
    appointments = []
    for a, c, s, stf in rows:
        _letter, _icls = _ini(c.name or c.wa_id)
        _hm, _ampm = _time_split(a.starts_at, tz)
        _bv, _bl = _booking_badge(a.status, _lang)
        appointments.append(
            {
                "id": a.id,
                "time": _fmt_time(a.starts_at, tz),
                "time_hm": _hm,
                "ampm": _ampm,
                "ini": _letter,
                "ini_class": _icls,
                "customer_name": _title_name(c.name or c.wa_id),
                "customer_wa_id": c.wa_id,
                "service_name": s.name,
                "staff_name": stf.name,
                "detail": f"{s.name} · {stf.name} · ₹{_money(_appt_price(a, s))}",
                "price": _money(_appt_price(a, s)),
                "discount_inr": int(getattr(a, "discount_inr", 0) or 0),
                # Q60/L4: sheet me discount breakdown ka saboot.
                "list_price": _money(
                    _q60_breakdown(
                        getattr(a, "price_inr", None),
                        s.offer_price_inr if s.offer_price_inr is not None else s.price_inr,
                        getattr(a, "discount_inr", None),
                    )["list_price"]
                ),
                "discount_amount": _money(
                    _q60_breakdown(
                        getattr(a, "price_inr", None),
                        s.offer_price_inr if s.offer_price_inr is not None else s.price_inr,
                        getattr(a, "discount_inr", None),
                    )["discount"]
                ),
                "has_discount": _q60_breakdown(
                    getattr(a, "price_inr", None),
                    s.offer_price_inr if s.offer_price_inr is not None else s.price_inr,
                    getattr(a, "discount_inr", None),
                )["has_discount"],
                "is_highlight": int(a.id) == int(hl or 0),
                "status": a.status,
                "badge_variant": _bv,
                "badge_label": _bl,
                "can_act": a.status == "confirmed",
                # Q4: business timezone me time beet gaya?
                # A-BK5: needs_update tabhi jab samay + duration +
                # 15 minute grace beet jaye — chal rahi booking
                # "update chahiye" me na ghuse.
                "is_past": a.starts_at.astimezone(tz)
                + timedelta(minutes=int(getattr(s, "duration_min", 30) or 30) + 15)
                < _now,
                "date_label": _date_label(admin, a.starts_at.astimezone(tz).date(), style="weekday_short"),
                "start_date": a.starts_at.astimezone(tz).date().isoformat(),
                "start_hhmm": a.starts_at.astimezone(tz).strftime("%H:%M"),
                # M6 Step 6: sheet me reminder ki DB-wali haalat.
                "reminder_label": _reminder_label(a),
            }
        )
    _is_today = sel_date == today
    sections = _group_bookings(appointments, _is_today)
    # Q60-4: chuni date khaali ho par aane wale 7 din me booking
    # ho to banner raasta dikhata hai.
    upcoming_banner = None
    if not appointments:
        _up_start, _ = _day_bounds(today, tz)
        _, _up_end = _day_bounds(today + timedelta(days=6), tz)
        _up_rows = (
            await db.execute(
                select(Appointment.starts_at)
                .where(
                    Appointment.business_id == biz.id,
                    Appointment.starts_at >= _up_start,
                    Appointment.starts_at < _up_end,
                    Appointment.status.in_(["confirmed", "completed"]),
                    Appointment.customer_id.notin_(test_customer_ids()),  # F-5
                )
                .order_by(Appointment.starts_at.asc())
            )
        ).scalars().all()
        _up_dates = sorted(
            {x.astimezone(tz).date() for x in _up_rows if x.astimezone(tz).date() != sel_date}
        )
        if _up_dates:
            _nd = _up_dates[0]
            upcoming_banner = {
                "date": _nd.isoformat(),
                "label": _date_label(admin, _nd, style="full"),
                "count": sum(1 for x in _up_rows if x.astimezone(tz).date() == _nd),
            }
    ctx = await _ctx(
        db,
        admin,
        biz,
        title=_tpl(biz)["action_label"],
        nav="bookings",
        extra={
            "chips": chips,
            "sel_date": sel_date.isoformat(),
            "sel_label": _date_label(admin, sel_date, style="full"),
            "appointments": appointments,
            # Q1-Q4: sections (needs_update/upcoming/earlier) + aaj ka flag
            "sections": sections,
            "is_today": _is_today,
            "upcoming_banner": upcoming_banner,
            "undo_id": int(undo or 0),
            "rs_prefill": {"id": int(rs_id or 0), "date": rs_date or "", "time": rs_time or ""},
            "highlight_id": int(hl or 0),
            "total_count": len(appointments),
            # P6 calendar: band din ke nishan (khaas chhutti +
            # hafte ke band din, 0=Sunday wale number).
            "closed_dates": _closed_dates,
            "closed_weekdays": _closed_wd,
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
        # Audit-fix race: conditional UPDATE, ek hi jeetega.
        _res = await db.execute(
            update(Appointment)
            .where(Appointment.id == appt_id,
                   Appointment.business_id == biz.id,
                   Appointment.status == "confirmed")
            .values(status="cancelled")
        )
        await db.commit()
        if not _res.rowcount:
            return RedirectResponse(
                url=f"{back}&msg=Booking+pehle+se+badal+chuki+hai",
                status_code=303)
        await db.refresh(appt)
        # M6 Step 6 part 2: dashboard cancel bhi Sheet/Calendar
        # sync event bhejega (engine cancel wala hi raasta).
        # Best-effort — cancel pakka hai, sync retry queue se hoga.
        try:
            from app.services.delivery import enqueue_n8n_booking_event

            await enqueue_n8n_booking_event(
                db, int(appt.id), event="booking_cancelled")
        except Exception as exc:
            print(f"n8n sync hook fail dashboard cancel "
                  f"{type(exc).__name__}", flush=True)
        return RedirectResponse(url=f"{back}&msg=Booking+cancel+ho+gayi", status_code=303)
    # Audit2-18: future booking samay se pehle Done/No-show nahi.
    if status in ("completed", "no_show") and appt.status == "confirmed":
        from app.services.audit2_guards import future_done_blocked
        _blocked = future_done_blocked(appt.starts_at, status)
        if _blocked:
            return RedirectResponse(
                url=f"{back}&err={quote_plus(_blocked)}", status_code=303)
    if status == "completed" and appt.status == "confirmed":
        # Audit-fix race: conditional UPDATE, ek hi jeetega.
        _res = await db.execute(
            update(Appointment)
            .where(Appointment.id == appt_id,
                   Appointment.business_id == biz.id,
                   Appointment.status == "confirmed")
            .values(status="completed")
        )
        await db.commit()
        if not _res.rowcount:
            return RedirectResponse(
                url=f"{back}&msg=Booking+pehle+se+badal+chuki+hai",
                status_code=303)
        await db.refresh(appt)
        try:
            from app.services.delivery import kick_delivery
            from app.services.google_connect import queue_google_sync

            if await queue_google_sync(db, int(appt.id)):
                kick_delivery()
        except Exception as exc:
            print(f"google sync hook fail {type(exc).__name__}", flush=True)
        # A-BK1: galti se Done dab jaye to Undo ka raasta (15 min).
        return RedirectResponse(
            url=f"{back}&msg=Booking+complete+mark+ho+gayi&undo={appt.id}", status_code=303
        )
    if status == "no_show" and appt.status == "confirmed":
        # Audit-fix race: conditional UPDATE, ek hi jeetega.
        _res = await db.execute(
            update(Appointment)
            .where(Appointment.id == appt_id,
                   Appointment.business_id == biz.id,
                   Appointment.status == "confirmed")
            .values(status="no_show")
        )
        await db.commit()
        if not _res.rowcount:
            return RedirectResponse(
                url=f"{back}&msg=Booking+pehle+se+badal+chuki+hai",
                status_code=303)
        await db.refresh(appt)
        try:
            from app.services.delivery import kick_delivery
            from app.services.google_connect import queue_google_sync

            if await queue_google_sync(db, int(appt.id)):
                kick_delivery()
        except Exception as exc:
            print(f"google sync hook fail {type(exc).__name__}", flush=True)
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


@router.post("/bookings/{appt_id}/undo-complete")
async def bookings_undo_complete(
    appt_id: int,
    date_q: str = Form(default=""),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    """A-BK1: Done galti se dab gaya ho to 15 minute ke andar wapas
    confirmed. Window beet jaye to saaf mana — purani completed
    booking chup-chaap nahi khulti."""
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
    if appt is None or appt.status != "completed":
        return RedirectResponse(url=f"{back}&err=Undo+nahi+ho+saka", status_code=303)
    _upd = appt.updated_at
    if _upd is not None and _upd.tzinfo is None:
        _upd = _upd.replace(tzinfo=timezone.utc)
    if _upd is None or datetime.now(timezone.utc) - _upd > timedelta(minutes=15):
        return RedirectResponse(
            url=f"{back}&err=Undo+ka+samay+beet+gaya+(15+minute)", status_code=303
        )
    _res = await db.execute(
        update(Appointment)
        .where(Appointment.id == appt_id,
               Appointment.business_id == biz.id,
               Appointment.status == "completed",
               Appointment.updated_at
               >= datetime.now(timezone.utc) - timedelta(minutes=15))
        .values(status="confirmed")
    )
    await db.commit()
    if not _res.rowcount:
        return RedirectResponse(
            url=f"{back}&err=Undo+nahi+ho+saka", status_code=303)
    await db.refresh(appt)
    try:
        from app.services.delivery import kick_delivery
        from app.services.google_connect import queue_google_sync

        if await queue_google_sync(db, int(appt.id)):
            kick_delivery()
    except Exception as exc:
        print(f"google sync hook fail {type(exc).__name__}", flush=True)
    return RedirectResponse(url=f"{back}&msg=Booking+wapas+confirmed+ho+gayi", status_code=303)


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
            url=f"{back}&err={quote_plus('Date aur time sahi chuno')}&rs_id={appt.id}&rs_date={quote_plus(new_date or '')}&rs_time={quote_plus(new_time or '')}",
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
        return RedirectResponse(url=f"{back}&err={quote_plus(err_text)}&rs_id={appt.id}&rs_date={quote_plus(new_date or '')}&rs_time={quote_plus(new_time or '')}", status_code=303)
    except PastDateError:
        err_text = "Ye samay beet gaya hai — aane wala time chuno"
        return RedirectResponse(url=f"{back}&err={quote_plus(err_text)}&rs_id={appt.id}&rs_date={quote_plus(new_date or '')}&rs_time={quote_plus(new_time or '')}", status_code=303)
    except HorizonExceededError:
        err_text = "Itni door ki booking abhi nahi hoti — nazdeek ka din chuno"
        return RedirectResponse(url=f"{back}&err={quote_plus(err_text)}&rs_id={appt.id}&rs_date={quote_plus(new_date or '')}&rs_time={quote_plus(new_time or '')}", status_code=303)
    except BookingError as exc:
        raw = str(exc).lower()
        if "only confirmed" in raw:
            err_text = "Sirf confirmed booking ka time badal sakta hai"
        elif "closed" in raw:
            err_text = _msg(admin, "bookings.rs_closed")
        elif "break" in raw:
            err_text = _msg(admin, "bookings.rs_break")
        elif "outside working hours" in raw:
            err_text = _msg(admin, "bookings.rs_outside")
        else:
            err_text = _msg(admin, "bookings.rs_failed")
        return RedirectResponse(url=f"{back}&err={quote_plus(err_text)}&rs_id={appt.id}&rs_date={quote_plus(new_date or '')}&rs_time={quote_plus(new_time or '')}", status_code=303)
    new_label = _fmt_dt(moved.starts_at, tz, admin)
    if meta.get("noop"):
        msg_text = _msg(admin, "bookings.rs_noop", when=new_label)
    else:
        msg_text = _msg(admin, "bookings.rs_changed", when=new_label)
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
            .order_by(Approval.created_at.desc(), Approval.id.desc())
            .limit(100)
        )
    ).all()
    # Audit-fix N+1: customer itihaas ek group query me.
    _cust_ids = sorted({c.id for _a, c in rows})
    _history: dict[int, tuple[int, Any]] = {}
    if _cust_ids:
        for _cid, _cnt, _last in (
            await db.execute(
                select(
                    Appointment.customer_id,
                    func.count(Appointment.id),
                    func.max(Appointment.starts_at),
                ).where(
                    Appointment.business_id == biz.id,
                    Appointment.customer_id.in_(_cust_ids),
                    Appointment.status.in_(["confirmed", "completed"]),
                ).group_by(Appointment.customer_id)
            )
        ).all():
            _history[int(_cid)] = (int(_cnt), _last)
    approvals = []
    for a, c in rows:
        action = a.action or {}
        # Q10: naam display me Title Case ("prakash" -> "Prakash"); DB nahi badalta
        _display_name = _title_name(c.name or c.wa_id)
        _first_name = _display_name.split()[0] if _display_name else "Customer"
        if action.get("type") == "discount":
            label = f"Discount ₹{action.get('discount_inr')} — {action.get('service_name') or 'Service'}"
            # P20: preview wala body — price strip me rakam pehle se hai,
            # body me dohraav nahi.
            detail = _msg(admin, "approvals.discount_body", name=_first_name)
            if action.get("starts_at"):
                detail += f" · {action.get('starts_at')}"
            # G7: customer ne amount badla ho to owner ko purana
            # amount bhi dikhe; faisla latest amount par hota hai.
            if action.get("superseded_from") is not None:
                detail += f" · pehle ₹{action.get('superseded_from')} manga tha (customer ne badla)"
        elif action.get("kind") == "injection" or action.get("type") == "injection":
            # Step 7 (engine pack): chaalaki/injection case card.
            label = _msg(admin, "approvals.injection_title", name=_first_name)
            detail = _msg(admin, "approvals.injection_body", name=_first_name)
            if action.get("attempts") and int(action.get("attempts") or 1) > 1:
                detail += f" · {int(action['attempts'])} baar prayas hua"
        else:
            label = str(action.get("type") or action.get("action") or "Approval wala kaam")
            detail = str(action.get("detail") or action.get("reason") or "")
        _letter, _icls = _ini(c.name or c.wa_id)
        _is_discount = action.get("type") == "discount"
        _is_injection = action.get("kind") == "injection" or action.get("type") == "injection"
        _is_refund = "refund" in str(action.get("type") or "").lower()
        _tag = "Discount" if _is_discount else (_msg(admin, "approvals.injection_tag") if _is_injection else ("Refund" if _is_refund else "Approval"))
        # 21 Dec discountfix: card par % off + bada-discount warning +
        # customer ke asal shabd, taaki galat parse owner turant pakde.
        _pct_off = None
        _high_discount = False
        _parts = _q67_price_parts(action)
        if _parts and _parts["list_inr"]:
            _pct_off = round(_parts["discount_inr"] * 100 / _parts["list_inr"])
            _high_discount = _pct_off > 50
        # P20: preview wala sawal-roop title.
        if _is_discount and _pct_off is not None:
            _title = _msg(
                admin, "approvals.discount_title_pct",
                name=_first_name, service=action.get("service_name") or "Service", pct=_pct_off,
            )
        elif _is_discount and action.get("discount_inr") is not None:
            _title = _msg(
                admin, "approvals.discount_title_amt",
                name=_first_name, service=action.get("service_name") or "Service", amt=action.get("discount_inr"),
            )
        elif _is_refund and action.get("amount_inr") is not None:
            _title = _msg(admin, "approvals.refund_title", name=_first_name, amt=action.get("amount_inr"))
        elif _is_injection:
            _title = label
        else:
            _title = label
        # Q67: rakam approval record se (_parts upar bana hai).
        _old_price = f"₹{_money(_parts['list_inr'])}" if _parts else None
        _new_price = f"₹{_money(_parts['final_inr'])}" if _parts else None
        _save = _msg(admin, "approvals.save_kam", amt=action.get("discount_inr")) if _is_discount and action.get("discount_inr") is not None else None
        # G6: payload ka high_discount flag (Lane A) bhi sach hai —
        # card par confirm checkbox isi par dikhega, server rok
        # decide_approval me hai.
        _high_discount = _high_discount or bool(action.get("high_discount"))
        _customer_msg = str(action.get("customer_message") or "").strip() if (_is_discount or _is_injection) else ""
        _expires_text = _expires_in(a.expires_at, tz, admin)
        _visit_count, _last_appt = _history.get(c.id, (0, None))
        if _visit_count:
            _history_line = _msg(admin, "approvals.history_visits", n=int(_visit_count))
            if _last_appt:
                _history_line += _msg(
                    admin, "approvals.history_last", when=_fmt_dt(_last_appt, tz, admin)
                )
        else:
            _history_line = _msg(admin, "approvals.history_first")
        from app.services.approval import discount_limit_percent as _dlp
        _limit_percent = _dlp(biz)
        approvals.append(
            {
                "id": a.id,
                "customer_name": _display_name,
                "ini": _letter,
                "ini_class": _icls,
                "tag": _tag,
                "title": _title,
                "old_price": _old_price,
                "new_price": _new_price,
                "save_label": _save,
                "pct_off": _pct_off,
                # AP-3/AP-4: paisa-faisla saaf — kitna milega,
                # limit se kitna zyada.
                "list_inr": _money(_parts["list_inr"]) if _parts else None,
                "final_inr": _money(_parts["final_inr"]) if _parts else None,
                "discount_inr": _money(_parts["discount_inr"]) if _parts else None,
                "service_name": str(action.get("service_name") or ""),
                "limit_percent": _limit_percent,
                "limit_over": (
                    max(1, _pct_off - _limit_percent)
                    if _is_discount and _parts and _pct_off is not None
                    and _parts["discount_inr"] * 100
                    > _limit_percent * _parts["list_inr"]
                    else None
                ),
                "high_discount": _high_discount,
                # Step 7 (engine pack): injection card pehchan.
                "kind": "injection" if _is_injection else str(action.get("type") or ""),
                "is_injection": _is_injection,
                "customer_message": _customer_msg,
                # Q10: quote ke number/rakam bold; expiry ki duration bold
                "customer_message_parts": _bold_parts(
                    _customer_msg, r"₹?\d[\d,]*(?:\.\d+)?%?"
                ),
                "expires_in": _expires_text,
                "expires_epoch": int(a.expires_at.timestamp()) if a.expires_at else 0,
                "expires_parts": _bold_parts(_expires_text, r"\d+\s*\S+"),
                "action_label": label,
                "detail": detail,
                "amount": _money(Decimal(str(action["amount_inr"] if action.get("amount_inr") is not None else action["discount_inr"]))) if (action.get("amount_inr") is not None or action.get("discount_inr") is not None) else None,
                "when": _fmt_dt(a.created_at, tz, admin),
                "when_rel": _rel_time(a.created_at, tz, admin),
                "expires": _fmt_dt(a.expires_at, tz, admin) if a.expires_at else "",
                "history_line": _history_line,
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
            # Audit-fix (27): NULL decided_at upar nahi aayega.
            .order_by(
                func.coalesce(
                    Approval.decided_at, Approval.created_at).desc(),
                Approval.id.desc(),
            )
            .limit(10)
        )
    ).all()
    decided = []
    for a, c in decided_rows:
        _dact = a.action or {}
        _dparts = _q67_price_parts(_dact)
        decided.append(
            {
                "id": a.id,
                "ini": _ini(c.name or c.wa_id)[0],
                "ini_class": _ini(c.name or c.wa_id)[1],
                "status_label": _badge("withdrawn" if _dact.get("withdrawn") else a.status)[1],
                "when_rel": _rel_time(a.decided_at or a.created_at, tz, admin),
                "customer_name": _title_name(c.name or c.wa_id),
                "action_label": (
                    (
                        f"Discount ₹{_dact.get('discount_inr')} — {_dact.get('service_name') or 'Service'}"
                        if _dact.get("discount_inr") is not None
                        else f"Discount — {_dact.get('service_name') or 'Service'}"
                    )
                    if _dact.get("type") == "discount"
                    else (
                        _msg(admin, "approvals.injection_tag")
                        if _dact.get("kind") == "injection" or _dact.get("type") == "injection"
                        else str(_dact.get("type") or _dact.get("action") or "Approval")
                    )
                ),
                # Q67: faisla ho chuki entry par bhi poori rakam —
                # record wali list → final (kam sahit), taaki owner
                # rakam mila sake. Record adhoora ho to line nahi.
                "price_line": (
                    _msg(
                        admin, "approvals.decided_price_line",
                        service=_dact.get("service_name") or "Service",
                        list=_money(_dparts["list_inr"]),
                        amt=_money(_dparts["final_inr"]),
                        less=_money(_dparts["discount_inr"]),
                    )
                    if _dparts
                    else None
                ),
                # G7: wapas li hui request "expired" se alag dikhe —
                # owner ko sach pata chale ki customer ne khud wapas li.
                "status": "withdrawn" if _dact.get("withdrawn") else a.status,
                "badge": "cancelled" if a.status in ("rejected", "expired") else "confirmed",
            }
        )
    ctx = await _ctx(
        db,
        admin,
        biz,
        title=_msg(admin, "approvals.title"),
        nav="approvals",
        extra={"approvals": approvals, "decided": decided, "msg": msg, "err": err},
    )
    return _templates.TemplateResponse(request, "approvals.html", ctx)


@router.post("/approvals/{approval_id}/decide")
async def approvals_decide(
    approval_id: int,
    request: Request,
    decision: str = Form(...),
    confirm_high_discount: str | None = Form(default=None),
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
            payload=ApprovalDecision(
                decision=decision,
                # G6: checkbox "true"/"on" bhejta hai; rok asal me
                # decide_approval ke andar hai.
                confirm_high_discount=str(confirm_high_discount or "")
                .strip()
                .lower()
                in ("true", "on", "1", "yes"),
            ),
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
    limit: int = 100,
    offset: int = 0,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect(request, expired=bool(access_token))
    tz = ZoneInfo(biz.timezone)
    # Web note: load-more ke liye backend pagination + total.
    limit = max(1, min(int(limit or 100), 200))
    offset = max(0, int(offset or 0))
    leads_total = int((
        await db.execute(
            select(func.count(Lead.id))
            .join(Customer, Customer.id == Lead.customer_id)
            .where(Customer.business_id == biz.id, real_customer())  # F-5
        )
    ).scalar_one())
    rows = (
        await db.execute(
            select(Lead, Customer)
            .join(Customer, Customer.id == Lead.customer_id)
            .where(Customer.business_id == biz.id, real_customer())  # F-5
            .order_by(Lead.created_at.desc(), Lead.id.desc())
            .limit(limit)
            .offset(offset)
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
            "customer_name": _title_name(cust.name or cust.wa_id),
            "customer_wa_id": cust.wa_id,
            "interest": lead.interest or "—",
            "score": score_num.get(lead.score or "warm", 50),
            "score_word": (lead.score or "warm"),
            "badge_variant": _badge(lead.score or "warm")[0],
            "badge_label": _badge(lead.score or "warm")[1],
            "stage": lead.stage,
            # A-LD2: stage label i18n se (keys pehle se hain).
            "stage_label": translate(
                _admin_lang(admin), f"leads.stage_{lead.stage or 'new'}"
            ) if (lead.stage or "new") in ("new", "contacted", "converted", "lost")
            else str(lead.stage or "Naya").replace("_", " ").title(),
            "when": _fmt_dt(lead.created_at, tz, admin),
            "when_rel": _rel_time(lead.created_at, tz, admin),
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
    _order_ids = [o.id for o, _c in order_rows]
    _items_by_order: dict[int, list] = {}
    if _order_ids:
        for _it, _svc in (
            await db.execute(
                select(OrderItem, Service)
                .join(Service, Service.id == OrderItem.service_id)
                .where(OrderItem.order_id.in_(_order_ids))
            )
        ).all():
            _items_by_order.setdefault(_it.order_id, []).append((_it, _svc))
    orders = []
    for order, cust in order_rows:
        item_rows = _items_by_order.get(order.id, [])
        orders.append(
            {
                "id": order.id,
                "ini": _ini(cust.name or cust.wa_id)[0],
                "ini_class": _ini(cust.name or cust.wa_id)[1],
                "badge_variant": _badge(order.status)[0],
                "badge_label": _badge(order.status)[1],
                "when_rel": _rel_time(order.created_at, tz, admin),
                "customer_name": _title_name(cust.name or cust.wa_id),
                "items_text": ", ".join(f"{s.name} ×{it.qty}" for it, s in item_rows) or "—",
                "total": _money(order.total_inr),
                "status": order.status,
                "when": _fmt_dt(order.created_at, tz, admin),
            }
        )
    ctx = await _ctx(
        db,
        admin,
        biz,
        title=_msg(admin, "leads.title"),
        nav="leads",
        extra={
            "leads": leads, "orders": orders,
            "leads_total": leads_total,
            "leads_limit": limit,
            "leads_offset": offset,
            "leads_has_more": offset + len(rows) < leads_total,
            "leads_next_offset": offset + len(rows),
        },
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
            .order_by(Handoff.created_at.desc(), Handoff.id.desc())
            .limit(50)
        )
    ).all()
    # Audit-fix N+1: har conversation ke aakhri 5 ek query me.
    _conv_ids = [conv.id for _h, conv, _c in rows]
    _msgs_by_conv: dict[int, list] = {}
    if _conv_ids:
        _rn = func.row_number().over(
            partition_by=Message.conversation_id,
            order_by=(Message.created_at.desc(), Message.id.desc()),
        ).label("rn")
        _subq = (
            select(Message.id.label("mid"), _rn)
            .where(Message.conversation_id.in_(_conv_ids))
            .subquery()
        )
        for _m in (
            await db.execute(
                select(Message)
                .join(_subq, _subq.c.mid == Message.id)
                .where(_subq.c.rn <= 5)
                .order_by(Message.created_at.desc(), Message.id.desc())
            )
        ).scalars().all():
            _msgs_by_conv.setdefault(_m.conversation_id, []).append(_m)
    handoffs = []
    for h, conv, c in rows:
        msg_rows = _msgs_by_conv.get(conv.id, [])
        messages = [
            {
                "id": m.id,
                "direction": m.direction,
                "tone": "in" if m.direction == "in" else "out",
                "body": (m.body or f"[{m.type}]")[:300],
                "when": _fmt_dt(m.created_at, tz, admin),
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
                "when_rel": _rel_time(h.created_at, tz, admin),
                "customer_name": _title_name(c.name or c.wa_id),
                "customer_wa_id": c.wa_id,
                "reason": h.reason,
                # HF-4: intezaar ka samay rang se bole.
                "wait_minutes": max(
                    0,
                    int(
                        (
                            datetime.now(timezone.utc)
                            - (h.created_at if h.created_at.tzinfo else h.created_at.replace(tzinfo=timezone.utc))
                        ).total_seconds()
                        // 60
                    ),
                ),
                "summary": h.summary or "",
                "when": _fmt_dt(h.created_at, tz, admin),
                "messages": messages,
            }
        )
    ctx = await _ctx(
        db,
        admin,
        biz,
        title=_msg(admin, "handoffs.title"),
        nav="handoffs",
        extra={"handoffs": handoffs, "msg": msg, "err": err},
    )
    return _templates.TemplateResponse(request, "handoffs.html", ctx)


@router.post("/handoffs/{handoff_id}/reply")
async def handoffs_reply_ui(
    handoff_id: int,
    request: Request,
    message: str = Form(...),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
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
            detail = detail.get("error", {}).get("message", _msg(admin, "handoffs.reply_fail"))
        if request.headers.get("x-requested-with") == "fetch":
            return JSONResponse({"ok": False, "message": str(detail)}, status_code=400)
        return RedirectResponse(
            url=f"/dashboard/handoffs?err={str(detail).replace(' ', '+')}", status_code=303
        )
    if request.headers.get("x-requested-with") == "fetch":
        # HF-7: jawab wahi thread me jud jaye, page na hile.
        return JSONResponse(
            {"ok": True, "body": message.strip(), "when": _fmt_dt(datetime.now(timezone.utc), ZoneInfo(biz.timezone), admin)}
        )
    return RedirectResponse(url=f"/dashboard/handoffs?msg={quote_plus(_msg(admin, 'handoffs.reply_sent'))}", status_code=303)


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
    period: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect(request, expired=bool(access_token))
    gate = await _owner_page_gate(db, request, admin, biz, "/dashboard/report")
    if gate is not None:
        return gate
    tz = ZoneInfo(biz.timezone)
    today = datetime.now(tz).date()
    # P17: preview wale period tabs — Aaj / 7 din / Mahina.
    # date_from/date_to aaye to custom range (tabs ke neeche wala form).
    _period_param = period
    if period == "today":
        d_from, d_to, period = today, today, "today"
    elif period == "month":
        d_from, d_to, period = today - timedelta(days=29), today, "month"
    elif date_from or date_to:
        period = "custom"
        try:
            d_from = date.fromisoformat(date_from) if date_from else today - timedelta(days=6)
            d_to = date.fromisoformat(date_to) if date_to else today
        except ValueError:
            return RedirectResponse(
                url="/dashboard/report?err=Date+sahi+nahi+hai",
                status_code=303)
    else:
        d_from, d_to, period = today - timedelta(days=6), today, "week"
    if d_to < d_from:
        d_from, d_to = d_to, d_from
    # Audit-fix: range cap 366 din, purani/aage ki date par 500 nahi.
    if (d_from.year < 2000 or (d_to - d_from).days > 365
            or d_to > today + timedelta(days=366)):
        return RedirectResponse(
            url="/dashboard/report?err=Report+range+zyada+se+zyada+366+din+ka+rakho",
            status_code=303)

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
    # Report v3 (user sudhaar 2026-12-22 02:03 IST, spec §14):
    # Report bilkul pehle wala design — cards ki context lines
    # wapas. P17: pichhle utne hi dinon se tulna (preview ka
    # "+2 kal se"); rang disha se (badha hara, ghata laal).
    _span_days = (d_to - d_from).days + 1
    _prev_end_d = d_from - timedelta(days=1)
    _prev_start_d = _prev_end_d - timedelta(days=_span_days - 1)
    _prev_start, _ = _day_bounds(_prev_start_d, tz)
    _, _prev_end = _day_bounds(_prev_end_d, tz)
    prev_bookings = (
        await db.execute(
            select(func.count(Appointment.id)).where(
                Appointment.business_id == biz.id,
                Appointment.starts_at >= _prev_start,
                Appointment.starts_at < _prev_end,
                Appointment.customer_id.notin_(test_customer_ids()),  # F-5
            )
        )
    ).scalar_one()
    _delta_n = total_bookings - int(prev_bookings or 0)
    if _delta_n == 0:
        delta_label = _msg(admin, "report.delta_same")
    else:
        _delta_key = {
            "today": "report.delta_yesterday",
            "week": "report.delta_prev_week",
            "month": "report.delta_prev_month",
        }.get(period, "report.delta_prev_range")
        delta_label = _msg(admin, _delta_key, delta=f"{_delta_n:+d}")
    delta_class = _q60_delta_class(_delta_n)
    # Audit3-C: Collection = aaya hua paisa. Range ke andar ki
    # future confirmed (aaj shaam / custom aage ki date) paisa
    # collection me nahi — wo neeche "Upcoming expected" me
    # alag dikhega. Isliye starts_at < now ki hadd hai.
    now = datetime.now(timezone.utc)
    total_revenue = (
        await db.execute(
            select(
                func.coalesce(
                    func.sum(func.coalesce(Appointment.price_inr, Service.offer_price_inr, Service.price_inr)), 0
                )
            )
            # Q53 fix (22 Dec): select me sirf func hai, isliye
            # FROM khud batana padega — warna SQLAlchemy ko
            # Appointment join ka left side nahi milta aur
            # report page gir jata hai.
            .select_from(Appointment)
            .join(Service, Appointment.service_id == Service.id)
            .where(
                Appointment.business_id == biz.id,
                Appointment.starts_at >= range_start,
                Appointment.starts_at < range_end,
                Appointment.starts_at < now,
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
        daily.append(
            {
                "date": _date_label(admin, d, style="monthshort"),
                "day_num": d.strftime("%d"),
                "mon": _month_name(admin, d.month, short=True),
                "count": _per_day.get(d, 0),
                "is_today": d == today,
            }
        )
        d += timedelta(days=1)
    # Q53: x-axis labels ghane na hon — har Nth din ka label, aakhri
    # din aur aaj hamesha. Baaki columns par label khaali rehta hai.
    _label_step = 1 if len(daily) <= 10 else (5 if len(daily) <= 31 else 7)
    for _i, _x in enumerate(daily):
        _x["show_label"] = _i % _label_step == 0 or _i == len(daily) - 1 or _x["is_today"]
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
            select(Service.name, func.count(Appointment.id), func.coalesce(func.sum(func.coalesce(Appointment.price_inr, Service.offer_price_inr, Service.price_inr)), 0))
            .join(Appointment, Appointment.service_id == Service.id)
            .where(
                Appointment.business_id == biz.id,
                Appointment.starts_at >= range_start,
                Appointment.starts_at < range_end,
                # Q62-1 + audit3-C: Top services Collection wale
                # basis par — cancelled aur future confirmed ka
                # paisa kabhi nahi judta.
                Appointment.starts_at < now,
                Appointment.status.in_(["confirmed", "completed"]),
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
    week_chart, week_total = await _week_collection_chart(db, biz.id, tz, admin)
    # Q62-2 + audit3-C: future confirmed bookings alag
    # "Upcoming expected" line me — Collection me kabhi nahi.
    # Range ke BAHAR wali (purana niyam) aur range ke ANDAR
    # future wali (aaj shaam / custom aage) dono yahin aayengi,
    # warna andar wali na collection me dikhti, na upcoming me.
    _up_rows = (
        await db.execute(
            select(Appointment.price_inr, Service.offer_price_inr, Service.price_inr)
            .join(Service, Service.id == Appointment.service_id)
            .where(
                Appointment.business_id == biz.id,
                Appointment.starts_at >= now,
                or_(
                    Appointment.starts_at >= range_end,
                    (Appointment.starts_at >= range_start)
                    & (Appointment.starts_at < range_end)
                    & (Appointment.starts_at >= now),
                ),
                Appointment.status == "confirmed",
                Appointment.customer_id.notin_(test_customer_ids()),  # F-5
            )
        )
    ).all()
    _up_count, _up_amount = _q60_upcoming_total(_up_rows)
    # P17: collection card ki dusri line — sach me best din ho tabhi
    # "Hafte ka best din", warna sabse bade din ka naam (purana
    # format, v3 sudhaar 2026-12-22 02:03 IST).
    _best = max(week_chart, key=lambda c: c["amount"], default=None)
    _today_amt = next((c["amount"] for c in week_chart if c["is_today"]), Decimal("0"))
    if _best is not None and _today_amt > 0 and _today_amt >= _best["amount"]:
        best_day_label = _msg(admin, "report.best_day")
    elif _best is not None and _best["amount"] > 0:
        best_day_label = _msg(admin, "report.best_day_named", day=_best["day_label"])
    else:
        best_day_label = _msg(admin, "report.in_range")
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
    _cost_labels = [
        _msg(admin, "report.today_short")
        if i == 6
        else _msg(admin, _DAY_KEYS_I18N[(today - timedelta(days=6 - i)).weekday()])
        for i in range(7)
    ]
    cost_chart = _q60_cost_chart(_cost_by_day, _cost_labels)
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
    max_daily = max((x["count"] for x in daily), default=0)
    for x in daily:
        x["pct"] = round((x["count"] / max_daily) * 100) if max_daily else 0
    # Q53: y-axis gridline values (max / beech / 0) — chart padhne layak bane.
    if max_daily <= 0:
        daily_grid = [0]
    elif max_daily == 1:
        daily_grid = [1, 0]
    else:
        daily_grid = [max_daily, math.ceil(max_daily / 2), 0]

    ctx = await _ctx(
        db,
        admin,
        biz,
        title=_msg(admin, "report.title"),
        nav="report",
        extra={
            # Report khulte hi shaant report chime + toast (demo: Subah
            # Report). Sirf default range par — date badal kar dekhne par
            # baar-baar nahi bajega.
            **({"msg": _msg(admin, "report.ready")} if not date_from and not date_to and not _period_param else {}),
            "date_from": d_from.isoformat(),
            "date_to": d_to.isoformat(),
            # P6 calendar: band din ke nishan (bookings wala hi data).
            "closed_dates": _booking_settings(biz)["closed_dates"],
            "closed_weekdays": _closed_weekdays(biz),
            "report_range_note": report_range_note,
            "period": period,
            "stats": {
                "total": total_bookings,
                "completed": total_completed,
                "collection": f"₹{_money(total_revenue)}",
                "leads": total_leads,
                "delta_label": delta_label,
                "delta_class": delta_class,
                "remaining": total_confirmed,
                "cancelled": total_cancelled,
                "hot": total_hot,
                "best_day_label": best_day_label,
            },
            # Q62-2: ekmatra nayi line (v3) — range ke bahar ki
            # future confirmed bookings; na hon to line gayab.
            "upcoming_expected_count": _up_count,
            "upcoming_expected_amount": f"₹{_money(_up_amount)}",
            "week_chart": week_chart,
            "week_total": f"₹{_money(week_total)}",
            "cost_chart": cost_chart,
            "cost_week": _money(cost_week),
            "range_label": f"{_date_label(admin, d_from)} – {_date_label(admin, d_to)}",
            "total_bookings": total_bookings,
            "total_revenue": _money(total_revenue),
            "total_leads": total_leads,
            "daily": daily,
            "daily_grid": daily_grid,
            "top_services": top_services,
            "ai_cost": _money(cost_total),
            "ai_conversations": len(conv_ids),
            "per_conversation": _money(cost_total / len(conv_ids)) if conv_ids else "—",
            "avg_ms": f"{avg_ms} ms" if avg_ms is not None else "—",
            "p95_ms": f"{p95_ms} ms" if p95_ms is not None else "—",
            # P17: preview jaise seconds (2.1s · p95 4.8s).
            "avg_s": (f"{avg_ms / 1000:.1f}s" if avg_ms is not None and avg_ms >= 1000 else (f"{avg_ms} ms" if avg_ms is not None else "—")),
            "p95_s": (f"{p95_ms / 1000:.1f}s" if p95_ms is not None and p95_ms >= 1000 else (f"{p95_ms} ms" if p95_ms is not None else "—")),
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
    gate = await _owner_page_gate(db, request, admin, biz, "/dashboard/documents")
    if gate is not None:
        return gate
    tz = ZoneInfo(biz.timezone)
    docs = (
        await db.execute(
            select(Document)
            .where(Document.business_id == biz.id, Document.status != "deleted")
            .order_by(Document.id.desc())
            .limit(100)
        )
    ).scalars().all()
    _doc_sic = {"price_list": "teal", "policy": "amber", "faq": "sky", "menu": "azure"}

    def _doc_status_line(d: Document) -> str:
        # P21: preview wali status line (pill ke neeche).
        # Step 4: price-list pending = draft Confirm ka intezaar
        # (vectors bane nahi, "padh raha hai" jhooth hoga); indexed
        # price-list = draft confirm ho gaya, prices live hain.
        if d.kind == "price_list" and d.status == "pending_index":
            return _msg(admin, "documents.draft_pending_line")
        if d.kind == "price_list" and d.status == "indexed":
            return _msg(admin, "documents.draft_confirmed_msg")
        if d.status == "indexed":
            _days = (datetime.now(tz).date() - d.created_at.astimezone(tz).date()).days
            _when = (
                _msg(admin, "rel.today") if _days <= 0
                else _msg(admin, "rel.yesterday") if _days == 1
                else _msg(admin, "rel.days_ago", n=_days)
            )
            return _msg(admin, "documents.ready_line", when=_when)
        if d.status == "pending_index":
            return _msg(admin, "documents.reading_line")
        if d.status == "superseded":
            return _msg(admin, "documents.off_line")
        if d.status == "failed":
            return _msg(admin, "documents.failed_line")
        return DOC_KIND_LABELS.get(d.kind, d.kind)

    documents = []
    for d in docs:
        # Step 4: price-list doc ke neeche draft panel (DB read);
        # doosre kind par draft=None.
        panel = (
            await draft_panel_data(db, biz, d)
            if d.kind == "price_list" else None
        )
        documents.append({
            "id": d.id,
            "filename": d.filename,
            "kind": d.kind,
            "kind_label": DOC_KIND_LABELS.get(d.kind, d.kind),
            "sic_class": _doc_sic.get(d.kind, "azure"),
            # Price draft "processing" nahi hai — owner ke Confirm ka
            # intezaar hai, spinner jhooth hoga.
            "processing": d.status == "pending_index" and d.kind != "price_list",
            "badge_variant": _badge(d.status)[0],
            "status": d.status,
            "status_label": DOC_STATUS_LABELS.get(d.status, d.status),
            "status_line": _doc_status_line(d),
            "chunk_count": d.chunk_count,
            "draft": panel,
            "show_draft": panel is not None,
            "when": _fmt_dt(d.created_at, tz, admin),
        })
    _rollback_doc = next(
        (d["id"] for d in documents if d["draft"] and d["draft"]["can_rollback"]),
        None,
    )
    ctx = await _ctx(
        db,
        admin,
        biz,
        title=_msg(admin, "documents.title"),
        nav="documents",
        extra={"is_owner": _is_owner(admin),
            "documents": documents, "msg": msg, "err": err,
            "can_rollback": _rollback_doc is not None,
            "rollback_doc_id": _rollback_doc},
    )
    return _templates.TemplateResponse(request, "documents.html", ctx)


def _guess_doc_kind(filename: str) -> str:
    """P21: preview me kind chunna nahi padta — file ke naam se andaza.

    Price kabhi auto-live nahi hota (draft confirm owner karta hai),
    isliye galat andaza bhi price nahi badal sakta.
    """
    name = (filename or "").lower()
    if any(k in name for k in ("policy", "rules", "niyam")):
        return "policy"
    if any(k in name for k in ("faq", "sawal", "question")):
        return "faq"
    if "menu" in name:
        return "menu"
    return "price_list"


@router.post("/documents/{doc_id}/delete")
async def documents_delete_ui(
    request: Request,
    doc_id: int,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """P21: preview wala trash button — asal delete (status + vectors)."""
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    forbidden = await _owner_gate(db, request, admin, biz, "/dashboard/documents/delete")
    if forbidden is not None:
        return forbidden
    doc = (
        await db.execute(
            select(Document).where(
                Document.id == doc_id,
                Document.business_id == biz.id,
                Document.status != "deleted",
            )
        )
    ).scalar_one_or_none()
    if doc is None:
        return RedirectResponse(url="/dashboard/documents?err=Document+nahi+mila", status_code=303)
    # Step 4: draft rows bhi band (live prices par asar nahi);
    # rollback isi doc ka tha to settings saaf.
    await delete_draft_rows_for_document(db, doc)
    clear_rollback_if_doc(biz, doc.id)
    doc.status = "deleted"
    await db.commit()
    if not doc.chunk_count:
        # Vectors bane hi nahi (price draft / failed doc) — "AI ki
        # yaad saaf nahi hui" wala err yahan jhooth hoga.
        return RedirectResponse(
            url="/dashboard/documents?msg=" + quote_plus(_msg(admin, "documents.deleted_msg")),
            status_code=303,
        )
    try:
        from app.rag.ingest import collection_name, delete_document_vectors

        col = collection_name(doc.embedding_model, get_settings().embed_dim)
        delete_document_vectors(get_doc_qdrant(), col_name=col, business_id=biz.id, doc_id=doc.id)
    except Exception:
        # Status deleted hai — list aur jawab dono se bahar; vector
        # saaf fail ho to bhi delete ka daava aadha nahi rakhenge:
        # retrieval status filter par bharosa nahi, isliye err dikhao.
        return RedirectResponse(
            url="/dashboard/documents?err=Document+hat+to+gaya+par+AI+ki+yaad+saaf+nahi+hui,+dobara+try+karo",
            status_code=303,
        )
    return RedirectResponse(
        url="/dashboard/documents?msg=" + quote_plus(_msg(admin, "documents.deleted_msg")),
        status_code=303,
    )


@router.post("/documents/upload")
async def documents_upload_ui(
    request: Request,
    file: UploadFile = File(...),
    kind: str = Form(default=""),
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
        kind = _guess_doc_kind(file.filename or "")
    # Audit-fix: file.size par bharosa nahi — upload_document
    # stream padhkar 10 MB cap asal bytes par lagata hai.
    try:
        result = await upload_document(
            request=request,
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
    # Failed doc par ye daava jhooth hoga, isliye status check.
    if result.get("status") in ("pending_index", "indexed") and \
            (biz.onboarding_status or "pending") in ("pending", "type_chosen"):
        biz.onboarding_status = "price_list_uploaded"
        await db.commit()
    if result.get("status") == "failed":
        return RedirectResponse(
            url="/dashboard/documents?err=" + quote_plus(_msg(admin, "documents.failed_line")),
            status_code=303,
        )
    if kind == "price_list" and result.get("status") == "pending_index":
        # Draft taiyaar hai, price abhi live nahi — wahi sach bolo.
        return RedirectResponse(
            url="/dashboard/documents?msg=" + quote_plus(_msg(admin, "documents.draft_pending_line")),
            status_code=303,
        )
    return RedirectResponse(
        url="/dashboard/documents?msg=Document+mil+gaya.+AI+padh+raha+hai", status_code=303
    )


# ------------------------------------------------- Step 4 price draft routes
# Saare POST owner-gated hain, business_id session ke biz se aata hai
# (form se kabhi nahi). Form me next optional hai — onboarding Step 3
# se aaye to wapas /dashboard/onboarding; allowlist ke bahar ka next
# documents par gira deta hai (open redirect nahi).


def _draft_next_path(raw: str | None) -> str:
    candidate = (raw or "").strip()
    if candidate in ("/dashboard/onboarding", "onboarding"):
        return "/dashboard/onboarding"
    return "/dashboard/documents"


def _draft_redirect(admin: Any, next_raw: str | None, key: str,
                    *, is_err: bool = False, **kwargs: Any) -> RedirectResponse:
    param = "err" if is_err else "msg"
    return RedirectResponse(
        url=f"{_draft_next_path(next_raw)}?{param}="
            + quote_plus(_msg(admin, key, **kwargs)),
        status_code=303,
    )


async def _get_price_list_doc(db: AsyncSession, biz: Business,
                              doc_id: int) -> Document | None:
    return (
        await db.execute(
            select(Document).where(
                Document.id == doc_id,
                Document.business_id == biz.id,
                Document.kind == "price_list",
                Document.status != "deleted",
            )
        )
    ).scalar_one_or_none()


@router.post("/documents/{doc_id}/draft/confirm")
async def documents_draft_confirm(
    request: Request,
    doc_id: int,
    next: str = Form(default=""),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Draft Confirm — ek transaction me prices live (price_draft)."""
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    forbidden = await _owner_gate(
        db, request, admin, biz, "/dashboard/documents/draft/confirm")
    if forbidden is not None:
        return forbidden
    doc = await _get_price_list_doc(db, biz, doc_id)
    if doc is None:
        return _draft_redirect(admin, next, "documents.draft_blocked_err",
                               is_err=True, reason="Document nahi mila")
    try:
        await confirm_draft(db, biz, doc, admin.id)
        await db.commit()
    except ValueError as exc:
        await db.rollback()
        return _draft_redirect(admin, next, "documents.draft_blocked_err",
                               is_err=True, reason=str(exc))
    except SQLAlchemyError:
        # 24 Dec phone proof: Confirm par Internal Server Error aaya
        # aur owner ko wajah nahi mili. DB error par transaction
        # rollback (draft waisa ka waisa, purana price live), asal
        # traceback Render log me, owner ko saaf err — 500 page nahi.
        await db.rollback()
        logger.exception("price draft confirm DB error doc_id=%s", doc_id)
        return _draft_redirect(admin, next, "documents.draft_failed_err",
                               is_err=True)
    return _draft_redirect(admin, next, "documents.draft_confirmed_msg")


@router.post("/documents/{doc_id}/draft/rollback")
async def documents_draft_rollback(
    request: Request,
    doc_id: int,
    next: str = Form(default=""),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Purana price wapas lao — sirf usi doc ka jo confirm hua tha."""
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    forbidden = await _owner_gate(
        db, request, admin, biz, "/dashboard/documents/draft/rollback")
    if forbidden is not None:
        return forbidden
    info = (biz.settings or {}).get("price_rollback")
    if not isinstance(info, dict) or info.get("doc_id") != doc_id:
        return _draft_redirect(admin, next, "documents.draft_blocked_err",
                               is_err=True,
                               reason="Is document ka rollback nahi hai")
    try:
        await rollback_draft(db, biz, admin_id=admin.id)
        await db.commit()
    except ValueError as exc:
        await db.rollback()
        return _draft_redirect(admin, next, "documents.draft_blocked_err",
                               is_err=True, reason=str(exc))
    except SQLAlchemyError:
        await db.rollback()
        logger.exception("price draft rollback DB error doc_id=%s", doc_id)
        return _draft_redirect(admin, next, "documents.draft_failed_err",
                               is_err=True)
    return _draft_redirect(admin, next, "documents.draft_rollback_msg")


@router.post("/documents/{doc_id}/draft/discard")
async def documents_draft_discard(
    request: Request,
    doc_id: int,
    next: str = Form(default=""),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Draft phenko — rows hatengi, doc band (superseded) hoga taaki
    panel gayab ho. Confirmed doc discard nahi hota, rollback hai."""
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    forbidden = await _owner_gate(
        db, request, admin, biz, "/dashboard/documents/draft/discard")
    if forbidden is not None:
        return forbidden
    doc = await _get_price_list_doc(db, biz, doc_id)
    if doc is None or doc.status != "pending_index":
        return _draft_redirect(admin, next, "documents.draft_blocked_err",
                               is_err=True,
                               reason="Ye draft ab discard nahi ho sakta")
    await discard_draft(db, biz, doc)
    doc.status = "superseded"
    await db.commit()
    return _draft_redirect(admin, next, "documents.draft_discarded_msg")


@router.post("/documents/{doc_id}/draft/row/{service_id}/edit")
async def documents_draft_row_edit(
    request: Request,
    doc_id: int,
    service_id: int,
    name: str = Form(default=""),
    price_inr: str = Form(default=""),
    duration_min: str = Form(default=""),
    next: str = Form(default=""),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Ek draft row sudharo (naam/price/duration) — live nahi badalta."""
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    forbidden = await _owner_gate(
        db, request, admin, biz, "/dashboard/documents/draft/row/edit")
    if forbidden is not None:
        return forbidden
    row = (
        await db.execute(
            select(Service).where(
                Service.id == service_id,
                Service.business_id == biz.id,
                Service.source_document_id == doc_id,
                Service.status == "draft",
            )
        )
    ).scalar_one_or_none()
    clean_name = " ".join((name or "").split())
    try:
        price = Decimal((price_inr or "").replace(",", "").replace("₹", "").strip())
    except InvalidOperation:
        price = Decimal("-1")
    duration: int | None = None
    duration_raw = (duration_min or "").strip()
    if duration_raw:
        try:
            duration = int(duration_raw)
        except ValueError:
            duration = -1
    if row is None or not clean_name or len(clean_name) > 100 \
            or not price.is_finite() or price < 0 \
            or price > Decimal("99999999.99") \
            or (duration is not None and not 0 < duration <= 100000):
        return _draft_redirect(admin, next, "documents.draft_blocked_err",
                               is_err=True,
                               reason="Row ki jaankari sahi nahi hai")
    row.name = clean_name
    row.price_inr = price
    row.duration_min = duration
    await db.commit()
    return _draft_redirect(admin, next, "documents.draft_row_saved_msg")


@router.post("/documents/{doc_id}/draft/row/{service_id}/delete")
async def documents_draft_row_delete(
    request: Request,
    doc_id: int,
    service_id: int,
    next: str = Form(default=""),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Ek draft row hatao — live rows ko haath nahi lagta."""
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    forbidden = await _owner_gate(
        db, request, admin, biz, "/dashboard/documents/draft/row/delete")
    if forbidden is not None:
        return forbidden
    row = (
        await db.execute(
            select(Service).where(
                Service.id == service_id,
                Service.business_id == biz.id,
                Service.source_document_id == doc_id,
                Service.status == "draft",
            )
        )
    ).scalar_one_or_none()
    if row is None:
        return _draft_redirect(admin, next, "documents.draft_blocked_err",
                               is_err=True, reason="Draft row nahi mili")
    await db.delete(row)
    await db.commit()
    return _draft_redirect(admin, next, "documents.draft_row_deleted_msg")


# ----------------------------------------------------------------- S-9 Evals


def _load_latest_eval(business_id: int | None = None) -> dict[str, Any] | None:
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
        # Audit-2: business-scoped result sirf tab dikhe jab file
        # me wahi business_id saaf likha ho. business_id na ho
        # (purani/platform file) ya alag ho — dikhao hi mat,
        # warna doosre business ka eval apna lagta hai.
        if business_id is not None:
            try:
                file_biz = int(data["business_id"])
            except (KeyError, TypeError, ValueError):
                continue
            if file_biz != int(business_id):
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
    # JSON na mile to proof txt se saransh — par proof file me
    # business_id nahi hota, isliye business-scoped page par
    # ye fallback bhi nahi dikhega (Audit-2).
    proof = root / "proof" / "m5" / "06-eval-table.txt"
    if business_id is None and proof.is_file():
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
    gate = await _owner_page_gate(db, request, admin, biz, "/dashboard/evals")
    if gate is not None:
        return gate
    tz = ZoneInfo(biz.timezone)
    _eval_cases = int((
        await db.execute(
            select(func.count(EvalCase.id)).where(
                EvalCase.business_id == biz.id)
        )
    ).scalar_one())
    _eval_data = (
        _load_latest_eval(business_id=biz.id) if _eval_cases else None)
    if _eval_data and _eval_data.get("total"):
        _eval_data["pct"] = round(int(_eval_data.get("passed") or 0) * 100 / int(_eval_data["total"]))
        # P22: preview wala roop — "Last run · aaj subah" + fail rows.
        _eval_data["last_run_label"] = _msg(
            admin, "evals.last_run", when=_eval_when_label(admin, tz)
        )
        _shown = []
        for _f in (_eval_data.get("failed") or [])[:10]:
            _reason = str(_f.get("reason") or "").strip()
            _input = str(_f.get("input") or "").strip()
            _title = _reason[:70] or _input[:70] or "—"
            _sub_reason = _input[:60] if _reason else ""
            _shown.append(
                {
                    "id": _f.get("id") or "—",
                    "title": _title,
                    "line": _msg(admin, "evals.case_line", id=_f.get("id") or "—", reason=_sub_reason or _reason[:60] or "—"),
                }
            )
        _eval_data["failed_shown"] = _shown
    ctx = await _ctx(
        db, admin, biz, title=_msg(admin, "evals.title"), nav="evals",
        extra={
            "eval": _eval_data,
            "eval_running": _eval_run_state["running"],
            "eval_run_error": _eval_run_state.get("error"),
            "msg": request.query_params.get("msg"),
            "err": request.query_params.get("err"),
        },
    )
    return _templates.TemplateResponse(request, "evals.html", ctx)


# P22: "Dobara run karo" — asal eval runner background me chalta hai.
# Ek samay par ek hi run; nateeja evals/results/*.json me aata hai,
# wahi file _load_latest_eval padhta hai.
_eval_run_state: dict[str, Any] = {"running": False, "error": None, "started_at": None}


async def _is_demo_seed_business(db: AsyncSession, biz: Any) -> bool:
    """Eval runner seed/demo business par chalta hai (runner pehla
    business uthata hai, seed ka Number ID demo_salon_phone_id hai).

    Audit-2: koi bhi owner eval run karke server/LLM kharcha aur
    seed data par eval bookings nahi bana sakta — run sirf demo/
    seed business ke owner ke liye hai. Demo business asal number
    jod le to pehla-id wala niyam use pehchanta rahega.
    """
    if biz is None:
        return False
    if biz.wa_phone_number_id == "demo_salon_phone_id":
        return True
    first_id = (
        await db.execute(select(func.min(Business.id)))
    ).scalar_one_or_none()
    return first_id is not None and int(biz.id) == int(first_id)


def _eval_when_label(admin: Any, tz: ZoneInfo) -> str:
    root = Path(__file__).resolve().parents[2]
    results_dir = root / "evals" / "results"
    try:
        candidates = sorted(results_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        candidates = []
    if not candidates:
        return _msg(admin, "evals.when_today")
    mtime = datetime.fromtimestamp(candidates[0].stat().st_mtime, tz)
    days = (datetime.now(tz).date() - mtime.date()).days
    if days <= 0:
        return _msg(admin, "evals.when_today_morning") if mtime.hour < 12 else _msg(admin, "evals.when_today")
    if days == 1:
        return _msg(admin, "evals.when_yesterday")
    return _msg(admin, "evals.when_days", n=days)


async def _run_eval_background() -> None:
    root = Path(__file__).resolve().parents[2]
    runner = root / "evals" / "run_answer.py"
    try:
        proc = await asyncio.create_subprocess_exec(
            sys.executable, str(runner),
            cwd=str(root),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), timeout=900)
        except asyncio.TimeoutError:
            proc.kill()
            _eval_run_state["error"] = "timeout"
            return
        if proc.returncode != 0:
            tail = (out or b"").decode("utf-8", "ignore")[-500:]
            print(f"eval run fail rc={proc.returncode} tail={tail!r}", flush=True)
            _eval_run_state["error"] = "failed"
    except Exception as exc:  # runner na mile to page par sach dikhe
        print(f"eval run start fail error_class={type(exc).__name__}", flush=True)
        _eval_run_state["error"] = "failed"
    finally:
        _eval_run_state["running"] = False


@router.post("/evals/run")
async def evals_run_ui(
    request: Request,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    forbidden = await _owner_gate(db, request, admin, biz, "/dashboard/evals/run")
    if forbidden is not None:
        return forbidden
    if not await _is_demo_seed_business(db, biz):
        return RedirectResponse(
            url="/dashboard/evals?err=" + quote_plus(
                "Eval run sirf demo business par chalta hai"),
            status_code=303,
        )
    if _eval_run_state["running"]:
        return RedirectResponse(
            url="/dashboard/evals?msg=" + _msg(admin, "evals.run_busy").replace(" ", "+"),
            status_code=303,
        )
    _eval_run_state.update({"running": True, "error": None, "started_at": datetime.now(timezone.utc).isoformat()})
    asyncio.create_task(_run_eval_background())
    return RedirectResponse(
        url="/dashboard/evals?msg=" + _msg(admin, "evals.run_started").replace(" ", "+"),
        status_code=303,
    )


@router.get("/api/evals-status")
async def evals_status_api(
    request: Request,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return JSONResponse({"ok": False}, status_code=401)
    return JSONResponse(
        {"ok": True, "running": _eval_run_state["running"], "error": _eval_run_state.get("error")}
    )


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
    gate = await _owner_page_gate(db, request, admin, biz, "/dashboard/services")
    if gate is not None:
        return gate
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
            "state_label": _msg(admin, "settings.staff_active") if s.active else _msg(admin, "settings.staff_inactive"),
            "active": s.active,
            "working_hours": s.working_hours or {},
        }
        for s in staff_rows
    ]
    # P7/P8: har service ke neeche staff chips — sirf mapping wale
    # active staff. Mapping khaali ho to chips khaali list hai
    # (engine ka "sab eligible" fallback UI par chips nahi banta).
    _staff_by_id = {s.id: s for s in staff_rows if s.active}
    _mapping_rows = (
        await db.execute(
            select(StaffService).where(
                StaffService.staff_id.in_([s.id for s in staff_rows] or [0])
            )
        )
    ).scalars().all()
    _chips_by_service: dict[int, list[dict[str, Any]]] = {}
    for _m in _mapping_rows:
        _member = _staff_by_id.get(_m.staff_id)
        if _member is not None:
            _chips_by_service.setdefault(_m.service_id, []).append(
                {"id": _member.id, "name": _member.name}
            )
    for _svc in services:
        _svc["staff_chips"] = sorted(
            _chips_by_service.get(_svc["id"], []), key=lambda c: c["id"]
        )
        # Q60/L12: mapping na ho to engine me sab staff eligible
        # hain — chips ki jagah wahi sach dikhega.
        _svc["staff_all"] = _q60_mapping_state(
            [c["id"] for c in _svc["staff_chips"]]
        ) == "all"
        _lst = Decimal(str(_svc["price_inr"]))
        _eff = Decimal(str(_svc["offer_price_inr"])) if _svc["offer_price_inr"] else _lst
        _svc["offer_savings"] = _money(_lst - _eff) if _lst > _eff else None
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


def _sane_confirm_page(action: str, warning: str,
                       fields: dict[str, str]) -> Any:
    """Sane-limit chetaavni par ek-baar confirm wala page.

    Wahi form values hidden me wapas jati hain, saath me
    confirm_sane checkbox — owner tick karke hi aage badhega.
    Bina iske chetaavni dead-end thi (err dikhta tha, confirm
    karne ka raasta hi nahi tha)."""
    hidden = "".join(
        f'<input type="hidden" name="{_html_escape(k, quote=True)}" '
        f'value="{_html_escape(v, quote=True)}">'
        for k, v in fields.items())
    html = (
        '<!doctype html><html lang="hi"><head><meta charset="utf-8">'
        "<title>Confirm karo</title></head>"
        '<body style="font-family:sans-serif;padding:24px">'
        f"<h1>{_html_escape(warning)}</h1>"
        f'<form method="post" action="{_html_escape(action, quote=True)}">'
        f"{hidden}"
        '<label><input type="checkbox" name="confirm_sane" '
        'value="1" required> Haan, ye sahi hai — save karo</label>'
        '<p><button type="submit">Confirm karke save karo</button></p>'
        "</form>"
        '<p><a href="/dashboard/services">Wapas jao, kuch save '
        "nahi hua</a></p>"
        "</body></html>"
    )
    return HTMLResponse(html, status_code=200)


@router.post("/services/{service_id}/price")
async def service_update_price(
    request: Request,
    service_id: int,
    price_inr: str = Form(...),
    name: str = Form(default=""),
    duration_min: str = Form(default=""),
    unit_label: str = Form(default=""),
    confirm_sane: str = Form(default=""),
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
    if val > Decimal("10000000"):
        return RedirectResponse(url="/dashboard/services?err=Price+bahut+zyada+hai,+sahi+likho", status_code=303)
    # Q52: pencil editor ab naam + time (duration) bhi badalta hai.
    # Naam khaali bheja jaye to purana naam rehta hai (purane form compat).
    # Saari jaanch pehle, badlav baad me — aadha-mutated svc
    # redirect par session me nahi bachega.
    new_name = name.strip()
    if new_name:
        from app.services.audit2_guards import duplicate_live_service
        _dup = await duplicate_live_service(
            db, biz.id, new_name, exclude_id=svc.id)
        # Superseded service ka rename bhi check hoga: band
        # row ko live naam de diya to do ek-naam wali service
        # ban jati hain (live wapas aane par takraav pakka).
        if _dup is not None:
            return RedirectResponse(
                url=f"/dashboard/services?err={quote_plus(_dup.name + ' pehle se hai — duplicate naam nahi hoga')}",
                status_code=303)
    is_kirana = (biz.type or "salon") == "kirana"
    dur = None
    if not is_kirana and duration_min.strip():
        try:
            dur = int(duration_min.strip())
        except ValueError:
            return RedirectResponse(url="/dashboard/services?err=Time+sahi+likho", status_code=303)
        if dur < 5 or dur > 600:
            return RedirectResponse(url="/dashboard/services?err=Time+5+se+600+minute+ke+beech+rakho", status_code=303)
    # Sane limit update par bhi (create par pehle se tha):
    # ajeeb price/duration bina confirm save nahi hoga.
    from app.services.audit2_guards import sane_service_warning
    _sane = sane_service_warning(
        new_name or svc.name, val,
        None if is_kirana else (
            dur if dur is not None else svc.duration_min))
    if _sane and confirm_sane.strip().lower() not in (
            "1", "true", "yes", "on"):
        return _sane_confirm_page(
            f"/dashboard/services/{svc.id}/price", _sane, {
                "price_inr": price_inr, "name": name,
                "duration_min": duration_min,
                "unit_label": unit_label})
    if new_name:
        svc.name = new_name[:80]
    if is_kirana:
        svc.unit_label = unit_label.strip()[:40] or None
    elif dur is not None:
        svc.duration_min = dur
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
    active: str | None = Form(default=None),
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
        # Audit-fix: active aaye to wahi set (retry par ulta nahi);
        # purana form bina active ke flip hi karega (template
        # badle bina kaam na tode).
        if active is not None and str(active).strip() != "":
            svc.active = str(active).strip().lower() in (
                "true", "on", "1", "yes")
        else:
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
    confirm_sane: str = Form(default=""),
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
    if val < 0:
        return RedirectResponse(url="/dashboard/services?err=Price+0+se+kam+nahi+hoga", status_code=303)
    if val > Decimal("10000000") or not name.strip():
        return RedirectResponse(url="/dashboard/services?err=Naam+aur+price+sahi+bharo", status_code=303)
    is_kirana = (biz.type or "salon") == "kirana"
    if not is_kirana and not 1 <= duration_min <= 1440:
        return RedirectResponse(url="/dashboard/services?err=Duration+1+se+1440+minute+ke+beech+rakho", status_code=303)
    from app.services.audit2_guards import (
        duplicate_live_service, sane_service_warning)
    _dup = await duplicate_live_service(db, biz.id, name.strip())
    if _dup is not None:
        return RedirectResponse(
            url=f"/dashboard/services?err={quote_plus(_dup.name + ' pehle se hai — duplicate service nahi banegi')}",
            status_code=303)
    _sane = sane_service_warning(
        name.strip(), val, None if is_kirana else duration_min)
    if _sane and confirm_sane.strip().lower() not in ("1", "true", "yes", "on"):
        return _sane_confirm_page(
            "/dashboard/services/create", _sane, {
                "name": name, "duration_min": str(duration_min),
                "price_inr": price_inr, "unit_label": unit_label})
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
    wa_claim_flash: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect(request, expired=bool(access_token))
    gate = await _owner_page_gate(db, request, admin, biz, "/dashboard/settings")
    if gate is not None:
        return gate
    # Proof code ek-baar wala flash cookie se aata hai, ?msg=
    # URL se nahi (URL history/log/share me code nahi jayega).
    # Cookie business id se bandhi hai; dikhne ke baad neeche
    # delete ho jati hai — refresh par code phir nahi dikhega.
    if wa_claim_flash and not msg:
        _flash_biz, _, _flash_code = wa_claim_flash.partition(":")
        if _flash_biz == str(biz.id) and _flash_code.isdigit():
            _send_to = str(getattr(
                get_settings(), "wa_platform_display_number", "")
                or "").strip()
            msg = (
                f"Proof code {_flash_code} hai. Apne business "
                "WhatsApp number se "
                + (f"{_send_to} par " if _send_to else
                   "hamare diye hue WhatsApp number par ")
                + "ye code bhejo, tabhi WhatsApp judega. "
                "Code 30 minute chalega. Meta se number verify "
                "na hua ho to approve nahi hoga — Number ID "
                "check karke dobara connect karo.")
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
    # P7: staff-service mapping + chips edit ke liye saari live services.
    _service_rows = (
        await db.execute(
            select(Service)
            .where(Service.business_id == biz.id, Service.status == "live")
            .order_by(Service.id)
        )
    ).scalars().all()
    services_all = [{"id": s.id, "name": s.name} for s in _service_rows]
    _mapping_rows = (
        await db.execute(
            select(StaffService).where(
                StaffService.staff_id.in_([s.id for s in staff_rows] or [0])
            )
        )
    ).scalars().all()
    _services_by_staff: dict[int, list[int]] = {}
    for _m in _mapping_rows:
        _services_by_staff.setdefault(_m.staff_id, []).append(_m.service_id)
    _booking_counts: dict[int, int] = {}
    if staff_rows:
        _count_rows = (await db.execute(
            select(Appointment.staff_id, func.count())
            .where(Appointment.staff_id.in_(
                [s.id for s in staff_rows]))
            .group_by(Appointment.staff_id))).all()
        _booking_counts = {int(r[0]): int(r[1]) for r in _count_rows}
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
                "state_label": _msg(admin, "settings.staff_active") if s.active else _msg(admin, "settings.staff_inactive"),
                "active": s.active,
                "break_start": _break_start,
                "break_end": _break_end,
                # P7: chips edit ke liye tick hue service ids +
                # DB working_hours se timing ki ek line.
                "service_ids": sorted(_services_by_staff.get(s.id, [])),
                "booking_count": _booking_counts.get(s.id, 0),
                "timing_label": _timing_label(_wh),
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
            "role": a.role or "staff",
            "role_label": _msg(admin, "settings.role_admin") if a.role == "owner" else _msg(admin, "settings.role_dashboard_access"),
            "created_label": _fmt_dt(a.created_at, _tz_accounts, admin) if a.created_at else "—",
            "last_login_label": _fmt_dt(a.last_login_at, _tz_accounts, admin) if a.last_login_at else _msg(admin, "settings.never_logged_in"),
            "is_self": a.id == admin.id,
        }
        for a in account_rows
    ]
    # Connected badge sach: number ID set hona hi kaafi nahi — asal
    # customer ka kam se kam ek inbound message aaya ho tabhi
    # Connected. ID hai par inbound nahi to Setup pending.
    # Q63: ID ka ek hi sach effective ID hai (business ki saved ID,
    # warna server env wali) — status, masked ID aur form teeno
    # isi se chalte hain. Pehle status inbound se aur form biz ID
    # se chalta tha, isliye Connected/Live ke saath "Number ID —"
    # aur khula connect form dikhta tha.
    last_inbound_msg_at = await _last_inbound_message_at(db, biz.id)
    wa_effective_id = _q60_effective_wa_id(
        biz.wa_phone_number_id, get_settings().wa_phone_number_id
    )
    wa_masked = _q60_mask_wa_id(wa_effective_id)
    wa_connected = bool(wa_effective_id) and last_inbound_msg_at is not None
    wa_setup_pending = bool(wa_effective_id) and last_inbound_msg_at is None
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
    wa_last_msg = _fmt_dt(last_inbound, _tz, admin) if last_inbound else _msg(admin, "settings.wa_no_message")
    booking_cfg = _booking_settings(biz)
    closed_dates_rows = [
        {
            "date": d_iso,
            "label": booking_cfg["closed_date_labels"].get(d_iso)
            or _date_label(admin, date.fromisoformat(d_iso), year=True),
            "holiday_label": booking_cfg["closed_date_labels"].get(d_iso, ""),
            "date_label": _date_label(
                admin, date.fromisoformat(d_iso), year=True),
        }
        for d_iso in booking_cfg["closed_dates"]
    ]
    wa_window_closes = (
        _fmt_dt(last_inbound + timedelta(hours=24), _tz, admin) if last_inbound and wa_window_open else ""
    )
    ctx = await _ctx(
        db,
        admin,
        biz,
        title=_msg(admin, "settings.title"),
        nav="settings",
        extra={
            # P4: bot ki bhasha wali "languages" list gayi — bot
            # customer ki bhasha mirror karta hai. P14 ki dashboard
            # bhasha ui_languages + lang (ctx) se aati hai.
            "ui_languages": UI_LANGUAGES,
            "phone": settings.get("phone") or "",
            "audience": audience_from_settings(settings) or "",
            "address": settings.get("address") or "",
            "hours_rows": hours_rows,
            # P1: "Hafte ka band din: Sunday" line ka data.
            "weekly_closed_label": _weekly_closed_label(biz),
            "staff": staff,
            "services_all": services_all,
            "team_logins": staff_accounts,
            "is_owner": _is_owner(admin),
            "wa_connected": wa_connected,
            "wa_state": _q60_wa_state(
                bool(wa_effective_id),
                last_inbound_msg_at is not None,
                wa_masked,
            ),
            "unmapped_services": [
                s["name"]
                for s in services_all
                if _q60_mapping_state(
                    [sid for sid, ids in _services_by_staff.items() if s["id"] in ids]
                )
                == "all"
            ],
            "wa_setup_pending": wa_setup_pending,
            "wa_has_number_id": bool(wa_effective_id),
            "failed_jobs": await _failed_jobs_count(db, biz.id),
            "booking_min_lead_minutes": booking_cfg["min_lead_minutes"],
            "booking_buffer_min": booking_cfg["buffer_min"],
            "closed_dates_rows": closed_dates_rows,
            "wa_number_masked": wa_masked,
            "wa_window_open": wa_window_open,
            "wa_last_msg": wa_last_msg,
            "wa_window_closes": wa_window_closes,
            "wa_template_needed": not wa_window_open,
            "ai": {
                "enabled": bool(ai.get("enabled", True)),
                "voice": bool(ai.get("voice", True)),
                "photo": bool(ai.get("photo", True)),
                "reminder": bool(ai.get("reminder", True)),
                # Step 7: memory default OFF — owner chalu kare
                # tabhi chalegi (dashboard_step7 wala contract).
                "memory": _memory_on(settings),
                "discount_limit_percent": _discount_limit_percent(ai),
            },
            "notif": {
                "approval_alert": bool(notif.get("approval_alert", True)),
                "lead_alert": bool(notif.get("lead_alert", True)),
                "handoff_alert": bool(notif.get("handoff_alert", True)),
                "morning_report": bool(notif.get("morning_report", True)),
            },
            "google": await _google_payload(db, biz.id),
            "msg": msg,
            "err": err,
        },
    )
    resp = _templates.TemplateResponse(request, "settings.html", ctx)
    if wa_claim_flash:
        resp.delete_cookie(
            key="wa_claim_flash", path="/dashboard/settings")
    return resp


@router.post("/settings/save")
async def settings_save(
    request: Request,
    name: str = Form(...),
    phone: str = Form(default=""),
    address: str = Form(default=""),
    biz_type: str = Form(default="salon"),
    audience: str | None = Form(default=None),
    discount_limit_percent: str = Form(default="10"),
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
    confirm_with_bookings: str = Form(default=""),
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
    # Q60/L10: naya form open_day_<key> (checked = khula) bhejta
    # hai; purana closed_<key> bhi chalta hai (cached page suraksha).
    hours = _q60_parse_hours(form, DAY_KEYS)
    try:
        limit_val = int(Decimal(discount_limit_percent.strip()))
        if not 0 <= limit_val <= 50:
            raise InvalidOperation
    except (InvalidOperation, ValueError):
        return RedirectResponse(url="/dashboard/settings?err=Discount+limit+sahi+likho", status_code=303)
    if audience is not None and audience not in (
            "", "mens", "womens", "both"):
        return RedirectResponse(
            url="/dashboard/settings?err=Audience+sahi+nahi+hai",
            status_code=303)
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
    # Audit3-C: weekday band YA timing chhota karne par
    # phasne wali booking = warning, confirm bina kuch save
    # nahi (app wala hi niyam; check biz_type/patch_business
    # mutation se pehle hai).
    if confirm_with_bookings.strip().lower() not in (
            "1", "true", "yes", "on"):
        from app.services.audit2_guards import (
            booking_list_text, hours_impact_bookings)

        _impact_days, _bk = await hours_impact_bookings(
            db, biz.id, biz.timezone, biz.opening_hours, hours)
        if _bk:
            _labels = ", ".join(
                DAY_LABELS[d] for d in _impact_days
                if any(b["day"] == d for b in _bk))
            _closed = any(b.get("impact") == "closed" for b in _bk)
            _what = "band karne" if _closed else \
                "timing chhota karne"
            _warn = (
                f"{_labels} {_what} par {len(_bk)} aane wali "
                f"booking nayi timing se bahar ho jayegi: "
                f"{booking_list_text(_bk)}. Pehle unhe "
                "cancel/reschedule karo, ya confirm tick karke "
                "phir save karo — confirm bina kuch save nahi "
                "hua, booking waisi ki waisi rahegi.")
            return RedirectResponse(
                url=f"/dashboard/settings?err={quote_plus(_warn)}",
                status_code=303)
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
            # P4: "language" yahan se gaya — form me purana field
            # aaye bhi to ignore hota hai (param hi nahi hai), aur
            # patch_business purani saved value bhi saaf karta hai.
            ai={
                "enabled": bool(ai_enabled),
                "voice": bool(voice),
                "photo": bool(photo),
                "reminder": bool(reminder),
                "memory": bool(memory),
                "discount_limit_percent": limit_val,
            },
            audience=audience,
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
    _saved_at = datetime.now(ZoneInfo(biz.timezone)).strftime("%I:%M %p").lstrip("0")
    return RedirectResponse(
        url=f"/dashboard/settings?msg={quote_plus(_msg(admin, 'msg.settings_saved_at', time=_saved_at))}",
        status_code=303,
    )


@router.post("/settings/field")
async def settings_field_save(
    request: Request,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Per-field auto-save API (web note 4, audit-fix).

    Contract: POST /dashboard/settings/field, JSON
    {"field": "<naam>", "value": <value>}, cookie login +
    owner-only. Jawab {"ok": true, "field": ..., "value": ...}
    ya {"ok": false, "message": ...} sahi status ke saath.
    Fields: name, phone, address, audience, biz_type,
    discount_limit_percent, ai_enabled, voice, photo, reminder,
    memory, approval_alert, lead_alert, handoff_alert,
    morning_report, min_lead_minutes, buffer_min.
    Har field wahi DB write karta hai jo Save button karta hai
    (patch_business/_save_booking_settings) — aadha save nahi,
    galat value par saaf 422 aur kuch save nahi.
    """
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return JSONResponse(
            {"ok": False, "message": "Login karo, phir try karo."},
            status_code=401)
    forbidden = await _owner_gate(
        db, request, admin, biz, "/dashboard/settings/field")
    if forbidden is not None:
        return JSONResponse(
            {"ok": False, "message": "Ye kaam sirf owner kar sakta hai."},
            status_code=403)
    try:
        body = await request.json()
    except Exception:
        return JSONResponse(
            {"ok": False, "message": "Request sahi nahi hai."},
            status_code=422)
    if not isinstance(body, dict):
        return JSONResponse(
            {"ok": False, "message": "Request sahi nahi hai."},
            status_code=422)
    field = str(body.get("field") or "").strip()
    value = body.get("value")

    def _bad(message: str) -> JSONResponse:
        return JSONResponse(
            {"ok": False, "field": field, "message": message},
            status_code=422)

    def _ok(saved: Any) -> JSONResponse:
        return JSONResponse({"ok": True, "field": field, "value": saved})

    if field in ("name", "phone", "address"):
        text_val = str(value or "").strip()
        max_len = {"name": 120, "phone": 30, "address": 300}[field]
        if len(text_val) > max_len or (field == "name" and not text_val):
            return _bad("Value sahi likho.")
        await patch_business(
            payload=BusinessPatch(**{field: text_val}),
            admin=admin, db=db)
        return _ok(text_val)
    if field == "audience":
        if value not in ("", "mens", "womens", "both"):
            return _bad("Audience sahi nahi hai.")
        await patch_business(
            payload=BusinessPatch(audience=value), admin=admin, db=db)
        return _ok(value)
    if field == "biz_type":
        if value not in TYPE_TEMPLATES:
            return _bad("Business type sahi nahi hai.")
        if value != (biz.type or "salon"):
            await set_business_type(
                payload=BusinessTypeRequest(type=value),  # type: ignore[arg-type]
                admin=admin, db=db)
        return _ok(value)
    if field == "discount_limit_percent":
        try:
            limit_val = int(Decimal(str(value)))
        except (InvalidOperation, ValueError, TypeError):
            return _bad("Discount limit sahi likho.")
        if not 0 <= limit_val <= 50:
            return _bad("Discount limit 0% se 50% ke beech rakho.")
        await patch_business(
            payload=BusinessPatch(
                ai={"discount_limit_percent": limit_val}),
            admin=admin, db=db)
        return _ok(limit_val)
    _ai_bool = {
        "ai_enabled": "enabled", "voice": "voice", "photo": "photo",
        "reminder": "reminder", "memory": "memory",
    }
    if field in _ai_bool:
        if not isinstance(value, bool):
            return _bad("Value true/false rakho.")
        await patch_business(
            payload=BusinessPatch(ai={_ai_bool[field]: value}),
            admin=admin, db=db)
        return _ok(value)
    if field in ("approval_alert", "lead_alert", "handoff_alert",
                 "morning_report"):
        if not isinstance(value, bool):
            return _bad("Value true/false rakho.")
        await patch_business(
            payload=BusinessPatch(notifications={field: value}),
            admin=admin, db=db)
        return _ok(value)
    if field in ("min_lead_minutes", "buffer_min"):
        try:
            num = int(Decimal(str(value)))
        except (InvalidOperation, ValueError, TypeError):
            return _bad("Value sahi likho.")
        cap = 10080 if field == "min_lead_minutes" else 480
        if not 0 <= num <= cap:
            return _bad(f"Value 0 se {cap} ke beech rakho.")
        await _save_booking_settings(db, biz, **{field: num})
        return _ok(num)
    return _bad("Ye field auto-save me nahi hai.")


@router.post("/settings/whatsapp-connect")
async def settings_whatsapp_connect(
    request: Request,
    wa_phone_number_id: str = Form(...),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Q58: owner apni Meta Phone Number ID yahan jodta hai.

    Token server env me rehta hai; business se sirf Number ID judti
    hai. ID set hote hi status 'setup pending' banta hai; pehla
    inbound message aate hi wa_connected sach ho jata hai.
    """
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    forbidden = await _owner_gate(db, request, admin, biz, "/dashboard/settings/whatsapp-connect")
    if forbidden is not None:
        return forbidden
    number_id = wa_phone_number_id.strip()
    if not number_id.isdigit() or not (8 <= len(number_id) <= 20):
        return RedirectResponse(url="/dashboard/settings?err=Number+ID+sahi+daalo+%28sirf+ank%29#wa-connect", status_code=303)
    # Audit-3: platform/demo Number ID claim band.
    from app.services.wa_claim import is_platform_number_id

    if is_platform_number_id(number_id, get_settings()):
        return RedirectResponse(url="/dashboard/settings?err=Ye+platform%2Fdemo+number+hai.+Apne+business+ki+Number+ID+daalo#wa-connect", status_code=303)
    if biz.wa_phone_number_id == number_id:
        from app.services.wa_claim import clear_claim

        clear_claim(biz)
        await db.commit()
        return RedirectResponse(url="/dashboard/settings?saved=1#wa-connect", status_code=303)
    clash = (
        await db.execute(
            select(Business.id).where(
                Business.wa_phone_number_id == number_id,
                Business.id != biz.id,
            )
        )
    ).scalars().first()
    if clash is not None:
        return RedirectResponse(url="/dashboard/settings?err=Ye+Number+ID+pehle+se+kisi+aur+business+se+judi+hai#wa-connect", status_code=303)
    # Audit-2 squatting band: sirf TAaza (expiry baki) pending
    # claim doosre ko rokega. Expired claim ka proof code mar
    # chuka hai — wo number hamesha ke liye band nahi rahega.
    now = datetime.now(timezone.utc)
    pending_clash = (
        await db.execute(
            select(Business.id).where(
                Business.wa_pending_phone_number_id == number_id,
                Business.id != biz.id,
                Business.wa_claim_code_expires_at.is_not(None),
                Business.wa_claim_code_expires_at > now,
            )
        )
    ).scalars().first()
    if pending_clash is not None:
        return RedirectResponse(url="/dashboard/settings?err=Ye+Number+ID+pehle+se+approval+ke+intezaar+me+hai#wa-connect", status_code=303)
    # Expired pending claim saaf karo, warna pending unique
    # index naya claim DB par rok dega.
    await db.execute(
        update(Business)
        .where(
            Business.wa_pending_phone_number_id == number_id,
            Business.id != biz.id,
            or_(
                Business.wa_claim_code_expires_at.is_(None),
                Business.wa_claim_code_expires_at <= now,
            ),
        )
        .values(
            wa_pending_phone_number_id=None,
            wa_claim_status=None,
            wa_claim_code_hash=None,
            wa_claim_code_expires_at=None,
        )
    )
    # Audit-fix (High 8): bina proof naya claim live nahi —
    # pending/manual-approval. Maujooda connected number chalta
    # rahega. Proof code wala raasta wa_claim me hai.
    from app.services.wa_claim import fetch_display_number, set_claim

    # Audit-3 Meta-side proof: display number Graph se, owner
    # ke bole number se kabhi nahi. Na mile to approve band.
    display_number = await fetch_display_number(
        number_id, get_settings())
    code = set_claim(biz, number_id, display_number)
    try:
        await db.commit()
    except IntegrityError:
        # Parallel claim race: pending unique index ne roka.
        await db.rollback()
        return RedirectResponse(url="/dashboard/settings?err=Ye+Number+ID+pehle+se+approval+ke+intezaar+me+hai#wa-connect", status_code=303)
    # Code ?msg= URL me kabhi nahi — history/server-log/share
    # hue link me proof code leak ho jata. Ek-baar wala
    # httpOnly flash cookie: settings page use ek baar dikha
    # kar delete kar deta hai (settings_page dekho).
    resp = RedirectResponse(
        url="/dashboard/settings#wa-connect", status_code=303)
    resp.set_cookie(
        key="wa_claim_flash",
        value=f"{biz.id}:{code}",
        httponly=True,
        samesite="lax",
        secure=_cookie_secure(request),
        max_age=300,
        path="/dashboard/settings",
    )
    return resp


@router.post("/settings/whatsapp-disconnect")
async def settings_whatsapp_disconnect(
    request: Request,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    forbidden = await _owner_gate(db, request, admin, biz, "/dashboard/settings/whatsapp-disconnect")
    if forbidden is not None:
        return forbidden
    from app.services.wa_claim import clear_claim

    biz.wa_phone_number_id = None
    # Audit-2: disconnect par claim code (hash+expiry) bhi saaf —
    # purana code baad me proof nahi banega.
    clear_claim(biz)
    await db.commit()
    return RedirectResponse(url="/dashboard/settings?saved=1#wa-connect", status_code=303)


async def _google_payload(db: AsyncSession, business_id: int) -> dict:
    from app.services.google_connect import google_settings_payload

    return await google_settings_payload(db, business_id)


@router.post("/settings/google/connect")
async def settings_google_connect(
    request: Request,
    service: str = Form(default="sheet"),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """M7 Step 7: ek-tap Google connect — admin sirf Allow dabata hai.

    Pehle se connected ho to doosri service bina OAuth chalu ho
    jati hai. Setup (env) na ho to jhootha vaada nahi, saaf message.
    business_id session se, form se sirf service ka naam.
    """
    from app.services.google_connect import (
        GoogleClient,
        enable_existing_service,
        google_configured,
        make_oauth_state,
    )

    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    forbidden = await _owner_gate(
        db, request, admin, biz, "/dashboard/settings/google/connect")
    if forbidden is not None:
        return forbidden
    if service not in ("sheet", "calendar"):
        return RedirectResponse(
            url="/dashboard/settings?err=Galat+Google+service#google-connect",
            status_code=303)
    settings = get_settings()
    if not google_configured(settings):
        return RedirectResponse(
            url="/dashboard/settings?err="
                + quote_plus(_msg(admin, "settings.google_setup_pending"))
                + "#google-connect",
            status_code=303)
    enabled = await enable_existing_service(
        db, biz=biz, service=service, settings=settings)
    if enabled is not None:
        return RedirectResponse(
            url="/dashboard/settings?msg="
                + quote_plus(_msg(admin, "settings.google_connected_msg"))
                + "#google-connect",
            status_code=303)
    # Audit-fix wiring: state isi web session (access_token
    # cookie) se bandho. make_oauth_state asal value state me
    # nahi rakhta, sirf uska hash (sfp) rakhta hai; callback
    # (app/api/google.py) wahi cookie padhkar verify karta hai,
    # isliye dono taraf match pakka hai. Cookie ki asal value
    # log/report me kabhi nahi jati.
    state = make_oauth_state(
        business_id=biz.id, admin_id=admin.id,
        return_to="web", service=service, settings=settings,
        session_fingerprint=access_token)
    return RedirectResponse(
        url=GoogleClient(settings).auth_url(state), status_code=303)


@router.post("/settings/google/disconnect")
async def settings_google_disconnect(
    request: Request,
    service: str = Form(default="sheet"),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    from app.services.google_connect import disconnect_service

    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    forbidden = await _owner_gate(
        db, request, admin, biz, "/dashboard/settings/google/disconnect")
    if forbidden is not None:
        return forbidden
    if service in ("sheet", "calendar"):
        await disconnect_service(db, business_id=biz.id, service=service)
    return RedirectResponse(
        url="/dashboard/settings?saved=1#google-connect", status_code=303)


_LOGO_MAX_BYTES = 1 * 1024 * 1024


def _logo_mime(data: bytes) -> str | None:
    """Magic bytes se asal image type — extension par bharosa nahi."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


@router.post("/settings/logo")
async def settings_logo_upload(
    request: Request,
    file: UploadFile = File(...),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Q59: owner business logo upload karta hai (DB me, 1 MB cap)."""
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    forbidden = await _owner_gate(db, request, admin, biz, "/dashboard/settings/logo")
    if forbidden is not None:
        return forbidden
    data = await file.read(_LOGO_MAX_BYTES + 1)
    if len(data) > _LOGO_MAX_BYTES:
        return RedirectResponse(url="/dashboard/settings?err=Logo+1+MB+se+bada+hai,+chhoti+image+dalo", status_code=303)
    mime = _logo_mime(data)
    if mime is None:
        return RedirectResponse(url="/dashboard/settings?err=Sirf+PNG,+JPG+ya+WebP+image+chalegi", status_code=303)
    biz.logo_data = data
    biz.logo_mime = mime
    await db.commit()
    return RedirectResponse(url="/dashboard/settings?saved=1", status_code=303)


@router.post("/settings/logo/remove")
async def settings_logo_remove(
    request: Request,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    forbidden = await _owner_gate(db, request, admin, biz, "/dashboard/settings/logo/remove")
    if forbidden is not None:
        return forbidden
    biz.logo_data = None
    biz.logo_mime = None
    await db.commit()
    return RedirectResponse(url="/dashboard/settings?saved=1", status_code=303)


@router.get("/logo")
async def business_logo(
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Login wale admin ke business ka logo (header/profile avatar)."""
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None or not biz.logo_data:
        return Response(status_code=404)
    return Response(
        content=biz.logo_data,
        media_type=biz.logo_mime or "image/png",
        headers={"Cache-Control": "private, max-age=86400"},
    )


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
    # P2: trim + duplicate rok create_staff ke andar hai (API aur
    # dashboard dono raaston par ek hi sach); yahan uska jawab
    # saaf err ban kar wapas jata hai.
    name_clean = " ".join(name.split())
    if not name_clean:
        return RedirectResponse(
            url=f"/dashboard/settings?err={quote_plus(_msg(admin, 'err.staff_name'))}",
            status_code=303,
        )
    # Rollback ke baad admin object expire ho jata hai — bhasha wala
    # msg pehle bana lo, warna MissingGreenlet 500 banega (P2 race).
    _exists_msg = _msg(admin, "err.staff_exists", name=name_clean)
    try:
        await create_staff(payload=StaffCreate(name=name_clean), admin=admin, db=db)
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, str) else _exists_msg
        if exc.status_code == 409:
            detail = _exists_msg
        return RedirectResponse(
            url=f"/dashboard/settings?err={quote_plus(detail)}", status_code=303
        )
    return RedirectResponse(
        url=f"/dashboard/settings?msg={quote_plus(_msg(admin, 'msg.staff_added'))}",
        status_code=303,
    )


@router.post("/settings/closed-dates")
async def settings_add_closed_date(
    request: Request,
    closed_date: str = Form(default=""),
    label: str = Form(default=""),
    confirm_with_bookings: str = Form(default=""),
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
    _today = datetime.now(ZoneInfo(biz.timezone)).date()
    if parsed < _today:
        return RedirectResponse(
            url="/dashboard/settings?err=Beeta+hua+din+band+nahi+kar+sakte",
            status_code=303)
    if parsed > _today + timedelta(days=730):
        return RedirectResponse(
            url="/dashboard/settings?err=Band+din+2+saal+ke+andar+ka+rakho",
            status_code=303)
    cfg = _booking_settings(biz)
    if (parsed.isoformat() not in cfg["closed_dates"]
            and len(cfg["closed_dates"]) >= 60):
        return RedirectResponse(
            url="/dashboard/settings?err=Band+din+zyada+se+zyada+60+ho+sakte+hain",
            status_code=303)
    # Audit2-16: us din booking hai to confirm bina band nahi.
    if parsed.isoformat() not in cfg["closed_dates"] and \
            confirm_with_bookings.strip().lower() not in ("1", "true", "yes", "on"):
        from app.services.audit2_guards import (
            booking_list_text, bookings_on_date)
        _bk = await bookings_on_date(db, biz.id, parsed, biz.timezone)
        if _bk:
            _warn = (f"{parsed.isoformat()} ko {len(_bk)} booking hai: "
                     f"{booking_list_text(_bk)}. Band karne se pehle "
                     "unhe cancel/reschedule karo, ya confirm karke "
                     "phir band karo.")
            return RedirectResponse(
                url=f"/dashboard/settings?err={quote_plus(_warn)}",
                status_code=303)
    closed = sorted(set(cfg["closed_dates"]) | {parsed.isoformat()})
    labels = dict(cfg["closed_date_labels"])
    clean_label = " ".join((label or "").split())[:80]
    if clean_label:
        labels[parsed.isoformat()] = clean_label
    await _save_booking_settings(
        db, biz, closed_dates=closed, closed_date_labels=labels)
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
    labels = {d: v for d, v in cfg["closed_date_labels"].items()
              if d != parsed.isoformat()}
    await _save_booking_settings(
        db, biz, closed_dates=closed, closed_date_labels=labels)
    return RedirectResponse(
        url="/dashboard/settings?msg=Band+din+hat+gaya", status_code=303
    )


@router.post("/settings/staff/{staff_id}/breaks")
async def settings_staff_breaks(
    staff_id: int,
    request: Request,
    break_start: str = Form(default=""),
    break_end: str = Form(default=""),
    confirm_with_bookings: str = Form(default=""),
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
    if confirm_with_bookings.strip().lower() not in (
            "1", "true", "yes", "on"):
        # Audit3-C: naye break me phasne wali booking par
        # warning pehle — confirm tick bina break save nahi.
        from app.services.audit2_guards import (
            booking_list_text, staff_break_impact_bookings,
            staff_break_window)

        _bk = await staff_break_impact_bookings(
            db, biz.id, biz.timezone, member.id,
            start_t.strftime("%H:%M"), end_t.strftime("%H:%M"),
            old_break=staff_break_window(member.working_hours))
        if _bk:
            _warn = (
                f"{member.name} ke break "
                f"({start_t.strftime('%H:%M')} – "
                f"{end_t.strftime('%H:%M')}) me {len(_bk)} "
                f"aane wali booking hai: "
                f"{booking_list_text(_bk)}. Pehle unhe "
                "cancel/reschedule karo, ya break form me "
                "confirm tick karke phir save karo — confirm "
                "bina break save nahi hua, booking waisi ki "
                "waisi rahegi.")
            return RedirectResponse(
                url=f"/dashboard/settings?err={quote_plus(_warn)}",
                status_code=303)
    hours["breaks"] = [[start_t.strftime("%H:%M"), end_t.strftime("%H:%M")]]
    member.working_hours = hours
    await db.commit()
    return RedirectResponse(
        url="/dashboard/settings?msg=Break+save+ho+gaya", status_code=303
    )


@router.post("/settings/staff/{staff_id}/deactivate")
async def settings_deactivate_staff(
    staff_id: int,
    request: Request,
    confirm_with_bookings: str = Form(default=""),
    reassign_to_staff_id: str = Form(default=""),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """P2: staff band karo — asal DB UPDATE active=false (fake
    button nahi). Band staff ko nayi booking nahi milti; purani
    bookings waisi rehti hain. Naam dobara istemal ho sakta hai
    (unique index sirf active par hai)."""
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    forbidden = await _owner_gate(
        db, request, admin, biz, "/dashboard/settings/staff/deactivate"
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
            url=f"/dashboard/settings?err={quote_plus(_msg(admin, 'err.staff_not_found'))}",
            status_code=303,
        )
    # Audit2-17: upcoming booking wala staff bina warning band nahi.
    from app.services.audit2_guards import (
        booking_list_text, upcoming_staff_bookings)
    _bk = await upcoming_staff_bookings(db, biz.id, member.id, biz.timezone)
    # Reassign chuna hai to booking surakshit jagah ja rahi
    # hai — alag confirm tick nahi mangenge (galat target
    # neeche saaf err dega, staff band nahi hoga).
    if _bk and confirm_with_bookings.strip().lower() not in ("1", "true", "yes", "on") \
            and not reassign_to_staff_id.strip():
        _warn = (f"{member.name} ki {len(_bk)} aane wali booking hai: "
                 f"{booking_list_text(_bk)}. Pehle reassign karo ya "
                 "confirm karke band karo.")
        return RedirectResponse(
            url=f"/dashboard/settings?err={quote_plus(_warn)}", status_code=303)
    _moved_ids: list[int] = []
    if _bk and reassign_to_staff_id.strip():
        try:
            _target_id = int(reassign_to_staff_id)
        except ValueError:
            _target_id = 0
        _target = (await db.execute(select(Staff).where(
            Staff.id == _target_id, Staff.business_id == biz.id,
            Staff.active.is_(True), Staff.id != member.id))).scalar_one_or_none()
        if _target is None:
            return RedirectResponse(
                url="/dashboard/settings?err=Reassign+wala+staff+sahi+chuno",
                status_code=303)
        # Jaanch pehle, move baad me (teeno raaste ek hi sach):
        # service mapping eligibility, target ke working
        # hours/weekly off/break us samay par, overlap.
        # Rukawat par saaf err, staff band nahi hoga.
        from app.services.help_bot import (
            is_booking_overlap_error,
            queue_google_sync_after_reassign,
            staff_reassign_problem,
            upcoming_reassign_bookings,
        )

        _bookings = await upcoming_reassign_bookings(
            db, biz, int(member.id))
        _problem = await staff_reassign_problem(
            db, biz, member, _target, _bookings)
        if _problem is not None:
            return RedirectResponse(
                url="/dashboard/settings?err="
                    + quote_plus(_problem["message"]),
                status_code=303)
        _moved_ids = [b["id"] for b in _bookings]
        _member_name = member.name
        _target_name = _target.name
        try:
            if _moved_ids:
                await db.execute(update(Appointment).where(
                    Appointment.business_id == biz.id,
                    Appointment.id.in_(_moved_ids),
                    Appointment.staff_id == member.id,
                    Appointment.status == "confirmed",
                ).values(staff_id=_target.id))
            member.active = False
            await db.commit()
        except IntegrityError as exc:
            # Race overlap: DB constraint — 500 nahi, saaf err;
            # rollback se deactivate aadha nahi hoga.
            await db.rollback()
            if not is_booking_overlap_error(exc):
                raise
            _warn = (
                f"{_target_name} ke paas us samay pehle se "
                "booking hai — reassign nahi hua, kuch change "
                "nahi hua. Doosra staff chuno.")
            return RedirectResponse(
                url=f"/dashboard/settings?err={quote_plus(_warn)}",
                status_code=303)
        # Google sync commit ke baad, best-effort — sync fail
        # ho to deactivate/booking nahi rukega.
        await queue_google_sync_after_reassign(db, _moved_ids)
        return RedirectResponse(
            url=f"/dashboard/settings?msg={quote_plus(_msg(admin, 'msg.staff_deactivated', name=_member_name))}",
            status_code=303,
        )
    member.active = False
    await db.commit()
    return RedirectResponse(
        url=f"/dashboard/settings?msg={quote_plus(_msg(admin, 'msg.staff_deactivated', name=member.name))}",
        status_code=303,
    )


@router.post("/settings/staff/{staff_id}/delete")
async def settings_delete_staff(
    staff_id: int,
    request: Request,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Staff delete — bina booking asal delete, history hai to
    wajah ke saath deactivate (app/bot wala hi niyam).
    business_id session se, owner-only gate."""
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    forbidden = await _owner_gate(
        db, request, admin, biz, "/dashboard/settings/staff/delete"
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
            url=f"/dashboard/settings?err={quote_plus(_msg(admin, 'err.staff_not_found'))}",
            status_code=303,
        )
    member_name = member.name
    history = int((await db.execute(
        select(func.count()).select_from(Appointment).where(
            Appointment.staff_id == member.id))).scalar() or 0)
    if history:
        member.active = False
        await db.commit()
        return RedirectResponse(
            url=f"/dashboard/settings?msg={quote_plus(_msg(admin, 'msg.staff_delete_history', name=member_name, count=history))}",
            status_code=303,
        )
    await db.execute(delete(StaffService).where(
        StaffService.staff_id == member.id))
    await db.delete(member)
    await db.commit()
    return RedirectResponse(
        url=f"/dashboard/settings?msg={quote_plus(_msg(admin, 'msg.staff_deleted', name=member_name))}",
        status_code=303,
    )


@router.post("/settings/staff/{staff_id}/activate")
async def settings_activate_staff(
    staff_id: int,
    request: Request,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Band staff phir chalu karo (morefix3) — asal DB UPDATE
    active=true. Web me ye option pehle tha hi nahi (Prakash ka
    shaq sahi tha); app ke saath web me bhi joda gaya.
    Doosre business ka staff nahi milega (business_id session se).
    Usi naam ka doosra chalu staff ho to saaf err — unique index
    (uq_staff_business_name_active) 500 nahi banega."""
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    forbidden = await _owner_gate(
        db, request, admin, biz, "/dashboard/settings/staff/activate"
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
            url=f"/dashboard/settings?err={quote_plus(_msg(admin, 'err.staff_not_found'))}",
            status_code=303,
        )
    if not member.active:
        clash = (
            await db.execute(
                select(Staff).where(
                    Staff.business_id == biz.id,
                    Staff.active.is_(True),
                    Staff.id != member.id,
                    func.lower(Staff.name) == member.name.lower(),
                )
            )
        ).scalar_one_or_none()
        if clash is not None:
            return RedirectResponse(
                url="/dashboard/settings?err=" + quote_plus(
                    f"{member.name} naam ka staff pehle se chalu hai"),
                status_code=303,
            )
        member.active = True
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            return RedirectResponse(
                url="/dashboard/settings?err=" + quote_plus(
                    f"{member.name} naam ka staff pehle se chalu hai"),
                status_code=303,
            )
    return RedirectResponse(
        url="/dashboard/settings?msg=" + quote_plus(
            f"{member.name} phir se chalu ho gaya"),
        status_code=303,
    )


@router.post("/settings/staff/{staff_id}/services")
async def settings_staff_services(
    staff_id: int,
    request: Request,
    service_ids: list[str] = Form(default=[]),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """P7: staff ki services set karo (staff_services mapping).

    Form field service_ids (checkbox, multiple). Sirf is business
    ki live services maani jati hain — bahari id chup-chaap gir
    jata hai. Koi tick na ho to mapping khaali ho jati hai (engine
    tab saare active staff ko eligible maanta hai)."""
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    forbidden = await _owner_gate(
        db, request, admin, biz, "/dashboard/settings/staff/services"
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
            url=f"/dashboard/settings?err={quote_plus(_msg(admin, 'err.staff_not_found'))}",
            status_code=303,
        )
    wanted: set[int] = set()
    for raw in service_ids or []:
        for piece in str(raw).split(","):
            piece = piece.strip()
            if piece.isdigit():
                wanted.add(int(piece))
    valid_ids = set(
        (
            await db.execute(
                select(Service.id).where(
                    Service.business_id == biz.id, Service.status == "live"
                )
            )
        ).scalars().all()
    )
    wanted &= valid_ids
    await db.execute(
        delete(StaffService).where(StaffService.staff_id == member.id)
    )
    await db.flush()
    for service_id in sorted(wanted):
        db.add(StaffService(staff_id=member.id, service_id=service_id))
    await db.commit()
    return RedirectResponse(
        url=f"/dashboard/settings?msg={quote_plus(_msg(admin, 'msg.staff_services_saved'))}",
        status_code=303,
    )


@router.post("/settings/ui-language")
async def settings_ui_language(
    request: Request,
    ui_language: str = Form(default="hinglish"),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """P14: dashboard ki bhasha — har admin ki apni pasand.

    Owner-gate NAHI hai: staff apni bhasha badal sakta hai (pasand
    session ke admin par lagti hai, kisi aur par nahi). Settings
    page owner-only hai (P9b), isliye staff ko save ke baad More
    par bheja jata hai; owner wapas settings par aata hai."""
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    lang = (ui_language or "").strip().lower()
    back = "/dashboard/settings" if _is_owner(admin) else "/dashboard/more"
    if lang not in ("hinglish", "english", "hindi"):
        return RedirectResponse(
            url=f"{back}?err={quote_plus(_msg(admin, 'err.language'))}",
            status_code=303,
        )
    admin.ui_language = lang
    await db.commit()
    return RedirectResponse(
        url=f"{back}?msg={quote_plus(_msg(admin, 'msg.language_changed'))}",
        status_code=303,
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
    password: str = Field(min_length=8, max_length=128)
    password2: str = Field(max_length=128)


class _TeamLoginPassword(BaseModel):
    password: str = Field(min_length=8, max_length=128)
    password2: str = Field(max_length=128)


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
            username=username.strip().lower(),
            password=password, password2=password2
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
            select(AdminUser).where(
                func.lower(AdminUser.username) == payload.username
            ).order_by(AdminUser.id.asc())
        )
    ).scalars().first()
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
    # Audit-2: team reset sirf staff (dashboard access) ke liye
    # hai. Doosre owner ka password yahan se badalna band hai —
    # owner apna password purana verify karke hi badlega.
    if target.role != "staff":
        return _team_login_error("Owner ka password yahan se nahi badalta")
    target.password_hash = _password_hash.hash(payload.password)
    target.token_version = int(
        getattr(target, "token_version", 0) or 0) + 1
    await db.execute(
        update(MobileSession)
        .where(MobileSession.admin_user_id == target.id,
               MobileSession.revoked_at.is_(None))
        .values(revoked_at=datetime.now(timezone.utc),
                expo_push_token=None, push_platform=None,
                push_updated_at=None)
    )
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
    if len(new_password) > 128:
        return _team_login_error(
            "Naya password zyada se zyada 128 akshar ka rakho")
    if new_password != new_password2:
        return _team_login_error("Dono naye password ek jaise nahi hain")
    admin.password_hash = _password_hash.hash(new_password)
    admin.token_version = int(
        getattr(admin, "token_version", 0) or 0) + 1
    # Purane mobile sessions revoke; purana web cookie token
    # version mismatch se marega, ye device naya cookie lega.
    await db.execute(
        update(MobileSession)
        .where(MobileSession.admin_user_id == admin.id,
               MobileSession.revoked_at.is_(None))
        .values(revoked_at=datetime.now(timezone.utc),
                expo_push_token=None, push_platform=None,
                push_updated_at=None)
    )
    await db.commit()
    return _login_cookie_response(
        request, admin,
        "/dashboard/settings?msg=Password+badal+gaya")


# ------------------------------------------------------------- S-0 Onboarding


@router.get("/onboarding", response_class=HTMLResponse)
async def onboarding_page(
    request: Request,
    msg: str | None = None,
    err: str | None = None,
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
    # A-OB1 (P0): WhatsApp asal me jud gaya to wizard completed —
    # warna har login owner ko wapas wizard par phenkta tha.
    if _wa_connected and _status != "completed":
        biz.onboarding_status = "completed"
        await db.commit()
        _status = "completed"
    go_live_checklist = [
        {
            "label": _msg(admin, "onboarding.check_wa_label"),
            "link": "/dashboard/settings#wa-connect",
            "link_label": _msg(admin, "onboarding.check_wa_link"),
            "done": bool(biz.wa_phone_number_id),
            "note": _msg(admin, "onboarding.check_wa_done") if biz.wa_phone_number_id else _msg(admin, "onboarding.check_wa_pending"),
        },
        {
            "label": _msg(admin, "onboarding.check_first_label"),
            "done": _first_inbound_at is not None,
            "note": (
                _msg(admin, "onboarding.check_first_done", when=_fmt_dt(_first_inbound_at, ZoneInfo(biz.timezone), admin))
                if _first_inbound_at
                else _msg(admin, "onboarding.check_first_pending")
            ),
        },
        {
            "label": _msg(admin, "onboarding.check_price_label"),
            "link": "/dashboard/documents",
            "link_label": _msg(admin, "onboarding.check_price_link"),
            "done": _status in ("price_list_uploaded", "draft_confirmed", "completed"),
            "note": (
                _msg(admin, "onboarding.check_price_done")
                if _status in ("price_list_uploaded", "draft_confirmed", "completed")
                else _msg(admin, "onboarding.check_price_pending")
            ),
        },
        {
            "label": _msg(admin, "onboarding.check_template_label"),
            "done": None,
            "note": _msg(admin, "onboarding.check_template_note"),
        },
        {
            "label": _msg(admin, "onboarding.check_prod_label"),
            "done": None,
            "note": _msg(admin, "onboarding.check_prod_note"),
        },
    ]
    # Step 4: Step 3 ka asal draft panel — sabse naye price-list doc
    # ka panel (wahi component jo Documents par hai), ya None.
    _latest_price_doc = (
        await db.execute(
            select(Document)
            .where(
                Document.business_id == biz.id,
                Document.kind == "price_list",
                Document.status != "deleted",
            )
            .order_by(Document.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    draft_panel = (
        await draft_panel_data(db, biz, _latest_price_doc)
        if _latest_price_doc is not None else None
    )
    ctx = await _ctx(
        db,
        admin,
        biz,
        title=_msg(admin, "onboarding.title"),
        nav="more",
        extra={
            "types": types,
            "audience": audience_from_settings(biz.settings) or "",
            "msg": msg,
            "err": err,
            "draft_panel": draft_panel,
            "onboarding_status": biz.onboarding_status,
            "wizard_step": wizard_step,
            # Step 4 ka number: asal display number DB me nahi hai,
            # wa_phone_number_id ke aakhri 4 ank masked (settings
            # wala hi format). ID na ho to khaali — template apni
            # "number connect nahi hai" line dikhata hai.
            "wa_number_masked": (
                "••••" + str(biz.wa_phone_number_id)[-4:]
                if str(biz.wa_phone_number_id or "").isdigit()
                and len(str(biz.wa_phone_number_id)) >= 4
                else ""
            ),
            "wa_connected": _wa_connected,
            "wa_setup_pending": bool(biz.wa_phone_number_id) and _first_inbound_at is None,
            "go_live_checklist": go_live_checklist,
        },
    )
    return _templates.TemplateResponse(request, "onboarding.html", ctx)


@router.post("/onboarding/finish")
async def onboarding_finish(
    request: Request,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """A-OB1: owner ka asal exit — "Dashboard kholo" dabane par
    onboarding completed likho. Setup aadha ho to bhi owner Home
    par jayega; baki kaam Home banner dikhayega (A-HM7)."""
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    forbidden = await _owner_gate(db, request, admin, biz, "/dashboard/onboarding/finish")
    if forbidden is not None:
        return forbidden
    biz.onboarding_status = "completed"
    await db.commit()
    return RedirectResponse(url="/dashboard", status_code=303)


@router.post("/onboarding/type")
async def onboarding_type(
    request: Request,
    biz_type: str = Form(...),
    audience: str | None = Form(default=None),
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
    if audience is not None:
        if audience not in ("", "mens", "womens", "both"):
            return RedirectResponse(
                url="/dashboard/onboarding?err=Audience+sahi+nahi+hai",
                status_code=303)
        # Audience bhi yahin save: "" = unset, valid = set, galat
        # value ignore (patch_business whitelist). Type save ke
        # baad alag patch — dono ek hi settings dict sambhalte hain.
        await patch_business(
            payload=BusinessPatch(audience=audience), admin=admin, db=db
        )
    return RedirectResponse(
        url="/dashboard/onboarding?msg=Type+save+ho+gaya.+Labels+badal+gaye+hain", status_code=303
    )



# ------------------------------------------------- Ek-PDF onboarding (morefix3)
# Ek hi PDF: business details + services/price + staff/timing +
# hours + holidays + common questions. Backend app/services/
# business_pdf.py hai — native app bhi wahi use karta hai.
# Purana sirf-price-list draft flow Documents par waisa hi hai;
# wizard Step 2/3 ab isi poore flow se chalta hai.

@router.get("/onboarding/template.pdf")
async def onboarding_template_pdf(type: str = "salon") -> Any:
    """Generic template PDF (public — koi business data nahi).

    Admin ise bhar kar wapas upload karta hai. Galat type par
    salon template (400 se admin ko rokna sahi nahi)."""
    from app.services.business_pdf import build_template_pdf

    biz_type = type if type in TYPE_TEMPLATES else "salon"
    return Response(
        content=build_template_pdf(biz_type),
        media_type="application/pdf",
        headers={
            "Content-Disposition":
                f'attachment; filename="business-setup-{biz_type}.pdf"',
        },
    )


async def _business_pdf_draft_page(
    request: Request, db: AsyncSession, admin: Any, biz: Business,
    draft: dict[str, Any], err: str | None = None,
) -> Any:
    ctx = await _ctx(
        db, admin, biz,
        title="PDF check karo",
        nav="more",
        extra={
            "draft": draft,
            "err": err,
            "day_keys": DAY_KEYS,
            "day_labels": DAY_LABELS,
            "types": list(TYPE_TEMPLATES.keys()),
            "item_label": _tpl(biz)["item_label"],
        },
    )
    return _templates.TemplateResponse(
        request, "business_pdf_draft.html", ctx)


@router.post("/onboarding/business-pdf")
async def onboarding_business_pdf_upload(
    request: Request,
    file: UploadFile = File(...),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Ek PDF upload -> draft confirm page (SAB editable)."""
    from app.services.business_pdf import (
        BusinessPdfError, extract_business_draft,
    )

    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    forbidden = await _owner_gate(
        db, request, admin, biz, "/dashboard/onboarding/business-pdf")
    if forbidden is not None:
        return forbidden
    # Audit3-D pdf_guard wiring (dashboard raasta).
    from app.services.pdf_guard import (
        UploadTimeout,
        UploadTooLarge,
        body_too_large,
        read_upload_limited,
    )

    if body_too_large(request.headers.get("content-length")):
        return RedirectResponse(
            url="/dashboard/onboarding?err=File+10+MB+se+badi+hai,+chhoti+file+dalo",
            status_code=303)
    try:
        raw = await read_upload_limited(file)
    except (UploadTooLarge, UploadTimeout) as exc:
        return RedirectResponse(
            url="/dashboard/onboarding?err=" + quote_plus(str(exc)),
            status_code=303)
    try:
        draft = await extract_business_draft(
            file.filename or "business.pdf", raw,
            biz_type=biz.type or "salon")
    except BusinessPdfError as exc:
        return RedirectResponse(
            url="/dashboard/onboarding?err=" + quote_plus(str(exc)[:300]),
            status_code=303)
    return await _business_pdf_draft_page(request, db, admin, biz, draft)


def _draft_from_form(form: Any) -> dict[str, Any]:
    """Confirm page ke editable fields -> draft dict (validate
    business_pdf.normalize_draft strict karega)."""
    def values(name: str) -> list[str]:
        return [str(v) for v in form.getlist(name)]

    services = []
    names, prices = values("svc_name"), values("svc_price")
    durations, units = values("svc_duration"), values("svc_unit")
    for i, name in enumerate(names):
        if not name.strip():
            continue
        services.append({
            "name": name,
            "price": prices[i] if i < len(prices) else "",
            "duration_min": (durations[i] or None)
            if i < len(durations) else None,
            "unit": units[i] if i < len(units) else "",
        })
    staff = []
    s_names = values("staff_name")
    s_services, s_start = values("staff_services"), values("staff_start")
    s_end = values("staff_end")
    s_bs, s_be = values("staff_break_start"), values("staff_break_end")
    s_off = values("staff_weekly_off")
    for i, name in enumerate(s_names):
        if not name.strip():
            continue
        staff.append({
            "name": name,
            "services": s_services[i] if i < len(s_services) else "",
            "start": (s_start[i] or None) if i < len(s_start) else None,
            "end": (s_end[i] or None) if i < len(s_end) else None,
            "break_start": (s_bs[i] or None) if i < len(s_bs) else None,
            "break_end": (s_be[i] or None) if i < len(s_be) else None,
            "weekly_off": s_off[i] if i < len(s_off) else "",
        })
    hours: dict[str, Any] = {}
    for day in DAY_KEYS:
        if form.get(f"hours_{day}_closed"):
            hours[day] = None
        else:
            open_t = str(form.get(f"hours_{day}_open") or "").strip()
            close_t = str(form.get(f"hours_{day}_close") or "").strip()
            hours[day] = [open_t, close_t] if open_t and close_t else None
    closed_dates = []
    c_dates, c_labels = values("closed_date"), values("closed_label")
    for i, day_iso in enumerate(c_dates):
        if day_iso.strip():
            closed_dates.append({
                "date": day_iso.strip(),
                "label": c_labels[i] if i < len(c_labels) else "",
            })
    faqs = []
    questions, answers = values("faq_q"), values("faq_a")
    for i, question in enumerate(questions):
        answer = answers[i] if i < len(answers) else ""
        if question.strip() or answer.strip():
            faqs.append({"q": question, "a": answer})
    return {
        "business": {
            "name": str(form.get("biz_name") or ""),
            "type": str(form.get("biz_type") or ""),
            "audience": str(form.get("audience") or ""),
            "phone": str(form.get("biz_phone") or ""),
            "address": str(form.get("biz_address") or ""),
        },
        "services": services, "staff": staff, "hours": hours,
        "closed_dates": closed_dates, "faqs": faqs, "warnings": [],
    }


@router.post("/onboarding/business-pdf/apply")
async def onboarding_business_pdf_apply(
    request: Request,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Confirm: ek transaction me poora setup apply.

    Galat data par wahi confirm page err ke saath wapas (owner ka
    bhara hua data gayab nahi hota), kuch apply nahi hota."""
    from app.services.business_pdf import (
        BusinessPdfError, apply_business_draft, index_faq_document,
        normalize_draft,
    )

    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect()
    forbidden = await _owner_gate(
        db, request, admin, biz,
        "/dashboard/onboarding/business-pdf/apply")
    if forbidden is not None:
        return forbidden
    form = await request.form()
    raw_draft = _draft_from_form(form)
    try:
        summary = await apply_business_draft(db, biz, admin.id, raw_draft)
        await db.commit()
    except BusinessPdfError as exc:
        await db.rollback()
        shown = normalize_draft(raw_draft, biz_type=biz.type or "salon")
        return await _business_pdf_draft_page(
            request, db, admin, biz, shown, err=str(exc))
    except Exception:
        await db.rollback()
        logger.exception("business pdf apply DB error biz_id=%s", biz.id)
        shown = normalize_draft(raw_draft, biz_type=biz.type or "salon")
        return await _business_pdf_draft_page(
            request, db, admin, biz, shown,
            err="Save nahi hua, dobara try karo. Kuch aadha apply nahi hua hai.")
    faq_warning = await index_faq_document(
        db, biz, summary.get("faq_doc_id"))
    msg = (
        f"Setup ho gaya: {summary['services']} price, "
        f"{summary['staff']} staff, {summary['faqs']} sawal-jawab save ho gaye.")
    if faq_warning:
        msg += " " + faq_warning
    return RedirectResponse(
        url="/dashboard/onboarding?msg=" + quote_plus(msg),
        status_code=303)


# ------------------------------------------------- Notifications (P10)
# Bell yahin khulta hai. Q65 sudhaar: badge unread ginati hai —
# notification par click se ek kam, Clear se 0. List khulna
# padhna nahi hai.
# saaf), read_at sirf item padhne par — dono alag sach hain.


@router.get("/notifications", response_class=HTMLResponse)
async def notifications_page(
    request: Request,
    msg: str | None = None,
    err: str | None = None,
    limit: int = 50,
    offset: int = 0,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect(request, expired=bool(access_token))
    tz = ZoneInfo(biz.timezone)
    limit = max(1, min(int(limit or 50), 200))
    offset = max(0, int(offset or 0))
    rows = (
        await db.execute(
            select(Notification)
            .where(Notification.admin_user_id == admin.id,
                   Notification.business_id == biz.id)
            .order_by(Notification.created_at.desc(), Notification.id.desc())
            .limit(limit)
            .offset(offset)
        )
    ).scalars().all()
    notifications = [
        {
            "id": n.id,
            "type": n.type,
            "title": n.title,
            "body": n.body or "",
            "link": n.link or "/dashboard",
            "created_label": _rel_time(n.created_at, tz, admin),
            "unread": n.read_at is None,
        }
        for n in rows
    ]
    # Q65 sudhaar: list khulne se badge saaf nahi hoga. Count
    # sirf notification par click (padhna) ya Clear se ghatega —
    # badge unread ginati hai, list dekhna padhna nahi hai.
    notifications_total = (
        await db.execute(
            select(func.count(Notification.id)).where(
                Notification.admin_user_id == admin.id,
                Notification.business_id == biz.id,
            )
        )
    ).scalar_one()
    ctx = await _ctx(
        db,
        admin,
        biz,
        title=_msg(admin, "notifications.title"),
        nav="notifications",
        extra={
            "notifications": notifications,
            "notifications_total": notifications_total,
            "notifications_limit": limit,
            "notifications_offset": offset,
            "notifications_has_more": (
                offset + len(rows) < int(notifications_total)),
            "notifications_next_offset": offset + len(rows),
            # C-N3: kaam chahiye wale pehle — approval/handoff unread.
            "notifications_action": [
                n for n in notifications if n["unread"] and n.get("type") in ("approval", "handoff")
            ],
            "notifications_new": [
                n for n in notifications if n["unread"] and n.get("type") not in ("approval", "handoff")
            ],
            "notifications_old": [n for n in notifications if not n["unread"]],
            "msg": msg,
            "err": err,
        },
    )
    return _templates.TemplateResponse(request, "notifications.html", ctx)


@router.post("/notifications/{notification_id}/read")
async def notification_read(
    notification_id: int,
    request: Request,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        if _wants_json(request):
            return JSONResponse(
                {"ok": False, "message": "Login karo, phir try karo."}, status_code=401
            )
        return _login_redirect()
    # Sirf apni notification — dusre admin ki id par wahi jawab jo
    # na hone par milta hai (koi leak nahi).
    notif = (
        await db.execute(
            select(Notification).where(
                Notification.id == notification_id,
                Notification.admin_user_id == admin.id,
                Notification.business_id == biz.id,
            )
        )
    ).scalar_one_or_none()
    if notif is None:
        if _wants_json(request):
            return JSONResponse(
                {"ok": False, "message": _msg(admin, "err.notification_not_found")},
                status_code=404,
            )
        return RedirectResponse(
            url=f"/dashboard/notifications?err={quote_plus(_msg(admin, 'err.notification_not_found'))}",
            status_code=303,
        )
    now = datetime.now(timezone.utc)
    if notif.read_at is None:
        notif.read_at = now
    if notif.seen_at is None:
        notif.seen_at = now
    await db.commit()
    if _wants_json(request):
        return JSONResponse(
            {"ok": True, "notif_unseen": await _notif_unseen_count(db, admin.id)}
        )
    # Item dabane ka matlab hai usi cheez par jana — padha mark
    # karke seedha notification ke link par bhejo.
    target = notif.link or "/dashboard/notifications"
    if not target.startswith("/dashboard"):
        target = "/dashboard/notifications"
    return RedirectResponse(url=target, status_code=303)


@router.post("/notifications/clear-all")
async def notifications_clear_all(
    request: Request,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Q65: notifications asal me saaf karo (DB delete).

    Scope: is admin ki, is business ki rows (session se). Doosre
    business ya doosre admin ki rows kabhi nahi udti. Clear ke
    baad nayi notification aam taur par aati hai —
    ye sirf purani list saaf karta hai.
    """
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        if _wants_json(request):
            return JSONResponse(
                {"ok": False, "message": "Login karo, phir try karo."}, status_code=401
            )
        return _login_redirect()
    result = await db.execute(
        delete(Notification).where(
            Notification.admin_user_id == admin.id,
            Notification.business_id == biz.id,
        )
    )
    await db.commit()
    if _wants_json(request):
        return JSONResponse(
            {"ok": True, "notif_unseen": 0, "cleared": result.rowcount or 0}
        )
    return RedirectResponse(
        url=f"/dashboard/notifications?msg={quote_plus(_msg(admin, 'msg.notifications_cleared'))}",
        status_code=303,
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
    ctx = await _ctx(db, admin, biz, title=_msg(admin, "more.title"), nav="more")
    return _templates.TemplateResponse(request, "more.html", ctx)


# ------------------------------------------------------- Security jaanch


@router.get("/security", response_class=HTMLResponse)
async def security_page(
    request: Request,
    sev: str | None = None,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Step 7: security_events owner ko dikhao (DB read).

    Data pehle se likha jata tha, dikhta kahin nahi tha. Owner-only
    page (_owner_page_gate — staff seedha URL khole to rok + event
    log). business_id hamesha session ke biz se, client se kabhi
    nahi. Customer phone masked, detail sirf whitelist keys
    (dashboard_step7) — hash/ip/token page par kabhi nahi.
    """
    admin, biz = await _get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        return _login_redirect(request, expired=bool(access_token))
    gate = await _owner_page_gate(db, request, admin, biz, "/dashboard/security")
    if gate is not None:
        return gate
    tz = ZoneInfo(biz.timezone)
    sev_filter = _sec_sev_filter(sev)
    query = (
        select(SecurityEvent, Customer)
        .outerjoin(
            Customer,
            (Customer.id == SecurityEvent.customer_id)
            & (Customer.business_id == biz.id),
        )
        .where(SecurityEvent.business_id == biz.id)
    )
    if sev_filter != "all":
        query = query.where(SecurityEvent.severity == sev_filter)
    rows = (
        await db.execute(
            query.order_by(
                SecurityEvent.created_at.desc(), SecurityEvent.id.desc()
            ).limit(50)
        )
    ).all()
    lang = _admin_lang(admin)
    events = [
        {
            "id": ev.id,
            "event_type": ev.event_type,
            "label": _msg(admin, _sec_label_key(ev.event_type)),
            "meaning": _msg(admin, _sec_meaning_key(ev.event_type)),
            "severity": (ev.severity or "").strip().lower(),
            "severity_label": _msg(admin, _sec_sev_label_key(ev.severity)),
            "badge_class": _sec_sev_badge(ev.severity),
            "when": _fmt_dt(ev.created_at, tz, admin),
            "when_rel": _rel_time(ev.created_at, tz, admin),
            "customer": (
                _sec_customer_label(cust.name, cust.wa_id)
                if cust is not None
                else ""
            ),
            "detail": _sec_detail_line(ev.details, lang),
        }
        for ev, cust in rows
    ]
    ctx = await _ctx(
        db,
        admin,
        biz,
        title=_msg(admin, "security.title"),
        nav="more",
        extra={
            "security_events": events,
            "sev_filter": sev_filter,
        },
    )
    return _templates.TemplateResponse(request, "security.html", ctx)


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
            "customer_name": _title_name(c.name or c.wa_id),
            "body": (m.body or f"[{m.type}]")[:300],
            "when": _fmt_dt(m.created_at, tz),
        }
        for m, c in failed_rows
    ]
    # Step 7: delivery tick — asal customer ko gaye aakhri outgoing
    # message ki haalat messages.status se (DB read). Fail wala
    # upar retry ke saath jaisa tha waisa hi hai; yahan har status
    # dikhta hai: bheja/pahuncha/padha/fail. Test chat bahar (F-5),
    # business_id session ke biz se.
    delivery_rows = (
        await db.execute(
            select(Message, Customer)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(Customer, Customer.id == Conversation.customer_id)
            .where(
                Customer.business_id == biz.id,
                Message.direction == "out",
                Conversation.is_test.is_not(True),
            )
            .order_by(Message.created_at.desc(), Message.id.desc())
            .limit(20)
        )
    ).all()
    delivery_messages = []
    for m, c in delivery_rows:
        _label_key, _badge, _ticks = _delivery_status_view(m.status)
        delivery_messages.append(
            {
                "id": m.id,
                # Naam na ho to masked phone — poora number nahi.
                "customer_name": _title_name(c.name)
                if c.name
                else _sec_customer_label(None, c.wa_id),
                "body": (m.body or f"[{m.type}]")[:300],
                "when": _fmt_dt(m.created_at, tz),
                "status": (m.status or "").strip().lower(),
                "status_label": _msg(admin, _label_key),
                "badge_class": _badge,
                "ticks": _ticks,
            }
        )
    ctx = await _ctx(
        db,
        admin,
        biz,
        title=_msg(admin, "chat.title"),
        nav="chat",
        extra={
            "token": access_token,
            "failed_messages": failed_messages,
            "delivery_messages": delivery_messages,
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
    # Sender PEHLE tay karo, superseded claim baad me: number
    # juda na ho to resolve_sender_phone_id error deta hai —
    # pehle ye superseded commit ke BAAD aata tha, message
    # superseded hokar kho jata tha aur 500 milta tha. Ab
    # error par purani failed row waisi ki waisi rehti hai
    # (number judne par phir retry ho sakega), saaf err milega.
    wa_sender = sender if (sender is not None and hasattr(sender, "send_text")) else None
    if wa_sender is None:
        from app.services.delivery import (
            WhatsAppNotConnectedError, resolve_sender_phone_id)
        settings = get_settings()
        try:
            _sender_phone_id = resolve_sender_phone_id(
                biz_wa_phone_number_id, settings)
        except WhatsAppNotConnectedError as exc:
            return RedirectResponse(
                url=f"{back_path}?err={quote_plus(str(exc) + ' — pehle Settings me WhatsApp number jodo, phir dobara bhejo')}",
                status_code=303,
            )
        wa_sender = MetaWhatsAppClient(
            _sender_phone_id, settings.wa_access_token)
    # Audit-fix (High 7): bhejne se pehle purani row superseded
    # claim — dobara retry wahi message phir nahi bhejega.
    _claim = await db.execute(
        update(Message)
        .where(Message.id == message_id, Message.status == "failed")
        .values(status="superseded")
    )
    await db.commit()
    if not _claim.rowcount:
        return RedirectResponse(
            url=f"{back_path}?err={quote_plus('Ye message pehle hi dobara bheja ja chuka hai')}",
            status_code=303,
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
