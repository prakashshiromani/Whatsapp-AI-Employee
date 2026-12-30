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
- n8n payload me customer phone masked — ek hi apvaad: Sheets
  sync (route="sync") ke sheet_row me poora number, owner ke
  faisle se (25 Dec 2026, spec-step6-part2.md §8). Alert, lead
  aur report me masked hi.
- Webhook URL sirf env se aata hai (client se kabhi nahi);
  yahan sirf uski jaanch hai (SSRF rok).
"""
from __future__ import annotations

import hashlib
import re
from datetime import date, datetime, timedelta, timezone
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
QUEUE_KINDS = ("booking_reminder", "template_message", "n8n_webhook",
               "owner_whatsapp")
# Subah owner report ka default samay (business ke timezone me).
# Prakash ka faisla 25 Dec 2026: subah 9 baje Asia/Kolkata.
# Env OWNER_REPORT_HOUR se badal sakta hai.
OWNER_REPORT_HOUR = 9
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
    skip_not_confirmed / skip_disabled / skip_too_late / skip_past

    Reminder marketing nahi hai (Shivam ka faisla): STOP/opt-out se
    sirf marketing band hota hai, booking reminder jaata rahega.
    Isliye opted_out yahan jaan-boojh kar nahi dekha jata.
    """
    now = _aware(now)
    starts_at = _aware(starts_at)
    if status != "confirmed":
        return "skip_not_confirmed"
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


# M6 Step 6 part 2 (IN-02/03/04): booking ke har event ka alag
# dedupe. Created/cancelled ek booking par ek hi baar; reschedule
# har naye samay par ek baar (purana samay Sheet/Calendar me
# update hoga, duplicate event nahi banega).
N8N_BOOKING_EVENTS = ("booking_created", "booking_cancelled",
                      "booking_rescheduled")
N8N_ROUTES = ("owner_alert", "sync", "lead")


def n8n_sync_dedupe_key(event: str, appointment_id: int,
                        starts_at: datetime | None = None) -> str:
    if event == "booking_rescheduled" and starts_at is not None:
        stamp = _aware(starts_at).astimezone(timezone.utc).strftime(
            "%Y%m%dT%H%M%SZ")
        return f"n8n:sync:{event}:{int(appointment_id)}:{stamp}"
    return f"n8n:sync:{event}:{int(appointment_id)}"


def n8n_lead_dedupe_key(lead_id: int) -> str:
    return f"n8n:lead_created:{int(lead_id)}"


def webhook_url_for_route(settings: Any, route: str) -> str:
    """Route -> env webhook URL. URL sirf env se (SSRF usool wahi);
    anjaan route par khaali — galat jagah event kabhi nahi jayega."""
    attr = {
        "owner_alert": "n8n_webhook_url",
        "sync": "n8n_sync_webhook_url",
        "lead": "n8n_lead_webhook_url",
    }.get(route or "")
    if not attr:
        return ""
    return str(getattr(settings, attr, "") or "")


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


def _sheet_datetime_label(starts_at: datetime, tz_name: str) -> str:
    """Sheet ke starts_at column ka format: din-mahina-saal, phir
    samay — Prakash ka manga format (26 Dec 2026). ISO UTC
    (2026-12-27T06:30:00+00:00) Sheet me padha nahi jata tha.
    Calendar/payload ke machine fields ISO hi rehte hain."""
    try:
        tz = ZoneInfo(tz_name or "Asia/Kolkata")
    except Exception:
        tz = ZoneInfo("Asia/Kolkata")
    local = _aware(starts_at).astimezone(tz)
    return local.strftime("%d-%m-%Y %I:%M %p")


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
    event: str = "booking_created",
    ends_at: datetime | None = None,
    status: str = "confirmed",
    old_starts_at: datetime | None = None,
    route: str = "owner_alert",
) -> dict[str, Any]:
    """n8n booking event ka payload — phone masked, Sheet apvaad.

    Prakash ka faisla (25 Dec 2026, spec-step6-part2.md §8): Sheet
    owner ki apni hai aur use customer ko call karna hota hai, isliye
    sirf sync route ke sheet_row me poora number jata hai. Baaki har
    jagah masked hi: owner alert payload me poora number kahin nahi
    (sheet_row ka phone bhi masked), Calendar title/description
    masked, lead alert aur subah report masked. Sheet share karne
    par number dikhega — ye chetaavni spec me hai.

    Ek hi payload teen kaam: owner alert text (part 1 wala
    workflow, fields wahi), Sheets sync (sheet_row), Calendar
    (calendar). Event booking_created / booking_cancelled /
    booking_rescheduled; reschedule par old_starts_at bhi jata hai
    taaki n8n purana Calendar event dhoondh kar badal sake.
    """
    if event not in N8N_BOOKING_EVENTS:
        event = "booking_created"
    if route not in N8N_ROUTES:
        route = "owner_alert"
    day, clock = _local_label(starts_at, tz_name)
    ends = ends_at or starts_at
    _eday, eclock = _local_label(ends, tz_name)
    cust = clean_text(customer_name, 60) or "Customer"
    svc = clean_text(service_name, 80)
    staff = clean_text(staff_name, 60)
    masked = mask_phone(customer_wa_id)
    # Poora number sirf Sheet sync ke liye (route="sync"); alert
    # route par sheet_row me bhi masked hi jata hai taaki poora
    # number alert workflow tak pahunche hi nahi.
    full_phone = re.sub(r"\D", "", customer_wa_id or "")
    sheet_phone = full_phone if route == "sync" else masked
    price = int(price_inr) if price_inr is not None else None
    payload: dict[str, Any] = {
        "event": event,
        "route": route,
        "appointment_id": int(appointment_id),
        "business_id": int(business_id),
        "business_name": clean_text(business_name, 80),
        "customer_name": cust,
        "customer_phone_masked": masked,
        "service_name": svc,
        "staff_name": staff,
        "starts_at": _aware(starts_at).astimezone(timezone.utc).isoformat(),
        "ends_at": _aware(ends).astimezone(timezone.utc).isoformat(),
        "starts_label": f"{day}, {clock}",
        "ends_label": eclock,
        "timezone": tz_name or "Asia/Kolkata",
        "price_inr": price,
        "status": clean_text(status, 20) or "confirmed",
        "dashboard_path": "/dashboard/bookings",
        # IN-03 Sheets sync: ek row, columns spec me bandhe hain.
        # booking_id hi Sheet me match key hai (update ke liye).
        "sheet_row": {
            "booking_id": int(appointment_id),
            "customer": cust,
            "phone": sheet_phone,
            "service": svc,
            "staff": staff,
            "date_time": f"{day}, {clock}",
            "starts_at": _sheet_datetime_label(starts_at, tz_name),
            "price_inr": price,
            "status": clean_text(status, 20) or "confirmed",
        },
        # IN-04 Calendar: title service + customer, samay slot ka.
        # calendar_event_key booking_id se bandha hai — n8n isi se
        # purana event dhoondh kar update/delete karega.
        "calendar": {
            "calendar_event_key": f"wa-booking-{int(appointment_id)}",
            "title": f"{svc} — {cust}",
            "start": _aware(starts_at).astimezone(timezone.utc).isoformat(),
            "end": _aware(ends).astimezone(timezone.utc).isoformat(),
            "timezone": tz_name or "Asia/Kolkata",
            "description": (
                f"Staff: {staff}. Phone: {masked}. "
                f"Booking ID: {int(appointment_id)}. "
                f"Status: {clean_text(status, 20) or 'confirmed'}."
            ),
        },
    }
    if old_starts_at is not None:
        oday, oclock = _local_label(old_starts_at, tz_name)
        payload["old_starts_at"] = _aware(old_starts_at).astimezone(
            timezone.utc).isoformat()
        payload["old_starts_label"] = f"{oday}, {oclock}"
    return payload


def n8n_lead_payload(
    *,
    lead_id: int,
    business_id: int,
    business_name: str,
    customer_name: str | None,
    customer_wa_id: str,
    interest: str | None,
    score: str | None,
    stage: str,
) -> dict[str, Any]:
    """IN-02 naya lead alert payload — phone masked, interest saaf
    bandha hua (customer ka likha text n8n tak jata hai, lambai cap
    aur control characters saaf)."""
    return {
        "event": "lead_created",
        "route": "lead",
        "lead_id": int(lead_id),
        "business_id": int(business_id),
        "business_name": clean_text(business_name, 80),
        "customer_name": clean_text(customer_name, 60) or "Customer",
        "customer_phone_masked": mask_phone(customer_wa_id),
        "interest": clean_text(interest, 200),
        "score": clean_text(score, 10) or "warm",
        "stage": clean_text(stage, 20) or "new",
        "dashboard_path": "/dashboard/leads",
    }


def owner_number_from(business_owner_wa_id: Any, env_number: Any) -> str:
    """Owner ka WhatsApp number — pehle business settings
    (Business.owner_wa_id), warna env OWNER_WHATSAPP_NUMBER
    (demo fallback). Client se kabhi nahi aata. Galat/chhota
    number khaali maana jata hai taaki message galat jagah na jaye;
    queue intezaar karegi aur bell bajegi (delivery.py)."""
    for raw in (business_owner_wa_id, env_number):
        digits = re.sub(r"\D", "", str(raw or ""))
        if 10 <= len(digits) <= 15:
            return digits
    return ""


def decide_owner_whatsapp(
    *, owner_number: str, window_open: bool, template_configured: bool,
) -> str:
    """Owner ko WhatsApp bhejne ka faisla — reminder wala usool:
    wait_owner_number / send_text / send_template /
    awaiting_template. Window band + template nahi = message
    queue me intezaar, girta nahi."""
    if not owner_number:
        return "wait_owner_number"
    if window_open:
        return "send_text"
    if template_configured:
        return "send_template"
    return "awaiting_template"


def owner_lead_dedupe_key(lead_id: int) -> str:
    """Ek lead = ek WhatsApp alert, sweep kitni bhi baar chale."""
    return f"wa:lead_created:{int(lead_id)}"


def owner_report_dedupe_key(business_id: int, day: date) -> str:
    """Ek business + ek din = ek subah report."""
    return f"wa:morning_report:{int(business_id)}:{day.isoformat()}"


def report_due_day(
    now: datetime, tz_name: str, hour: int = OWNER_REPORT_HOUR,
) -> date | None:
    """Report kab queue ho: business ke local samay me subah ke
    ghante ke baad, usi din ke liye. Sweep der se chale (laptop
    band, Render soya) to bhi usi din ki report jayegi — dedupe
    din se bandha hai, duplicate nahi. Ghanta bandha 0..23."""
    try:
        tz = ZoneInfo(tz_name or "Asia/Kolkata")
    except Exception:
        tz = ZoneInfo("Asia/Kolkata")
    local = _aware(now).astimezone(tz)
    due_hour = max(0, min(23, int(hour)))
    if local.hour < due_hour:
        return None
    return local.date()


def lead_alert_text(
    *,
    business_name: str,
    customer_name: str | None,
    customer_wa_id: str,
    interest: str | None,
    score: str | None,
    lead_id: int,
) -> str:
    """Owner ko WhatsApp par naya lead alert — important words
    bold, customer phone masked (Sheet wala poora number yahan
    nahi; scope sirf Sheet tha)."""
    name = clean_text(customer_name, 60) or "Customer"
    interest_text = clean_text(interest, 200)
    lines = [
        f"*Naya lead!* {clean_text(business_name, 80)}",
        f"Customer: *{name}* [{clean_text(score, 10) or 'warm'}]",
    ]
    if interest_text:
        lines.append(f"Interest: {interest_text}")
    lines.append(
        f"Phone: {mask_phone(customer_wa_id)} | Lead ID: {int(lead_id)}")
    lines.append("Dashboard me Leads khol kar dekho.")
    return "\n".join(lines)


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
