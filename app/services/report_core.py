"""M6 Step 6 part 2 (IN-02) — subah owner report ka pure core.

Report app-side sweep subah 9 baje owner ko WhatsApp par bhejta
hai (Prakash ka faisla 25 Dec 2026; PRD n8n Schedule kehta tha —
farak aur wajah spec-step6-part2.md me). Token-gated read-only
endpoint manual/n8n dekhne ke liye rehta hai. Usool MCP token wala hi hai:
- business_id client kabhi nahi deta; token server par business
  se bandha hai, identity server inject karta hai.
- DB me sirf sha256 hash (Business.settings['report']['tokens']).
- Report me customer phone hamesha masked.
Ye file pure hai (DB/FastAPI nahi) taaki VM par test ho sake.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

TOKEN_PREFIX = "wa_rpt_"


def generate_token() -> str:
    """Naya report token — owner ko ek baar dikhao (n8n credential
    me jayega), DB me sirf hash rakho."""
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256((token or "").encode("utf-8")).hexdigest()


def verify_token(token: str, stored_hash: str) -> bool:
    if not token or not token.startswith(TOKEN_PREFIX):
        return False
    return hmac.compare_digest(hash_token(token), stored_hash or "")


def token_matches_settings(settings: Any, token: str) -> bool:
    """settings shape (CLI likhega, client kabhi nahi):
      {"report": {"tokens": [{"label": "n8n-subah-report",
                              "hash": "<sha256>", "revoked": false}]}}
    """
    if not isinstance(settings, dict):
        return False
    report = settings.get("report") or {}
    if not isinstance(report, dict):
        return False
    for entry in report.get("tokens") or []:
        if not isinstance(entry, dict) or entry.get("revoked"):
            continue
        if verify_token(token, str(entry.get("hash") or "")):
            return True
    return False


def day_bounds_utc(tz_name: str, day: date) -> tuple[datetime, datetime]:
    """Business ke local din ki [shuru, agla din) seema UTC me —
    report 'aaj' dashboard wala hi din ginata hai, UTC din nahi."""
    try:
        tz = ZoneInfo(tz_name or "Asia/Kolkata")
    except Exception:
        tz = ZoneInfo("Asia/Kolkata")
    start = datetime.combine(day, time.min, tzinfo=tz)
    end = start + timedelta(days=1)
    return (start.astimezone(timezone.utc),
            end.astimezone(timezone.utc))


def today_in_tz(tz_name: str, now: datetime | None = None) -> date:
    try:
        tz = ZoneInfo(tz_name or "Asia/Kolkata")
    except Exception:
        tz = ZoneInfo("Asia/Kolkata")
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(tz).date()


def report_text(report: dict[str, Any]) -> str:
    """Owner ko subah WhatsApp par jane wala report text —
    important words bold. Number hamesha price snapshot se aata
    hai, report dict app banata hai; yahan koi naya number invent
    nahi hota. Customer phone report me masked hi rehta hai."""
    lines = [
        f"*Subah report* — {report.get('business_name', '')} "
        f"({report.get('date_label', '')})",
        f"*Aaj ki bookings: {int(report.get('bookings_today', 0))}* "
        f"(expected ₹{int(report.get('expected_inr', 0)):,})",
    ]
    for row in report.get("bookings") or []:
        lines.append(
            f"- {row.get('time_label', '')} {row.get('service_name', '')}"
            f" — {row.get('customer_name', '')} "
            f"({row.get('staff_name', '')})"
        )
    lines.append(
        f"Cancel hui: {int(report.get('cancelled_today', 0))} | "
        f"Naye lead (kal se): {int(report.get('new_leads', 0))}"
    )
    for lead in report.get("leads") or []:
        interest = str(lead.get("interest") or "").strip()
        lines.append(
            f"- Lead: {lead.get('customer_name', '')} "
            f"[{lead.get('score', '')}]"
            + (f" — {interest}" if interest else "")
        )
    return "\n".join(lines)
