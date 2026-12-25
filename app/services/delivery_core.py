"""M6 Step 6 pure core — reminder/template/n8n ke faisle, bina DB.

Ye file jaan-boojh kar pure hai (koi SQLAlchemy/httpx import nahi):
faisla wala hissa VM par bhi test hota hai, DB wala hissa
app/services/delivery.py me hai. MCP core/tools wala hi pattern.

Usool (locked, spec-step6.md):
- Ek booking = ek reminder (dedupe_key DB unique hai).
- Opted-out customer ko reminder nahi.
- 24h window khula ho to free-form text, band ho to template;
  template configured na ho to queue me intezaar — message girta
  nahi, dashboard jhootha vaada nahi karta.
- n8n payload me customer phone hamesha masked.
- Webhook URL sirf env se aata hai (client se kabhi nahi);
  yahan sirf uski jaanch hai (SSRF rok).
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

# Default: booking se 3 ghante pehle. Wajah spec-step6.md §3 me hai
# (same-day booking par window khula milne ka chance zyada, template
# kharcha kam). Business settings['reminder']['lead_hours'] se badal
# sakta hai, env REMINDER_LEAD_HOURS uska default hai.
DEFAULT_LEAD_HOURS = 3
MIN_LEAD_HOURS = 1
MAX_LEAD_HOURS = 72
# Booking se itna kam samay bacha ho to reminder nahi jayega —
# confirmation ke turant baad wahi baat dohrana spam lagega.
MIN_GAP = timedelta(minutes=30)

# Queue row ki haalat (delivery_queue.status check constraint).
QUEUE_STATUSES = (
    "pending", "processing", "awaiting_template",
    "sent", "failed", "skipped",
)
QUEUE_KINDS = ("booking_reminder", "template_message", "n8n_webhook")
MAX_ATTEMPTS = 5

_BLOCKED_HOSTS = {
    "169.254.169.254",          # cloud metadata (AWS/GCP/Azure)
    "metadata.google.internal",
    "metadata.goog",
}
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _aware(dt: datetime) -> datetime:
    """Naive datetime ko UTC maano (DB timestamptz hamesha aware deta
    hai; ye sirf test/haath ke input ki suraksha hai)."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def lead_hours_from_settings(settings: Any, env_default: int) -> int:
    """Business settings se lead hours, hamesha 1..72 me bandha.

    Settings JSONB owner-side hai, phir bhi galat value (500, "abc")
    par sweep nahi rukega — clamp ya env default.
    """
    raw: Any = None
    if isinstance(settings, dict):
        reminder = settings.get("reminder")
        if isinstance(reminder, dict):
            raw = reminder.get("lead_hours")
    try:
        value = int(raw) if raw is not None else int(env_default)
    except (TypeError, ValueError):
        value = int(env_default) if str(env_default).strip() else DEFAULT_LEAD_HOURS
    return max(MIN_LEAD_HOURS, min(MAX_LEAD_HOURS, value))


def reminder_enabled_from_settings(settings: Any) -> bool:
    """Settings page ka maujooda 'reminder' toggle (ai.reminder).

    Pehle ye toggle sirf DB me save hota tha, peeche kuch hota nahi
    tha (List A). Step 6 se yahi toggle asal reminder chalata hai.
    Default chalu (dashboard default bhi True hai).
    """
    if isinstance(settings, dict):
        ai = settings.get("ai")
        if isinstance(ai, dict) and "reminder" in ai:
            return bool(ai.get("reminder"))
    return True


def decide_reminder(
    *,
    now: datetime,
    starts_at: datetime,
    lead_hours: int,
    status: str,
    opted_out: bool,
    reminder_enabled: bool,
    window_open: bool,
    template_configured: bool,
) -> str:
    """Ek booking ke reminder ka faisla — ek shabd me.

    wait / send_text / send_template / awaiting_template /
    skip_opt_out / skip_not_confirmed / skip_disabled /
    skip_too_late / skip_past
    """
    now = _aware(now)
    starts_at = _aware(starts_at)
    if status != "confirmed":
        return "skip_not_confirmed"
    if opted_out:
        return "skip_opt_out"
    if not reminder_enabled:
        return "skip_disabled"
    if starts_at <= now:
        return "skip_past"
    if starts_at - now < MIN_GAP:
        return "skip_too_late"
    if now < starts_at - timedelta(hours=int(lead_hours)):
        return "wait"
    if window_open:
        return "send_text"
    if template_configured:
        return "send_template"
    return "awaiting_template"


def reminder_dedupe_key(appointment_id: int, starts_at: datetime) -> str:
    """Ek booking + ek samay = ek reminder.

    Reschedule par starts_at badalta hai, isliye nayi key banti hai;
    purani queue row process hote samay stale pakdi jaakar skip
    hogi (delivery.py re-check). Samay UTC me bandha hai taaki
    IST/UTC likhne se key na badle.
    """
    stamp = _aware(starts_at).astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"reminder:{int(appointment_id)}:{stamp}"


def n8n_dedupe_key(appointment_id: int) -> str:
    return f"n8n:booking_created:{int(appointment_id)}"


def template_dedupe_key(conversation_id: int, body: str) -> str:
    """Window-band reply queue me ek hi baar — worker retry par
    wahi text dobara queue nahi hoga."""
    digest = hashlib.sha256((body or "").encode("utf-8")).hexdigest()[:24]
    return f"template:{int(conversation_id)}:{digest}"


def mask_phone(value: str) -> str:
    digits = re.sub(r"\D", "", value or "")
    if len(digits) < 4:
        return "***"
    return f"***{digits[-4:]}"


def clean_text(value: Any, cap: int = 200) -> str:
    text = _CONTROL_RE.sub("", str(value or "")).strip()
    return text[:cap]


def _local_label(starts_at: datetime, tz_name: str) -> tuple[str, str]:
    try:
        tz = ZoneInfo(tz_name or "Asia/Kolkata")
    except Exception:
        tz = ZoneInfo("Asia/Kolkata")
    local = _aware(starts_at).astimezone(tz)
    day = local.strftime("%d %b").lstrip("0")
    clock = local.strftime("%I:%M %p").lstrip("0")
    return day, clock


def reminder_text(
    *,
    business_name: str,
    customer_name: str | None,
    service_name: str,
    staff_name: str,
    starts_at: datetime,
    tz_name: str,
) -> str:
    """24h window ke andar jane wala free-form reminder.

    Important words bold hain (service, samay) — Prakash ka pakka
    usool. Koi price/discount nahi: reminder me paisa ghusana
    grounding ka naya raasta kholega, zaroorat nahi.
    """
    day, clock = _local_label(starts_at, tz_name)
    name = clean_text(customer_name, 60)
    greeting = f"Namaste {name}! " if name else "Namaste! "
    return (
        f"{greeting}*{clean_text(business_name, 80)}* se reminder hai — "
        f"aapki *{clean_text(service_name, 80)}* booking "
        f"*{day}, {clock}* par hai"
        + (f" ({clean_text(staff_name, 60)} ke saath)" if staff_name else "")
        + ". Samay par pahunch jaiye. Badalna ho to yahin message kar dijiye."
    )


def sanitize_template_param(value: Any) -> str:
    """Meta template parameter ke usool: newline/tab nahi, khaali
    nahi, lambai bandhi. Template naam kabhi yahan se nahi aata —
    wo env se hai, injection ka raasta band."""
    text = re.sub(r"[\r\n\t]+", " ", str(value or ""))
    text = _CONTROL_RE.sub("", text).strip()
    text = re.sub(r" {2,}", " ", text)
    return text[:1024] or "-"


def reminder_template_params(
    *,
    customer_name: str | None,
    service_name: str,
    starts_at: datetime,
    tz_name: str,
    business_name: str,
) -> list[str]:
    """Approved template ke {{1}}..{{4}} — kram spec-step6.md §4 me
    bandha hai, Meta par template banate samay yahi kram rakhna hai:
    1 customer naam, 2 service, 3 din+samay, 4 business naam."""
    day, clock = _local_label(starts_at, tz_name)
    return [
        sanitize_template_param(customer_name or "Customer"),
        sanitize_template_param(service_name),
        sanitize_template_param(f"{day}, {clock}"),
        sanitize_template_param(business_name),
    ]


def n8n_booking_payload(
    *,
    appointment_id: int,
    business_id: int,
    business_name: str,
    customer_name: str | None,
    customer_wa_id: str,
    service_name: str,
    staff_name: str,
    starts_at: datetime,
    tz_name: str,
    price_inr: int | None,
) -> dict[str, Any]:
    """n8n owner alert ka payload — phone hamesha masked.

    Poora number n8n (owner ka apna tool) me bhi nahi jata: workflow
    export/screenshot me number leak hone ka raasta band. Owner ko
    asal number dashboard/WhatsApp par milta hai.
    """
    day, clock = _local_label(starts_at, tz_name)
    return {
        "event": "booking_created",
        "appointment_id": int(appointment_id),
        "business_id": int(business_id),
        "business_name": clean_text(business_name, 80),
        "customer_name": clean_text(customer_name, 60) or "Customer",
        "customer_phone_masked": mask_phone(customer_wa_id),
        "service_name": clean_text(service_name, 80),
        "staff_name": clean_text(staff_name, 60),
        "starts_at": _aware(starts_at).astimezone(timezone.utc).isoformat(),
        "starts_label": f"{day}, {clock}",
        "timezone": tz_name or "Asia/Kolkata",
        "price_inr": int(price_inr) if price_inr is not None else None,
        "dashboard_path": "/dashboard/bookings",
    }


def validate_webhook_url(url: str) -> tuple[bool, str]:
    """Env wale webhook URL ki jaanch (SSRF rok).

    URL sirf operator (env) deta hai, client kabhi nahi — isliye
    localhost/private IP chalta hai (n8n local Docker asal istemal
    hai). Phir bhi: scheme sirf http/https, userinfo nahi, cloud
    metadata host kabhi nahi. Redirect delivery.py me band hai.
    """
    raw = (url or "").strip()
    if not raw:
        return False, "khaali"
    try:
        parts = urlsplit(raw)
    except ValueError:
        return False, "galat_url"
    if parts.scheme not in ("http", "https"):
        return False, "scheme"
    if parts.username or parts.password:
        return False, "userinfo"
    host = (parts.hostname or "").lower()
    if not host:
        return False, "host_nahi"
    if host in _BLOCKED_HOSTS:
        return False, "metadata_host"
    return True, "ok"


def backoff_seconds(attempt: int) -> int:
    """Retry ki der: 1m, 5m, 15m, 1h cap. Tez retry se n8n/Meta
    par bheed nahi, aur booking ka kaam kabhi ispar rukta nahi."""
    table = {1: 60, 2: 300, 3: 900, 4: 1800}
    return table.get(int(attempt), 3600)
