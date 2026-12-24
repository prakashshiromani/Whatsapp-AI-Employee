"""M6 Step 5 — MCP server ka pure core (koi DB, koi SDK nahi).

Usool (locked core se):
- business_id KABHI client se nahi. Token server par business se
  bandha hai; identity server inject karta hai (dashboard session
  wala hi usool).
- Price truth services table hai; MCP koi price bana/badla nahi sakta.
- Read default hai. Write do gate se guzarta hai: token scope
  'write' + server env MCP_WRITE_ENABLED=1.
- Har tool call audit payload banata hai (SecurityEvent me jayega;
  event_type check-constraint migration spec-step5.md me hai).

Ye file pure hai taaki VM par bina DB/SDK test ho sake.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any, Callable

TOKEN_PREFIX = "wa_mcp_"
SCOPES = ("read", "write")
MAX_LIMIT = 100
DEFAULT_LIMIT = 50
MAX_TEXT = 200

# Client in keys ko bheje to seedha reject — identity server ki hai.
FORBIDDEN_ARG_KEYS = {
    "business_id", "business", "owner_id", "admin_id", "role",
    "price_inr", "price", "discount_inr", "discount",
}


class McpError(Exception):
    """Client ko dikhane layak galti (andar ki detail nahi)."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


# ------------------------------------------------------------------ token

def generate_token() -> str:
    """Naya token — owner ko ek baar dikhao, DB me sirf hash rakho."""
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def verify_token(token: str, stored_hash: str) -> bool:
    if not token or not token.startswith(TOKEN_PREFIX):
        return False
    return hmac.compare_digest(hash_token(token), stored_hash or "")


@dataclass(frozen=True)
class Identity:
    """Server-injected identity. Client isse bana nahi sakta."""

    business_id: int
    scopes: frozenset[str]
    token_label: str = "default"

    def can(self, scope: str) -> bool:
        return scope in self.scopes


def identity_from_settings(business_id: int, settings: dict | None,
                           token: str) -> Identity | None:
    """Business.settings['mcp'] se token milao.

    settings shape (dashboard/CLI likhega, client kabhi nahi):
      {"mcp": {"tokens": [{"label": "claude-desktop",
                           "hash": "<sha256>", "scopes": ["read"],
                           "revoked": false}]}}
    """
    mcp = (settings or {}).get("mcp") or {}
    for entry in mcp.get("tokens") or []:
        if entry.get("revoked"):
            continue
        if verify_token(token, entry.get("hash") or ""):
            scopes = frozenset(s for s in entry.get("scopes") or []
                               if s in SCOPES)
            if "read" not in scopes:
                return None  # bina read scope token bekaar hai
            return Identity(business_id=business_id, scopes=scopes,
                            token_label=str(entry.get("label") or "default"))
    return None


# -------------------------------------------------------------- tool specs

@dataclass(frozen=True)
class ToolSpec:
    name: str
    scope: str  # 'read' ya 'write'
    description: str
    # arg naam -> (type naam, required)
    args: dict[str, tuple[str, bool]] = field(default_factory=dict)


TOOL_SPECS: dict[str, ToolSpec] = {s.name: s for s in [
    ToolSpec("business_info", "read",
             "Business ka naam, type aur timezone. Koi secret nahi."),
    ToolSpec("list_services", "read",
             "Live services aur unke asal price (services table = "
             "price truth). Draft/superseded kabhi nahi dikhte."),
    ToolSpec("list_staff", "read", "Active staff ke naam."),
    ToolSpec("list_bookings", "read",
             "Bookings ek date range me (IST din). Customer phone "
             "masked aata hai.",
             {"date_from": ("date", True), "date_to": ("date", False),
              "status": ("status", False), "limit": ("limit", False)}),
    ToolSpec("list_leads", "read",
             "Leads hot/warm/cold band ke saath (number score nahi — "
             "DB me hai hi nahi). Phone masked.",
             {"stage": ("stage", False), "limit": ("limit", False)}),
    ToolSpec("today_report", "read",
             "Aaj ki bookings ginati aur collection (price snapshot "
             "se). Aane wali bookings ki ginati bhi."),
    ToolSpec("create_booking", "write",
             "Booking banao live service price par. Price/discount "
             "client nahi de sakta; discount approval flow se hi hoga.",
             {"service_id": ("int", True), "staff_id": ("int", True),
              "customer_wa_id": ("wa_id", True),
              "customer_name": ("text", False),
              "starts_at": ("datetime", True),
              "request_id": ("text", True)}),
    ToolSpec("cancel_booking", "write",
             "Apne business ki confirmed booking cancel karo.",
             {"appointment_id": ("int", True),
              "request_id": ("text", True)}),
]}

BOOKING_STATUSES = {"confirmed", "cancelled", "completed", "no_show"}
LEAD_STAGES = {"new", "contacted", "converted", "lost"}
_WA_RE = re.compile(r"^\+?\d{10,15}$")


def visible_tools(identity: Identity, write_enabled: bool) -> list[ToolSpec]:
    """Jo tool identity ko dikhne chahiye wahi list karo.

    Write tool tabhi dikhe jab scope bhi ho aur server gate bhi khula
    ho — band darwaza dikhana hi nahi hai.
    """
    out = []
    for spec in TOOL_SPECS.values():
        if spec.scope == "read" and identity.can("read"):
            out.append(spec)
        elif spec.scope == "write" and identity.can("write") and write_enabled:
            out.append(spec)
    return out


def authorize(identity: Identity, tool_name: str,
              write_enabled: bool) -> ToolSpec:
    spec = TOOL_SPECS.get(tool_name)
    if spec is None:
        raise McpError("unknown_tool", "Aisa tool nahi hai.")
    if spec.scope == "write" and not write_enabled:
        raise McpError("write_disabled",
                       "Write tools server par band hain.")
    if not identity.can(spec.scope):
        raise McpError("forbidden",
                       "Is token ko ye tool chalane ki ijazat nahi hai.")
    return spec


# ------------------------------------------------------------- arg safai

def _clean_text(value: Any) -> str:
    text = str(value)
    # Control character hatao — customer naam/interest untrusted hai,
    # tool output prompt-injection ka raasta na bane.
    text = "".join(ch for ch in text if ch >= " " or ch in "\n\t")
    return text.strip()[:MAX_TEXT]


def validate_args(spec: ToolSpec, raw: dict | None) -> dict[str, Any]:
    raw = dict(raw or {})
    bad = FORBIDDEN_ARG_KEYS & set(raw)
    if bad:
        raise McpError("forbidden_arg",
                       "Ye field client nahi bhej sakta: "
                       + ", ".join(sorted(bad)))
    unknown = set(raw) - set(spec.args)
    if unknown:
        raise McpError("unknown_arg",
                       "Anjaan field: " + ", ".join(sorted(unknown)))
    out: dict[str, Any] = {}
    for name, (kind, required) in spec.args.items():
        if name not in raw or raw[name] is None:
            if required:
                raise McpError("missing_arg", f"{name} chahiye.")
            continue
        value = raw[name]
        if kind == "int":
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise McpError("bad_arg", f"{name} sahi number nahi hai.")
            out[name] = value
        elif kind == "limit":
            if isinstance(value, bool) or not isinstance(value, int):
                raise McpError("bad_arg", "limit number hona chahiye.")
            out[name] = max(1, min(value, MAX_LIMIT))
        elif kind == "date":
            try:
                out[name] = date.fromisoformat(str(value))
            except ValueError:
                raise McpError("bad_arg", f"{name} YYYY-MM-DD me do.")
        elif kind == "datetime":
            try:
                dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            except ValueError:
                raise McpError("bad_arg", f"{name} ISO datetime me do.")
            if dt.tzinfo is None:
                raise McpError("bad_arg",
                               f"{name} me timezone lazmi hai (+05:30).")
            out[name] = dt.astimezone(timezone.utc)
        elif kind == "status":
            if value not in BOOKING_STATUSES:
                raise McpError("bad_arg", "status galat hai.")
            out[name] = value
        elif kind == "stage":
            if value not in LEAD_STAGES:
                raise McpError("bad_arg", "stage galat hai.")
            out[name] = value
        elif kind == "wa_id":
            digits = re.sub(r"[\s-]", "", str(value))
            if not _WA_RE.match(digits):
                raise McpError("bad_arg", "customer_wa_id sahi nahi hai.")
            out[name] = digits.lstrip("+")
        else:  # text
            cleaned = _clean_text(value)
            if required and not cleaned:
                raise McpError("missing_arg", f"{name} chahiye.")
            out[name] = cleaned
    if spec.name == "list_bookings":
        out.setdefault("limit", DEFAULT_LIMIT)
        if out.get("date_to") and out["date_to"] < out["date_from"]:
            raise McpError("bad_arg", "date_to, date_from se pehle hai.")
        if out.get("date_to") and (out["date_to"] - out["date_from"]).days > 31:
            raise McpError("bad_arg", "Range 31 din se zyada nahi.")
    if spec.name == "list_leads":
        out.setdefault("limit", DEFAULT_LIMIT)
    return out


# ----------------------------------------------------------------- output

def mask_wa_id(wa_id: str | None) -> str | None:
    """Phone poora kabhi bahar nahi — sirf aakhri 4 ank."""
    if not wa_id:
        return None
    digits = re.sub(r"\D", "", wa_id)
    return "****" + digits[-4:] if len(digits) >= 4 else "****"


def clean_output_text(value: Any) -> str | None:
    if value is None:
        return None
    return _clean_text(value)


# -------------------------------------------------------------- rate limit

class RateLimiter:
    """Per-token token-bucket. stdio v1 ek process hai, isliye
    in-memory kaafi hai; HTTP aaye to RateLimitCounter table use hoga
    (spec §4). Clock inject hota hai taaki test pure rahe."""

    def __init__(self, per_minute: int = 60,
                 clock: Callable[[], float] = time.monotonic):
        self.capacity = per_minute
        self.refill_per_sec = per_minute / 60.0
        self.clock = clock
        self._buckets: dict[str, tuple[float, float]] = {}

    def allow(self, key: str) -> bool:
        now = self.clock()
        tokens, last = self._buckets.get(key, (float(self.capacity), now))
        tokens = min(self.capacity, tokens + (now - last) * self.refill_per_sec)
        if tokens < 1.0:
            self._buckets[key] = (tokens, now)
            return False
        self._buckets[key] = (tokens - 1.0, now)
        return True


# ------------------------------------------------------------------- audit

def audit_payload(identity: Identity, tool_name: str, ok: bool,
                  detail: dict | None = None) -> dict[str, Any]:
    """SecurityEvent.details ke liye payload. Token/secret kabhi nahi."""
    spec = TOOL_SPECS.get(tool_name)
    return {
        "source": "mcp",
        "tool": tool_name,
        "scope": spec.scope if spec else None,
        "token_label": identity.token_label,
        "ok": ok,
        "detail": {k: v for k, v in (detail or {}).items()
                   if k not in ("token", "password", "wa_id",
                                "customer_wa_id")},
    }
