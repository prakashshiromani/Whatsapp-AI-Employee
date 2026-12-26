"""M6 Step 7 pure core — customer memory preferences + opt-in/forget pehchan.

Ye file jaan-boojh kar pure hai (koi SQLAlchemy/httpx/app import nahi):
faisla wala hissa VM par bhi test hota hai, DB wala hissa
app/worker/jobs.py me hai. delivery_core / injection_core wala hi pattern.

Pakka schema (spec-step7, coordinator ke saath bandha):
    customers.preferences["memory"] = {
        "preferred_staff": {"id": int, "name": str} | None,
        "preferred_service": {"id": int, "name": str} | None,
        "preferred_time_label": str | None,   # "4:00 PM" (IST)
        "language": "hinglish" | "en" | "hi",
        "bookings_count": int,
        "updated_at": iso str,
    }
Iske alawa memory ke andar koi key nahi jayegi — read_memory kachra
keys gira deta hai, record_booking sirf yahi keys likhta hai.
Ek sibling key hai: preferences["memory_last_appointment_id"] — wahi
booking dobara ginne (already-booked jawab / reschedule) se rokne ke
liye. "Bhool jao" dono saaf karta hai.

Usool:
- Settings contract: settings["ai"]["memory"] is True ho tabhi
  likho/padho. Default OFF — key na ho, False ho, ya "false"/"1"
  jaisi string ho to band. (Dashboard bool likhta hai; string par
  bharosa karna "false" ko ON bana deta.)
- Price kabhi memory se nahi aata — memory me price hai hi nahi.
  Sujhaav sirf kram/naam ka hai, rakam hamesha services table se.
- Customer sirf apni memory: business_id/customer_id server-injected
  hain (worker), ye module koi identity input leta hi nahi.
- Bhoolna toggle se bandha nahi hai: memory band hone par bhi
  customer "bhool jao" bole to purani pasand delete hogi — ye
  customer ka haq hai, feature toggle nahi.
"""
from __future__ import annotations

import re
from copy import deepcopy
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")

MEMORY_KEY = "memory"
MEMORY_DEDUPE_KEY = "memory_last_appointment_id"
MEMORY_KEYS = (
    "preferred_staff",
    "preferred_service",
    "preferred_time_label",
    "language",
    "bookings_count",
    "updated_at",
)
LANGUAGES = ("hinglish", "en", "hi")

_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_TIME_LABEL_RE = re.compile(r"^\d{1,2}:\d{2}\s?(AM|PM)$")


def _norm_text(text: str | None) -> str:
    return " ".join((text or "").lower().split()).strip(" .,!?")


def normalize_lang(lang: str | None) -> str:
    value = str(lang or "").strip().lower()
    if value in ("en", "english"):
        return "en"
    if value in ("hi", "hindi"):
        return "hi"
    return "hinglish"


def memory_enabled(settings: Any) -> bool:
    """settings["ai"]["memory"] is True ho tabhi ON — default OFF.

    String "false"/"1"/"true" par ON kabhi nahi: dashboard form se
    string aane par bool("false") wala jaal yahin band hai.
    """
    if not isinstance(settings, dict):
        return False
    ai = settings.get("ai")
    if not isinstance(ai, dict):
        return False
    return ai.get("memory") is True


def _clean_name(value: Any) -> str | None:
    text = _CONTROL_RE.sub("", str(value or "")).replace("*", "").strip()
    text = " ".join(text.split())[:60].strip()
    return text or None


def _clean_choice(value: Any) -> dict[str, Any] | None:
    """{"id": int, "name": str} ka saaf roop; kachra ho to None."""
    if not isinstance(value, dict):
        return None
    try:
        choice_id = int(value.get("id") or 0)
    except (TypeError, ValueError):
        return None
    name = _clean_name(value.get("name"))
    if choice_id <= 0 or not name:
        return None
    return {"id": choice_id, "name": name}


def _clean_memory(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    try:
        count = int(raw.get("bookings_count") or 0)
    except (TypeError, ValueError):
        count = 0
    label = str(raw.get("preferred_time_label") or "").strip().upper()
    updated = str(raw.get("updated_at") or "").strip()[:40]
    return {
        "preferred_staff": _clean_choice(raw.get("preferred_staff")),
        "preferred_service": _clean_choice(raw.get("preferred_service")),
        "preferred_time_label": label if _TIME_LABEL_RE.match(label) else None,
        "language": normalize_lang(raw.get("language")),
        "bookings_count": max(0, count),
        "updated_at": updated or None,
    }


def read_memory(
    preferences: Any, settings: Any
) -> dict[str, Any] | None:
    """Pasand padho — toggle band ho to None (padhna bhi band hai).

    Return hamesha saaf copy hai: sirf pakki keys, sahi type.
    JSONB me purana kachra ho to crash nahi, gira diya jata hai.
    """
    if not memory_enabled(settings):
        return None
    if not isinstance(preferences, dict):
        return None
    return _clean_memory(preferences.get(MEMORY_KEY))


def has_memory(preferences: Any) -> bool:
    """Toggle se alag sach: pasand save hai kya (bhoolne ke jawab ke liye)."""
    if not isinstance(preferences, dict):
        return False
    return _clean_memory(preferences.get(MEMORY_KEY)) is not None


def time_label(starts_at: datetime | None) -> str | None:
    """Booking samay ka IST label ("4:00 PM") — tareekh nahi, sirf samay."""
    if starts_at is None:
        return None
    dt = starts_at
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(IST).strftime("%I:%M %p").lstrip("0")


def record_booking(
    preferences: Any,
    settings: Any,
    *,
    staff_id: Any = None,
    staff_name: Any = None,
    service_id: Any = None,
    service_name: Any = None,
    starts_at: datetime | None = None,
    language: str | None = None,
    appointment_id: Any = None,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """Confirm booking par pasand likho — nayi preferences copy wapas.

    Toggle band ho to None (caller kuch nahi likhega). Wahi
    appointment dobara aaye (already-booked jawab / reschedule) to
    bookings_count nahi badhta, sirf pasand taaza hoti hai.
    Naam/id caller DB rows se deta hai — customer ke bole naam par
    bharosa nahi (galat naam memory me ghus kar sujhaav nahi bigaadega;
    id match hi asal pehchan hai).
    """
    if not memory_enabled(settings):
        return None
    prefs = deepcopy(preferences) if isinstance(preferences, dict) else {}
    old = _clean_memory(prefs.get(MEMORY_KEY)) or {
        "preferred_staff": None,
        "preferred_service": None,
        "preferred_time_label": None,
        "language": "hinglish",
        "bookings_count": 0,
        "updated_at": None,
    }
    try:
        appt_id = int(appointment_id or 0)
    except (TypeError, ValueError):
        appt_id = 0
    try:
        last_id = int(prefs.get(MEMORY_DEDUPE_KEY) or 0)
    except (TypeError, ValueError):
        last_id = 0
    count = int(old["bookings_count"])
    if appt_id <= 0 or appt_id != last_id:
        count += 1
    staff = _clean_choice({"id": staff_id, "name": staff_name})
    service = _clean_choice({"id": service_id, "name": service_name})
    stamp = (now or datetime.now(timezone.utc)).isoformat()
    prefs[MEMORY_KEY] = {
        "preferred_staff": staff or old["preferred_staff"],
        "preferred_service": service or old["preferred_service"],
        "preferred_time_label": time_label(starts_at)
        or old["preferred_time_label"],
        "language": normalize_lang(language or old["language"]),
        "bookings_count": count,
        "updated_at": stamp,
    }
    if appt_id > 0:
        prefs[MEMORY_DEDUPE_KEY] = appt_id
    return prefs


def forget_memory(preferences: Any) -> dict[str, Any]:
    """Pasand delete karo — baaki preferences (last_list/opt-out) waisi hi.

    Toggle band ho tab bhi chalta hai (customer ka haq). Asal dict
    nahi badalta, nayi copy wapas aati hai.
    """
    prefs = deepcopy(preferences) if isinstance(preferences, dict) else {}
    prefs.pop(MEMORY_KEY, None)
    prefs.pop(MEMORY_DEDUPE_KEY, None)
    return prefs


# --- "Bhool jao" pehchan -------------------------------------------------
# Sirf "bhool jao" akela, ya pasand/data/memory ke saath hata/delete.
# "booking bhool jao, kal kar do" yahan nahi phansta — wo booking
# badlav hai, memory delete nahi.
_FORGET_EXACT = {
    "bhool jao",
    "bhul jao",
    "bhool jaao",
    "forget me",
    "forget my preferences",
    "delete my data",
    "delete my preferences",
    "भूल जाओ",
    "मेरी पसंद हटा दो",
}
_FORGET_SUBJECTS = (
    "pasand",
    "meri jaankari",
    "meri jankari",
    "mera data",
    "meri details",
    "memory",
    "preference",
    "preferences",
    "पसंद",
    "मेरा डेटा",
    "जानकारी",
)
_FORGET_VERBS = (
    "hata",
    "delete",
    "bhool",
    "bhul",
    "mita",
    "remove",
    "saaf kar",
    "yaad mat rakho",
    "mat rakho",
    "हटा",
    "डिलीट",
    "भूल",
    "मिटा",
)


def is_forget_text(text: str | None) -> bool:
    low = _norm_text(text)
    if not low:
        return False
    if low in _FORGET_EXACT:
        return True
    return any(s in low for s in _FORGET_SUBJECTS) and any(
        v in low for v in _FORGET_VERBS
    )


def forget_reply(lang: str | None, *, had_memory: bool) -> str:
    """Bhoolne ka jawab — important shabd *bold*, jhooth kabhi nahi.

    Pasand thi hi nahi to wahi sach bolenge, "delete kar diya" nahi.
    """
    lang = normalize_lang(lang)
    if had_memory:
        return {
            "hinglish": (
                "Theek hai, aapki *pasand* hata di hai. "
                "Ab main aapki *purani pasand* yaad nahi rakhunga."
            ),
            "en": (
                "Done — your *preferences* have been deleted. "
                "I will not remember your *old preferences* now."
            ),
            "hi": (
                "ठीक है, आपकी *पसंद* हटा दी है। "
                "अब मैं आपकी *पुरानी पसंद* याद नहीं रखूँगा।"
            ),
        }[lang]
    return {
        "hinglish": (
            "Aapki koi *pasand* save nahi thi, isliye hatane ko kuch "
            "nahi tha. *Booking* karni ho to service ka naam likh dijiye."
        ),
        "en": (
            "You had no saved *preferences*, so there was nothing to "
            "delete. To *book*, just write the service name."
        ),
        "hi": (
            "आपकी कोई *पसंद* save नहीं थी, इसलिए हटाने को कुछ नहीं था। "
            "*Booking* करनी हो तो service का नाम लिख दीजिए।"
        ),
    }[lang]


# --- Opt-out wapas (START / phir se bhejo) -------------------------------
# Handler sirf tab chalta hai jab customer asal me opted-out ho —
# "phir se bhejo" ka matlab list dobara bhi ho sakta hai, isliye
# pehchan ke saath worker opted_out flag bhi jaanchta hai.
_OPT_IN_EXACT = {
    "start",
    "phir se shuru karo",
    "phir se shuru kar do",
    "dobara shuru karo",
    "phir se bhejo",
    "phir se bhej do",
    "messages phir se bhejo",
    "message phir se bhejo",
    "opt in",
    "opt-in",
    "unstop",
    "फिर से शुरू करो",
    "फिर से भेजो",
}
_OPT_IN_PHRASES = (
    "phir se shuru",
    "dobara shuru",
    "phir se bhejo",
    "phir se bhej",
    "messages shuru karo",
    "message shuru karo",
    "फिर से शुरू",
    "फिर से भेज",
)


def is_opt_in_text(text: str | None) -> bool:
    low = _norm_text(text)
    if not low:
        return False
    if low in _OPT_IN_EXACT:
        return True
    return any(p in low for p in _OPT_IN_PHRASES)


def opt_in_reply(lang: str | None) -> str:
    """Opt-in confirmation — important shabd *bold*."""
    lang = normalize_lang(lang)
    return {
        "hinglish": (
            "Theek hai, *messages* phir se bheje jayenge. "
            "*Booking* ya service ke liye kabhi bhi message kar sakte hain."
        ),
        "en": (
            "Done — *messages* will be sent again. "
            "You can message anytime for a *booking* or service."
        ),
        "hi": (
            "ठीक है, *messages* फिर से भेजे जाएँगे। "
            "*Booking* या service के लिए कभी भी message कर सकते हैं।"
        ),
    }[lang]


def clear_opt_out(preferences: Any) -> dict[str, Any]:
    """Preferences se opt-out keys saaf karo (memory/last_list waisi hi)."""
    prefs = deepcopy(preferences) if isinstance(preferences, dict) else {}
    prefs.pop("opted_out_at", None)
    prefs.pop("opt_out_scope", None)
    return prefs


# --- Sujhaav kram ---------------------------------------------------------

def preferred_first(
    items: list[dict[str, Any]],
    *,
    preferred_id: Any,
    id_prefix: str,
) -> list[dict[str, Any]]:
    """List rows me pasandeeda row pehle — baaki kram waisa hi.

    Row id "<prefix><id>" roop ka hai (service_12 / staff_3). Pasand
    list me na ho (service band ho gayi) to kram bilkul nahi badalta.
    Price/description row ke andar pehle se live table se hai — ye
    function sirf kram badalta hai, rakam kabhi nahi chhoota.
    """
    try:
        want = int(preferred_id or 0)
    except (TypeError, ValueError):
        want = 0
    if want <= 0 or len(items) < 2:
        return list(items)
    target = f"{id_prefix}{want}"
    head = [it for it in items if str(it.get("id") or "") == target]
    if not head:
        return list(items)
    return head + [it for it in items if str(it.get("id") or "") != target]


def suggestion_line(
    lang: str | None, *, kind: str, name: str | None
) -> str | None:
    """Sujhaav ki ek line, naam *bold* — naam saaf karke hi jata hai."""
    clean = _clean_name(name)
    if not clean:
        return None
    lang = normalize_lang(lang)
    if kind == "staff":
        return {
            "hinglish": f"Pichhli baar aapki booking *{clean}* ke saath thi.",
            "en": f"Last time your booking was with *{clean}*.",
            "hi": f"पिछली बार आपकी booking *{clean}* के साथ थी।",
        }[lang]
    return {
        "hinglish": (
            f"Pichhli baar aapne *{clean}* liya tha — wahi pehle rakha hai."
        ),
        "en": f"Last time you took *{clean}* — I have put it first.",
        "hi": f"पिछली बार आपने *{clean}* लिया था — वही पहले रखा है।",
    }[lang]
