"""Shop audience + unknown-fact sawal pehchan (pure, DB nahi).

26 Dec 2026 incident: customer ne poochha "Kya girls ka haircut hota
hai app ki shop me" aur bot ne bina data ke "haan bilkul" bol diya.
App me shop kis ke liye hai (mens/womens/both) kahin record hi nahi
tha. Ye module usi ka pure hissa hai:

- audience_from_settings: Business.settings["audience"] whitelist
  se padho; galat/absent value = None (unset). Unset par bot haan/na
  kabhi nahi bolega, handoff karega.
- detect_audience_question: sawal me ladies/gents wala shabd hai
  kya (word-boundary, substring trap se bacho: "men" har shabd me).
- is_availability_question: "X hota hai kya / milta hai kya" shape
  wala sawal jiska jawab data me nahi hai -> handoff, invent nahi.
- audience_reply_key: audience fact + sawal ki side se lang.py
  template key chuno. None = jawab data me nahi, handoff karo.
"""
import re

AUDIENCE_VALUES = ("mens", "womens", "both")

_FEMALE_WORDS = (
    "girls", "girl", "ladies", "lady", "women", "woman", "female",
    "ladki", "ladkiyon", "ladkiyo", "mahila", "aurat", "auraton",
    "लड़की", "लड़कियों", "महिला", "औरत", "औरतों",
)
_MALE_WORDS = (
    "mens", "men", "gents", "gent", "boys", "boy", "male",
    "ladka", "ladkon", "ladko", "purush",
    "लड़का", "लड़कों", "पुरुष",
)

_FEMALE_RE = re.compile(
    r"(?<![a-z0-9])(?:" + "|".join(map(re.escape, _FEMALE_WORDS)) + r")(?![a-z0-9])"
)
_MALE_RE = re.compile(
    r"(?<![a-z0-9])(?:" + "|".join(map(re.escape, _MALE_WORDS)) + r")(?![a-z0-9])"
)

# Availability sawal ki shape: "hota hai", "milti hai", "hai kya",
# "available hai", Devanagari roop. Sirf shape hai — known service
# ka sawal caller pehle hi alag raaste par bhej chuka hota hai.
_AVAILABILITY_RE = re.compile(
    r"(hota|hoti|hote|milta|milti|milte)\s+(hai|hain|he)\b"
    r"|\bhai\s+kya\b|\bhain\s+kya\b"
    r"|\bavailable\b"
    r"|(होता|होती|मिलता|मिलती)\s+(है|हैं)"
    r"|है\s+क्या"
)

# In shabdon wala sawal data/KB raaste ka hai (timing, list, price),
# unknown-fact handoff ka nahi.
_AVAILABILITY_SKIP = (
    "menu", "list", "timing", "khulta", "khula", "band", "open",
    "close", "baje", "slot", "price", "rate", "kitne", "kitna",
    "समय", "खुलता", "बंद",
)


def audience_from_settings(settings) -> str | None:
    """settings["audience"] whitelist value ya None (unset)."""
    if not isinstance(settings, dict):
        return None
    value = settings.get("audience")
    return value if value in AUDIENCE_VALUES else None


def detect_audience_question(text: str) -> str | None:
    """'female' / 'male' jab sawal us side ke baare me ho, warna None.

    Dono side ke shabd hon ("ladies aur gents dono ke liye hai kya")
    to 'both' — jawab audience fact se seedha banta hai.
    """
    low = (text or "").lower()
    female = bool(_FEMALE_RE.search(low))
    male = bool(_MALE_RE.search(low))
    if female and male:
        return "both"
    if female:
        return "female"
    if male:
        return "male"
    return None


def is_availability_question(text: str) -> bool:
    """'X hota/milta hai kya' shape, timing/list/price sawal chhod kar."""
    low = (text or "").lower()
    if any(w in low for w in _AVAILABILITY_SKIP):
        return False
    return bool(_AVAILABILITY_RE.search(low))


def audience_reply_key(audience: str | None, side: str | None) -> str | None:
    """lang.py template key, ya None jab jawab data me nahi (handoff).

    audience unset -> None hamesha: bot andaze se haan/na nahi bolega.
    """
    if audience not in AUDIENCE_VALUES or side is None:
        return None
    if audience == "both":
        return "audience_both"
    if side == "both":
        return "audience_mens_only" if audience == "mens" else "audience_womens_only"
    if audience == "mens":
        return "audience_mens_yes" if side == "male" else "audience_mens_only"
    return "audience_womens_yes" if side == "female" else "audience_womens_only"
