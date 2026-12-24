"""Step 4 PDF safety — price draft ke Confirm-se-pehle checks (pure).

Usool (memory, pakka): price truth hamesha services table hai, PDF kabhi
nahi. PDF se bana draft tab tak live nahi hota jab tak owner Confirm na
kare. Ye module draft rows ko live rows se mila kar wo checks deta hai jo
Confirm screen par dikhne chahiye — koi DB, koi LLM, sirf hisaab.

Har check ek DraftIssue hai: level "block" = Confirm rukega jab tak owner
row sudhare/hataye; level "warn" = Confirm ho sakta hai par owner ko
saaf dikhega ki kya badal raha hai.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class DraftRow:
    name: str
    price_inr: Decimal
    duration_min: int | None = None


@dataclass(frozen=True)
class DraftIssue:
    level: str  # "block" | "warn"
    code: str
    service_name: str
    message: str


def _norm(name: str) -> str:
    return " ".join((name or "").strip().lower().split())


def check_price_draft(
    draft: list[DraftRow],
    live: list[DraftRow],
    *,
    big_change_ratio: Decimal = Decimal("0.5"),
) -> list[DraftIssue]:
    """Draft ko live se milao. Khali draft = block (galat PDF ka sanket)."""
    issues: list[DraftIssue] = []
    if not draft:
        return [DraftIssue("block", "empty_draft", "",
                           "Draft me ek bhi price nahi mila — PDF sahi hai kya?")]

    live_by_name = {_norm(r.name): r for r in live}
    seen: dict[str, int] = {}

    for row in draft:
        key = _norm(row.name)
        if not key:
            issues.append(DraftIssue("block", "blank_name", row.name,
                                     "Ek row ka naam khali hai."))
            continue
        seen[key] = seen.get(key, 0) + 1
        if seen[key] == 2:
            issues.append(DraftIssue(
                "block", "duplicate_name", row.name,
                f"'{row.name}' draft me do baar hai — AI kaunsa price bolega?"))
        if row.price_inr < 0:
            issues.append(DraftIssue("block", "negative_price", row.name,
                                     f"'{row.name}' ka price negative hai."))
        elif row.price_inr == 0:
            issues.append(DraftIssue(
                "warn", "zero_price", row.name,
                f"'{row.name}' ₹0 hai — AI 'Free' bolega. Pakka hai?"))
        if row.duration_min is not None and row.duration_min <= 0:
            issues.append(DraftIssue("block", "bad_duration", row.name,
                                     f"'{row.name}' ka samay sahi nahi hai."))

        old = live_by_name.get(key)
        if old is None:
            issues.append(DraftIssue(
                "warn", "new_service", row.name,
                f"'{row.name}' nayi service jud jayegi (₹{row.price_inr})."))
        elif old.price_inr > 0 and row.price_inr >= 0:
            diff = abs(row.price_inr - old.price_inr)
            if diff > old.price_inr * big_change_ratio:
                issues.append(DraftIssue(
                    "warn", "big_price_change", row.name,
                    f"'{row.name}' ₹{old.price_inr} → ₹{row.price_inr} — "
                    "aadhe se zyada farak hai, ek zero to nahi bhoola?"))

    draft_keys = {_norm(r.name) for r in draft if _norm(r.name)}
    for old in live:
        if _norm(old.name) not in draft_keys:
            issues.append(DraftIssue(
                "warn", "missing_service", old.name,
                f"'{old.name}' naye draft me nahi hai — Confirm par ye "
                "band ho jayegi."))
    return issues


def draft_can_confirm(issues: list[DraftIssue]) -> bool:
    return not any(i.level == "block" for i in issues)
