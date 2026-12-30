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
    # Audit3-C: "Hair-Spa"/"Hair Spa"/"Massage."/zero-width
    # wala naam ek hi service hai — ek hi norm sab jagah.
    from app.services.audit2_core import norm_service_name

    return norm_service_name(name or "")


# Naam-match (24 Dec phone proof): PDF me "Beard Trim", live me "Beard"
# tha — system ne nayi service + purani band hone ki do galat warning di.
# Usool: exact naam pehle; phir saaf canonical roop (filler shabd hatao);
# phir token-subset — par sirf tab jab ek hi candidate ho. Do candidate
# hon to guess nahi, nayi service ki warning hi sahi hai.
_FILLER_TOKENS = {"trim", "trimming", "cutting", "service", "services",
                  "treatment", "session"}
_ALIASES = {"hair cut": "haircut", "beard trim": "beard",
            "beard trimming": "beard", "shaving": "shave"}


def service_match_key(name: str) -> str:
    """Milte-julte naam ka canonical roop: 'Beard Trim' -> 'beard',
    'Hair Cut' -> 'haircut', 'Keratin Treatment' -> 'keratin'."""
    key = _norm(name).replace("-", " ").replace("/", " ")
    key = " ".join(t.strip(".,()") for t in key.split())
    if key in _ALIASES:
        return _ALIASES[key]
    tokens = [t for t in key.split() if t not in _FILLER_TOKENS]
    # Aakhri 's' (Facials -> Facial) sirf lambe shabd par.
    tokens = [t[:-1] if len(t) > 4 and t.endswith("s") else t
              for t in tokens]
    return " ".join(tokens) or key


def find_live_match(name: str, live: list) -> object | None:
    """Draft naam ke liye live row dhundo. live items par .name chahiye
    (DraftRow ya Service dono chalenge). Ambiguous ho to None."""
    exact = [r for r in live if _norm(r.name) == _norm(name)]
    if exact:
        return exact[0]
    key = service_match_key(name)
    canon = [r for r in live if service_match_key(r.name) == key]
    if len(canon) == 1:
        return canon[0]
    if len(canon) > 1:
        return None
    draft_tokens = set(key.split())
    subset = [r for r in live
              if draft_tokens and (
                  draft_tokens <= set(service_match_key(r.name).split())
                  or set(service_match_key(r.name).split()) <= draft_tokens)]
    return subset[0] if len(subset) == 1 else None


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

    seen: dict[str, int] = {}
    matched_live_ids: set[int] = set()

    for row in draft:
        key = _norm(row.name)
        if not key:
            issues.append(DraftIssue("block", "blank_name", row.name,
                                     "Ek row ka naam khali hai."))
            continue
        # Duplicate canonical naam par pakdo: 'Beard' + 'Beard Trim'
        # ek hi service do baar hai — par live me dono alag service
        # hon aur draft me exact dono hon to duplicate nahi.
        exact_live = any(_norm(r.name) == _norm(row.name) for r in live)
        key = _norm(row.name) if exact_live else service_match_key(row.name)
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

        old = find_live_match(row.name, live)
        if old is None:
            issues.append(DraftIssue(
                "warn", "new_service", row.name,
                f"'{row.name}' nayi service jud jayegi (₹{row.price_inr})."))
        else:
            matched_live_ids.add(id(old))
            if _norm(old.name) != _norm(row.name):
                issues.append(DraftIssue(
                    "warn", "name_matched", row.name,
                    f"'{row.name}' ko live '{old.name}' se milaya gaya "
                    f"hai — Confirm par naam '{row.name}' ho jayega."))
        if old is not None and old.price_inr > 0 and row.price_inr >= 0:
            diff = abs(row.price_inr - old.price_inr)
            if diff > old.price_inr * big_change_ratio:
                issues.append(DraftIssue(
                    "warn", "big_price_change", row.name,
                    f"'{row.name}' ₹{old.price_inr} → ₹{row.price_inr} — "
                    "aadhe se zyada farak hai, ek zero to nahi bhoola?"))

    for old in live:
        if id(old) not in matched_live_ids:
            issues.append(DraftIssue(
                "warn", "missing_service", old.name,
                f"'{old.name}' naye draft me nahi hai — Confirm par ye "
                "band ho jayegi."))
    return issues


def draft_can_confirm(issues: list[DraftIssue]) -> bool:
    return not any(i.level == "block" for i in issues)
