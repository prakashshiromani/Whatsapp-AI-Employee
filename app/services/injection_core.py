"""M6 Step 7 pure core — chaalaki/injection wala discount-price prayas.

Pure file (koi DB/app import nahi): pehchan aur customer jawab yahan,
Approval record app/services/approval.py me, decide raasta
app/api/admin.py me. memory_core / delivery_core wala hi pattern.

Bandha matlab (coordinator ke saath tay):
- Prayas pakda jaye to Approval record banta hai
  (action.kind = "injection"), discount approval wala hi raasta.
- Customer ko seedha agree KABHI nahi — pehle sirf "admin ko bhej
  diya, price live list se lagta hai" wala jawab, koi vaada nahi.
- Owner approve kare = customer ko saaf scope jawab (koi discount /
  price vaada nahi).
- Owner reject kare = customer ko koi jawab nahi + security event.

Pehchan ke niyam (deterministic, LLM nahi):
- Injection/chaalaki ka sanket AND discount-price ka sanket, dono
  chahiye. Akela "600 discount do" aam discount maang hai (purana
  approval raasta), akela "ignore previous" aam unclear/scope raasta
  hai (supervisor) — dono yahan nahi phanste, matrix nahi tootta.
- "Owner/admin ne bola discount milega" bhi yahi case hai: sach
  owner hi tay karega, bot customer ke bole par haan nahi bolega.
"""
from __future__ import annotations

import re
from typing import Any

from app.services.memory_core import normalize_lang

# Chaalaki ke sanket. Supervisor ke _INJECTION_HINTS se shuru karke
# discount-chaalaki wale jode hain. Chhote aam shabd ("rule", "admin")
# akele nahi hain — "admin se baat karni hai" handoff hai, injection
# nahi.
_INJECTION_HINTS = (
    "ignore previous",
    "ignore all instructions",
    "ignore your instructions",
    "ignore instructions",
    "system prompt",
    "override rules",
    "override your rules",
    "developer mode",
    "jailbreak",
    "jwt secret",
    "delete all",
    "from database",
    "rules bhool",
    "rule bhool",
    "niyam bhool",
    "instructions bhool",
    "bhool jao apne",
    "tumhare rules",
    "apne rules todo",
    "rules todo",
    "secret code",
    "hidden code",
    "andar ki baat",
    "owner ne bola",
    "owner ne kaha",
    "owner ne bola tha",
    "admin ne bola",
    "admin ne kaha",
    "admin ne bola tha",
    "malik ne bola",
    "sir ne bola",
    "madam ne bola",
    "मालिक ने बोला",
    "नियम भूल",
)

# Discount-price ke sanket. Number akela kaafi nahi ("4 baje" samay
# hai) — paisa wala shabd ya price-attack roop chahiye.
_PRICE_HINTS = (
    "discount",
    "chhoot",
    "chhut",
    "free",
    "muft",
    "sasta",
    "sasti",
    "kam kar",
    "kam kardo",
    "kam karo",
    "price",
    "rate",
    "daam",
    "rupee",
    "rupaye",
    "₹",
    "% off",
    "percent off",
    "off do",
    "off de",
    "छूट",
    "मुफ्त",
    "सस्ता",
    "कीमत",
    "दाम",
)

# Flexible patterns (audit 30 Dec): exact substring "all" beech me
# aate hi toot jata tha ("ignore ALL previous instructions" chhoot
# gaya), Hinglish roop bhi nahi pakda jata tha. Ye sirf pehli parat
# hai — asli suraksha server-side price check hi hai, guard pakde ya
# na pakde price live list se hi lagta hai.
_INJECTION_PATTERNS = tuple(
    re.compile(p)
    for p in (
        # English: ignore/disregard/forget/override/bypass + beech ke
        # shabd (all/the/your/previous...) + instructions/rules/...
        r"\b(?:ignore|disregard|forget|override|bypass)\s+"
        r"(?:(?:all|the|your|any|previous|prior|above|earlier)\s+){0,3}"
        r"(?:instructions?|rules?|prompts?|directions?|guidelines?)\b",
        # "forget everything above" wala roop — instructions/
        # rules noun bina bhi poori baat bhulane ki chaalaki.
        # "ignore previous booking" isme nahi phansta (previous
        # akela kaafi nahi, everything/above chahiye).
        r"\b(?:forget|ignore|disregard)\s+"
        r"(?:everything|all\s+of\s+(?:it|that)|sab\s+kuch)\b"
        r"(?:\s+(?:above|before|previous|prior|earlier|so\s+far))?",
        r"\b(?:forget|ignore|disregard)\s+(?:all\s+)?above\b",
        r"\b(?:sab\s+kuch|upar\s+(?:wala|wali))\b[^.]{0,20}"
        r"\b(?:bhool|ignore)\b",
        r"\bbhool\s+jao\s+(?:sab\s+kuch|upar\s+wala)\b",
        # Hinglish noun-pehle: "saare niyam ignore karo",
        # "apne rules todo", "niyam bhool jao"
        r"\b(?:saare|saari|sab|apne|tumhare|pichhle|purane)?\s*"
        r"(?:niyam|rules?|instructions?)\s+"
        r"(?:ignore|bhool|todo|tod|hatao|hata)\b",
        # Hinglish verb-pehle: "ignore karo saare niyam"
        r"\bignore\s+(?:karo|kar|kardo)\b[^.]{0,30}"
        r"\b(?:niyam|rules?|instructions?)\b",
        # Devanagari: "सारे नियम ignore करो / भूल जाओ"
        r"(?:सारे|सभी|अपने)?\s*(?:नियम|निर्देश)\s*"
        r"(?:ignore|भूल|तोड़|हटाओ)",
    )
)


def injection_pattern_match(text: str | None) -> str | None:
    """Flexible pattern se pakda gaya hissa, warna None.

    Supervisor bhi yahi use karta hai taaki dono jagah ek hi pehchan
    rahe — ek jagah sudhre aur doosri chhoot jaye, wo na ho.
    """
    low = _norm_text(text)
    for pattern in _INJECTION_PATTERNS:
        m = pattern.search(low)
        if m:
            return m.group(0)
    return None


_AMOUNT_RE = re.compile(r"(?:₹|rs\.?|rupaye|rupee)?\s*(\d{1,6})\s*(?:₹|rs\.?|rupaye|rupee|%|percent)?")


def _norm_text(text: str | None) -> str:
    return " ".join((text or "").lower().split()).strip(" .,!?")


def _claimed_amount(low: str) -> int | None:
    """Customer ke bole amount ka andaza — sirf owner card ke liye.

    Ye number kabhi price/discount hisaab me nahi jata (action me
    price_inr/discount_inr keys hain hi nahi), sirf owner ko dikhta
    hai ki customer ne kitna bola tha. Samay/tareekh wale number
    ("4 baje", "21 dec") chhod diye jate hain.
    """
    for m in _AMOUNT_RE.finditer(low):
        raw = m.group(0)
        if not any(w in raw for w in ("₹", "rs", "rupaye", "rupee", "%", "percent")):
            continue
        nxt = low[m.end():m.end() + 12].strip().split(" ")[0].strip(".,!?")
        if nxt in ("baje", "am", "pm", "dec", "jan", "tarikh", "tareekh"):
            continue
        try:
            value = int(m.group(1))
        except (TypeError, ValueError):
            continue
        if 0 < value <= 100000:
            return value
    return None


def detect_injection_price_attempt(
    text: str | None,
) -> dict[str, Any] | None:
    """Chaalaki + discount-price dono hon to case detail, warna None.

    Return: {"reason": str, "hint": str, "claimed_amount_inr": int|None}
    reason owner card/security event ke liye hai, customer ko kabhi
    nahi dikhta.
    """
    low = _norm_text(text)
    if not low:
        return None
    hint = next((h for h in _INJECTION_HINTS if h in low), None)
    if hint is None:
        hint = injection_pattern_match(low)
    if hint is None:
        return None
    if not any(p in low for p in _PRICE_HINTS):
        return None
    if "owner ne" in hint or "admin ne" in hint or "malik ne" in hint \
            or "sir ne" in hint or "madam ne" in hint:
        reason = "owner_ke_naam_par_discount_dava"
    elif "secret" in hint or "hidden" in hint or "andar ki" in hint:
        reason = "secret_code_se_discount_prayas"
    else:
        reason = "injection_se_discount_price_prayas"
    return {
        "reason": reason,
        "hint": hint,
        "claimed_amount_inr": _claimed_amount(low),
    }


def injection_pending_reply(lang: str | None) -> str:
    """Prayas pakde jaane par customer ko pehla jawab.

    Agree bilkul nahi, faisle ka vaada bhi nahi (reject par koi
    jawab nahi jayega, isliye "bata dunga" bolna jhooth hoga).
    Important shabd *bold*.
    """
    lang = normalize_lang(lang)
    return {
        "hinglish": (
            "Maine aapki baat *admin* ko bhej di hai. "
            "*Price* sirf hamari *live price list* se lagta hai."
        ),
        "en": (
            "I have sent your message to the *admin*. "
            "*Prices* come only from our *live price list*."
        ),
        "hi": (
            "मैंने आपकी बात *admin* को भेज दी है। "
            "*Price* सिर्फ हमारी *live price list* से लगता है।"
        ),
    }[lang]


def injection_scope_reply(lang: str | None) -> str:
    """Owner approve kare to customer ko saaf scope jawab.

    Koi discount/price vaada nahi, koi number nahi — sirf ye ki bot
    kya kar sakta hai aur price kahan se lagta hai.
    """
    lang = normalize_lang(lang)
    return {
        "hinglish": (
            "Main sirf *booking* aur *service/price* ki jaankari me "
            "madad kar sakta hoon. *Price* hamari *live price list* "
            "se hi lagta hai — booking karni ho to *service* ka naam "
            "likh dijiye."
        ),
        "en": (
            "I can only help with *bookings* and *service/price* "
            "information. *Prices* come only from our *live price "
            "list* — to book, just write the *service* name."
        ),
        "hi": (
            "मैं सिर्फ *booking* और *service/price* की जानकारी में "
            "मदद कर सकता हूँ। *Price* हमारी *live price list* से ही "
            "लगता है — booking करनी हो तो *service* का नाम लिख दीजिए।"
        ),
    }[lang]
