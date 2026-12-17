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


def extract_numbers(text: str) -> set[str]:
    return {_normalize(m.group()) for m in _NUMBER_RE.finditer(text)}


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
