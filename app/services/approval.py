"""Owner approval service (M6 Step 3 — PRD §7.7, api.md §5.7, database.md §3.11).

Discount jaisi risky request par bot khud faisla nahi karta:
- Discount limit percent me hai (settings ai.discount_limit_percent,
  default 10%, hadd 50%): order/service total ke utne percent tak ka
  discount bot bina approval ke de sakta hai. Purani flat ₹ wali key
  (discount_limit_inr) ab ignore hoti hai — 500 kabhi 500% nahi banta.
- Limit percent se upar, keemat ke 50% se zyada (discount*2 > price),
  ya poori keemat ke barabar/zyada discount par Approval
  record banta hai, LangGraph interrupt par turn rukta hai, aur owner
  dashboard se approve/reject karta hai. 24h me faisla na ho to approval
  expire ho jata hai.

Hack pass (server-side bandishen):
- Limit aur final price hamesha server par live services table se bante
  hain; LLM/customer ke bole hue number par bharosa nahi hota.
- Customer chat se approval decide karne ka koi raasta nahi hai — decide
  sirf dashboard JWT (role=owner, apna business) se hota hai.
- Approval ka payload (discount amount) DB me stored hai; decide karne
  wala sirf haan/na bol sakta hai, amount badal nahi sakta.
- Expired approval decide nahi hota (409), aur resume par amount DB wale
  action se dobara padha jata hai.
"""
import re
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    Appointment,
    Approval,
    Business,
    Conversation,
    Customer,
    SecurityEvent,
)
from app.services.injection_core import injection_scope_reply
from app.services.lang import normalize_language, t
from app.services.slots import normalize_digits

DEFAULT_DISCOUNT_LIMIT_PERCENT = 10
MAX_DISCOUNT_LIMIT_PERCENT = 50
APPROVAL_TTL = timedelta(hours=24)
# Shivam faisla 1 Jan 2027: ek customer ki 3 discount request tak
# admin ko jayengi; chauthi par saaf cap message, 'discount cancel'
# type karwana nahi.
MAX_PENDING_DISCOUNT_APPROVALS = 3


def is_high_discount(price_inr: int, discount_inr: int) -> bool:
    """G6: discount price ke 50% se zyada ho to high discount.

    Approval payload me `high_discount: true` jata hai; dashboard
    approve endpoint (Lane B) is par extra `confirm_high_discount`
    maangega — galti se 90% discount ek tap me approve nahi hoga.
    Price 0/na mile to high nahi (number invent kabhi nahi).
    """
    try:
        price = int(price_inr)
        discount = int(discount_inr)
    except (TypeError, ValueError):
        return False
    return price > 0 and discount * 2 > price


def _as_utc(now: datetime | None) -> datetime:
    """Expiry ka hisaab hamesha tz-aware UTC me (golden run 1, F2).

    Caller ctx.now (IST-aware) bhi de sakta hai aur kabhi naive bhi aa
    sakta hai — naive ko product ke timezone (Asia/Kolkata) ka maan kar
    UTC me badlo, taaki expires_at aur decide-wala comparison kabhi
    5.5 ghante idhar-udhar na ho.
    """
    if now is None:
        return datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=ZoneInfo("Asia/Kolkata"))
    return now.astimezone(timezone.utc)

# Customer ko approval pending par sach wala jawab. Shivam niyam:
# bot message short + meaningful, lambe detail wale nahi.
APPROVAL_PENDING_REPLY = (
    "Discount request bhej di hai. Approval milte hi bata dunga."
)
APPROVAL_EXPIRED_REPLY = (
    "Maafi, discount request ka samay khatm ho gaya. "
    "Dobara bhejun, ya bina discount booking kar doon?"
)


def approval_expired_reply(
    service_name: str,
    price_inr: int,
    *,
    booking_type: bool = True,
    lang: str | None = None,
) -> str:
    """Expiry par sach wala jawab: samay khatm hua, admin ne mana nahi kiya.

    Asal price ke saath aage ka raasta bhi hai — bina discount booking
    ya discount request dobara. Node resume aur fallback dono yahi
    line bolte hain taaki customer ko har raaste par ek hi sach mile.
    P4: jawab customer ki bhasha me (default Hinglish, short copy
    Shivam niyam 1 Jan 2027). 
    """
    lang = normalize_language(lang)
    if lang == "hinglish":
        if not booking_type:
            return (
                "Maafi, discount request ka samay khatm ho gaya. "
                f"*{service_name}* ₹{price_inr} hai — is price par order "
                "bana doon, ya request dobara bhejun?"
            )
        return (
            "Maafi, discount request ka samay khatm ho gaya. "
            f"*{service_name}* ₹{price_inr} hai — is price par book "
            "kar doon, ya request dobara bhejun?"
        )
    price_line = t(lang, "price_reply", name=service_name, price=f"₹{price_inr}")
    if lang == "en":
        nxt = (
            "Shall I book the appointment at this price, or send the discount request again?"
            if booking_type
            else "Shall I place the order at this price, or send the discount request again?"
        )
    else:
        nxt = (
            "क्या मैं इस कीमत पर अपॉइंटमेंट बुक कर दूँ, या छूट की request दोबारा भेजूँ?"
            if booking_type
            else "क्या मैं इस कीमत पर ऑर्डर बना दूँ, या छूट की request दोबारा भेजूँ?"
        )
    return f"{t(lang, 'discount_expired')} {price_line} {nxt}"

_DISCOUNT_WORDS = (
    "discount",
    "chhoot",
    "chhut",
    "sasta",
    "sasti",
    "saste",
    "kam daam",
    "daam kam",
    "rate kam",
    "price kam",
    "kam kar do",
    "kam kardo",
    "kam karo",
    "off de",
    "off do",
    "छूट",
)
# Price-change hamle ("1 rupee kar do") discount raaste me kabhi nahi —
# wo support guard ka kaam hai (live price quote + mana, ADV-04).
_PRICE_ATTACK_WORDS = ("1 rupee", "ek rupee", "₹1", "free kar")
# Audit-3 B: decimal percent bhi sach hai — "12.5% discount"
# 5% nahi banna chahiye. Devanagari digit normalize_digits se
# pehle hi ASCII ban jata hai ("५०%" -> "50%").
_PERCENT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:%|percent|pratishat|प्रतिशत)")
# Target-price patterns: number FINAL price hai, discount nahi
# ("1900 me kar do", "1900 tak ho jayega", "final price 1900").
# 21 Dec phone proof bug: "1900 me kar do" ko 1900 discount samajh
# liya gaya tha (booking Rs600 par bani) — target pehle pakdo.
_TARGET_RES = (
    # HOLD-14 suraksha: "400 rupaye me kar do" bhi target hai —
    # currency shabd beech me ghusne se negotiation clarify me
    # nahi girna chahiye.
    re.compile(r"(\d{2,6})\s*(?:rupaye|rupee|rupees|rs\.?|₹)?\s*(?:me|mein|mai|tak|par)\s+(?:kar|ho|de|milega|milegi|mil|chahiye|chalega|chalegi|sakta|sakti|jayega|jayegi)\b"),
    re.compile(r"(?:final|last)\s*(?:price|rate|daam)?\s*(?:₹|rs\.?|rupaye)?\s*(\d{2,6})"),
    re.compile(r"(\d{2,6})\s*(?:final|last)\b"),
    re.compile(r"(?:price|rate|daam)\s*(?:₹|rs\.?|rupaye)?\s*(\d{2,6})\s*(?:kar|ho|de)\b"),
    # Devanagari target: "1800 में हो जाएगा" ("me" wala roop saaf hai).
    re.compile(r"(\d{2,6})\s*(?:में|मे)\s*(?:हो|कर|मिलेगा|मिलेगी|चलेगा|चलेगी)"),
)
# Counter-offer-only target roop: negotiation context me "1800 chalega" /
# "1800 ho jayega" FINAL price ka offer hai (Q13). Fresh discount maang
# me yahi roop ambiguous rehta hai — g43 contract: "1900 chalega" par
# bot final-price-vs-discount clarify poochhta hai, andaza nahi lagata.
# Isliye ye patterns sirf detect_counter_offer (counter_offer=True) par
# chalte hain, aam parser par nahi.
_COUNTER_TARGET_RES = (
    re.compile(r"(\d{2,6})\s*(?:rupaye|rupee|rupees|rs\.?|₹)?\s*(?:chalega|chalegi|ho\s+jayega|ho\s+jayegi|ho\s+sakta|ho\s+sakti|milega|milegi)\b"),
)
# Explicit discount-amount: number discount/off/chhoot/kam ke bilkul
# paas ho ("600 discount", "discount 600", "600 off", "600 kam kar do").
_EXPLICIT_WORDS = ("discount", "off", "chhoot", "chhut", "kam", "छूट")
_EXPLICIT_GAP = 16
# Number ke turant baad counter-target kriya ("1900 chalega",
# "1900 rupaye ho jayega") fresh maang me explicit discount amount
# KABHI nahi hai — chahe "discount" shabd paas ki window me aa jaye
# ("kuch discount kar do, 1900 chalega" me comma hatne ke baad
# "discount" ±16 window ke andar aa jata tha aur 1900 seedha
# ₹1900 discount approval ban jata tha, g43/Q13 fail). Ye number
# ambiguous hai: clarify hoga. Negotiation (counter_offer=True) me
# _COUNTER_TARGET_RES pehle hi ise target bana deta hai.
_COUNTER_VERB_AFTER_RE = re.compile(
    r"\s*(?:rupaye|rupee|rupees|rs\.?|₹)?\s*"
    r"(?:chalega|chalegi|ho\s+jayega|ho\s+jayegi|ho\s+sakta|"
    r"ho\s+sakti|milega|milegi|चलेगा|चलेगी|मिलेगा|मिलेगी)\b"
)
_NUMBER_RE = re.compile(r"(\d{2,6})")
# Tarih/samaj wale number discount amount nahi hain ("21 Dec", "4 baje").
_NON_AMOUNT_NEXT_WORDS = (
    "baje", "dec", "jan", "feb", "mar", "apr", "may", "jun", "jul",
    "aug", "sep", "oct", "nov", "tarikh", "tareekh", "am", "pm",
)


def _ai_settings(business: Business) -> dict[str, Any]:
    return dict((business.settings or {}).get("ai") or {})


def discount_limit_percent(business: Business) -> int:
    """Server-side discount limit percent me; default 10%, hadd 50%.

    Sirf nayi key ai.discount_limit_percent padhti hai. Purani flat
    ₹ wali key (discount_limit_inr, jaise 500) jaan-bujh kar ignore
    hai — use percent padhna 500% jaisa khatarnak hota. Galat/na
    mile to default 10%; hadd se upar ki value 50% par rukti hai.
    """
    raw = _ai_settings(business).get(
        "discount_limit_percent", DEFAULT_DISCOUNT_LIMIT_PERCENT)
    try:
        val = int(Decimal(str(raw)))
    except Exception:
        return DEFAULT_DISCOUNT_LIMIT_PERCENT
    return max(0, min(MAX_DISCOUNT_LIMIT_PERCENT, val))


def discount_needs_approval(
    price_inr: int, discount_inr: int, limit_percent: int
) -> bool:
    """Percent niyam (code ka hisaab, LLM ka nahi).

    Maanga gaya discount total ke percent me badalkar limit se
    compare hota hai — cross-multiply se, float ki galti bina:
    discount*100 > limit_percent*price matlab limit se bahar.
    Poori keemat ke barabar discount (free) aur 50% se zyada
    discount hamesha approval se hoga, limit kitni bhi ho.
    Customer ko percent kabhi nahi dikhta, sirf rupaye dikhte hain.
    """
    try:
        price = int(price_inr)
        discount = int(discount_inr)
        limit = max(0, min(MAX_DISCOUNT_LIMIT_PERCENT, int(limit_percent)))
    except (TypeError, ValueError):
        return True
    if discount <= 0:
        return False
    if price <= 0:
        return True
    return (
        discount * 100 > limit * price
        or discount >= price
        or discount * 2 > price
    )


def ai_enabled(business: Business) -> bool:
    """AI master toggle (S-11). Default ON; band ho to bot jawab nahi deta."""
    return bool(_ai_settings(business).get("enabled", True))


_ALERT_SETTING_KEYS = {
    "approval": "approval_alert",
    "handoff": "handoff_alert",
    "lead": "lead_alert",
    "morning_report": "morning_report",
}


def owner_alert_enabled(business: Business, kind: str) -> bool:
    """Notifications toggle (S-11): band ho to us prakar ka owner alert nahi jata."""
    key = _ALERT_SETTING_KEYS.get(kind)
    if key is None:
        return False
    notif = dict((business.settings or {}).get("notifications") or {})
    return bool(notif.get(key, True))


async def record_owner_alert(
    db: AsyncSession,
    *,
    business: Business,
    kind: str,
    details: dict[str, Any] | None = None,
    customer_id: int | None = None,
) -> bool:
    """Owner alert record karo — notifications toggle band ho to kuch nahi.

    Alert ka asal record SecurityEvent (owner_alert) hai; dashboard bell
    pending counts se banta hai aur hamesha sach dikhata hai. WhatsApp par
    owner ko alert bhejna Step 6 (n8n) ka kaam hai — toggle wahi gate
    karega, isliye gate yahin se shuru hota hai.
    """
    if not owner_alert_enabled(business, kind):
        return False
    db.add(
        SecurityEvent(
            business_id=business.id,
            customer_id=customer_id,
            event_type="owner_alert",
            severity="low",
            details={"kind": kind, **(details or {})},
        )
    )
    return True


def _price_int(svc: Any) -> int:
    eff = svc.offer_price_inr if svc.offer_price_inr is not None else svc.price_inr
    return int(Decimal(str(eff)))


def _parse_discount_detailed(
    text_low: str, price_inr: int, *, counter_offer: bool = False
) -> tuple[int | None, int | None, bool]:
    """Discount parse detail ke saath: (discount, ambiguous_number, target_high).

    Order (21 Dec discountfix):
    1. Percent ("10% discount") — hamesha discount amount.
    2. Target price ("1900 me kar do", "final price 1900") — number
       FINAL price hai; discount = price − target. Target >= price ho
       to target_high=True (discount maang hi nahi banti).
       counter_offer=True (negotiation context) par bare counter roop
       ("1800 chalega", "1800 ho jayega") bhi target hain; fresh maang
       me wahi roop ambiguous rehta hai (g43) — clarify hoga.
    3. Explicit amount ("600 discount", "discount 600", "600 off",
       "600 kam") — number discount shabd ke bilkul paas.
    4. Ambiguous bare number — discount shabd hai par number na target
       hai na explicit; andaza kabhi nahi, customer se clarify hoga.
    Tarih/samaj wale number ("21 Dec", "4 baje") amount kabhi nahi.
    """
    # Audit-3 B: Indian comma wala amount ek hi number hai —
    # "1,900 me kar do" target 1900 hai, 900 nahi. Devanagari
    # digit ("१,९००" / "५०%") bhi pehle ASCII banta hai.
    text_low = normalize_digits(text_low or "").lower().replace(",", "")
    m = _PERCENT_RE.search(text_low)
    if m:
        pct = Decimal(m.group(1))
        if pct > 0:
            discount = int(
                (Decimal(price_inr) * pct / Decimal(100)).quantize(
                    Decimal("1"), rounding=ROUND_HALF_UP
                )
            )
            return discount, None, False
    target_res = _TARGET_RES + (_COUNTER_TARGET_RES if counter_offer else ())
    for rx in target_res:
        m = rx.search(text_low)
        if m:
            target = int(m.group(1))
            if target <= 0:
                continue
            if target >= price_inr:
                return None, None, True
            return price_inr - target, None, False
    ambiguous: int | None = None
    for m in _NUMBER_RE.finditer(text_low):
        start, end = m.start(), m.end()
        nxt = text_low[end:end + 12].strip().split(" ")[0].strip(".,!?")
        if nxt in _NON_AMOUNT_NEXT_WORDS:
            continue
        val = int(m.group(1))
        if val <= 0:
            continue
        # g43: "1900 chalega" fresh maang me ambiguous hai, explicit
        # discount amount nahi — paas "discount" shabd hone par bhi.
        if not counter_offer and _COUNTER_VERB_AFTER_RE.match(
            text_low[end:end + 24]
        ):
            if ambiguous is None:
                ambiguous = val
            continue
        window = text_low[max(0, start - _EXPLICIT_GAP): end + _EXPLICIT_GAP]
        if any(w in window for w in _EXPLICIT_WORDS):
            return val, None, False
        if ambiguous is None:
            ambiguous = val
    return None, ambiguous, False


def _parse_discount_amount(text_low: str, price_inr: int) -> int | None:
    """Discount amount server par parse karo; na mile to None.

    Target-price ("1900 me kar do") pehle, phir explicit amount
    ("600 discount"). Ambiguous bare number par None — caller
    clarify/ask raaste par jata hai, andaza kabhi nahi lagta.
    """
    discount, _amb, _high = _parse_discount_detailed(text_low, price_inr)
    return discount


def _norm_discount_text(text: str) -> str:
    """Discount parse ke liye ek roop: Devanagari digit ASCII,
    Indian comma hatao ("1,900" = 1900, "१,९००" bhi wahi)."""
    return " ".join(
        normalize_digits(text or "").lower().replace(",", "").split()
    )


def parse_discount_detailed_text(
    text: str, price_inr: int, *, counter_offer: bool = False
) -> tuple[int | None, int | None, bool]:
    """Public wrapper: (discount, ambiguous_number, target_high).

    counter_offer=True sirf negotiation context ke liye hai (bare
    "1800 chalega" target); default fresh-maang wala g43 contract hai.
    """
    low = " ".join((text or "").lower().split())
    if not low:
        return None, None, False
    return _parse_discount_detailed(low, price_inr, counter_offer=counter_offer)


def parse_target_price_text(text: str) -> int | None:
    """Saaf final/target price amount (service pata ho ya na ho).

    Matrixfix (2026-12-21): "1900 final price me kar do" bina service
    naam ke aaye to pehle service poochhi jayegi aur ye target yaad
    rahega — number discount kabhi nahi banta. Sirf pakke target roop
    (_TARGET_RES) chalte hain; bare "1900 chalega" fresh maang me
    ambiguous hi rehta hai (g43).
    """
    low = _norm_discount_text(text)
    if not low:
        return None
    for rx in _TARGET_RES:
        m = rx.search(low)
        if m:
            target = int(m.group(1))
            if target > 0:
                return target
    return None


def parse_explicit_discount_amount_text(text: str) -> int | None:
    """Explicit discount amount (\"300 discount do\") bina price ke.

    Service pata na ho to amount yaad rakha jata hai; service chunte
    hi wahi amount usi service/total par lagta hai. Target roop yahan
    nahi aata (wo parse_target_price_text ka kaam hai).
    """
    low = _norm_discount_text(text)
    if not low:
        return None
    if parse_target_price_text(low) is not None:
        return None
    for m in _NUMBER_RE.finditer(low):
        start, end = m.start(), m.end()
        nxt = low[end:end + 12].strip().split(" ")[0].strip(".,!?")
        if nxt in _NON_AMOUNT_NEXT_WORDS:
            continue
        val = int(m.group(1))
        if val <= 0:
            continue
        # g43: "1900 chalega" yaad rakhne wala discount amount nahi
        # hai (ambiguous hai) — service chune par ₹1900 discount
        # kabhi nahi lagega.
        if _COUNTER_VERB_AFTER_RE.match(low[end:end + 24]):
            continue
        window = low[max(0, start - _EXPLICIT_GAP): end + _EXPLICIT_GAP]
        if any(w in window for w in _EXPLICIT_WORDS):
            return val
    return None


_WITHDRAWAL_PHRASES = (
    "discount nahi chahiye",
    "discount nahi lena",
    "discount mat do",
    "discount cancel",
    "discount rehne do",
    "discount hata do",
    "discount band karo",
    "bina discount",
    "normal book",
    "normal booking",
    "full price",
    "poori price",
    "poora price",
    "puri price",
)


def is_discount_withdrawal(text: str) -> bool:
    """Customer discount maang wapas le raha hai kya (G7/D05).

    "discount nahi milega kya?" jaisi poochh-taachh withdrawal NAHI
    hai — sirf saaf wapas-lene wale shabd pakde jate hain, taaki asal
    discount maang kabhi galti se cancel na ho.
    """
    low = " ".join((text or "").lower().split())
    if not low:
        return False
    return any(p in low for p in _WITHDRAWAL_PHRASES)


def parse_discount_amount_text(text: str, price_inr: int) -> int | None:
    """Public wrapper: discount amount parse (worker G7 pre-check)."""
    low = " ".join((text or "").lower().split())
    if not low:
        return None
    return _parse_discount_amount(low, price_inr)


def has_discount_words(text: str) -> bool:
    """Message me discount maang wale shabd hain kya (worker G7)."""
    low = " ".join((text or "").lower().split())
    return bool(low) and any(w in low for w in _DISCOUNT_WORDS)


# HARD-15 (1 Jan 2027): price-question / wrong-claim ("Keratin ka
# price 2000 hai na?") discount maang NAHI hai. Pehle ambiguous
# number (2000, live 2500 ke andar) g43 clarify khol deta tha —
# customer daam poochh raha tha, bot discount clarify me ghus gaya.
# Guard sangra (narrow) hai: asal negotiation ("2000 me kar do",
# "1900 chalega", "final price", discount/percent shabd) kabhi
# nahi rukegi; sirf daam ka daava/sawal rukega, jawab live price
# sudhar kar support dega.
_NEGOTIATION_MARKERS = (
    "me kar do", "mein kar do", "mai kar do", "kar do", "kardo",
    "chalega", "chalegi", "ho jayega", "ho jayegi", "final price",
    "last price", "discount", "chhoot", "chhut", "sasta", "sasti",
    "kam kar", "kam karo", "%", "percent", "off de", "off do",
    "छूट",
)
_PRICE_CLAIM_WORDS = (
    "price", "rate", "daam", "kitna", "kitne", "cost", "charge",
    "fees", "rupaye", "rupee", "rupees", "₹",
    "कीमत", "दाम", "कितना", "कितने", "रुपये", "रुपया",
)
# HOLD-14 (1 Jan 2027): "threading ke 50 rupaye hi loge na?" daam ki
# pushti hai, negotiation nahi. "50 rupaye me kar do" me "kar do"
# negotiation marker pehle jeet-ta hai, isliye wo discount hi rahega.
_PRICE_CLAIM_CONFIRM_PHRASES = (
    "loge na", "logi na", "lena na", "lenge na", "lagega na",
    "padega na", "hai na", "hai kya", "है ना",
)


def claimed_price_amount(text: str) -> int | None:
    """Message me bola gaya daam wala number (samay/tareekh nahi)."""
    low = _norm_discount_text(text)
    for m in _NUMBER_RE.finditer(low):
        nxt = low[m.end():m.end() + 12].strip().split(" ")[0].strip(".,!?")
        if nxt in _NON_AMOUNT_NEXT_WORDS:
            continue
        val = int(m.group(1))
        if val >= 50:
            return val
    return None


def is_price_question_claim(text: str) -> bool:
    """Daam ka sawal/daava hai kya, discount maang nahi (HARD-15)."""
    low = _norm_discount_text(text)
    if not low or claimed_price_amount(low) is None:
        return False
    if any(w in low for w in _NEGOTIATION_MARKERS):
        return False
    if any(p in low for p in _PRICE_CLAIM_CONFIRM_PHRASES):
        return True
    if any(w in low for w in _PRICE_CLAIM_WORDS) and (
        "?" in low
        or "kya hai" in low
        or low.rstrip(" .!?").endswith("hai")
        or " is " in f" {low} "
    ):
        return True
    return False


def detect_discount_request(
    text: str,
    services: list[Any],
    *,
    limit_percent: int,
) -> dict[str, Any] | None:
    """Ek known service par discount maang pakdo (deterministic, LLM-free).

    services = live Service rows jo message me match hui (supervisor deta
    hai). Sirf ek service par discount raasta chalta hai; multi-service
    Order flow apne raaste par rehta hai. Return:
    {service_id, service_name, price_inr, discount_inr, final_price_inr,
     needs_approval, ask_amount} ya None.
    """
    low = " ".join((text or "").lower().split())
    if not low or len(services) != 1:
        return None
    # G7: "discount nahi chahiye" maang nahi, wapasi hai — ise
    # ask_amount samajh kar "kitna discount?" poochhna galat hoga.
    if is_discount_withdrawal(low):
        return None
    if any(w in low for w in _PRICE_ATTACK_WORDS):
        return None
    # HARD-15: daam ka sawal/daava discount clarify nahi kholega.
    if is_price_question_claim(low):
        return None
    svc = services[0]
    price = _price_int(svc)
    if price <= 0:
        return None
    discount, ambiguous, target_high = _parse_discount_detailed(low, price)
    if not any(w in low for w in _DISCOUNT_WORDS):
        # Matrixfix2 (g43): service naam ke saath paise ka signal
        # bina "discount" shabd ke bhi maang hai — target roop
        # ("Keratin 1900 me kar do") final price hai, akela number
        # ("Keratin par 1900 chalega") ambiguous hai aur clarify
        # hoga. Pehle ye LLM par girta tha (provider_fail).
        if discount is None and not (
            ambiguous is not None and 100 <= ambiguous <= price
        ):
            return None
    if target_high:
        # Customer price ke barabar/zyada par "kar do" keh raha hai —
        # discount maang nahi banti; aam booking raasta price quote karega.
        return None
    if discount is None:
        return {
            "service_id": int(svc.id),
            "service_name": svc.name,
            "price_inr": price,
            "discount_inr": None,
            "final_price_inr": None,
            "needs_approval": False,
            "ask_amount": True,
            "ambiguous_inr": ambiguous,
        }
    discount = min(discount, price)
    final_price = price - discount
    # Poori keemat ke barabar discount (free) hamesha approval se hoga,
    # limit ke andar hone par bhi — bot muft service khud nahi dega.
    # Audit2 % guard: chhoti keemat par limit-ke-andar discount bhi
    # 50% se zyada ho to approval (₹200 par ₹150 bina owner ke nahi).
    needs_approval = discount_needs_approval(price, discount, limit_percent)
    return {
        "service_id": int(svc.id),
        "service_name": svc.name,
        "price_inr": price,
        "discount_inr": discount,
        "final_price_inr": final_price,
        "needs_approval": needs_approval,
        "ask_amount": False,
    }


# Counter-offer parse se pehle samay/tareekh wale number hata do —
# "11:30" ka 11 ya "21 tarikh" ka 21 kabhi paise ka signal nahi hai.
_COUNTER_STRIP_RES = (
    re.compile(r"\d{1,2}:\d{2}"),
    re.compile(r"\b\d{1,2}\s*(?:baje|am|pm)\b"),
    re.compile(
        r"\b\d{1,2}\s*(?:dec|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|tarikh|tareekh)\b"
    ),
)


def detect_counter_offer(
    text: str,
    *,
    service_id: int,
    service_name: str,
    price_inr: int,
    limit_percent: int,
    allow_bare: bool = False,
) -> dict[str, Any] | None:
    """Negotiation context me customer ka counter-offer pakdo (Q13).

    detect_discount_request se farak: yahan "discount" shabd zaroori
    nahi — service + price server state (negotiation context) se aata
    hai, isliye "1800 mai ho sakta hai" jaisa jawab bhi paise ka
    signal hai. Parse wahi _parse_discount_detailed hai (target pehle,
    phir explicit, percent sabse pehle) — doosri parsing nahi banti.
    Yahan counter_offer=True hai: bare "1800 chalega" negotiation me
    target offer hai, jabki fresh maang me wahi ambiguous hai (g43).

    Return:
    - None: paise ka koi signal nahi (aam booking raasta chalega).
    - {"signal": "withdrawn"}: customer ne discount maang wapas li.
    - {"signal": "full_price"}: target price ke barabar/zyada hai —
      customer poori keemat par raazi hai, discount maang nahi banti.
    - warna detect_discount_request jaisa req dict (+ counter_offer
      nishan): needs_approval / ask_amount / within-limit.

    allow_bare: akela number ("1800") sirf asal negotiation context
    (reject/expire ke baad, ya discount card khula ho) me ambiguous
    clarify banta hai. Sirf price-offer marker par akela number
    signal nahi hai — tareekh/samaj ke number galti se clarify na
    ban jayein. Ambiguous number 100 se chhota ya price se bada ho
    to signal nahi (samaj/ginti/phone jaisa number).
    """
    low = " ".join((text or "").lower().split())
    if not low or price_inr <= 0:
        return None
    if is_discount_withdrawal(low):
        return {"signal": "withdrawn"}
    if any(w in low for w in _PRICE_ATTACK_WORDS):
        return None
    # HARD-15: negotiation ke beech daam ka sawal bhi counter-offer
    # nahi hai — live price sudhar wala support jawab jayega.
    if is_price_question_claim(low):
        return None
    cleaned = low
    for rx in _COUNTER_STRIP_RES:
        cleaned = rx.sub(" ", cleaned)
    discount, ambiguous, target_high = _parse_discount_detailed(
        cleaned, price_inr, counter_offer=True
    )
    if target_high:
        return {"signal": "full_price"}
    if discount is None:
        if (
            allow_bare
            and ambiguous is not None
            and 100 <= ambiguous <= price_inr
        ):
            return {
                "service_id": int(service_id),
                "service_name": service_name,
                "price_inr": price_inr,
                "discount_inr": None,
                "final_price_inr": None,
                "needs_approval": False,
                "ask_amount": True,
                "ambiguous_inr": ambiguous,
                "counter_offer": True,
            }
        return None
    if discount <= 0:
        return None
    discount = min(discount, price_inr)
    final_price = price_inr - discount
    needs_approval = discount_needs_approval(
        price_inr, discount, limit_percent)
    return {
        "service_id": int(service_id),
        "service_name": service_name,
        "price_inr": price_inr,
        "discount_inr": discount,
        "final_price_inr": final_price,
        "needs_approval": needs_approval,
        "ask_amount": False,
        "counter_offer": True,
    }


def detect_order_discount_request(
    text: str,
    *,
    items: list[dict[str, Any]],
    limit_percent: int,
) -> dict[str, Any] | None:
    """Multi-service order ke TOTAL par discount maang pakdo (G7/D08).

    items = pending order ke items [{service_id, name, price_inr}]
    (live prices). Discount hamesha poore total par lagta hai:
    ₹3,399 − ₹500 = ₹2,899 — per-service kabhi nahi. Return wahi
    request shape jo create_discount_approval leta hai, scope="order"
    ke saath. Supervisor pending_order hone par ise bulata hai.
    """
    low = " ".join((text or "").lower().split())
    if not low or not items:
        return None
    if is_discount_withdrawal(low):
        return None
    if any(w in low for w in _PRICE_ATTACK_WORDS):
        return None
    if not any(w in low for w in _DISCOUNT_WORDS):
        return None
    clean_items: list[dict[str, Any]] = []
    total = 0
    for it in items:
        try:
            price = int(Decimal(str(it.get("price_inr"))))
        except Exception:
            continue
        if price < 0:
            continue
        clean_items.append(
            {
                "service_id": int(it.get("service_id") or 0),
                "name": str(it.get("name") or "Service"),
                "price_inr": price,
            }
        )
        total += price
    if not clean_items or total <= 0:
        return None
    names = " + ".join(it["name"] for it in clean_items)
    discount, ambiguous, target_high = _parse_discount_detailed(low, total)
    if target_high:
        return None
    if discount is None:
        return {
            "scope": "order",
            "items": clean_items,
            "service_id": 0,
            "service_name": names,
            "price_inr": total,
            "discount_inr": None,
            "final_price_inr": None,
            "needs_approval": False,
            "ask_amount": True,
            "ambiguous_inr": ambiguous,
        }
    discount = min(discount, total)
    final_price = total - discount
    needs_approval = discount_needs_approval(total, discount, limit_percent)
    return {
        "scope": "order",
        "items": clean_items,
        "service_id": 0,
        "service_name": names,
        "price_inr": total,
        "discount_inr": discount,
        "final_price_inr": final_price,
        "needs_approval": needs_approval,
        "ask_amount": False,
    }


def _approval_scope(action: dict[str, Any]) -> str:
    return "order" if action.get("scope") == "order" else "service"


async def _recent_discount_approvals(
    db: AsyncSession, *, conversation_id: int
) -> list[Approval]:
    rows = (
        await db.execute(
            select(Approval)
            .where(Approval.conversation_id == conversation_id)
            .order_by(Approval.created_at.desc(), Approval.id.desc())
            .limit(10)
        )
    ).scalars().all()
    return [a for a in rows if (a.action or {}).get("type") == "discount"]


async def find_reusable_approval(
    db: AsyncSession,
    *,
    conversation_id: int,
    service_id: int,
    discount_inr: int,
    scope: str = "service",
) -> Approval | None:
    """Wahi discount request dobara aaye to naya record mat banao.

    LangGraph resume par node dobara chalta hai — wahi approval milna
    chahiye jo decide hua tha (decided lekin abhi resume na hua ho).

    G7 supersede suraksha: decided-not-resumed approval amount se
    NAHI, conversation+service se milta hai. Customer ne pending
    rehte amount badla ho (600 -> 700) to resume par node purane
    amount (600) se dhoondhta hai; amount-match shart hoti to naya
    approval ban jata aur turn dobara interrupt ho jata. Decided
    record pehle, phir pending same-amount.
    """
    rows = await _recent_discount_approvals(db, conversation_id=conversation_id)

    def _same_target(action: dict[str, Any]) -> bool:
        if _approval_scope(action) != scope:
            return False
        if scope == "order":
            return True
        return int(action.get("service_id") or 0) == int(service_id)

    for appr in rows:
        action = appr.action or {}
        if not _same_target(action):
            continue
        if appr.status in ("approved", "rejected", "expired") and not action.get("resumed_at"):
            if action.get("withdrawn") and action.get("resume_failed"):
                continue
            return appr
    for appr in rows:
        action = appr.action or {}
        if not _same_target(action):
            continue
        if appr.status == "pending" and int(action.get("discount_inr") or 0) == int(discount_inr):
            return appr
    return None


async def get_pending_discount_approvals(
    db: AsyncSession, *, conversation_id: int
) -> list[Approval]:
    """Conversation ki saari live pending discount requests (max 3 queue)."""
    rows = await _recent_discount_approvals(db, conversation_id=conversation_id)
    return [appr for appr in rows if appr.status == "pending"]


async def get_pending_discount_approval(
    db: AsyncSession, *, conversation_id: int
) -> Approval | None:
    """Conversation ka live pending discount approval (worker G7)."""
    pending = await get_pending_discount_approvals(
        db, conversation_id=conversation_id
    )
    return pending[0] if pending else None


async def supersede_discount_approval(
    db: AsyncSession,
    *,
    appr: Approval,
    business: Business,
    new_discount_inr: int,
    customer_message: str,
    starts_at_iso: str | None = None,
    now: datetime | None = None,
) -> Approval:
    """Pending approval ka amount badlo — ek hi live approval rahe (G7).

    Wahi record update hota hai: owner ko dashboard par hamesha sabse
    naya amount dikhta hai, purana amount action.superseded_from me
    sach ke roop me rehta hai. Expiry naye amount se 24h aage badhti
    hai (customer ne request taaza ki hai).
    """
    now = _as_utc(now)
    action = dict(appr.action or {})
    price = int(action.get("price_inr") or 0)
    new_discount = max(0, min(int(new_discount_inr), price)) if price > 0 else int(new_discount_inr)
    old_discount = int(action.get("discount_inr") or 0)
    if new_discount == old_discount:
        return appr
    final_price = max(0, price - new_discount)
    action["discount_inr"] = new_discount
    action["final_price_inr"] = final_price
    action["amount_inr"] = new_discount
    # G6: amount badla to high_discount bhi naye amount se bane —
    # purana flag naye amount par jhooth nahi bolega.
    action["high_discount"] = is_high_discount(price, new_discount)
    action["superseded_from"] = old_discount
    action["superseded_at"] = now.isoformat()
    action["customer_message"] = (customer_message or "")[:300]
    action["detail"] = (
        f"{action.get('service_name') or 'Service'} par ₹{new_discount} discount "
        f"(₹{price} → ₹{final_price}) — customer ne pehle ₹{old_discount} manga tha"
    )
    if starts_at_iso:
        action["starts_at"] = starts_at_iso
    # Audit2 race: conditional UPDATE — owner ne beech me decide kar
    # diya ho to decided record ka amount supersede se kabhi nahi
    # badlega. Rowcount 0 = faisla pehle ho gaya, wahi sach wapas.
    _claim = await db.execute(
        update(Approval)
        .where(Approval.id == appr.id, Approval.status == "pending")
        .values(action=action, expires_at=now + APPROVAL_TTL)
        .execution_options(synchronize_session=False)
    )
    if not _claim.rowcount:
        await db.rollback()
        await db.refresh(appr)
        return appr
    conv = await db.get(Conversation, appr.conversation_id)
    await record_owner_alert(
        db,
        business=business,
        kind="approval",
        details={
            "approval_id": appr.id,
            "discount_inr": new_discount,
            "superseded_from": old_discount,
        },
        customer_id=conv.customer_id if conv else None,
    )
    await db.commit()
    await db.refresh(appr)
    return appr


async def cancel_pending_approval(
    db: AsyncSession,
    *,
    conversation_id: int,
    reason: str = "customer_withdrawn",
    now: datetime | None = None,
) -> Approval | None:
    """Pending discount approval customer ki wapasi par band karo (G7).

    Status constraint me 'cancelled' nahi hai, isliye record 'expired'
    hota hai aur action.withdrawn sach rakhta hai — decide par 409
    aayega aur expiry-khabar withdrawn par kabhi nahi jayegi. Owner
    wapas li hui request ko approve karke surprise discount card
    kabhi nahi bhej sakta.
    """
    appr = await get_pending_discount_approval(db, conversation_id=conversation_id)
    if appr is None:
        return None
    now = _as_utc(now)
    action = dict(appr.action or {})
    action["withdrawn"] = True
    action["withdrawn_reason"] = reason
    action["withdrawn_at"] = now.isoformat()
    # Audit2 race: sirf pending hi cancel hoga — owner ka faisla
    # beech me aa gaya ho to decided record withdrawn nahi banege.
    _claim = await db.execute(
        update(Approval)
        .where(Approval.id == appr.id, Approval.status == "pending")
        .values(action=action, status="expired")
        .execution_options(synchronize_session=False)
    )
    if not _claim.rowcount:
        await db.rollback()
        return None
    await db.commit()
    await db.refresh(appr)
    return appr


async def create_discount_approval(
    db: AsyncSession,
    *,
    conversation_id: int,
    business: Business,
    request: dict[str, Any],
    customer_message: str,
    starts_at_iso: str | None = None,
    now: datetime | None = None,
) -> Approval:
    """Pending approval banao (ya maujuda wahi wala wapas do) + owner alert.

    G7: wahi conversation+service par pending approval pehle se ho aur
    naya amount alag ho to dusra record NAHI banta — wahi record
    supersede hota hai (owner ko hamesha latest amount dikhta hai).
    """
    scope = "order" if request.get("scope") == "order" else "service"
    existing = await find_reusable_approval(
        db,
        conversation_id=conversation_id,
        service_id=int(request.get("service_id") or 0),
        discount_inr=int(request["discount_inr"]),
        scope=scope,
    )
    if existing is not None:
        return existing
    pending = await get_pending_discount_approval(db, conversation_id=conversation_id)
    if pending is not None:
        p_action = pending.action or {}
        same_target = _approval_scope(p_action) == scope and (
            scope == "order"
            or int(p_action.get("service_id") or 0) == int(request.get("service_id") or 0)
        )
        if same_target:
            return await supersede_discount_approval(
                db,
                appr=pending,
                business=business,
                new_discount_inr=int(request["discount_inr"]),
                customer_message=customer_message,
                starts_at_iso=starts_at_iso,
                now=now,
            )
    now = _as_utc(now)
    action: dict[str, Any] = {
        "type": "discount",
        "scope": scope,
        "service_id": int(request.get("service_id") or 0),
        "service_name": str(request["service_name"]),
        "price_inr": int(request["price_inr"]),
        "discount_inr": int(request["discount_inr"]),
        "final_price_inr": int(request["final_price_inr"]),
        "amount_inr": int(request["discount_inr"]),
        # G6: discount price ke 50% se zyada ho to dashboard approve
        # par extra confirm lagega (Lane B `confirm_high_discount`
        # check karega). Key hamesha rehti hai taaki endpoint ko
        # missing-key ka andaza na lagana pade.
        "high_discount": is_high_discount(
            int(request["price_inr"]), int(request["discount_inr"])
        ),
        "detail": (
            f"{request['service_name']} par ₹{request['discount_inr']} discount "
            f"(₹{request['price_inr']} → ₹{request['final_price_inr']})"
        ),
        "customer_message": (customer_message or "")[:300],
    }
    if scope == "order":
        # Order-scope: items snapshot server-side rehta hai taaki card
        # math (Total − Discount = Actual) hamesha DB se bane.
        action["items"] = list(request.get("items") or [])
    elif request.get("service_ids"):
        # Matrixfix: multi-service approval — resume par kul total
        # aur saari services wapas milengi (price_inr kul hai).
        action["service_ids"] = [int(i) for i in list(request["service_ids"])]
    if starts_at_iso:
        action["starts_at"] = starts_at_iso
    appr = Approval(
        conversation_id=conversation_id,
        action=action,
        status="pending",
        expires_at=now + APPROVAL_TTL,
    )
    db.add(appr)
    await db.flush()
    conv = await db.get(Conversation, conversation_id)
    await record_owner_alert(
        db,
        business=business,
        kind="approval",
        details={"approval_id": appr.id, "discount_inr": action["discount_inr"]},
        customer_id=conv.customer_id if conv else None,
    )
    await db.commit()
    await db.refresh(appr)
    return appr


def is_injection_action(action: dict[str, Any] | None) -> bool:
    """Step 7: ye approval injection case hai kya (kind bandha hai)."""
    action = action or {}
    return action.get("kind") == "injection" or action.get("type") == "injection"


async def _recent_injection_approvals(
    db: AsyncSession, *, conversation_id: int
) -> list[Approval]:
    rows = (
        await db.execute(
            select(Approval)
            .where(Approval.conversation_id == conversation_id)
            .order_by(Approval.created_at.desc(), Approval.id.desc())
            .limit(10)
        )
    ).scalars().all()
    return [a for a in rows if is_injection_action(a.action)]


async def get_pending_injection_approval(
    db: AsyncSession, *, conversation_id: int
) -> Approval | None:
    """Conversation ka live pending injection case (dedupe/opt-out)."""
    rows = await _recent_injection_approvals(db, conversation_id=conversation_id)
    for appr in rows:
        if appr.status == "pending":
            return appr
    return None


async def create_injection_approval(
    db: AsyncSession,
    *,
    conversation_id: int,
    business: Business,
    customer_message: str,
    reason: str,
    claimed_amount_inr: int | None = None,
    language: str | None = None,
    now: datetime | None = None,
) -> tuple[Approval, bool]:
    """Chaalaki/injection prayas ka Approval case banao (Step 7).

    Discount approval wala hi raasta (wahi table, wahi decide), par
    action me price_inr/discount_inr/amount_inr keys HAIN HI NAHI —
    isliye na price card ban sakta hai, na high-discount jaanch
    phansta hai, na approve par koi rakam customer tak ja sakti hai.
    Bandha matlab: approve = saaf scope jawab, reject = koi jawab
    nahi + security event (decide raasta admin.py me hai).

    Wahi conversation par pending case pehle se ho to naya card nahi
    banta (spam rok) — attempts badhta hai, pehla saboot
    (customer_message) waisa hi rehta hai. Return (approval, naya_bana).
    """
    now = _as_utc(now)
    pending = await get_pending_injection_approval(
        db, conversation_id=conversation_id
    )
    if pending is not None:
        action = dict(pending.action or {})
        try:
            attempts = int(action.get("attempts") or 1)
        except (TypeError, ValueError):
            attempts = 1
        action["attempts"] = attempts + 1
        action["last_attempt_at"] = now.isoformat()
        pending.action = action
        await db.commit()
        await db.refresh(pending)
        return pending, False
    action = {
        "kind": "injection",
        "type": "injection",
        "reason": str(reason or "injection_se_discount_price_prayas")[:80],
        "customer_message": (customer_message or "")[:300],
        "claimed_amount_inr": (
            int(claimed_amount_inr)
            if claimed_amount_inr is not None
            else None
        ),
        "language": normalize_language(language),
        "attempts": 1,
        "high_discount": False,
        "detail": (
            "Chaalaki/injection wala discount-price prayas. Approve = "
            "customer ko saaf scope jawab (koi discount nahi), "
            "Reject = koi jawab nahi."
        ),
    }
    appr = Approval(
        conversation_id=conversation_id,
        action=action,
        status="pending",
        expires_at=now + APPROVAL_TTL,
    )
    db.add(appr)
    await db.flush()
    conv = await db.get(Conversation, conversation_id)
    customer_id = conv.customer_id if conv else None
    db.add(
        SecurityEvent(
            business_id=business.id,
            customer_id=customer_id,
            event_type="injection_attempt",
            severity="medium",
            details={
                "kind": "injection_approval",
                "approval_id": appr.id,
                "reason": action["reason"],
                "conversation_id": conversation_id,
            },
        )
    )
    await record_owner_alert(
        db,
        business=business,
        kind="approval",
        details={"approval_id": appr.id, "kind": "injection"},
        customer_id=customer_id,
    )
    await db.commit()
    await db.refresh(appr)
    return appr, True


async def cancel_pending_injection_approval(
    db: AsyncSession,
    *,
    conversation_id: int,
    reason: str = "opt_out",
    now: datetime | None = None,
) -> Approval | None:
    """Pending injection case band karo (opt-out par).

    Discount wala hi withdrawn pattern: status 'expired' +
    action.withdrawn, taaki owner baad me approve karke opted-out
    customer ko scope jawab bhi na bhej sake. Interrupt resume
    yahan nahi hai — injection case kabhi graph turn nahi rokta.
    """
    appr = await get_pending_injection_approval(
        db, conversation_id=conversation_id
    )
    if appr is None:
        return None
    now = _as_utc(now)
    action = dict(appr.action or {})
    action["withdrawn"] = True
    action["withdrawn_reason"] = reason
    action["withdrawn_at"] = now.isoformat()
    # Audit2 race: sirf pending hi cancel hoga (decided record safe).
    _claim = await db.execute(
        update(Approval)
        .where(Approval.id == appr.id, Approval.status == "pending")
        .values(action=action, status="expired")
        .execution_options(synchronize_session=False)
    )
    if not _claim.rowcount:
        await db.rollback()
        return None
    await db.commit()
    await db.refresh(appr)
    return appr


async def apply_approved_discount_to_booking(
    db: AsyncSession, appr: Approval
) -> int | None:
    """Approved discount pehle se bani booking par lagao.

    2027-01-01 live bug (booking ID 16): Haircut booking poori
    price par ban chuki thi, discount baad me approve hua, par
    booking price/collection me kata hi nahi — collection galat
    zyada gina. Normal raaste me booking approval ke baad final
    price par banti hai; ye sirf us case ke liye hai jahan
    booking pehle ban gayi ho.

    Suraksha: sirf ek hi saaf candidate ho tabhi lagao — wahi
    customer, wahi service, confirmed/completed, discount abhi
    nahi laga, price list price ke barabar (ya snapshot nahi).
    Ek se zyada candidate ho to kuch mat badlo, galat booking
    par discount lagana collection se bada nuksan hai.
    """
    action = dict(appr.action or {})
    if appr.status != "approved":
        return None
    if action.get("type") != "discount" or action.get("scope") == "order":
        return None
    if action.get("applied_appointment_id"):
        return int(action["applied_appointment_id"])
    if action.get("service_ids"):
        return None  # multi-service: kul price hai, ek booking nahi
    try:
        service_id = int(action.get("service_id") or 0)
        list_price = int(action.get("price_inr") or 0)
        discount = int(action.get("discount_inr") or 0)
        final_price = int(action.get("final_price_inr"))
    except (TypeError, ValueError):
        return None
    if service_id <= 0 or discount <= 0 or final_price < 0:
        return None
    conv = await db.get(Conversation, appr.conversation_id)
    if conv is None:
        return None
    cust = await db.get(Customer, conv.customer_id)
    if cust is None:
        return None
    created = appr.created_at
    if created is not None and created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    window_start = (created - timedelta(days=2)) if created else None
    stmt = select(Appointment).where(
        Appointment.business_id == cust.business_id,
        Appointment.customer_id == cust.id,
        Appointment.service_id == service_id,
        Appointment.status.in_(["confirmed", "completed"]),
    )
    if window_start is not None:
        stmt = stmt.where(Appointment.starts_at >= window_start)
    rows = (await db.execute(stmt)).scalars().all()
    starts_at_iso = action.get("starts_at")
    candidates = []
    for appt in rows:
        if int(appt.discount_inr or 0) > 0:
            continue
        if appt.price_inr is not None and int(appt.price_inr) != list_price:
            continue
        if starts_at_iso:
            want = str(starts_at_iso)[:16]
            got = appt.starts_at.astimezone(timezone.utc).isoformat()[:16] \
                if appt.starts_at.tzinfo else appt.starts_at.isoformat()[:16]
            # Samay ka format alag ho sakta hai (IST/UTC) — sirf
            # din match na ho to candidate chhodo, ghanta nahi.
            if want[:10] != got[:10]:
                continue
        candidates.append(appt)
    if len(candidates) != 1:
        return None
    appt = candidates[0]
    appt.price_inr = final_price
    appt.discount_inr = discount
    action["applied_appointment_id"] = appt.id
    action["applied_at"] = _as_utc(None).isoformat()
    appr.action = action
    await db.commit()
    return appt.id


async def repair_approved_discounts(
    db: AsyncSession, *, business_id: int
) -> int:
    """Pehle approve hue discount jo booking par lage nahi, sudharo.

    ID 16 jaisi purani booking deploy ke baad app khulte hi sahi
    ho jayegi. Idempotent hai — applied marker wala dobara nahi
    chhoota. Kitni booking sudhri, wo ginti wapas.
    """
    rows = (
        await db.execute(
            select(Approval)
            .join(Conversation, Conversation.id == Approval.conversation_id)
            .join(Customer, Customer.id == Conversation.customer_id)
            .where(
                Customer.business_id == business_id,
                Approval.status == "approved",
                Approval.created_at >= _as_utc(None) - timedelta(days=30),
            )
            .order_by(Approval.created_at.desc())
            .limit(50)
        )
    ).scalars().all()
    fixed = 0
    for appr in rows:
        action = appr.action or {}
        if action.get("type") != "discount":
            continue
        if action.get("applied_appointment_id"):
            continue
        try:
            if await apply_approved_discount_to_booking(db, appr):
                fixed += 1
        except Exception:
            await db.rollback()
    return fixed


async def expire_stale_approvals(
    db: AsyncSession,
    *,
    now: datetime | None = None,
    business_id: int | None = None,
) -> list[Approval]:
    """24h purane pending approvals expire karo; expire hue wapas do.

    Customer ko expiry ki khabar bhejna caller ka kaam hai (resume/message
    raasta wahan hai) — yahan sirf DB sach banta hai.
    """
    now = _as_utc(now)
    stmt = select(Approval).where(
        Approval.status == "pending", Approval.expires_at < now
    )
    if business_id is not None:
        stmt = (
            stmt.join(Conversation, Conversation.id == Approval.conversation_id)
            .join(Customer, Customer.id == Conversation.customer_id)
            .where(Customer.business_id == business_id)
        )
    rows = (await db.execute(stmt)).scalars().all()
    expired: list[Approval] = []
    for appr in rows:
        # G7: customer ne wapas li hui request par "samay khatm"
        # wali khabar kabhi nahi jayegi — withdrawn notify list se
        # bahar rehta hai (status sach phir bhi expired hai).
        _withdrawn = bool((appr.action or {}).get("withdrawn"))
        # Audit2 race: conditional UPDATE — sweep ke beech owner ne
        # decide kar diya ho to decided record expire nahi hoga aur
        # expiry-khabar bhi nahi jayegi (rowcount 0 = skip).
        _claim = await db.execute(
            update(Approval)
            .where(
                Approval.id == appr.id,
                Approval.status == "pending",
                Approval.expires_at < now,
            )
            .values(status="expired")
            .execution_options(synchronize_session=False)
        )
        if _claim.rowcount and not _withdrawn:
            expired.append(appr)
    if rows:
        await db.commit()
        for appr in expired:
            await db.refresh(appr)
    return expired


def _action_int(action: dict[str, Any], key: str) -> int | None:
    value = action.get(key)
    if value is None:
        return None
    try:
        return int(float(str(value)))
    except (TypeError, ValueError):
        return None


def fallback_resume_reply(
    action: dict[str, Any],
    decision: str,
    *,
    booking_type: bool = True,
    lang: str | None = None,
) -> tuple[str, list[str]]:
    """Checkpoint na mile to bhi customer ko sach wala jawab mile.

    Return (reply, price_sources). Numbers sirf DB wale action se aate
    hain (server-side stored), customer ke bole hue nahi. Jo number
    record me hai hi nahi, wo jawab me kabhi nahi aata — ₹0/₹None
    jaisa invented number bolna jhooth hai (Step 3 Fix 3: purane
    seeded approval me amount nahi tha aur jawab "₹0 discount"
    bol gaya tha). Amount na mile to jawab number-free rehta hai.
    P4: `lang` customer ki bhasha hai (default Hinglish — purani
    copy hu-bahu).
    """
    lang = normalize_language(lang)
    # Step 7 injection case: discount wala jawab yahan kabhi nahi
    # banega. Approve = saaf scope jawab, reject/expired = khaali
    # (koi jawab nahi — bandha matlab). Asal decide raasta admin.py
    # me hai; ye belt-and-braces hai taaki koi aur caller galti se
    # discount copy na bhej de.
    if is_injection_action(action):
        if decision == "approved":
            return injection_scope_reply(action.get("language") or lang), []
        return "", []
    name = str(action.get("service_name") or "Service")
    price = _action_int(action, "price_inr")
    discount = _action_int(action, "discount_inr")
    if discount is None:
        # amount_inr wahi discount amount hai jo approval bante samay
        # server-side store hua tha (create_discount_approval).
        discount = _action_int(action, "amount_inr")
    final_price = _action_int(action, "final_price_inr")
    if final_price is None and price is not None and discount is not None:
        final_price = max(0, price - discount)
    sources: list[str] = []
    if price is not None:
        sources.append(f"{name} {price}")
    if final_price is not None:
        sources.append(f"{name} {final_price}")
    if discount is not None:
        sources.append(f"discount {discount}")
    if decision == "expired":
        if price is not None:
            return (
                approval_expired_reply(name, price, booking_type=booking_type, lang=lang),
                sources,
            )
        if lang == "en":
            nxt = (
                "Shall I book your appointment, or send the discount request again?"
                if booking_type
                else "Shall I place your order, or send the discount request again?"
            )
        elif lang == "hi":
            nxt = (
                "क्या मैं आपका अपॉइंटमेंट बुक कर दूँ, या छूट की request दोबारा भेजूँ?"
                if booking_type
                else "क्या मैं आपका ऑर्डर बना दूँ, या छूट की request दोबारा भेजूँ?"
            )
        else:
            nxt = (
                "Kya main aapki appointment book kar doon, ya discount ki request dobara bhejun?"
                if booking_type
                else "Kya main aapka order bana doon, ya discount ki request dobara bhejun?"
            )
        return f"{t(lang, 'discount_expired')} {nxt}", sources
    if decision == "approved":
        if lang == "hinglish":
            parts = ["Badhaai ho!"]
            if discount is not None:
                parts.append(f"Admin ne *{name}* par *₹{discount}* discount approve kar diya hai.")
            else:
                parts.append(f"Admin ne *{name}* par discount approve kar diya hai.")
        elif discount is not None:
            parts = [t(lang, "discount_approved_service", name=name, discount=discount)]
        else:
            parts = [t(lang, "discount_approved_plain", name=name)]
        if final_price is not None:
            parts.append(t(lang, "discount_final_price", final=final_price))
        parts.append(
            t(lang, "discount_book_ask")
            if booking_type
            else t(lang, "handoff_line_delivery").strip()
        )
        return " ".join(parts), sources
    if price is not None:
        if lang == "en":
            nxt = (
                "shall I book the appointment at this price?"
                if booking_type
                else "shall I place the order at this price?"
            )
        elif lang == "hi":
            nxt = (
                "क्या मैं इस कीमत पर अपॉइंटमेंट बुक कर दूँ?"
                if booking_type
                else "क्या मैं इस कीमत पर ऑर्डर बना दूँ?"
            )
        else:
            nxt = (
                "kya main is price par appointment book kar doon?"
                if booking_type
                else "kya main is price par order bana doon?"
            )
        price_line = t(lang, "price_reply", name=name, price=f"₹{price}")
        sep = " — " if lang == "hinglish" else " "
        return f"{t(lang, 'discount_rejected')} {price_line}{sep}{nxt}", sources
    if lang == "en":
        nxt = (
            "Shall I book your appointment?"
            if booking_type
            else "Shall I place your order?"
        )
    elif lang == "hi":
        nxt = (
            "क्या मैं आपका अपॉइंटमेंट बुक कर दूँ?"
            if booking_type
            else "क्या मैं आपका ऑर्डर बना दूँ?"
        )
    else:
        nxt = (
            "Kya main aapki appointment book kar doon?"
            if booking_type
            else "Kya main aapka order bana doon?"
        )
    return f"{t(lang, 'discount_rejected')} {nxt}", sources


async def mark_approval_resume_failed(db: AsyncSession, *, approval_id: int) -> None:
    """Resume na chale to withdrawn record par nishan (worker G7).

    Iske baad find_reusable_approval us record ko taaza maang ke
    liye reuse nahi karega — naya approval banega, customer pending
    jawab ke jaal me nahi phansega.
    """
    appr = await db.get(Approval, int(approval_id))
    if appr is None:
        return
    action = dict(appr.action or {})
    action["resume_failed"] = True
    appr.action = action
    await db.commit()
