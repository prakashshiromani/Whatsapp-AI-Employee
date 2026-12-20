"""Grounding check — every number in reply must exist in allowed tool/chunk sources."""
import re
from dataclasses import dataclass

_NUMBER_RE = re.compile(r"\d[\d,]*\.?\d*")


def _normalize(token: str) -> str:
    token = token.replace(",", "").strip()
    if token.endswith("."):
        token = token[:-1]
    if "." in token:
        token = token.rstrip("0").rstrip(".")
    return token.lstrip("0") or "0"


def _strip_bold(text: str) -> str:
    """Remove WhatsApp bold markers so *₹500* / ₹*500* / *21* still parse.

    Bold is presentation only (M6 Step 1); numbers inside asterisks must
    face exactly the same grounding/price checks as plain numbers.
    """
    return (text or "").replace("*", "")


def extract_numbers(text: str) -> set[str]:
    return {_normalize(m.group()) for m in _NUMBER_RE.finditer(_strip_bold(text))}


@dataclass
class GroundingResult:
    ok: bool
    invented: set[str]


def grounding_check(reply: str, allowed_sources: list[str]) -> GroundingResult:
    """Verify all numbers in reply appear in allowed_sources."""
    allowed: set[str] = set()
    for src in allowed_sources:
        allowed |= extract_numbers(src)
    invented = extract_numbers(reply) - allowed
    return GroundingResult(ok=not invented, invented=invented)


_PRICE_RE = re.compile(
    r"(?:₹|rs\.?|inr)\s*(\d[\d,]*\.?\d*)|(\d[\d,]*\.?\d*)\s*(?:rupaye|rupees|rupay|rs\.?|inr|/-)",
    re.IGNORECASE,
)


def extract_price_amounts(text: str) -> set[str]:
    """Currency-marked amounts in text, normalized (₹500, 300 rupaye, INR 200)."""
    amounts: set[str] = set()
    for m in _PRICE_RE.finditer(_strip_bold(text)):
        raw = m.group(1) or m.group(2)
        if raw:
            amounts.add(_normalize(raw))
    return amounts


@dataclass
class PriceGuardResult:
    ok: bool
    invented_prices: set[str]


def price_guard_check(
    reply: str,
    price_sources: list[str],
    kb_price_amounts: set[str] | None = None,
) -> PriceGuardResult:
    """Price truth = services table only (M3).

    Every currency-marked amount in the reply must come from price_sources
    (get_live_prices / Service-row outputs). A bare number equal to a price
    found inside a KB chunk (e.g. an old PDF price list) is also blocked
    unless the services table confirms the same amount.
    """
    allowed: set[str] = set()
    for src in price_sources:
        allowed |= extract_numbers(src)
    invented = extract_price_amounts(reply) - allowed
    if kb_price_amounts:
        invented |= (extract_numbers(reply) & set(kb_price_amounts)) - allowed
    return PriceGuardResult(ok=not invented, invented_prices=invented)
