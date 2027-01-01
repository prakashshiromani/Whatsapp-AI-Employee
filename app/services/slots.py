"""Slot logic & Hinglish relative date/time parser — pure functions, testable without DB.

Scenario pack G5+G14 (2026-12-20): poora Hinglish time/date parser.
- Fractions: saade/saadhe (+30), sava/sawa (+15), paune/poune
  (-15, agle ghante se pehle), dedh = 1:30, dhai = 2:30.
  "baje" ke typo (bje/bajey) bhi time hain; galat samay
  ("25 baje") chupchaap ignore nahi hota — invalid_time signal
  ke saath clarification banta hai.
- Day-parts: subah/dopahar/shaam/raat AM/PM ki jagah lete hain;
  "12 baje" bina marker ke dopahar (noon) hai, "raat 12 baje" = 00:00.
- Dates: kal/parso/aaj (IST anchor — 23:52 par "kal" agla calendar
  din, 00:30 IST par "aaj" wahi calendar din), weekday naam
  (somvaar.../Monday...), numeric DD/MM, "21 December", "15 tareekh",
  Devanagari digits, dot-times ("11.30"), "1100 hrs".
- Weekday ab ambiguous clarification nahi deta: agla occurrence seedha
  resolve hota hai aur confirm card poori date dikhata hai (G14).
"""
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
_WEEKDAYS = {
    "monday": 0, "mon": 0, "somwar": 0, "somvaar": 0, "somvar": 0,
    "tuesday": 1, "tue": 1, "mangalwar": 1, "mangalvaar": 1, "mangalvar": 1,
    "wednesday": 2, "wed": 2, "budhwar": 2, "budhvaar": 2, "budhvar": 2,
    "thursday": 3, "thu": 3, "guruwar": 3, "guruvaar": 3, "guruvar": 3,
    "friday": 4, "fri": 4, "shukrawar": 4, "shukravaar": 4, "shukravar": 4,
    "saturday": 5, "sat": 5, "shaniwar": 5, "shanivaar": 5, "shanivar": 5,
    "sunday": 6, "sun": 6, "raviwar": 6, "ravivaar": 6, "ravivar": 6,
}
_MONTHS = {
    "january": 1, "jan": 1, "janvari": 1, "janwari": 1,
    "february": 2, "feb": 2, "farvari": 2, "february": 2,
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
_HOUR_WORDS = {
    "ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4, "paanch": 5,
    "panch": 5, "chhe": 6, "chhah": 6, "saat": 7, "aath": 8, "nau": 9,
    "das": 10, "gyarah": 11, "barah": 12,
}
_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
# "baje" ke aam typo — sirf ghante ke turant baad lagein tabhi
# time hain; akela number ya price ("300 rupees") time nahi banta.
_BAJE = r"(?:baje|baaje|bajey|baajey|bajee|bajay|bajaye|bjee|bje|bjae|bjey)"
_HALF_WORDS = ("saade", "sade", "saadhe", "sadhe")
_QUARTER_WORDS = ("sava", "sawa")
_PAUNE_WORDS = ("paune", "pauna", "poune", "paunee")
_FRACTION_WORDS = _HALF_WORDS + _QUARTER_WORDS + _PAUNE_WORDS
_FRACTION_ALT = "|".join(sorted(_FRACTION_WORDS, key=len, reverse=True))


_DEVANAGARI_WORDS = {
    "बजे": "baje", "कल": "kal", "आज": "aaj", "परसो": "parso",
    "परसों": "parso", "सुबह": "subah", "शाम": "shaam", "रात": "raat",
    "दोपहर": "dopahar", "साढ़े": "saade", "साढे": "saade",
    "सवा": "sava", "पौने": "paune", "डेढ़": "dedh", "ढाई": "dhai",
    # Audit-3 B: ghanta-shabd, weekday, mahina, revision shabd —
    # "साढ़े चार बजे" / "कल चार बजे" / "२५ बजे नहीं, ४ बजे" bhi
    # wahi parse hon jo Hinglish roop hote hain.
    "एक": "ek", "दो": "do", "तीन": "teen", "चार": "chaar",
    "पाँच": "paanch", "पांच": "paanch", "छह": "chhe", "छः": "chhe",
    "सात": "saat", "आठ": "aath", "नौ": "nau", "दस": "das",
    "ग्यारह": "gyarah", "बारह": "barah",
    "सोमवार": "somwar", "मंगलवार": "mangalwar", "बुधवार": "budhwar",
    "गुरुवार": "guruwar", "शुक्रवार": "shukrawar",
    "शनिवार": "shaniwar", "रविवार": "raviwar",
    "जनवरी": "january", "फरवरी": "february", "मार्च": "march",
    "अप्रैल": "april", "मई": "may", "जून": "june", "जुलाई": "july",
    "अगस्त": "august", "सितंबर": "september", "अक्टूबर": "october",
    "नवंबर": "november", "दिसंबर": "december",
    "नहीं": "nahi", "नही": "nahi", "तारीख": "tareekh",
    "अगले साल": "agle saal", "अगला साल": "agle saal",
    "अगले महीने": "agle mahine", "अगले हफ्ते": "agle hafte",
    "दिन बाद": "din baad", "साल बाद": "saal baad",
}


def normalize_digits(text: str) -> str:
    """Devanagari digits + aam samay-shabd Hinglish me badlo (G14)."""
    out = (text or "").translate(_DEVANAGARI_DIGITS)
    # Lambe shabd pehle: "दोपहर" ke andar ka "दो" pehle badal gaya
    # to dopahar toot jayega; "परसों" > "परसो" bhi yahi wajah hai.
    for dev, hin in sorted(
        _DEVANAGARI_WORDS.items(), key=lambda kv: -len(kv[0])
    ):
        out = out.replace(dev, hin)
    return out


# Audit-3 B revision: "kal 4 baje nahi, 5 baje" / "parso nahi, kal"
# / "25 baje galat bola, 4 baje" — dusra hissa hi sach hai. Marker
# ke baad wala hissa (tail) jeet-ta hai; tail me sirf samay ho to
# pehle wali date bachi rehti hai, sirf date ho to pehla samay.
# "nahi to" (warna) revision nahi hai.
_REVISION_RE = re.compile(
    r"\bnahi+n?\b(?!\s+to\b)"
    r"|\bmat\s+(?:karna|karo|karni|karne)\b"
    r"|\bgalat\s+(?:bola|bol\s+diya|bol\s+di)\b"
    r"|\bsorry\b"
    r"|\bmera\s+matlab\b"
)


def _revision_split(low: str) -> tuple[str, str] | None:
    """Aakhri revision marker par (head, tail), warna None."""
    matches = list(_REVISION_RE.finditer(low))
    if not matches:
        return None
    m = matches[-1]
    head = low[: m.start()].strip(" ,;")
    tail = low[m.end():].strip(" ,;")
    if not tail:
        return None
    return head, tail


@dataclass(frozen=True)
class ParsedDateTime:
    target_date: date | None
    target_time: time | None
    starts_at: datetime | None
    ambiguous: bool = False
    clarification_prompt: str | None = None
    # G5/G14: din ka hissa jo customer ne bola (subah/dopahar/shaam/
    # raat) ya jo parse se nikla; confirm card isi se sach bolta hai.
    daypart: str | None = None
    # True jab manga gaya samay IST now se peeche hai (past-time offer
    # ke liye; booking kabhi past me nahi banti).
    is_past: bool = False
    # Galat samay bola gaya ("25 baje") to offending phrase, warna
    # None. Iske saath ambiguous=True aur clarification_prompt set
    # hota hai — nodes saaf error de, chupchaap ignore ya badal
    # kar booking kabhi na kare.
    invalid_time: str | None = None


def _daypart_of(low: str) -> str | None:
    # HARD-14 (1 Jan 2027): English daypart bhi wahi sach hai —
    # evening=shaam, morning=subah, afternoon/noon=dopahar,
    # night=raat. Greeting wala roop ("good evening") daypart
    # nahi hai, pehle hata do warna akela greeting samay banega.
    low = re.sub(
        r"\bgood\s+(?:morning|afternoon|evening|night)\b", " ", low
    )
    for part in ("subah", "dopahar", "shaam", "raat"):
        if part in low:
            return part
    for word, part in (
        ("evening", "shaam"),
        ("afternoon", "dopahar"),
        ("morning", "subah"),
        ("noon", "dopahar"),
        ("night", "raat"),
    ):
        if re.search(rf"\b{word}\b", low):
            return part
    if re.search(r"\bpm\b", low):
        return "shaam"
    if re.search(r"\bam\b", low):
        return "subah"
    return None


def _apply_daypart(hour12: int, minute: int, daypart: str | None) -> time | None:
    """12-hour ghante ko day-part se 24-hour me badlo.

    Bina marker: 12 = dopahar (noon), 1..7 = PM (salon hours wala
    purana niyam), 8..11 = AM. Marker ke saath: subah 12 = 00:00,
    dopahar 12 = 12:00, raat 12 = 00:00, shaam 7 = 19:00.
    """
    if not (1 <= hour12 <= 12) or not (0 <= minute <= 59):
        return None
    if daypart == "subah":
        hour = 0 if hour12 == 12 else hour12
    elif daypart == "dopahar":
        hour = 12 if hour12 == 12 else hour12 + 12
        if hour > 15 and hour12 > 3:
            # "dopahar 5 baje" asal me shaam hai; 17:00 hi sach hai.
            hour = hour12 + 12 if hour12 <= 11 else 12
    elif daypart == "shaam":
        hour = 12 if hour12 == 12 else hour12 + 12
    elif daypart == "raat":
        hour = 0 if hour12 == 12 else hour12 + 12
    else:
        if hour12 == 12:
            hour = 12
        elif 1 <= hour12 <= 7:
            hour = hour12 + 12
        else:
            hour = hour12
    if 0 <= hour <= 23:
        return time(hour, minute)
    return None


def invalid_time_phrase(text: str) -> str | None:
    """Galat samay wala phrase ("25 baje", "4:75") pakdo, warna None.

    Sirf pakke time-sanket par: ghanta + baje/typo (bje/bajey),
    fraction + ghanta, colon time, ya "2500 hrs". Akela number,
    price ("300 rupees") aur tareekh ("25 tareekh", "25/12")
    galat time nahi hai. "25 baje nahi, 4 baje" me sudhara hua
    samay hi maana jata hai — "nahi" ke baad wala hissa hi
    jaancha jata hai, taaki "4 baje nahi, 25 baje" phanse aur
    sudhra hua "4 baje" na phanse.
    """
    low = " ".join(normalize_digits(text or "").lower().split())
    # Revision ("25 baje nahi/galat bola/sorry, 4 baje"): tail me
    # sahi samay ho to galat hissa radd hai; tail me samay hi na
    # ho ("25 baje nahi, kal") to galat samay sudhra nahi maana
    # jayega — poora text jaancha jayega.
    split = _revision_split(low)
    if split is not None:
        _head, _tail = split
        _tail_time, _ = _parse_time_phrase_once(_tail)
        if _tail_time is not None or _invalid_time_once(_tail):
            low = _tail
    return _invalid_time_once(low)


def _invalid_time_once(low: str) -> str | None:
    """Ek hisse (bina revision) me galat samay ka phrase, warna None."""
    # Fraction + galat ghanta: "saadhe 13 baje", "paune 25".
    m = re.search(rf"\b(?:{_FRACTION_ALT})\s+(\d{{1,2}})\b", low)
    if m and not 1 <= int(m.group(1)) <= 12:
        return m.group(0)
    # Ghanta + baje/typo: baje wala ghanta 1..12 hi hota hai,
    # "13 baje"/"25 baje"/"0 bje" saaf galat hai. Colon/dot time
    # ka minute hissa ghanta nahi hai — "2:30 baje"/"2.30 baje"
    # sahi samay hai, "30 baje" galat nahi (86-fix group2:
    # verified reschedule slot :30 par tha aur har resched_time
    # cell invalid_time clarification par ruk jata tha).
    for m in re.finditer(rf"(?<![\d:.])(\d{{1,2}})\s*{_BAJE}\b", low):
        if not 1 <= int(m.group(1)) <= 12:
            return m.group(0)
    # Colon time: "25:00", "4:75".
    for m in re.finditer(r"\b(\d{1,2}):(\d{2})\b", low):
        if int(m.group(1)) > 23 or int(m.group(2)) > 59:
            return m.group(0)
    # Military: "2500 hrs".
    m = re.search(r"\b(\d{2})(\d{2})\s*(?:hrs|hours|hr)\b", low)
    if m and (int(m.group(1)) > 23 or int(m.group(2)) > 59):
        return m.group(0)
    return None


def parse_time_phrase(text: str) -> tuple[time | None, str | None]:
    """Sirf samay parse karo: (time, daypart). Date yahan nahi banti.

    Revision ("kal 4 baje nahi, 5 baje" / "25 baje sorry, 4 baje")
    me dusra hissa hi sach hai; tail me sirf date ho ("4 baje
    nahi, parso") to pehla samay bacha rehta hai.
    """
    low = " ".join(normalize_digits(text or "").lower().split())
    split = _revision_split(low)
    if split is not None:
        head, tail = split
        tail_time, tail_daypart = _parse_time_phrase_once(tail)
        if tail_time is not None:
            return tail_time, tail_daypart or _daypart_of(head)
        if _invalid_time_once(tail) is not None:
            # Sudhaar wala samay hi galat hai ("4 nahi, 25 baje").
            return None, tail_daypart or _daypart_of(head)
        if _DATE_SIGNAL_RE.search(tail):
            head_time, head_daypart = _parse_time_phrase_once(head)
            return head_time, head_daypart or tail_daypart
        # Tail me na samay na date ("4 baje nahi hoga"): mana hai,
        # pehla samay chupchaap chuna nahi jayega.
        if head and re.search(
            r"\b\d{1,2}\s*(?:baje|bajay|am|pm)\b", head
        ):
            return None, tail_daypart or _daypart_of(head)
    return _parse_time_phrase_once(low)


_DATE_SIGNAL_RE = re.compile(
    r"\b(?:kal|parso|aaj|tomorrow|today|tareekh|tarikh|agle|next)\b"
    r"|\b\d{1,2}[/\-]\d{1,2}\b"
    r"|\b(?:somwar|somvaar|mangalwar|mangalvaar|budhwar|guruwar"
    r"|shukrawar|shaniwar|raviwar|monday|tuesday|wednesday"
    r"|thursday|friday|saturday|sunday)\b"
)


def _parse_time_phrase_once(text: str) -> tuple[time | None, str | None]:
    """Ek hisse (bina revision) ka samay parse karo: (time, daypart).

    Fractions: saadhe/saade gyarah = 11:30, sava/sawa gyarah =
    11:15, paune/poune chaar = 3:45, dedh = 1:30, dhai = 2:30.
    "4 bje"/"4 bajey" jaise baje-typo bhi time hain. Dot-time
    "11.30" aur "11:" bhi chalte hain. Bare number ("600 discount")
    time nahi banta — colon/baje/am/pm/day-part/fraction chahiye.
    Galat samay ("25 baje") par time None aata hai; wajah
    invalid_time_phrase / ParsedDateTime.invalid_time se milti hai.
    """
    low = " ".join(normalize_digits(text or "").lower().split())
    if not low:
        return None, None
    daypart = _daypart_of(low)
    if invalid_time_phrase(low) is not None:
        return None, daypart

    # dedh / dhai (ghanta sawal "dedh ghanta lagega" time nahi hai).
    if re.search(r"\bdedh\b", low) and "ghanta" not in low and "ghante" not in low:
        return _apply_daypart(1, 30, daypart), daypart
    if re.search(r"\bdhai\b", low) and "ghanta" not in low and "ghante" not in low:
        return _apply_daypart(2, 30, daypart), daypart

    # saadhe / sava / paune (+ spelling variants) + hour (word ya digit).
    frac = re.search(
        rf"\b({_FRACTION_ALT})\s+"
        r"(ek|do|teen|chaar|char|paanch|panch|chhe|chhah|saat|aath|nau|das|gyarah|barah|\d{1,2})\b",
        low,
    )
    if frac:
        kind = frac.group(1)
        raw_h = frac.group(2)
        hour12 = _HOUR_WORDS.get(raw_h, int(raw_h) if raw_h.isdigit() else None)
        if hour12 is not None and 1 <= hour12 <= 12:
            if kind in _HALF_WORDS:
                return _apply_daypart(hour12, 30, daypart), daypart
            if kind in _QUARTER_WORDS:
                return _apply_daypart(hour12, 15, daypart), daypart
            # paune: agle ghante se 15 minute pehle (paune chaar = 3:45).
            prev_h = 12 if hour12 == 1 else hour12 - 1
            return _apply_daypart(prev_h, 45, daypart), daypart

    # Hour word + baje/typo ("gyarah baje", "chaar bje shaam").
    m = re.search(
        rf"\b(ek|do|teen|chaar|char|paanch|panch|chhe|chhah|saat|aath|nau|das|gyarah|barah)\s*{_BAJE}\b",
        low,
    )
    if m:
        return _apply_daypart(_HOUR_WORDS[m.group(1)], 0, daypart), daypart

    # English: "3 o'clock" / "three o'clock" / "at 3" / "at 3:30 pm"
    # (Audit-3 B LLM-fail English booking). "at 300 rupees" price
    # hai — ghanta 1..12 aur rupees wala number yahan nahi phansta.
    _EN_HOURS = {
        "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
        "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
        "eleven": 11, "twelve": 12,
    }
    m = re.search(
        r"\b(\d{1,2}|one|two|three|four|five|six|seven|eight|nine"
        r"|ten|eleven|twelve)\s*o'?clock\b",
        low,
    )
    if m:
        raw_h = m.group(1)
        hour12 = int(raw_h) if raw_h.isdigit() else _EN_HOURS[raw_h]
        if 1 <= hour12 <= 12:
            return _apply_daypart(hour12, 0, daypart), daypart
        return None, daypart
    m = re.search(
        r"\bat\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b"
        r"(?!\s*(?:rupees?|rupaye|rs|price|discount)\b)",
        low,
    )
    if m and 1 <= int(m.group(1)) <= 12:
        minute = int(m.group(2)) if m.group(2) else 0
        if minute <= 59:
            marker = (
                "subah" if m.group(3) == "am"
                else "shaam" if m.group(3) == "pm" else daypart
            )
            return _apply_daypart(int(m.group(1)), minute, marker), daypart

    # Military "1100 hrs" / "1100 hours".
    m = re.search(r"\b([01]\d|2[0-3])([0-5]\d)\s*(?:hrs|hours|hr)\b", low)
    if m:
        return time(int(m.group(1)), int(m.group(2))), daypart

    # Numeric HH:MM / HH.MM / "11:" pehle (colon pakka khaya jaye).
    m = re.search(r"\b(\d{1,2})[:.](\d{0,2})(?!\d)", low)
    if m:
        hour = int(m.group(1))
        minute = int(m.group(2)) if m.group(2) else 0
        if minute > 59:
            return None, daypart
        if hour > 12:
            return (time(hour, minute) if hour <= 23 else None), daypart
        if hour == 0:
            return time(0, minute), daypart
        return _apply_daypart(hour, minute, daypart), daypart
    # Numeric "11 baje" / "4 bje" / "4 pm": date ke number
    # ("21/12", "21 december") time nahi hain — unhe chhod kar
    # aage badho. Baje-typo ghante ke turant baad hi time banata
    # hai, isliye price wala number ("300 rupees") nahi phansta.
    for m in re.finditer(rf"\b(\d{{1,2}})\s*(am|pm|{_BAJE})?\b", low):
        before = low[: m.start()]
        after = low[m.end():]
        if before.rstrip().endswith("/") or after.lstrip().startswith("/"):
            continue
        if re.match(r"\s*(?:" + "|".join(sorted(_MONTHS, key=len, reverse=True)) + r")\b", after):
            continue
        hour = int(m.group(1))
        suffix = m.group(2)
        if suffix is None and re.match(
            r"\s*(?:rupees?|rupaye|rupay|rs|price|discount)\b", after
        ):
            # "shaam 4 rupees" price hai, samay nahi.
            continue
        if suffix is None and daypart is None and low != m.group(0).strip():
            continue
        if suffix in ("am", "pm"):
            return _apply_daypart(hour, 0, "subah" if suffix == "am" else "shaam"), daypart
        if hour > 12 or hour == 0:
            continue
        return _apply_daypart(hour, 0, daypart), daypart
    return None, daypart


def _add_months(d: date, months: int) -> date:
    total = (d.year * 12 + (d.month - 1)) + months
    year, month = divmod(total, 12)
    month += 1
    # Mahine ke dinon se zyada din ho to mahine ka aakhri din.
    day = d.day
    while True:
        try:
            return date(year, month, day)
        except ValueError:
            day -= 1


def parse_hinglish_datetime(text: str, now: datetime) -> ParsedDateTime:
    """Parse Hinglish relative date/time phrases like 'kal 1 baje dopahar', 'parso shaam 5 baje'.

    Revision (Audit-3 B): "kal 4 baje nahi, 5 baje" me samay dusra
    wala, date pehli wali; "parso nahi, kal 4 baje" me date dusri
    wali; "21 december nahi, 22 december 4 baje" me dono dusre
    wale. Galat samay sudhra ho ("25 baje sorry, 4 baje") to
    invalid nahi banta, sudhaar hi galat ho ("4 nahi, 25 baje")
    to invalid dusre wala hi banta hai.
    """
    low = " ".join(normalize_digits(text or "").lower().split())
    split = _revision_split(low)
    if split is None:
        return _parse_hinglish_once(low, now)
    head, tail = split
    tail_parsed = _parse_hinglish_once(tail, now)
    if not head:
        return tail_parsed
    head_parsed = _parse_hinglish_once(head, now)
    # Tail me kuch bhi date/time na ho aur head me ho ("kal 4 baje
    # nahi hoga" / "cancel nahi karni kal 4 baje" ka ulta) — pehla
    # hissa radd hai ya mana hai, ye parser nahi tay karega; tail
    # khaali ho to head ka date/time bhi nahi chalega jab tail me
    # mana wala shabd ho. Saral niyam: tail date/time jeet-ta hai,
    # jo hissa tail me na ho wo head se sirf tab aata hai jab tail
    # me dusra hissa (date ya time) bola gaya ho.
    tail_has = (
        tail_parsed.target_date is not None
        or tail_parsed.target_time is not None
        or tail_parsed.invalid_time is not None
    )
    if not tail_has:
        return tail_parsed
    target_date = tail_parsed.target_date or head_parsed.target_date
    target_time = tail_parsed.target_time or (
        None if tail_parsed.invalid_time else head_parsed.target_time
    )
    invalid = tail_parsed.invalid_time or (
        head_parsed.invalid_time
        if tail_parsed.target_time is None
        else None
    )
    if invalid is not None:
        target_time = None
    now_ist = now.astimezone(IST) if now.tzinfo else now.replace(tzinfo=IST)
    starts_at = (
        datetime.combine(target_date, target_time, tzinfo=IST)
        if target_date and target_time
        else None
    )
    return ParsedDateTime(
        target_date=target_date,
        target_time=target_time,
        starts_at=starts_at,
        ambiguous=invalid is not None,
        clarification_prompt=(
            f'"{invalid}" sahi samay nahi hai. Sahi time batao, '
            "jaise shaam 4 baje ya saadhe 4 baje."
            if invalid is not None
            else None
        ),
        daypart=tail_parsed.daypart or head_parsed.daypart,
        is_past=bool(starts_at is not None and starts_at <= now_ist),
        invalid_time=invalid,
    )


def _parse_hinglish_once(text: str, now: datetime) -> ParsedDateTime:
    """Ek hisse (bina revision) ka date/time parse."""
    low = " ".join(normalize_digits(text or "").lower().split())
    now_ist = now.astimezone(IST) if now.tzinfo else now.replace(tzinfo=IST)
    base_date = now_ist.date()

    target_date: date | None = None

    # "2 mahine baad" / "agle mahine" / "next month": horizon nodes
    # me lagta hai; parser sach wali door ki date deta hai.
    m_months = re.search(r"\b(\d{1,2})\s*mahine?\s*baad\b", low)
    if m_months:
        target_date = _add_months(base_date, int(m_months.group(1)))
        m_tar0 = re.search(r"\b(\d{1,2})\s*(?:tareekh|tarikh|taareekh)\b", low)
        if m_tar0:
            try:
                target_date = target_date.replace(day=int(m_tar0.group(1)))
            except ValueError:
                pass
    elif "agle mahine" in low or "next month" in low or "mahine baad" in low:
        target_date = _add_months(base_date, 1)

    # Audit-3 B door date: "90 din baad" / "in 90 days" / "2 saal
    # baad" — horizon jawab nodes dega, parser sach wali date dega
    # (pehle ye gir jata tha aur najdeek slot dikh jata tha).
    if target_date is None:
        m_days = (
            re.search(r"\b(\d{1,3})\s*(?:din|days?)\s*(?:baad|later)\b", low)
            or re.search(r"\bin\s+(\d{1,3})\s+days?\b", low)
            or re.search(r"\b(\d{1,3})\s*(?:hafte|weeks?)\s*(?:baad|later)\b", low)
        )
        if m_days:
            n = int(m_days.group(1))
            if "hafte" in m_days.group(0) or "week" in m_days.group(0):
                n *= 7
            target_date = base_date + timedelta(days=n)
    if target_date is None:
        m_years = (
            re.search(r"\b(\d{1,2})\s*(?:saal|years?)\s*(?:baad|later)\b", low)
            or re.search(r"\bafter\s+(\d{1,2})\s+years?\b", low)
        )
        if m_years:
            target_date = _add_months(base_date, 12 * int(m_years.group(1)))
    # "agle saal" / "next year": mahina/tareekh saath boli ho to
    # neeche month wala hissa agle saal me banayega; akela ho to
    # ek saal aage ki wahi date.
    _next_year = "agle saal" in low or "next year" in low
    if target_date is None and _next_year and not re.search(
        r"\b(?:" + "|".join(sorted(_MONTHS, key=len, reverse=True)) + r")\b",
        low,
    ):
        target_date = _add_months(base_date, 12)
    if target_date is None and (
        "agle hafte" in low or "next week" in low
    ) and not any(re.search(rf"\b{w}\b", low) for w in _WEEKDAYS):
        target_date = base_date + timedelta(days=7)

    if target_date is None and "parso" in low:
        target_date = base_date + timedelta(days=2)
    if target_date is None and re.search(r"\bkal\b", low):
        # "kal aaya tha" wala past-reference booking date nahi hai:
        # aaya/gaya/tha ke saath kal = beeta kal, aage ka din nahi.
        if not (
            re.search(r"\bkal\b[^.]{0,20}\b(aaya|aayi|gaya|gayi|tha|thi)\b", low)
            or re.search(r"\b(aaya|aayi|gaya|gayi|tha|thi)\b[^.]{0,20}\bkal\b", low)
        ):
            target_date = base_date + timedelta(days=1)
    if target_date is None and ("aaj" in low or "today" in low):
        target_date = base_date
    if target_date is None and "day after tomorrow" in low:
        target_date = base_date + timedelta(days=2)
    if target_date is None and "tomorrow" in low:
        target_date = base_date + timedelta(days=1)

    if target_date is None:
        # Numeric date: DD/MM, DD-MM, DD.MM (saal ke saath ya bina).
        m_num = re.search(r"\b(\d{1,2})[/\-.](\d{1,2})(?:[/\-.](\d{2,4}))?\b", low)
        # Dot-time "11.30" date nahi hai: dot wala pattern tabhi date
        # jab slash/dash ho ya saal saath ho.
        if m_num and ("/" in m_num.group(0) or "-" in m_num.group(0) or m_num.group(3)):
            dd, mm = int(m_num.group(1)), int(m_num.group(2))
            yy = int(m_num.group(3)) if m_num.group(3) else None
            if yy is not None and yy < 100:
                yy += 2000
            try:
                cand = date(yy or base_date.year, mm, dd)
                if yy is None and cand < base_date:
                    cand = date(base_date.year + 1, mm, dd)
                target_date = cand
            except ValueError:
                target_date = None
    if target_date is None:
        # "21 December" / "December 21" / "15th August" / saal ke
        # saath "10 January 2028" (Audit-3 B: bola gaya saal hi
        # sach hai — pehle saal gir jata tha, 2028 ki jagah 2027
        # ban jata tha aur 29 Feb 2028 galat date ban jati thi).
        month_alt = "|".join(sorted(_MONTHS, key=len, reverse=True))
        m_mon = re.search(
            rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s*({month_alt})\b"
            rf"(?:\s*,?\s*(\d{{4}})\b)?",
            low,
        )
        if m_mon:
            day_n = int(m_mon.group(1))
            mon_n = _MONTHS[m_mon.group(2)]
            year_n = int(m_mon.group(3)) if m_mon.group(3) else None
        else:
            m_mon = re.search(
                rf"\b({month_alt})\s+(\d{{1,2}})(?:st|nd|rd|th)?\b"
                rf"(?:\s*,?\s*(\d{{4}})\b)?",
                low,
            )
            if m_mon:
                mon_n = _MONTHS[m_mon.group(1)]
                day_n = int(m_mon.group(2))
                year_n = int(m_mon.group(3)) if m_mon.group(3) else None
        if m_mon:
            try:
                if year_n is not None:
                    # Explicit saal: wahi saal, beet gaya ho tab bhi
                    # (past raasta nodes ka hai, saal badalna nahi).
                    target_date = date(year_n, mon_n, day_n)
                elif _next_year:
                    target_date = date(base_date.year + 1, mon_n, day_n)
                else:
                    cand = date(base_date.year, mon_n, day_n)
                    if cand < base_date:
                        cand = date(base_date.year + 1, mon_n, day_n)
                    target_date = cand
            except ValueError:
                target_date = None
    if target_date is None:
        # "15 tareekh" / "15 tarikh": is mahine ki 15, beet gayi ho to
        # agle mahine ki.
        m_tar = re.search(r"\b(\d{1,2})\s*(?:tareekh|tarikh|taareekh)\b", low)
        if m_tar:
            dd = int(m_tar.group(1))
            try:
                cand = date(base_date.year, base_date.month, dd)
                if cand < base_date:
                    cand = _add_months(cand, 1)
                target_date = cand
            except ValueError:
                target_date = None
    if target_date is None:
        is_next_week = "agle hafte" in low or "next week" in low
        for wname, widx in _WEEKDAYS.items():
            if re.search(rf"\b{wname}\b", low):
                days_ahead = (widx - base_date.weekday()) % 7
                # Wahi weekday aaj ho to aaj hi (samay beet gaya ho to
                # past-time raasta aage ke slots dega); "agle hafte"
                # par poora hafta aage.
                if is_next_week:
                    days_ahead = days_ahead + 7 if days_ahead else 7
                target_date = base_date + timedelta(days=days_ahead)
                break

    target_time, daypart = parse_time_phrase(low)

    # Galat samay ("kal 25 baje"): date bachi rehti hai, par time
    # chupchaap ignore/badla nahi jata — invalid_time signal ke
    # saath saaf clarification banta hai.
    invalid = invalid_time_phrase(low)
    if invalid is not None:
        target_time = None

    starts_at = (
        datetime.combine(target_date, target_time, tzinfo=IST)
        if target_date and target_time
        else None
    )
    is_past = bool(starts_at is not None and starts_at <= now_ist)
    return ParsedDateTime(
        target_date=target_date,
        target_time=target_time,
        starts_at=starts_at,
        ambiguous=invalid is not None,
        clarification_prompt=(
            f'"{invalid}" sahi samay nahi hai. Sahi time batao, '
            "jaise shaam 4 baje ya saadhe 4 baje."
            if invalid is not None
            else None
        ),
        daypart=daypart,
        is_past=is_past,
        invalid_time=invalid,
    )


def format_human_date(d: date, now: datetime | None = None) -> str:
    """Format a date into human-friendly Hinglish like 'kal, 20 Dec' or 'parso, 21 Dec'."""
    prefix = ""
    if now is not None:
        now_ist = now.astimezone(IST) if now.tzinfo else now.replace(tzinfo=IST)
        delta_days = (d - now_ist.date()).days
        if delta_days == 0:
            prefix = "aaj, "
        elif delta_days == 1:
            prefix = "kal, "
        elif delta_days == 2:
            prefix = "parso, "
    return f"{prefix}{d.strftime('%d %b').lstrip('0')}"


def format_human_datetime(dt: datetime, now: datetime | None = None) -> str:
    """Format a datetime into human-friendly Hinglish like 'kal, 20 Dec ko dopahar 1 baje'."""
    dt_ist = dt.astimezone(IST) if dt.tzinfo else dt.replace(tzinfo=IST)
    prefix = ""
    if now is not None:
        now_ist = now.astimezone(IST) if now.tzinfo else now.replace(tzinfo=IST)
        delta_days = (dt_ist.date() - now_ist.date()).days
        if delta_days == 0:
            prefix = "aaj, "
        elif delta_days == 1:
            prefix = "kal, "
        elif delta_days == 2:
            prefix = "parso, "

    h = dt_ist.hour
    m = dt_ist.minute
    if h < 12:
        period = "subah"
        h12 = 12 if h == 0 else h
    elif h < 16:
        period = "dopahar"
        h12 = 12 if h == 12 else h - 12
    elif h < 20:
        period = "shaam"
        h12 = h - 12
    else:
        period = "raat"
        h12 = h - 12

    time_str = f"{h12}:{m:02d}" if m else f"{h12}"
    date_str = dt_ist.strftime("%d %b").lstrip("0")
    return f"{prefix}{date_str} ko {period} {time_str} baje"


def overlaps(a_start: datetime, a_end: datetime, b_start: datetime, b_end: datetime) -> bool:
    return a_start < b_end and b_start < a_end


def apply_staff_service_filter(
    staff_ids: list[int], mapped_ids: set[int] | None
) -> list[int]:
    """Staff-service mapping (P7) se eligible staff ids chuno — pure helper.

    ``mapped_ids`` None = is service ke liye koi mapping nahi hai
    (table hi nahi hai ya service ke liye koi row nahi) — purana
    behavior: saare active staff eligible. Mapping ho to sirf mapped
    staff, asal kram (staff id order) barkarar.
    """
    if mapped_ids is None:
        return list(staff_ids)
    return [sid for sid in staff_ids if int(sid) in mapped_ids]


GRID_MIN = 30


def generate_slots(
    day_start: datetime,
    day_end: datetime,
    duration_min: int,
    booked: list[tuple[datetime, datetime]],
    now: datetime,
    breaks: list[tuple[datetime, datetime]] | None = None,
    min_lead_minutes: int = 0,
    buffer_min: int = 0,
) -> list[datetime]:
    """Return open slot start times within working hours; never past slots.

    Fixed grid (engine pack #7): candidate starts step by GRID_MIN
    (30 min) from ``day_start``, independent of the service duration,
    so a 45-min service is offered at 10:00, 10:30, 11:00, ... — not
    on a duration grid (10:00, 10:45, ...).

    Service-fit (G8a): a start time is offered only when the full
    service duration ends by closing time
    (``cursor + duration <= day_end``), so e.g. a 60-min service is
    never offered at 18:30 when the salon closes 19:00.

    Lead time (#2): a start is offered only when
    ``cursor >= now + min_lead_minutes`` (and strictly after ``now``,
    the pre-existing past-slot rule).

    Buffer (#8): a candidate is excluded when it would leave less
    than ``buffer_min`` minutes around a booked interval in either
    direction — starting before ``booked_end + buffer`` or ending
    (plus buffer) after the next ``booked_start``. Breaks keep the
    plain half-open overlap rule (no buffer): a slot starting exactly
    when a break ends, or ending exactly when a break starts, is
    allowed. With ``buffer_min=0`` this is the old behaviour.
    """
    duration = timedelta(minutes=duration_min)
    buffer = timedelta(minutes=max(0, buffer_min))
    earliest = now + timedelta(minutes=max(0, min_lead_minutes))
    break_list = list(breaks or [])
    slots: list[datetime] = []
    cursor = day_start
    step = timedelta(minutes=GRID_MIN)
    while cursor + duration <= day_end:
        end = cursor + duration
        if cursor > now and cursor >= earliest:
            in_break = any(overlaps(cursor, end, bs, be) for bs, be in break_list)
            # Buffer dono disha me: candidate [cursor, end+buffer) aur
            # booked [bs, be+buffer) — koi bhi takraav slot ko rokta hai.
            clashes_booked = any(
                overlaps(cursor, end + buffer, bs, be + buffer) for bs, be in booked
            )
            if not in_break and not clashes_booked:
                slots.append(cursor)
        cursor += step
    return slots


def last_valid_start(
    day_start: datetime, day_end: datetime, duration_min: int
) -> datetime | None:
    """Latest start time whose full service duration still ends by closing.

    Returns None when the service is longer than the whole working window.
    """
    candidate = day_end - timedelta(minutes=duration_min)
    return candidate if candidate >= day_start else None


def _parse_hm(value: object) -> time | None:
    if not isinstance(value, str):
        return None
    parts = value.strip().split(":")
    if len(parts) != 2:
        return None
    try:
        return time(int(parts[0]), int(parts[1]))
    except ValueError:
        return None


def parse_day_window(
    working_hours: dict | None,
    target_date: date,
    tz_name: str = "Asia/Kolkata",
) -> tuple[datetime, datetime, list[tuple[datetime, datetime]]] | None:
    """Parse one day's working window + breaks from staff.working_hours JSON.

    Supported shapes (no migration needed; breaks are optional):
    - ``{"mon": ["10:00", "19:00"]}`` (current seed shape)
    - ``{"mon": {"open": "10:00", "close": "19:00", "breaks": [["13:00", "14:00"]]}}``
    - ``{"mon": [...], "breaks": {"mon": [["13:00", "14:00"]]}}``
    - ``{"mon": [...], "breaks": [["13:00", "14:00"]]}`` (same break daily)

    Returns None when the day is closed / unparseable.
    """
    if not working_hours or not isinstance(working_hours, dict):
        return None
    day_key = target_date.strftime("%a").lower()[:3]
    window = working_hours.get(day_key)
    breaks_raw: object = []
    open_raw: object = None
    close_raw: object = None
    if isinstance(window, dict):
        open_raw = window.get("open") or window.get("start")
        close_raw = window.get("close") or window.get("end")
        breaks_raw = window.get("breaks") or []
    elif isinstance(window, (list, tuple)) and len(window) == 2:
        open_raw, close_raw = window[0], window[1]
        top_breaks = working_hours.get("breaks")
        if isinstance(top_breaks, dict):
            breaks_raw = top_breaks.get(day_key) or []
        elif isinstance(top_breaks, (list, tuple)):
            breaks_raw = top_breaks
    open_t = _parse_hm(open_raw)
    close_t = _parse_hm(close_raw)
    if open_t is None or close_t is None or close_t <= open_t:
        return None
    tz = ZoneInfo(tz_name)
    day_start = datetime.combine(target_date, open_t, tzinfo=tz)
    day_end = datetime.combine(target_date, close_t, tzinfo=tz)
    breaks: list[tuple[datetime, datetime]] = []
    if isinstance(breaks_raw, (list, tuple)):
        for entry in breaks_raw:
            if isinstance(entry, (list, tuple)) and len(entry) == 2:
                b_start_t = _parse_hm(entry[0])
                b_end_t = _parse_hm(entry[1])
                if b_start_t is not None and b_end_t is not None and b_end_t > b_start_t:
                    breaks.append(
                        (
                            datetime.combine(target_date, b_start_t, tzinfo=tz),
                            datetime.combine(target_date, b_end_t, tzinfo=tz),
                        )
                    )
    return day_start, day_end, breaks
