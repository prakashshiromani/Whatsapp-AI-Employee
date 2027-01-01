"""Audit-2 pure decision helpers (30 Dec 2026) — stdlib only.

Negation, implicit reschedule, galat date, timing/address sawal,
unknown salon service aur horizon jawab ke faisle yahan hain taaki
bina DB/LLM ke test ho sakein. Nodes/supervisor sirf inhe bulate
hain; DB sach (booking hai ya nahi, live services, opening_hours)
caller hi laata hai — yahan koi invent nahi hota.
"""
import calendar
import re

# Audit-3 B bhasha normalize: Devanagari digits/shabd, curly
# apostrophe ("don’t") ek hi roop me, taaki neeche ke saare
# pattern Hinglish/English/Devanagari teeno par chalein.
_DEV_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
_DEV_WORDS = {
    "कर दो": "kar do", "कर दीजिए": "kar dijiye",
    "मेरी": "meri", "मेरा": "mera", "मुझे": "mujhe",
    "बुकिंग": "booking", "अपॉइंटमेंट": "appointment",
    "बुक": "book", "कैंसल": "cancel", "रद्द": "radd",
    "नहीं": "nahi", "नही": "nahi", "मत": "mat", "ना": "na",
    "करना": "karna", "करनी": "karni", "करने": "karne",
    "करो": "karo", "कर": "kar", "चाहिए": "chahiye",
    "करवानी": "karwani", "करवाना": "karwana",
    "करानी": "karani", "कराना": "karana",
    "बजे": "baje", "कल": "kal", "आज": "aaj", "परसों": "parso",
    "परसो": "parso", "मालिश": "malish", "मेहंदी": "mehndi",
    "वैक्सिंग": "waxing", "थ्रेडिंग": "threading",
    "फेशियल": "facial", "हेयरकट": "haircut", "दाढ़ी": "beard",
    "समय": "samay", "कब": "kab", "खुलता": "khulta",
    "खुलती": "khulti", "खुलते": "khulte", "खुला": "khula",
    "खुले": "khule", "बंद": "band", "पता": "pata",
    "क्या": "kya", "है": "hai", "कहाँ": "kahan", "कहां": "kahan",
    "किधर": "kidhar", "दूसरी": "dusri", "दूसरा": "dusra",
    "नयी": "nayi", "नई": "nayi", "नया": "naya",
    "बदल": "badal", "बदलो": "badlo",
}


def _norm_bhasha(text: str) -> str:
    out = (text or "").translate(_DEV_DIGITS)
    out = out.replace("’", "'").replace("‘", "'")
    out = out.replace("​", "").replace("‌", "").replace("‍", "")
    for dev, hin in sorted(_DEV_WORDS.items(), key=lambda kv: -len(kv[0])):
        out = out.replace(dev, hin)
    return " ".join(out.lower().split())


# ---------------------------------------------------------------- negation
# "cancel nahi karni" / "book mat karna" ulta na samjha jaye.
# Negation action se chipka hona chahiye: "kal nahi, parso book
# kar do" aur "4 baje nahi, 5 baje" revision hain, mana nahi.
_ACTION_WORDS = {
    "cancel": r"(?:cancel|radd)",
    "book": r"(?:book|booking|appointment)",
    "reschedule": r"(?:reschedule|shift|badal|badlo)",
}
_KAR = r"(?:karna|karni|karne|karo|kar|kardo|karna\s+hai|karni\s+hai|chahiye)"
_NEG = r"(?:nahi|nahin|mat|na)"


def negated_actions(text: str) -> set[str]:
    """Jo action customer saaf mana kar raha hai, unke naam.

    {"cancel"} = "cancel nahi karni"; {"book"} = "book mat karna".
    Mixed line ("cancel nahi, reschedule kar do") me sirf mana
    wala action aata hai — dusra positive action caller chalata hai.
    """
    low = _norm_bhasha(text)
    out: set[str] = set()
    if not low:
        return out
    for name, act in _ACTION_WORDS.items():
        # ACTION + nahi/nahin/mat + kar-family/chahiye
        # ("cancel nahin karni", "कैंसल नहीं करना", "बुक मत करो")
        if re.search(rf"\b{act}\s+{_NEG}\s+{_KAR}\b", low):
            out.add(name)
            continue
        # ACTION + karna/karni + nahi (+hai): "cancel karna nahi hai"
        if re.search(
            rf"\b{act}\s+(?:karna|karni|karne)\s+(?:nahi|nahin)\b", low
        ):
            out.add(name)
            continue
        # ACTION + nahi/mat + comma/aakhir ("cancel nahi, reschedule...")
        if re.search(rf"\b{act}\s+(?:nahi|nahin|mat)\s*(?:,|$)", low):
            out.add(name)
            continue
        # nahi/mat + ACTION + kar-family — comma beech me ho to
        # revision hai ("nahi, book kar do"), mana nahi.
        if re.search(rf"\b(?:nahi|nahin|mat)\s+{act}\s+{_KAR}\b", low):
            out.add(name)
            continue
        # mat karo/karna + ACTION: "mat karo cancel"
        if re.search(rf"\bmat\s+(?:karo|karna|karni|kar)\s+{act}\b", low):
            out.add(name)
            continue
        # English: "don't cancel" (curly ’ bhi) / "do not book"
        if re.search(rf"\b(?:don't|dont|do\s+not|never)\s+{act}\b", low):
            out.add(name)
    return out


def _positive_reschedule_signal(low: str) -> bool:
    """Saaf reschedule maang: "time badal do" / "reschedule kar do"
    / "cancel nahi, 4 baje kar do" (samay + kar do).

    Aakhri roop me action shabd hai hi nahi — mana sirf cancel ka
    hai, isliye samay par "kar do" maujooda booking ko us samay
    par karne ki maang hai. Caller negated set se tay karta hai
    ki ye signal chalega ya nahi (book/reschedule mana ho to nahi).
    """
    if re.search(
        r"\b(?:reschedule|shift|badal|badlo|badalna|change|move)\b"
        r"[^.,]{0,24}\b(?:kar\s+do|kardo|kar\s+dijiye|kar\s+dena"
        r"|karna\s+hai|do|dijiye|dena|karo)\b",
        low,
    ):
        return True
    if re.search(r"\b(?:time|samay)\s+(?:badal|badlo|badalna|change|shift)\b", low):
        return True
    return bool(
        _TIME_SIGNAL.search(low)
        and re.search(
            r"\b(?:kar\s+do|kardo|kar\s+dijiye|kar\s+dena)\b", low
        )
    )


def has_positive_action(text: str, negated: set[str]) -> bool:
    """Negated ke alawa koi positive cancel/book/reschedule hai kya?

    "cancel nahi karni, haircut kal book kar do" me book positive
    hai — ack dekar booking rokna galat hoga. Sirf shabd nahi,
    kar-family ke saath wala action hi positive maana jata hai.
    "cancel mat karo par time badal do" aur "cancel nahi, 4 baje
    kar do" me reschedule positive hai — sirf cancel mana hai.
    """
    low = _norm_bhasha(text)
    # Audit-3 B mixed wahi-action: mana ek clause ka, positive
    # dusre clause ka ho sakta hai — "haircut book mat karna,
    # beard book kar do" / "ye booking cancel nahi karni, dusri
    # booking cancel kar do". Isliye positive har clause me usi
    # clause ke negation se jaancha jata hai, poore message ke
    # negated set se nahi.
    clauses = [
        c.strip()
        for c in re.split(r"[,;]|\bpar\b|\blekin\b|\baur\b", low)
        if c.strip()
    ] or [low]
    for clause in clauses:
        clause_neg = negated_actions(clause)
        # Reschedule signal: saaf badal/shift shabd ho to clause
        # ka negation hi gate hai; samay+kar-do wala roop sirf
        # tab, jab kul mana sirf cancel ka ho ("book mat karna,
        # 4 baje kar do" ulta hai, positive nahi).
        if "reschedule" not in clause_neg and _positive_reschedule_signal(
            clause
        ):
            if re.search(
                r"\b(?:reschedule|shift|badal|badlo|badalna|change|move)\b",
                clause,
            ) or not (negated - {"cancel"}):
                return True
        for name, act in _ACTION_WORDS.items():
            if name in clause_neg:
                continue
            # Beech me nahi/mat/cancel ho to wo kar-family us
            # action ka positive nahi hai ("booking cancel nahi
            # karni" me booking+karni positive book nahi hai).
            if re.search(
                rf"\b{act}\b"
                rf"(?:(?!\b(?:nahi|nahin|mat|cancel|radd)\b)[^.,]){{0,20}}"
                rf"\b{_KAR}\b",
                clause,
            ):
                return True
            if name == "book" and re.search(
                r"\b(?:karwana|karwani|karani|chahiye|want|need)\b", clause
            ) and not re.search(
                r"\b(?:nahi|nahin|mat)\s+(?:karwana|karwani|chahiye)\b",
                clause,
            ):
                # Service maang ("haircut karwana hai") bhi positive hai.
                return True
    return False


# ------------------------------------------------------- implicit reschedule
_TIME_SIGNAL = re.compile(
    r"\b\d{1,2}\s*(?:baje|baaje|bajey|bajay|bajaye|bje|bjae|am|pm)\b"
    r"|\b\d{1,2}:\d{0,2}\b"
    r"|\b\d{1,2}\s*o'?clock\b"
    r"|\b(?:saade|saadhe|sava|sawa|paune|poune|dedh|dhai)\b"
    r"|\b(?:ek|do|teen|chaar|char|paanch|panch|chhe|saat|aath|nau|das|gyarah|barah)"
    r"\s*(?:baje|bajay|bjae|bje)\b"
)
_DATE_SIGNAL = re.compile(
    r"\b(?:kal|parso|aaj|tomorrow|today|tareekh|tarikh)\b"
    r"|\b\d{1,2}[/\-]\d{1,2}\b"
    r"|\b(?:somwar|somvaar|mangalwar|budhwar|guruwar|shukrawar|shaniwar|raviwar"
    r"|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b"
)


def is_implicit_reschedule_request(text: str) -> bool:
    """ "meri booking 1 baje kar do" wala roop — badal/shift shabd
    bina bhi, maujooda booking ka samay badalne ki maang.

    Sirf pattern yahan hai; asal booking hai ya nahi ye DB se
    caller tay karta hai (booking na ho to purana bartav).
    Nayi booking, cancel, price sawal aur negation isme nahi aate.
    """
    low = _norm_bhasha(text)
    if not low:
        return False
    _neg = negated_actions(low)
    if _neg:
        # "cancel mat karo par time badal do" / "cancel nahi, 4
        # baje kar do": mana sirf cancel ka hai, positive maang
        # reschedule ki hai — wahi chalegi. Nayi booking ki saaf
        # maang ("haircut book kar do") isme nahi ghusegi.
        if (
            _neg == {"cancel"}
            and _positive_reschedule_signal(low)
            and not re.search(
                r"\b(?:nayi|naya|new|dusri|dusra)\s+(?:booking|appointment)\b"
                r"|\bbook\s+(?:kar|kardo)\b",
                low,
            )
            and not (
                any(w in low for w in ("price", "kitna", "kitne"))
                and not _TIME_SIGNAL.search(low)
            )
        ):
            return True
        return False
    if re.search(r"\b(?:nayi|naya|new|dusri|dusra)\s+(?:booking|appointment)\b", low):
        return False
    if any(w in low for w in ("cancel", "radd")):
        return False
    # Audit-3 B do-kaam: "meri booking 4 baje kar do aur haircut
    # price batao" — price sawal saath ho tab bhi reschedule
    # maang sach hai (price jawab nodes prefix me dega). Sirf
    # price sawal ("booking price kitna hai") me samay+kar-do
    # hai hi nahi, wo neeche ke pattern se khud bahar hai.
    if not re.search(r"\b(?:booking|appointment)\b", low):
        return False
    if not (_TIME_SIGNAL.search(low) or _DATE_SIGNAL.search(low)):
        return False
    return bool(
        re.search(
            r"\b(?:kar\s+do|kardo|kar\s+dijiye|kar\s+dena|kar\s+dijiyega"
            r"|move|change\s+kar|shift\s+kar)\b",
            low,
        )
    )


# ------------------------------------------------------------- galat date
_MONTHS = {
    "january": 1, "jan": 1, "janvari": 1, "janwari": 1,
    "february": 2, "feb": 2, "farvari": 2,
    "march": 3, "mar": 3,
    "april": 4, "apr": 4,
    "may": 5, "mai": 5,
    "june": 6, "jun": 6,
    "july": 7, "jul": 7, "julai": 7,
    "august": 8, "aug": 8, "agast": 8,
    "september": 9, "sep": 9, "sept": 9, "sitambar": 9,
    "october": 10, "oct": 10, "aktubar": 10,
    "november": 11, "nov": 11, "navambar": 11,
    "december": 12, "dec": 12, "disambar": 12,
}
_MONTH_NAMES = (
    "", "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)


def invalid_date_phrase(text: str, *, year: int | None = None) -> str | None:
    """ "31 February" jaisi na-hone-wali date ka phrase, warna None.

    Parser aisi date ko chupchaap gira deta tha aur bot dusri date
    ke slot dikha deta tha. 29 February leap saal me sahi hai —
    is saal ya agle saal (parser ke dono candidate) me padti ho
    to galat nahi maani jayegi.
    """
    low = _norm_bhasha(text)
    if not low:
        return None
    # Audit-3 B sudhaar: "31 february nahi, 28 february" me dusri
    # date hi sach hai — tail me date ho to sirf tail jaancho.
    _rev = re.split(
        r"\bnahi+n?\b(?!\s+to\b)|\bgalat\s+(?:bola|bol\s+diya)\b|\bsorry\b",
        low,
    )
    if len(_rev) > 1:
        _tail = _rev[-1].strip(" ,;")
        if re.search(
            r"\b\d{1,2}(?:st|nd|rd|th)?\s*(?:"
            + "|".join(sorted(_MONTHS, key=len, reverse=True))
            + r")\b|\b\d{1,2}[/\-]\d{1,2}\b",
            _tail,
        ):
            low = _tail
    month_alt = "|".join(sorted(_MONTHS, key=len, reverse=True))
    # Explicit saal bola ho to wahi saal sach hai: "29 February
    # 2027" galat hai chahe agla saal leap ho, aur "29 February
    # 2028" sahi hai chahe is saal leap na ho. Saal na bola ho
    # to parser ke dono candidate (is saal/agla saal) chalte hain.
    m = (
        re.search(
            rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s*({month_alt})\b"
            rf"\s*,?\s*(\d{{4}})\b",
            low,
        )
        or re.search(
            rf"\b({month_alt})\s+(\d{{1,2}})(?:st|nd|rd|th)?"
            rf"\s*,?\s*(\d{{4}})\b",
            low,
        )
        or re.search(
            rf"\b(\d{{4}})\s+({month_alt})\s+(\d{{1,2}})\b", low
        )
    )
    if m:
        groups = m.groups()
        if len(groups[0]) == 4 and groups[0].isdigit():
            explicit_year, mon_name, day = (
                int(groups[0]), groups[1], int(groups[2]),
            )
        elif groups[0].isdigit():
            day, mon_name, explicit_year = (
                int(groups[0]), groups[1], int(groups[2]),
            )
        else:
            mon_name, day, explicit_year = (
                groups[0], int(groups[1]), int(groups[2]),
            )
        mon = _MONTHS[mon_name]
        if day < 1 or day > calendar.monthrange(explicit_year, mon)[1]:
            return f"{day} {_MONTH_NAMES[mon]}"
        return None
    m = re.search(
        rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s*({month_alt})\b", low
    ) or re.search(
        rf"\b({month_alt})\s+(\d{{1,2}})(?:st|nd|rd|th)?\b", low
    )
    if m:
        if m.group(1).isdigit():
            day, mon_name = int(m.group(1)), m.group(2)
        else:
            mon_name, day = m.group(1), int(m.group(2))
        mon = _MONTHS[mon_name]
        years = [year, year + 1] if year else [2027, 2028]
        if day < 1 or all(
            day > calendar.monthrange(y, mon)[1] for y in years
        ):
            return f"{day} {_MONTH_NAMES[mon]}"
        return None
    m = re.search(r"\b(\d{1,2})[/\-](\d{1,2})(?:[/\-](\d{2,4}))?\b", low)
    if m:
        day, mon = int(m.group(1)), int(m.group(2))
        if mon < 1 or mon > 12 or day < 1 or day > 31:
            return m.group(0)
        yy = int(m.group(3)) if m.group(3) else None
        if yy is not None and yy < 100:
            yy += 2000
        years = [yy] if yy else ([year, year + 1] if year else [2027, 2028])
        if all(day > calendar.monthrange(y, mon)[1] for y in years):
            return f"{day} {_MONTH_NAMES[mon]}"
    return None


# ------------------------------------------------- galat samay sudhaar
_TIME_TOKEN = re.compile(
    r"\b(?:saade|saadhe|sava|sawa|paune|poune|pauna)\s+"
    r"(\d{1,2})(?::(\d{2}))?\s*(?:baje|bje|bajey|bajay|bjae|am|pm)?\b"
    r"|\b(\d{1,2})(?::(\d{2}))?\s*(?:baje|bje|bajey|bajay|bjae|am|pm)\b"
    r"|\b(\d{1,2}):(\d{2})\b",
    re.IGNORECASE,
)


def _time_token_valid(m: re.Match) -> bool:
    if m.group(5) is not None:
        hour, minute = int(m.group(5)), int(m.group(6))
        return 0 <= hour <= 23 and minute <= 59
    raw_hour = m.group(1) or m.group(3)
    raw_minute = m.group(2) or m.group(4)
    hour = int(raw_hour)
    minute = int(raw_minute) if raw_minute else 0
    return 1 <= hour <= 12 and minute <= 59


def corrected_invalid_time_text(text: str) -> str | None:
    """ "25 baje mat karna, 4 baje" wala sudhaar, warna None.

    Galat samay mana karke sahi samay bola gaya ho to galat hissa
    hata kar bacha hua text lauta do — parser phir sahi samay
    pakdega. Galat samay aakhir me ho ("4 baje nahi, 25 baje")
    ya sahi samay bola hi na ho to None: galat samay wala saaf
    error waisa hi chalega, purana sahi samay chupchaap booking
    nahi banega.
    """
    # Devanagari digit/baje/nahi bhi wahi sudhaar hai
    # ("२५ बजे नहीं, ४ बजे"); saaf kiya text Hinglish roop me
    # laut-ta hai, parser dono roop samajhta hai.
    raw = _norm_bhasha(text)
    tokens = list(_TIME_TOKEN.finditer(raw))
    for i, tok in enumerate(tokens):
        if _time_token_valid(tok):
            continue
        neg = re.match(
            r"\s*(?:mat|nahi|nahin|na|galat\s+(?:bola|bol\s+diya|bol\s+di)"
            r"|sorry|mera\s+matlab)\b"
            r"(?:\s+(?:karna|karo|karni|karne|chahiye|kar\s+do|kardo|kar))?"
            r"\s*[,;]?\s*",
            raw[tok.end():],
            re.IGNORECASE,
        )
        if not neg:
            return None
        rest_start = tok.end() + neg.end()
        if any(
            _time_token_valid(t) for t in tokens[i + 1:]
            if t.start() >= rest_start
        ):
            cleaned = " ".join(
                (raw[:tok.start()] + " " + raw[rest_start:]).split()
            )
            return cleaned or None
        return None
    return None


# ------------------------------------------------------ timing / address
# HOLD-20 (1 Jan 2027): beech me shabd ghusne se substring toot-ta tha
# ("kitne baje tak salon khulta hai" me "kitne baje khulta" nahi
# milta). Sawal-shabd aur khulta/band ke beech chhota antar chalega;
# "subah 10 baje book kar do" me na sawal-shabd hai na khulta, isliye
# booking revision timing nahi banta.
_TIMING_INSERTION_RE = re.compile(
    r"\b(?:kitne\s+baje|kab|kis\s+(?:time|samay))\b.{0,25}?"
    r"\b(?:khulta|khulti|khulte|khulega|khulegi|khulenge|khula|khule"
    r"|band\s+(?:hota|hoti|hote|hoga|hogi|hota\s+hai))\b"
)


def is_timing_question(text: str) -> bool:
    low = _norm_bhasha(text)
    if _TIMING_INSERTION_RE.search(low):
        return True
    return any(
        p in low
        for p in (
            "kab tak khule", "kab tak khula", "kab khulta", "kab khulti",
            "kab khulte", "kab band", "kitne baje khulta",
            "kitne baje khulte", "kitne baje khul", "kitne baje band",
            "timing", "timings", "opening hours", "open hours",
            "khule ho", "khulte ho", "khula hai", "khula rehta",
            "open hai kya", "open rehta", "are you open",
            "open today", "your hours", "hours kya",
            "kab se kab tak", "samay kya", "time kya hai khul",
            "what time do you open", "when do you close",
            "when do you open", "opening time", "closing time",
            "khulne ka time", "band hone ka time", "khulne ka samay",
            "band hone ka samay", "band kab", "close kab",
            "shop kab", "salon kab khul",
        )
    )


def is_address_question(text: str) -> bool:
    low = _norm_bhasha(text)
    return any(
        p in low
        for p in (
            "kahan hai", "kahan par hai", "kidhar hai", "address kya",
            "address bata", "address aur", "aur address", "pata kya",
            "pata bata", "location kya",
            "location bata", "where are you", "your address",
            "location bhejo", "location bhej", "address bhejo",
            "pata bhejo", "map bhejo", "location share",
            "kahan aana", "aana kahan", "kidhar padega",
            "kahan padega", "where is your", "where is the salon",
            "salon kahan", "shop kahan", "dukaan kahan",
        )
    )


def is_price_question(text: str) -> bool:
    """Price sawal hai kya ("massage price kitna hai")."""
    low = _norm_bhasha(text)
    return any(
        w in low
        for w in (
            "price", "rate", "kitna", "kitne", "kitni", "cost",
            "charge", "padega", "lagega", "fees", "daam",
            "कीमत", "दाम", "कितना", "कितने", "कितनी", "रेट", "चार्ज",
        )
    )


_DAY_ORDER = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_DAY_NAMES = {
    "mon": "Monday", "tue": "Tuesday", "wed": "Wednesday",
    "thu": "Thursday", "fri": "Friday", "sat": "Saturday",
    "sun": "Sunday",
}


def _fmt_hm(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    parts = value.strip().split(":")
    if len(parts) != 2:
        return None
    try:
        hour, minute = int(parts[0]), int(parts[1])
    except ValueError:
        return None
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    if hour < 12:
        period, h12 = "subah", (12 if hour == 0 else hour)
    elif hour < 16:
        period, h12 = "dopahar", (12 if hour == 12 else hour - 12)
    elif hour < 20:
        period, h12 = "shaam", hour - 12
    else:
        period, h12 = "raat", hour - 12
    return f"{period} {h12}:{minute:02d} baje" if minute else f"{period} {h12} baje"


def format_opening_hours(opening_hours: dict | None) -> str | None:
    """Business opening_hours JSON se ek saaf timing line.

    Shape seed wala hai: {"mon": ["10:00", "19:00"], "sun": None}.
    Data na ho/na samjhe to None — caller handoff karega, timing
    invent kabhi nahi hogi.
    """
    if not opening_hours or not isinstance(opening_hours, dict):
        return None
    windows: dict[str, tuple[str, str] | None] = {}
    for day in _DAY_ORDER:
        raw = opening_hours.get(day)
        window = None
        if isinstance(raw, (list, tuple)) and len(raw) == 2:
            open_s, close_s = _fmt_hm(raw[0]), _fmt_hm(raw[1])
            if open_s and close_s:
                window = (open_s, close_s)
        elif isinstance(raw, dict):
            open_s = _fmt_hm(raw.get("open") or raw.get("start"))
            close_s = _fmt_hm(raw.get("close") or raw.get("end"))
            if open_s and close_s:
                window = (open_s, close_s)
        windows[day] = window
    if not any(windows.values()):
        return None
    # Lagatar ek-jaise din ek saath: Monday–Saturday ... Sunday band.
    groups: list[tuple[list[str], tuple[str, str] | None]] = []
    for day in _DAY_ORDER:
        if groups and groups[-1][1] == windows[day]:
            groups[-1][0].append(day)
        else:
            groups.append(([day], windows[day]))
    parts: list[str] = []
    for days, window in groups:
        if len(days) == 1:
            label = _DAY_NAMES[days[0]]
        elif len(days) == 7:
            label = "Roz"
        else:
            label = f"{_DAY_NAMES[days[0]]}–{_DAY_NAMES[days[-1]]}"
        if window is None:
            parts.append(f"{label} band rehta hai")
        else:
            parts.append(f"{label} {window[0]} se {window[1]} tak khule hain")
    return "Humari timing: " + ". ".join(parts) + "."


# ---------------------------------------------------- unknown salon service
# Aam salon service shabd. Live list me na hon aur customer booking
# maange to saaf "available nahi" — service-list sawal se ghumana
# nahi. Price sawal isme nahi aata (unknown_price handoff purana
# raasta hai, golden g33), isliye makeup/bridal jaan-bujh kar bahar.
_SALON_SERVICE_WORDS = (
    "massage", "manicure", "pedicure", "waxing", "threading",
    "mehndi", "mehendi", "balayage", "smoothening", "rebonding",
    "cleanup", "bleach", "detan", "keratin", "facial", "haircut",
    "beard", "shave", "trim", "spa", "colour", "color",
)
# Audit-3 B: aam typo/Hinglish roop bhi wahi service hai —
# "malish/masage/मालिश karwana hai" chupchaap girna nahi chahiye.
_SERVICE_ALIASES = {
    "malish": "massage", "masage": "massage", "massag": "massage",
    "masaj": "massage", "menicure": "manicure",
    "pedicuree": "pedicure", "wax": "waxing",
    "thread": "threading", "mehandi": "mehndi",
    "facail": "facial", "feshial": "facial",
    "haircutt": "haircut", "balayaj": "balayage",
    "smoothning": "smoothening", "rebond": "rebonding",
    "clean-up": "cleanup", "clean up": "cleanup",
}


def unknown_salon_service(
    text: str, live_service_names: list[str]
) -> str | None:
    """Bola gaya salon service jo live list me nahi hai, warna None."""
    low = _norm_bhasha(text)
    live_tokens: set[str] = set()
    for name in live_service_names or []:
        live_tokens.update(re.findall(r"[a-z]+", (name or "").lower()))
    for alias, canonical in _SERVICE_ALIASES.items():
        if re.search(rf"\b{re.escape(alias)}\b", low) and (
            canonical not in live_tokens and alias not in live_tokens
        ):
            return canonical.title()
    for word in _SALON_SERVICE_WORDS:
        if re.search(rf"\b{word}\b", low) and word not in live_tokens:
            return word.title()
    return None


def is_booking_request_text(text: str) -> bool:
    low = _norm_bhasha(text)
    return bool(
        re.search(
            r"\b(?:book|booking|appointment|karwana|karwani|karvani"
            r"|karani|chahiye|kar\s+do|kardo|want|need|schedule"
            r"|can\s+i\s+get|katwana|banwana)\b",
            low,
        )
        # HOLD-12 (1 Jan 2027): English availability roop bhi booking
        # maang hai jab service ke liye poochha gaya ho ("Are you
        # available for a wax ... on Wednesday at 11 AM?"). Sirf
        # "available hai kya" (audience/unknown-fact) isme nahi aata.
        or re.search(r"\bare\s+you\s+available\s+for\b", low)
    )


# ---------------------------------------------------------------- horizon
def horizon_reply(human_date: str, horizon_days: object) -> str:
    """Door ki date par ek saaf jawab — nearest/slot mix nahi."""
    days = horizon_days if horizon_days else 30
    date_part = f"*{human_date}* " if human_date else ""
    return (
        f"Maafi, {date_part}bahut door hai — booking sirf *{days} din* "
        f"aage tak hoti hai, isliye us date ki booking abhi nahi ho "
        f"sakti. {days} din ke andar ki koi date bata dijiye, main "
        "usi par slots dikha dunga."
    )


# ------------------------------------------------------- audit2 16-19 pure
from datetime import datetime as _dt, timezone as _tz
from decimal import Decimal as _Dec

MAX_SANE_DURATION_MIN = 480
MAX_SANE_PRICE_INR = _Dec("100000")


def norm_service_name(name: str) -> str:
    """Duplicate pehchan ka ek hi sach (audit3 B+C merge).

    "Hair-Spa" = "Hair Spa" = "hair  spa", "Massage." = "Massage",
    zero-width wala naam bhi wahi, aur "HairSpa" (camel, B wala
    roop) bhi "Hair Spa" hi hai. NFKC + casefold, format/
    zero-width character (category Cf) gayab, punctuation/symbol
    ki jagah space. Akshar/ank aur combining mark (Devanagari
    matra) bache rehte hain, isliye Hindi naam khaali nahi hota.
    DB index (audit3c) camel wala roop nahi pakadta — app guard
    yahi pehla sach hai, index race par backstop hai.
    """
    import unicodedata

    text = unicodedata.normalize("NFKC", str(name or ""))
    text = "".join(
        ch for ch in text if unicodedata.category(ch) != "Cf")
    # Camel split casefold se pehle (B): HairSpa -> Hair Spa.
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text)
    text = "".join(
        ch if (ch.isalnum()
               or unicodedata.category(ch).startswith("M"))
        else " "
        for ch in text.casefold())
    return " ".join(text.split())


def sane_service_warning(name, price, duration_min):
    bits = []
    try:
        p = _Dec(str(price)) if price is not None else None
    except Exception:
        p = None
    if p is not None and p < 0:
        bits.append(f"price \u20b9{p:,.0f} negative hai")
    elif p is not None and p > MAX_SANE_PRICE_INR:
        bits.append(f"price \u20b9{p:,.0f} bahut zyada hai")
    try:
        dur = int(duration_min) if duration_min is not None else None
    except (TypeError, ValueError):
        dur = None
    if dur is not None and dur <= 0:
        bits.append(f"duration {dur} minute sahi nahi hai")
    elif dur is not None and dur > MAX_SANE_DURATION_MIN:
        bits.append(f"duration {dur} minute "
                    f"({dur // 60} ghante) bahut lamba hai")
    if not bits:
        return None
    return (f"Chetaavni: '{name}' ka " + " aur ".join(bits) +
            " — sahi hai to confirm karke save karo.")


def future_done_blocked(starts_at, status, now=None):
    if status not in ("completed", "no_show"):
        return None
    now = now or _dt.now(_tz.utc)
    start = starts_at
    if start.tzinfo is None:
        start = start.replace(tzinfo=_tz.utc)
    if start > now:
        return ("Ye booking abhi aayi nahi hai — samay se pehle "
                "Done/No-show nahi hoga. Booking ke samay par "
                "mark karo.")
    return None
