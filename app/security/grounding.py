"""Grounding check — every number in reply must exist in allowed tool/chunk sources."""
import re
from dataclasses import dataclass

_NUMBER_RE = re.compile(r"\d[\d,]*\.?\d*")
# Audit-3 B: Devanagari digit wala sahi price ("₹५००") galat
# block nahi hona chahiye, aur shabd wala price ("paanch sau
# rupaye") guard se bahar nahi jana chahiye.
_DEV_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")


def _ascii_digits(text: str) -> str:
    return (text or "").translate(_DEV_DIGITS)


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
    numbers = {
        _normalize(m.group())
        for m in _NUMBER_RE.finditer(_ascii_digits(_strip_bold(text)))
    }
    # Shabd wala price bhi number hai ("paanch sau rupaye" = 500),
    # warna sahi shabd-price grounding me invented ban jayega.
    numbers |= _word_price_amounts(text)
    return numbers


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
    r"(?:₹|rs\.?|inr)\s*(\d[\d,]*\.?\d*)"
    r"|(\d[\d,]*\.?\d*)\s*(?:rupaye|rupees|rupay|rs\.?|inr|/-|रुपये|रुपए|रुपया)",
    re.IGNORECASE,
)


# Shabd-number (Hinglish + English + Devanagari roop).
_WORD_NUMBERS = {
    "ek": 1, "do": 2, "teen": 3, "chaar": 4, "char": 4,
    "paanch": 5, "panch": 5, "chhe": 6, "chhah": 6, "saat": 7,
    "aath": 8, "nau": 9, "das": 10, "gyarah": 11, "barah": 12,
    "terah": 13, "chaudah": 14, "pandrah": 15, "solah": 16,
    "satrah": 17, "atharah": 18, "unnees": 19, "bees": 20,
    "ikkees": 21, "baees": 22, "teis": 23, "chaubees": 24,
    "pachchees": 25, "chhabbees": 26, "sattaees": 27,
    "atthaees": 28, "untees": 29, "tees": 30, "iktees": 31,
    "battees": 32, "taintees": 33, "chauntees": 34,
    "paintees": 35, "chhattees": 36, "saintees": 37,
    "adtees": 38, "untaalees": 39, "chaalees": 40,
    "iktaalees": 41, "bayaalees": 42, "taintaalees": 43,
    "chavaalees": 44, "paintaalees": 45, "chhiyaalees": 46,
    "saintaalees": 47, "adtaalees": 48, "unchaas": 49,
    "pachaas": 50, "ikyavan": 51, "baavan": 52, "tirpan": 53,
    "chauvan": 54, "pachpan": 55, "chhappan": 56,
    "sattaavan": 57, "atthaavan": 58, "unsath": 59, "saath": 60,
    "iksath": 61, "baasath": 62, "tirsath": 63, "chausath": 64,
    "painsath": 65, "chhiyaasath": 66, "sadsath": 67,
    "adsath": 68, "unhattar": 69, "sattar": 70, "ikhattar": 71,
    "bahattar": 72, "tihattar": 73, "chauhattar": 74,
    "pachhattar": 75, "chhihattar": 76, "satattar": 77,
    "athhattar": 78, "unnaasi": 79, "assi": 80, "ikyaasi": 81,
    "bayaasi": 82, "tiraasi": 83, "chauraasi": 84,
    "pachaasi": 85, "chhiyaasi": 86, "sattaasi": 87,
    "athaasi": 88, "nawaasi": 89, "nabbe": 90, "ikyaanve": 91,
    "baanve": 92, "tiraanve": 93, "chauraanve": 94,
    "pachaanve": 95, "chhiyaanve": 96, "sattaanve": 97,
    "athaanve": 98, "ninyaanve": 99,
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17,
    "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30,
    "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
    "eighty": 80, "ninety": 90,
    "एक": 1, "दो": 2, "तीन": 3, "चार": 4, "पाँच": 5, "पांच": 5,
    "छह": 6, "सात": 7, "आठ": 8, "नौ": 9, "दस": 10,
    "ग्यारह": 11, "बारह": 12, "बीस": 20, "तीस": 30,
    "चालीस": 40, "पचास": 50, "साठ": 60, "सत्तर": 70,
    "अस्सी": 80, "नब्बे": 90,
}
_WORD_MULTIPLIERS = {
    "sau": 100, "hundred": 100, "सौ": 100,
    "hazaar": 1000, "hazar": 1000, "thousand": 1000,
    "हज़ार": 1000, "हजार": 1000,
    "lakh": 100000, "लाख": 100000,
    "crore": 10000000, "करोड़": 10000000,
}
_CURRENCY_WORDS = {
    "rupaye", "rupees", "rupee", "rupay", "rs", "inr", "₹",
    "रुपये", "रुपए", "रुपया",
}
_PRICE_CONTEXT_WORDS = {
    "lagega", "lagegi", "padega", "padegi", "price", "rate",
    "daam", "cost", "charge", "fees", "कीमत", "दाम",
}


def _word_price_amounts(text: str) -> set[str]:
    """Shabd wala price amount ("paanch sau rupaye" -> {"500"}).

    Sirf currency/price context me: "paanch sau log" price nahi
    hai, "paanch sau rupaye lagega" hai.
    """
    tokens = re.findall(
        r"[^\s,;:!?()\[\]{}*]+", _strip_bold(text or "").lower()
    )
    tokens = [t.strip(".") for t in tokens]
    amounts: set[str] = set()
    i = 0
    while i < len(tokens):
        if tokens[i] not in _WORD_NUMBERS and tokens[i] not in _WORD_MULTIPLIERS:
            i += 1
            continue
        j = i
        current = 0
        total = 0
        seen = False
        while j < len(tokens) and (
            tokens[j] in _WORD_NUMBERS or tokens[j] in _WORD_MULTIPLIERS
        ):
            tok = tokens[j]
            if tok in _WORD_NUMBERS:
                current += _WORD_NUMBERS[tok]
            else:
                mult = _WORD_MULTIPLIERS[tok]
                if mult == 100:
                    current = (current or 1) * 100
                else:
                    total += (current or 1) * mult
                    current = 0
            seen = True
            j += 1
        value = total + current
        before = tokens[max(0, i - 2):i]
        after = tokens[j:j + 3]
        context = before + after
        if seen and value > 0 and (
            any(t in _CURRENCY_WORDS for t in context)
            or any(t in _PRICE_CONTEXT_WORDS for t in after)
        ):
            amounts.add(str(value))
        i = j
    return amounts


def extract_price_amounts(text: str) -> set[str]:
    """Currency-marked amounts in text, normalized (₹500, 300 rupaye, INR 200)."""
    amounts: set[str] = set()
    for m in _PRICE_RE.finditer(_ascii_digits(_strip_bold(text))):
        raw = m.group(1) or m.group(2)
        if raw:
            amounts.add(_normalize(raw))
    amounts |= _word_price_amounts(text)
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
