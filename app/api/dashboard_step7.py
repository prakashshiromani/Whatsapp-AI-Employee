"""M6 Step 7 dashboard pure core — security page + delivery tick +
memory toggle ke faisle, bina DB.

Ye file jaan-boojh kar pure hai (koi FastAPI/SQLAlchemy import nahi):
label/detail/mask wala hissa VM par bhi test hota hai, DB wala hissa
app/api/dashboard.py me hai. delivery_core/mcp core wala hi pattern.

Usool:
- Security detail me sirf whitelist keys dikhti hain. username_hash,
  ip, token jaisi cheez kabhi page par nahi aati.
- Customer phone hamesha masked (***1234) — poora number kabhi nahi.
- Memory toggle default OFF hai: owner Settings se chalu kare tabhi
  settings['ai']['memory'] True hoga. Engine hissa yahi contract
  padhta hai — key gayab ho to memory band samjho.
- Delivery status DB ka sach hai (messages.status): sent/delivered/
  read/failed; status khaali ho to "pata nahi", andaza nahi.
"""
from __future__ import annotations

import re
from typing import Any

from app.i18n import translate
from app.services.delivery_core import mask_phone

# security_events.event_type check constraint ke saare type
# (app/db/models.py ck_security_events_type). Naya type DB me jude
# to yahan + i18n me label/meaning jodna hoga, warna page par
# "security.ev_<type>" key khud dikhegi (galti turant pakdi jayegi).
SECURITY_EVENT_TYPES: tuple[str, ...] = (
    "auth_failure",
    "rate_limit",
    "injection_attempt",
    "grounding_fail",
    "window_violation",
    "idempotency_collision",
    "provider_fail",
    "price_draft_confirmed",
    "business_type_changed",
    "approval_decided",
    "owner_alert",
    "mcp_auth_failure",
    "mcp_tool_call",
    "mcp_write",
    "reminder_sent",
    "n8n_alert",
)

SEVERITIES: tuple[str, ...] = ("high", "medium", "low")

_SEVERITY_BADGE = {
    "high": "cancel",
    "medium": "pend",
    "low": "cold",
}

# Detail whitelist: key -> i18n label key. Is list ke bahar ki key
# (username_hash, ip, payload, token...) page par kabhi nahi aati.
_DETAIL_LABEL_KEYS: dict[str, str] = {
    "endpoint": "security.detail_endpoint",
    "action": "security.detail_action",
    "decision": "security.detail_decision",
    "kind": "security.detail_kind",
    "stage": "security.detail_stage",
    "channel": "security.detail_channel",
    "event": "security.detail_event",
    "filename": "security.detail_file",
    "limit": "security.detail_limit",
    "http": "security.detail_http",
    "appointment_id": "security.detail_appointment",
    "approval_id": "security.detail_approval",
    "doc_id": "security.detail_document",
    "message_id": "security.detail_message",
    "handoff_id": "security.detail_handoff",
    "conversation_id": "security.detail_conversation",
}

# Value me lamba phone-number jaisa ank dikhe to mask — whitelist
# value bhi galti se number le aaye to poora number page par na jaye.
_LONG_DIGITS_RE = re.compile(r"\d{7,}")


def security_event_label_key(event_type: str) -> str:
    return f"security.ev_{event_type}"


def security_event_meaning_key(event_type: str) -> str:
    return f"security.ev_{event_type}_sub"


def severity_badge_class(severity: str | None) -> str:
    return _SEVERITY_BADGE.get((severity or "").strip().lower(), "cold")


def severity_label_key(severity: str | None) -> str:
    sev = (severity or "").strip().lower()
    if sev not in SEVERITIES:
        sev = "low"
    return f"security.sev_{sev}"


def normalize_severity_filter(raw: str | None) -> str:
    """?sev= wala filter — sirf high/medium/low, baaki sab 'all'."""
    sev = (raw or "").strip().lower()
    return sev if sev in SEVERITIES else "all"


def _safe_detail_value(value: Any) -> str:
    if isinstance(value, (list, tuple)):
        text = ", ".join(str(v) for v in value[:5])
    elif isinstance(value, bool):
        text = "haan" if value else "nahi"
    else:
        text = str(value)
    text = " ".join(text.split())[:120]
    return _LONG_DIGITS_RE.sub(lambda m: mask_phone(m.group(0)), text)


def security_detail_line(details: Any, lang: str | None = None) -> str:
    """Event ki detail ek saaf line me — sirf whitelist keys.

    Koi whitelist key na ho to khaali string (page par line hi nahi
    dikhegi, jhoothi detail nahi banegi).
    """
    if not isinstance(details, dict):
        return ""
    parts: list[str] = []
    # 'invented' (grounding_fail ke bina-saboot number) alag se —
    # ye owner ke liye sabse kaam ki detail hai.
    invented = details.get("invented")
    if invented:
        label = translate(lang, "security.detail_invented")
        parts.append(f"{label}: {_safe_detail_value(invented)}")
    for key, label_key in _DETAIL_LABEL_KEYS.items():
        value = details.get(key)
        if value is None or value == "":
            continue
        parts.append(f"{translate(lang, label_key)}: {_safe_detail_value(value)}")
    return " · ".join(parts)


def customer_label(name: str | None, wa_id: str | None) -> str:
    """Customer ki pehchan page par: naam ho to naam + masked phone,
    naam na ho to sirf masked phone. Poora number kabhi nahi."""
    masked = mask_phone(wa_id or "")
    clean_name = " ".join((name or "").split())[:60]
    if clean_name:
        return f"{clean_name} ({masked})"
    return masked


# messages.status -> (i18n label key, badge class, tick nishan).
# Tick ke saath shabd bhi hai — rang akela signal kabhi nahi.
_DELIVERY_VIEWS: dict[str, tuple[str, str, str]] = {
    "sent": ("chat.delivery_sent", "cold", "✓"),
    "delivered": ("chat.delivery_delivered", "hand", "✓✓"),
    "read": ("chat.delivery_read", "ok", "✓✓"),
    "failed": ("chat.delivery_failed", "cancel", "✕"),
}


def delivery_status_view(status: str | None) -> tuple[str, str, str]:
    """Outgoing message ki haalat. Status khaali/anjaan ho to
    'pata nahi' — bheja/pahuncha ka andaza kabhi nahi."""
    return _DELIVERY_VIEWS.get(
        (status or "").strip().lower(),
        ("chat.delivery_unknown", "cold", ""),
    )


def memory_enabled_from_settings(settings: Any) -> bool:
    """Settings Memory toggle ka sach: settings['ai']['memory'].

    Default OFF — key gayab, settings khaali, ya value galat ho to
    memory band. Owner chalu kare tabhi True. Engine hisse ka
    contract yahi hai.
    """
    if isinstance(settings, dict):
        ai = settings.get("ai")
        if isinstance(ai, dict) and "memory" in ai:
            return bool(ai.get("memory"))
    return False
