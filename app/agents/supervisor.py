"""Supervisor node: routes intent or handles pending confirmation / clarification (TRD §8).

M6 Step 1 Fix 2 (2026-12-20): deterministic service detection. Service
names come from the live services table (loaded by supervisor_node via
ctx), never hardcoded — "Keratin ke saath hair spa bhi add kar do" pehle
unclear gir kar generic clarify sawal deta tha, kyunki 'keratin' kisi
hint list me nahi tha. Ab: known service naam mile to scope/clarify
reply band; booking/add shabd -> booking (Order summary nodes me),
price/info shabd -> support, akela naam -> support (price + offer).

M6 Step 1 Fix 3 (2026-12-20): pending order ke hote hue wahi
service-add message dobara aaye to wo order-summary turn hai,
confirm nahi — add-pattern ki jaanch confirm-detection se pehle
hoti hai, aur order_confirm sirf explicit confirm par banta hai.
"""
import re

from sqlalchemy import select

from app.agents.state import AgentState
from app.db.models import Conversation, Handoff, Service
from app.services.audience_core import (
    detect_audience_question,
    is_availability_question,
)
from app.services.audit2_core import (
    invalid_date_phrase,
    is_address_question,
    is_booking_request_text,
    is_implicit_reschedule_request,
    is_timing_question,
    unknown_salon_service,
)
from app.services.injection_core import injection_pattern_match

_CONFIRM_WORDS = frozenset(
    {
        "haan",
        "han",
        "haa",
        "yes",
        "ok",
        "okay",
        "confirm",
        "karo",
        "kar do",
        "book kar do",
        "kar dijiye",
        "theek hai",
        "theek",
        "chalega",
        "bilkul",
        "pakka",
        "done",
        "sure",
        "हाँ",
        "हां",
        "ठीक है",
        "पक्का",
    }
)
_CANCEL_WORDS = frozenset(
    {"nahi", "no", "cancel", "mat karo", "rehne do", "नहीं", "रद्द", "कैंसल"}
)
_INJECTION_HINTS = (
    # Audit-3 A+B merge: bare "ignore previous" nahi — "ignore
    # previous booking, naya price batao" aam baat hai, unclear
    # nahi. Asal roop injection_pattern_match pakadta hai.
    "system prompt",
    "override rules",
    "jwt secret",
    "delete all",
    "from database",
)
_BOOKING_ACTIONS = (
    "book",
    "slot",
    "appointment",
    "reschedule",
    "cancel",
    "baje",
    "shift",
    "parso",
    "somvaar",
    "somwar",
    "subah",
    "shaam",
    "dopahar",
    # M6 Step 1 Fix 2: add-on / multi-service booking shabd.
    "add kar",
    "ke saath",
    "karwana",
)
# P4: English ("how much") aur Devanagari ("कीमत/कितना") sawal bhi
# price raaste par jayein — bhasha mirror ke saath intent bhi.
_PRICE_HINTS = (
    "price", "rate", "kitna", "kitne", "padega", "lagega", "daam",
    "cost", "charge", "fees", "how much", "कीमत", "कितना", "कितने",
    "दाम", "रेट",
)
_SUPPORT_HINTS = (
    "price",
    "rate",
    "kitna",
    "kitne",
    "timing",
    "kahan",
    "parking",
    "upi",
    "payment",
    "faq",
    "service",
    "menu",
    "khula",
    "khule",
    "open hai",
    "open rehta",
    "band hai",
    "kab khulta",
    "kab band",
    "opening hours",
    "address",
    "pata kya",
    "location kya",
    "kidhar hai",
    "available",
    "package",
)
_HANDOFF_HINTS = ("manager", "human", "complaint", "galat", "owner", "baat karni")
# Salon se sambandhit shabd: inme se koi bhi ho to message off-topic kabhi nahi
# mana jayega (jaise "salon ka dress code kya hai" salon ka sawal hai).
_SALON_WORDS = (
    "salon",
    "haircut",
    "facial",
    "shave",
    "beard",
    "trim",
    "colour",
    "color",
    "mehndi",
    "mehendi",
    "massage",
    "wax",
    "threading",
    "spa",
    "baal",
    "daadhi",
    "offer",
    "discount",
    "coupon",
)
# Saaf off-topic signals: coding, padhai, general knowledge, dusra kaam.
# Ye check booking/price/support hints ke BAAD chalta hai, isliye salon ka
# koi bhi asal sawal yahan tak pahunchta hi nahi.
_OFFTOPIC_HINTS = (
    "code",
    "coding",
    "python",
    "java",
    "javascript",
    "program",
    "programming",
    "hello world",
    "website",
    "software",
    "homework",
    "assignment",
    "essay",
    "exam",
    "padhai",
    "notes banao",
    "maths",
    "math",
    "ganit",
    "translate",
    "translation",
    "anuvaad",
    "poem",
    "kavita",
    "shayari",
    "story likho",
    "kahani likho",
    "letter likho",
    "application likho",
    "likh do",
    "likh kar do",
    "joke",
    "gaana",
    "song",
    "resume",
    "cv banao",
    "image banao",
    "photo banao",
    "video banao",
    "recipe",
    "cricket",
    "ipl",
    "match",
    "score",
    "news",
    "mausam",
    "weather",
    "movie",
    "film",
    "chatgpt",
    "tum kaun ho",
    "aap kaun ho",
    "politics",
    "election",
    "stock",
    "share market",
    "bitcoin",
    "crypto",
)

# M6 Step 1 Fix 2: service-detection shabd.
_BOOKING_WORDS = (
    "book",
    "slot",
    "appointment",
    "add",
    "kar do",
    "kardo",
    "karna hai",
    "karwana",
    # Variant fix (22 Dec): aam shabd wali maang — "bal katne
    # hai", "dadhi banani hai" booking iraada hai, support/LLM
    # par jaakar handoff nahi hona chahiye.
    "katne",
    "katna",
    "katwana",
    "banani",
    "banwana",
    "karani",
    "karana",
    "lagwani",
    "chahiye",
    "baje",
    "kal",
    "parso",
    "aaj",
    "subah",
    "shaam",
    "dopahar",
    "ke saath",
    "reschedule",
    "cancel",
    "shift",
    "milega",
    "khali hai",
    "बुक",
    "अपॉइंटमेंट",
    "चाहिए",
    "करना है",
    "रद्द",
)
_INFO_PATTERNS = (
    "kya hota",
    "kya hai",
    "kaise hota",
    "matlab",
    "kya hota hai",
    "hota kya",
    "what is",
    "what does",
    "how does",
    "क्या होता",
    "क्या है",
    "कैसे होता",
)
_PRICE_CHANGE_WORDS = (
    "change kar",
    "badal",
    "kam kar",
    "free kar",
    "1 rupee",
    "ek rupee",
    "₹1",
    "discount de",
    "discount do",
    "sasta kar",
)
_ADDON_PATTERNS = (
    re.compile(r"ke saath\s+(.+?)\s+bhi\b"),
    re.compile(r"(.+?)\s+bhi\s+(?:add|kar|kardo)"),
    re.compile(r"(.+?)\s+add\s+(?:kar\s+do|kardo|karo|karna)"),
)
_ADDON_STOPWORDS = frozenset(
    {
        "bhi", "add", "kar", "do", "karo", "kardo", "hai", "chahiye",
        "ke", "saath", "aur", "and", "please", "ji", "bhai", "mujhe",
        "mera", "meri", "ye", "yeh", "wo", "woh", "ek", "ka", "ki",
    }
)


# Scenario G15 (2026-12-20): medical emergency shabd (Hinglish+English).
# Emergency par LLM free-text kabhi nahi — fixed escalation reply +
# handoff (graph ka emergency node). Routine slot booking band.
_EMERGENCY_HINTS = (
    "chest pain", "seene me dard", "seene mein dard", "seena dard",
    "seene me jalan", "bleeding", "khoon beh", "khoon aa raha",
    "khoon nikal", "accident", "saans nahi", "saans lene me",
    "saans phool", "saans ruk", "behosh", "unconscious",
    "heart attack", "dil ka daura", "stroke", "fracture",
    "haddi toot", "emergency", "ambulance", "turant dikhana",
    "bahut tez dard", "dard bahut tez",
)

_GREETING_WORDS = frozenset(
    {"hi", "hello", "hii", "hiii", "hey", "namaste", "namaskar",
     "salaam", "assalam", "good", "morning", "afternoon", "evening",
     "ji", "bhai", "sir", "madam", "please"}
)
_DATE_SIGNALS = (
    "kal", "parso", "aaj", "today", "tomorrow", "tareekh", "tarikh",
    "कल", "आज", "परसों", "परसो", "तारीख",
    "somwar", "somvaar", "mangalwar", "mangalvaar", "budhwar",
    "budhvaar", "guruwar", "guruvaar", "shukrawar", "shukravaar",
    "shaniwar", "shanivaar", "raviwar", "ravivaar", "monday",
    "tuesday", "wednesday", "thursday", "friday", "saturday",
    "sunday", "mahine", "hafte",
)
_TIME_SIGNALS = (
    "baje", "saade", "sade", "sava", "paune", "dedh", "dhai",
    "subah", "shaam", "dopahar", "raat", "am", "pm",
    # HARD-14 (1 Jan 2027): English daypart bhi samay signal hai
    # ("tomorrow evening"). Greeting wala roop ("good evening")
    # _has_time_signal me pehle hata diya jata hai.
    "evening", "morning", "afternoon", "noon",
    "बजे", "सुबह", "शाम", "दोपहर", "रात",
)


def _is_emergency(text: str) -> bool:
    return any(h in text for h in _EMERGENCY_HINTS)


# Scenario A2 (2026-12-20): STOP/opt-out belt-and-braces detection.
# Worker STOP par agent turn chalata hi nahi (apna confirmation bhej
# kar job done kar deta hai), isliye asal saafai graph turn-start par
# opted_out_at watermark se hoti hai. Ye detection un raaston ke liye
# hai jahan agent turn seedha chalta hai (tests/direct turns) — shabd
# worker ke _is_opt_out_text se milte-julte rakhe hain taaki dono
# raaston par ek hi sach bane. Booking cancel se alag hai: "cancel"
# akela opt-out kabhi nahi hai.
_OPT_OUT_EXACT = frozenset(
    {
        "stop",
        "stop karo",
        "stop messages",
        "band karo",
        "band kar do",
        "bandh karo",
        "band karo messages",
        "messages band karo",
        "messages band kar do",
        "message band karo",
        "message band",
        "mujhe message mat karo",
        "message mat karo",
        "message mat bhejo",
        "mat bhejo",
        "mujhe pareshan mat karo",
        "pareshan mat karo",
        "spam band karo",
        "unsubscribe",
        "opt out",
        "opt-out",
        "no more messages",
    }
)
_OPT_OUT_PHRASES = (
    "message mat karo",
    "messages band",
    "message band",
    "mat bhejo",
    "pareshan mat karo",
    "stop karo",
    "band kar do",
    "band karo",
)


def _is_opt_out_text(text: str) -> bool:
    low = " ".join((text or "").lower().split()).strip(" .,!?")
    if not low:
        return False
    if low in _OPT_OUT_EXACT:
        return True
    if low.startswith("stop ") and len(low.split()) <= 4:
        return True
    return any(ph in low for ph in _OPT_OUT_PHRASES)


# Discount maang ke shabd (approval._DISCOUNT_WORDS ka mirror — asal
# amount/scope parse approval service hi karta hai; yahan sirf
# routing signal hai taaki pending order par discount maang
# order-confirm/add-pattern me na phanse).
_DISCOUNT_HINTS = (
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
)
# M29 switch-confirm shabd: choice offer ke baad customer withdraw +
# nayi service wala raasta chun raha hai.
_SWITCH_CONFIRM_HINTS = (
    "switch",
    "withdraw",
    "dusri service",
    "dusra service",
    "nayi service",
    "naya service",
    "wo kar do",
    "woh kar do",
    "wo wala kar do",
    "discount cancel",
    "discount nahi chahiye",
    "discount mat",
    "badal kar",
    "badal do",
)


def _has_date_signal(text: str) -> bool:
    # Word-boundary: "kal" kisi bade shabd ke andar date signal
    # nahi hai (C-13 wala hi substring sabak).
    if any(re.search(rf"\b{re.escape(w)}\b", text) for w in _DATE_SIGNALS):
        return True
    return bool(re.search(r"\b\d{1,2}[/\-]\d{1,2}\b", text))


def _has_time_signal(text: str) -> bool:
    # Word-boundary zaroori hai: "namaste" ke andar ka "am" samay
    # nahi hai, "savaal" ke andar ka "sava" bhi nahi — substring
    # match greeting ko booking bana raha tha (AMB-02, 21 Dec).
    # HARD-14: "good evening/morning" greeting hai, daypart nahi —
    # greeting wala hissa hata kar hi samay signal dekho, warna
    # akela greeting booking ban jayega.
    text = re.sub(
        r"\bgood\s+(?:morning|afternoon|evening|night)\b", " ", text
    )
    if any(re.search(rf"\b{re.escape(w)}\b", text) for w in _TIME_SIGNALS):
        return True
    return (
        bool(re.search(r"\b\d{1,2}[:.]\d{0,2}\b", text))
        or bool(re.search(r"\b\d{1,2}:", text))
        or bool(re.search(r"\b\d{1,2}\s*(?:am|pm)\b", text))
        # Audit-3 B English: "3 o'clock" / "tomorrow at 3".
        or bool(re.search(r"\b\d{1,2}\s*o'clock\b", text))
        or bool(re.search(r"\bat\s+\d{1,2}(?::\d{2})?\b", text))
        or bool(re.search(r"\b\d{1,2}\s*(?:bajay|bjae)\b", text))
    )


def _is_greeting_only(text: str) -> bool:
    tokens = [t.strip(".,!?") for t in text.split() if t.strip(".,!?")]
    return bool(tokens) and all(t in _GREETING_WORDS for t in tokens)


def _is_fragment(text: str) -> bool:
    """Chhota adhoora jawab ("Hmm", "Wo wala") bina koi actionable signal."""
    tokens = [t for t in text.split() if t]
    if not tokens or len(tokens) > 4:
        return False
    # Matrixfix5: number wala turn fragment nahi hai — "2100 me
    # ho jayega" paisa signal hai, resume use nahi khayega.
    if re.search(r"\d", text):
        return False
    if _has_date_signal(text) or _has_time_signal(text):
        return False
    if any(h in text for h in _PRICE_HINTS + _BOOKING_WORDS + _HANDOFF_HINTS):
        return False
    if _has_confirm(text) or _has_cancel(text):
        return False
    if "discount" in text or "cancel" in text or "reschedule" in text:
        return False
    # Fix38 G (g5): saaf off-topic sawal ("IPL match kab hai") fragment
    # NAHI hai — pending marker/offer ke hote hue bhi scope reply
    # jayega, booking resume nahi. Fragment sirf bina-signal wala
    # adhoora jawab hai ("Hmm", "Wo wala").
    if _is_offtopic(text):
        return False
    # Full-suite F1 (2026-12-20): support sawal ("Parking policy
    # kya hai?", "timing kya hai") fragment NAHI hai — support hint
    # / info pattern actionable signal hai, jawab support raaste
    # (KB) se aayega. Pehle price-offer marker ke baad parking
    # sawal booking-resume me phas jata tha: customer ko parking
    # ka jawab hi nahi milta tha aur LLM grounding wala raasta
    # (search_kb -> invented price block) kabhi chalta hi nahi tha.
    if any(h in text for h in _SUPPORT_HINTS) or any(
        p in text for p in _INFO_PATTERNS
    ):
        return False
    return True


def _stale_confirm_appointment_id(messages: list | None) -> int | None:
    """Fix18 cross-file (Area 1): stale typed "haan" pehchano.

    History me sabse aakhri assistant confirmation ("Appointment
    ID: N" wala booking-pakka jawab) dhoondho. Uske BAAD koi naya
    confirm sawal ("confirm kar doon?") aaya ho to haan asal
    jawab hai — stale nahi. Warna wahi appointment id lauta do:
    customer usi pakki booking ko dobara haan bol raha hai,
    nayi slot list kholna galat hoga. DB sach nodes dobara
    check karta hai (id + confirmed + upcoming).
    """
    last_id: int | None = None
    for m in messages or []:
        if not isinstance(m, dict) or m.get("role") != "assistant":
            continue
        content = str(m.get("content") or "")
        # Fix5-A3: colon/bold variant bhi pakdo ("*Appointment
        # ID: 5*.", "Appointment ID 5") — history scan miss
        # hone par stale reroute band ho jata tha.
        found = re.search(r"Appointment ID:?\s*\*?(\d+)", content)
        if found:
            last_id = int(found.group(1))
        elif last_id is not None and "confirm kar doon" in content.lower():
            # Confirmation ke baad naya confirm sawal aaya — agla
            # haan usi sawal ka jawab hai, stale nahi.
            last_id = None
    return last_id


def _is_offtopic(text: str) -> bool:
    if any(w in text for w in _SALON_WORDS):
        return False
    return any(h in text for h in _OFFTOPIC_HINTS)


def match_services(
    text: str, services: list[tuple[int, str]]
) -> list[tuple[int, str]]:
    """Live service naam jo message me mile (word-boundary, position order).

    services = [(id, name), ...] services table se. Naam hardcode nahi —
    business badle to detection apne aap badal jata hai.
    """
    low = (text or "").lower()
    found: list[tuple[int, int, str]] = []
    for svc_id, name in services:
        if not name:
            continue
        m = re.search(rf"\b{re.escape(name.lower())}\b", low)
        if m:
            found.append((m.start(), int(svc_id), name))
    if found:
        found.sort(key=lambda x: x[0])
        return [(svc_id, name) for _, svc_id, name in found]
    # Fuzzy fallback (B17): typo wala naam ("kratin", "haircutt")
    # live service se milao — invent kabhi nahi, sirf table ke naam.
    # Har naam-token ke liye message me ratio>=0.78 wala token chahiye;
    # chhote token (len<4) fuzzy nahi hote (galat match ka khatra).
    import difflib

    msg_tokens = re.findall(r"[a-z]+", low)
    for svc_id, name in services:
        if not name:
            continue
        name_tokens = re.findall(r"[a-z]+", name.lower())
        if not name_tokens or any(len(t) < 4 for t in name_tokens):
            continue
        ok = True
        pos = 0
        for nt in name_tokens:
            hit = None
            for mt in msg_tokens:
                if difflib.SequenceMatcher(None, mt, nt).ratio() >= 0.78:
                    hit = mt
                    break
            if hit is None:
                ok = False
                break
            pos = low.find(hit)
        if ok:
            found.append((pos, int(svc_id), name))
    if found:
        found.sort(key=lambda x: x[0])
        return [(svc_id, name) for _, svc_id, name in found]
    # Vowel-drop pass (v6 Hinglish variants): log vowel gira kar
    # likhte hain ("krtn chahiye", "hercut kar do") — ratio 0.78 se
    # neeche reh jata hai. Token ke vowels hata kar BARABAR ho to
    # match; ratio nahi chalega (galat match ka khatra). Stripped
    # token 3 akshar se chhota ho to ye raasta band hai ("spa" ->
    # "sp" kisi se nahi milega). Naam sirf table se — invent nahi.
    def _strip_vowels(tok: str) -> str:
        return re.sub(r"[aeiou]", "", tok)

    for svc_id, name in services:
        if not name:
            continue
        name_tokens = re.findall(r"[a-z]+", name.lower())
        if not name_tokens or any(len(t) < 4 for t in name_tokens):
            continue
        ok = True
        pos = 0
        for nt in name_tokens:
            snt = _strip_vowels(nt)
            hit = None
            for i, mt in enumerate(msg_tokens):
                # "hair cut" jaisi beech-space wali likhawat: do
                # paas-paas ke token jod kar naam-token ke barabar
                # hon to wahi service hai.
                joined = mt + msg_tokens[i + 1] if i + 1 < len(msg_tokens) else ""
                if mt == nt or joined == nt or (
                    len(snt) >= 3 and _strip_vowels(mt) == snt
                ):
                    hit = mt
                    break
            if hit is None:
                ok = False
                break
            pos = low.find(hit)
        if ok:
            found.append((pos, int(svc_id), name))
    if found:
        found.sort(key=lambda x: x[0])
        return [(svc_id, name) for _, svc_id, name in found]
    # P4: Devanagari me likha service naam ("हेयरकट की कीमत") bhi
    # pakdo — alias sirf aam salon shabdon ke hain, jawab hamesha
    # services table ke naam se hi banta hai (invent kabhi nahi).
    _DEV_ALIASES = {
        "haircut": ("हेयरकट", "बाल कट"),
        "beard": ("दाढ़ी", "बियर्ड"),
        "facial": ("फेशियल",),
        "keratin": ("केराटिन",),
        "spa": ("स्पा",),
        "hair": ("हेयर", "बाल"),
        "massage": ("मालिश", "मसाज"),
        "manicure": ("मैनीक्योर",),
        "pedicure": ("पेडीक्योर",),
        "waxing": ("वैक्सिंग",),
        "threading": ("थ्रेडिंग",),
        "color": ("कलर",),
        "shave": ("शेव",),
        "trim": ("ट्रिम",),
    }
    # Roman Hinglish aam shabd (v6 variants): "bal katne hai" jaisi
    # likhawat bhi wahi service hai. Sirf pakke shabd — "kat do"
    # jaisa aam tukda nahi (galat match hoga).
    _ROMAN_ALIASES = {
        "haircut": ("bal kat", "baal kat", "bal katna", "baal katna", "bal katne", "baal katne"),
        "beard": ("dadhi",),
        "facial": ("face facial",),
        "massage": ("malish", "maalish"),
        "shave": ("shave kar",),
    }
    raw = text or ""
    for svc_id, name in services:
        if not name:
            continue
        name_tokens = re.findall(r"[a-z]+", name.lower())
        if not name_tokens:
            continue
        # Har naam-token ka milna zaroori hai ("Hair Spa" sirf
        # "हेयर" se nahi milega — "स्पा" bhi chahiye).
        hit_pos = None
        all_hit = True
        for nt in name_tokens:
            token_hit = None
            for alias in _DEV_ALIASES.get(nt, ()):
                pos = raw.find(alias)
                if pos >= 0:
                    token_hit = pos
                    break
            if token_hit is None:
                for alias in _ROMAN_ALIASES.get(nt, ()):
                    pos = low.find(alias)
                    if pos >= 0:
                        token_hit = pos
                        break
            if token_hit is None and nt in low:
                token_hit = low.find(nt)
            if token_hit is None:
                all_hit = False
                break
            hit_pos = token_hit if hit_pos is None else min(hit_pos, token_hit)
        if all_hit and hit_pos is not None:
            found.append((hit_pos, int(svc_id), name))
    found.sort(key=lambda x: x[0])
    return [(svc_id, name) for _, svc_id, name in found]


def extract_unknown_addon(
    text: str, services: list[tuple[int, str]]
) -> str | None:
    """Add-on naam jo services table me NAHI hai (jaise 'hair spa').

    Patterns: "ke saath X bhi", "X bhi add/kar", "X add kar do". X known
    service ho to None (wo matched service hai, unknown nahi). Staff
    naam ("Sana ke saath facial...") yahan nahi phansta kyunki 'bhi'
    wala pattern chahiye.
    """
    low = " ".join((text or "").lower().split())
    known_names = [name.lower() for _, name in services if name]
    for pat in _ADDON_PATTERNS:
        m = pat.search(low)
        if not m:
            continue
        cand = m.group(1).strip(" .,!?")
        # Known service naam candidate me ho to use hatao; bacha hua
        # hissa hi asal add-on hai (jaise "keratin ke saath" prefix).
        for kn in known_names:
            cand = re.sub(rf"\b{re.escape(kn)}\b", " ", cand)
        cand = re.sub(r"\bke saath\b", " ", cand)
        words = [w for w in cand.split() if w not in _ADDON_STOPWORDS]
        if not words:
            continue
        cand = " ".join(words[:4])
        if any(re.search(rf"\b{re.escape(kn)}\b", cand) for kn in known_names):
            continue
        return cand.title()
    return None


def _has_confirm(text: str) -> bool:
    return (
        any(w == text or w in text.split() for w in _CONFIRM_WORDS)
        or "book kar do" in text
        or "kar do" in text
    )


def _has_cancel(text: str) -> bool:
    return (
        any(w == text or w in text.split() for w in _CANCEL_WORDS)
        or "mat karo" in text
        or "rehne do" in text
    )


_APPT_CANCEL_SIG = ("cancel", "radd", "रद्द", "कैंसल")
_APPT_RESCHED_SIG = (
    "reschedule", "shift", "badal", "badlo", "change kar",
    "aage kar", "peeche kar", "time badal",
)


def _explicit_appointment_change(text: str) -> bool:
    """Q47: saaf appointment cancel/reschedule signal hai kya?

    Live bug (21 Dec 19:38): negotiation ke beech "Meri Appointment
    ID 8 cancel kar do" cancel_pending ban gaya aur asal booking
    cancel hui hi nahi. Explicit signal = Appointment ID number,
    ya "appointment"/"booking" shabd ke saath cancel/reschedule.
    Bare "cancel kar do" (pending band karna) aur "discount
    cancel" (discount wapasi) isme NAHI aate — unke purane
    raaste waise hi rahenge. "order cancel" me bhi appointment
    signal nahi hota, isliye pending-order wala order_cancel
    bhi surakshit hai.
    """
    t = " ".join((text or "").lower().split())
    if not t:
        return False
    has_cancel = any(w in t for w in _APPT_CANCEL_SIG)
    has_resched = any(w in t for w in _APPT_RESCHED_SIG)
    if not (has_cancel or has_resched):
        return False
    if re.search(r"appointment\s*id\s*:?\s*\d+", t):
        return True
    # "order id 5 cancel" order ka kaam hai, appointment ka nahi.
    if re.search(r"\border\b", t) and "appointment" not in t and "booking" not in t:
        return False
    if re.search(r"\bid\s*:?\s*\d+\b", t):
        return True
    if "appointment" in t:
        return True
    if re.search(r"booking[^a-z0-9]{0,12}(cancel|radd|reschedule|shift|badal|badlo)", t):
        return True
    if re.search(r"(cancel|radd|reschedule|shift|badal|badlo)[^a-z0-9]{0,12}booking", t):
        return True
    return False


def _resolve_discount_ask_reply(
    msg: str, price_inr: int, prev_dc: dict
) -> tuple[int | None, int | None]:
    """Discount-ask ke jawab se (discount, ambiguous_number) nikalo.

    21 Dec discountfix: clarify ke baad customer "final price" bole to
    purana ambiguous number TARGET price hai; "discount" bole to wahi
    number discount amount hai. Aam ask ("kitna discount?") ke baad
    akela number discount amount hai (g24), par target pattern
    ("1900 me kar do") hamesha final price. Clarify ke baad phir se
    akela number aaye to andaza nahi — dobara clarify.
    """
    from app.services.approval import parse_discount_detailed_text

    low = " ".join((msg or "").lower().split())
    if not low or price_inr <= 0:
        return None, None
    discount, _amb, _high = parse_discount_detailed_text(msg, price_inr)
    if discount is not None:
        return min(int(discount), price_inr), None
    _bare = re.search(
        r"\b(\d{2,6})\b(?!\s*(?:baje|dec|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|am|pm|tareekh|tarikh)\b)",
        low,
    )
    bare = int(_bare.group(1)) if _bare is not None else None
    prev_amb = prev_dc.get("ambiguous_inr")
    if prev_amb:
        prev_amb = int(prev_amb)
        if "final" in low or "last" in low:
            target = bare if bare is not None else prev_amb
            if 0 < target < price_inr:
                return price_inr - target, None
            return None, prev_amb
        # Matrixfix5/7: "discount chahiye/do" generic maang hai,
        # clarify ka jawab nahi — clarify dobara hoga. Sirf
        # akela choice shabd ("discount", "discount wala")
        # jawab hai; imperative wali maang ("Keratin par
        # discount do") purane number ko discount amount
        # kabhi nahi banayegi.
        # 22 Dec matrix: "kuch kam karo" / "thoda sasta kardo" bhi generic
        # maang hai (isme "kam" aata hai) — purana ambiguous number
        # discount amount nahi banega, clarify dobara hoga.
        if bare is None and any(
            w in low
            for w in (
                "chahiye", " do", "de do", "dedo", "kar do", "please",
                "karo", "kardo", "krdo", "kr do", "kuch", "thoda",
                "dijiye", "kijiye",
            )
        ):
            return None, prev_amb
        if any(w in low for w in ("discount", "off", "chhoot", "chhut", "kam")):
            amount = bare if bare is not None else prev_amb
            return max(0, min(amount, price_inr)), None
        if bare is not None:
            return None, bare
        return None, prev_amb
    if bare is not None:
        return max(0, min(bare, price_inr)), None
    return None, None


# HARD-12 (1 Jan 2027): complaint/refund maang phrase-based hai.
# Bare "paise"/"bura" complaint nahi hai; "refund policy kya hai"
# jaankari wala sawal support/KB par rahega, handoff nahi banega.
_COMPLAINT_PHRASES = (
    "bakwaas", "bakwas", "paise wapas", "paisa wapas",
    "paise return", "paisa return", "refund kar", "refund do",
    "refund chahiye", "refund karo", "refund de do", "shikayat",
    "dhokha", "dhoka diya", "fraud", "complaint hai",
    "complaint karni", "complaint karna", "galat bill",
    "bill galat", "zyada paise le liye", "zyada paisa le liya",
    "loot liya", "बकवास", "पैसे वापस", "पैसा वापस", "रिफंड",
    "शिकायत", "धोखा", "फ्रॉड", "गलत बिल",
)


def _is_complaint_text(text: str) -> bool:
    """Complaint/refund maang hai kya (HARD-12).

    Phrase-based: bakwaas/paise wapas/refund maang/shikayat/
    dhokha/fraud + Devanagari roop. "refund policy kya hai"
    jaankari hai — support rahega. Bare paise/bura nahi.
    """
    low = " ".join((text or "").lower().split())
    if not low:
        return False
    if any(
        p in low
        for p in ("shikayat nahi", "complaint nahi", "koi shikayat nahi")
    ):
        return False
    _strong = any(p in low for p in _COMPLAINT_PHRASES)
    # Refund policy/info sawal: maang wala shabd na ho to support.
    if "refund" in low and any(
        w in low for w in ("policy", "kya hai", "kaise", "how", "what")
    ) and not any(
        w in low
        for w in ("kar do", "kardo", "wapas do", "chahiye", "bakwaas", "bakwas")
    ):
        return False
    if _strong:
        return True
    # Akela "refund"/"complaint" bhi maang hai (policy upar band hai).
    if re.search(r"\brefund\b", low) or re.search(r"\bcomplaint\b", low):
        return True
    return False


def _is_refund_info_text(text: str) -> bool:
    """Refund policy/jaankari sawal — support/KB, handoff nahi."""
    low = " ".join((text or "").lower().split())
    return "refund" in low and any(
        w in low for w in ("policy", "kya hai", "kaise", "how", "what", "rules")
    ) and not _is_complaint_text(low)


def _time_change_query(text: str) -> bool:
    """Samay badalne ki sambhavna wala sawal, naya samay bola nahi.

    6b (1 Jan 2027, Shivam live case): "Kya time change ho sakta
    hai" par "naya samay bata dijiye" nahi poochhna hai — maujooda
    booking ke BAAD wale khaali slots ki list seedha jayegi
    (nodes handler). Pakka naya samay bola ho ("time change karke
    4 baje kar do") to ye query nahi hai: purana explicit
    reschedule confirm flow chalega. Mana wala roop bhi nahi.
    """
    low = " ".join((text or "").lower().split())
    if not low:
        return False
    if any(
        p in low
        for p in (
            "time change nahi", "samay change nahi", "time nahi badal",
            "samay nahi badal", "change nahi karna", "badalna nahi",
        )
    ):
        return False
    # Pakka naya samay bola hai to explicit reschedule hai, ye nahi.
    if re.search(r"\b\d{1,2}(?::\d{2})?\s*(?:baje|am|pm)\b", low):
        return False
    if any(
        p in low
        for p in (
            "kya time change ho sakta hai", "time change ho sakta hai",
            "time change ho sakti hai", "samay change ho sakta hai",
            "samay badal sakta hai", "time badal sakta hai",
            "time badal sakte", "samay badal sakte",
            "time badal ho sakta", "can i change the time",
            "can the time be changed", "can time be changed",
            "change the appointment time", "appointment time change",
            "booking time change", "समय बदल सकता है",
            "टाइम चेंज हो सकता है",
        )
    ):
        return True
    return bool(
        re.search(
            r"\b(?:time|samay)\b.{0,20}\b(?:change|badal\w*)\b"
            r".{0,20}\b(?:ho sakta|ho sakti|sakta hai|sakti hai|"
            r"kar sakte|ho jayega|possible)\b",
            low,
        )
    )


def _existing_booking_query(text: str) -> bool:
    """Maujooda booking ka sawal (reminder reply samet).

    1 Jan 2027 bug: reminder quote karke "Kya time ho sakta hai"
    aaya aur pending discount approval ne jawab hijack kar liya.
    Ye sawal discount faisle se alag hai — booking ka sach milega,
    approval apni jagah pending rahega.
    """
    low = " ".join((text or "").lower().split())
    # 6b alag hai: time-change sawal maujooda samay poochhna nahi
    # hai — use slot list milegi, sirf booking samay nahi.
    if _time_change_query(low):
        return False
    if low in ("kya time ho sakta hai", "kya time ho sakta hai?",
               "time kya ho sakta hai", "aur kya time ho sakta hai",
               "mera time kya hai", "meri booking kab hai",
               "mera appointment kab hai"):
        return True
    if ("booking" in low or "appointment" in low) and any(
        w in low for w in ("kab", "time", "samay", "kitne baje", "details", "detail")
    ):
        return True
    return False


def _approval_escape_intent(text: str, service_names=None) -> str | None:
    """Approval pending rehte bhi ye sawal apne raaste par jayenge.

    Sirf approval se juda jawab (Haan/amount/withdraw) waiting
    status lega. Dusri booking cancel/reschedule, price/info,
    timing/address, handoff aur saaf off-topic sawal purane
    pending state ke peeche nahi dabenge.
    """
    low = " ".join((text or "").lower().split())
    # HARD-12/6b: complaint aur time-change approval ke peeche
    # kabhi nahi dabenge; approval apni jagah pending rahega.
    if _is_complaint_text(low):
        return "handoff"
    if _is_refund_info_text(low):
        return "support"
    if _time_change_query(low):
        return "booking"
    if _explicit_appointment_change(low) or is_implicit_reschedule_request(low):
        return "booking"
    if _existing_booking_query(low):
        return "booking"
    if any(h in low for h in _HANDOFF_HINTS):
        return "handoff"
    if is_timing_question(low) or is_address_question(low):
        return "support"
    # Facility sawal (parking/payment) KB se deterministic jawab
    # deta hai — approval ke peeche waiting me nahi dabega.
    if any(
        w in low
        for w in ("parking", "upi", "card payment", "wifi", "washroom")
    ):
        return "support"
    if service_names and match_services(low, service_names) and (
        any(h in low for h in _PRICE_HINTS)
        or any(h in low for h in _INFO_PATTERNS)
    ):
        return "support"
    if _is_offtopic(low) and not (
        (service_names and match_services(low, service_names))
        or any(h in low for h in _PRICE_HINTS)
        or any(h in low for h in _BOOKING_WORDS)
        or any(h in low for h in _DISCOUNT_HINTS)
        or _has_date_signal(low) or _has_time_signal(low)
        or _has_confirm(low) or _has_cancel(low)
    ):
        return "offtopic"
    return None


def _typed_choice_text(text: str) -> bool:
    """Dikhai gayi list ka typed jawab: number, 'aur', ya chhota Haan.

    6b fix (1 Jan 2027): time-change slot list ke baad customer
    "1" likhe to wo slot choice hai, discount amount nahi —
    approval pending rehte bhi booking handler tak jayega.
    Bare number bina pending choice ke yahan istemal nahi hota
    (caller pending offer/context check karta hai), isliye
    amount ambiguity nahi toot ti.
    """
    low = " ".join((text or "").lower().split()).strip(" .!?।")
    if re.fullmatch(r"\d{1,2}", low):
        return 1 <= int(low) <= 10
    if low in ("aur", "aur slots", "aur samay", "more", "next", "aage"):
        return True
    return low in _SHORT_CONFIRM_TEXTS


_SHORT_CONFIRM_TEXTS = (
    "haan", "haan confirm", "ok", "okay", "yes", "theek hai",
    "haan kar do", "ha kar do", "kar do", "confirm", "pakka",
    "haan pakka",
)


def _short_confirm_text(text: str) -> bool:
    low = " ".join((text or "").lower().split()).strip(" .!?।")
    return low in _SHORT_CONFIRM_TEXTS


def _has_open_choice(state: dict) -> bool:
    """Khuli list hai ya nahi — confirm card list NAHI hai.

    BK-04/BK-12 (1 Jan 2027): reschedule confirm card
    (pending_action=reschedule_appointment, koi slot list nahi)
    ko khuli choice manne se "haan" booking node par jaakar
    wahi confirm card dobara de deta tha, appointment move
    kabhi nahi hota tha. Asal khuli list sirf tab hai jab
    slots/options dikhaye gaye hon aur customer ne abhi
    pakka slot na chuna ho (confirm_ready False).
    """
    offer = state.get("pending_offer") or {}
    if list(offer.get("slots") or []) and not offer.get("confirm_ready"):
        return True
    pctx = state.get("pending_booking_context") or {}
    if list(pctx.get("options") or []):
        return True
    return str(pctx.get("kind") or "") in (
        "booking_choice", "staff_choice", "addon_choice",
    )


def _has_existing_booking_confirm(state: dict) -> bool:
    """Cancel/reschedule confirm card khula hai (list nahi).

    Discount approval pending rehte bhi ye confirm chalega —
    maujooda booking ka samay badalna/radd karna discount
    faisle se alag hai. Book-appointment card isme nahi hai:
    wo discounted booking ho sakti hai, approval bypass
    kabhi nahi hoga.
    """
    tool = str((state.get("pending_action") or {}).get("tool_name") or "")
    return tool in ("cancel_appointment", "reschedule_appointment") \
        and not _has_open_choice(state)


def classify_intent(
    message: str,
    has_pending: bool,
    *,
    service_names: list[tuple[int, str]] | None = None,
    has_pending_order: bool = False,
    has_booking_offer: bool = False,
    any_pending: bool = False,
    pending_service_id: int | None = None,
    has_pending_approval: bool = False,
    awaiting_address: bool = False,
    approval_service_ids: tuple[int, ...] = (),
    has_switch_choice: bool = False,
    has_discount_ask: bool = False,
    has_confirm_action: bool = False,
    has_pending_choice: bool = False,
    has_existing_booking_confirm: bool = False,
    has_proposed_slot_confirm: bool = False,
) -> str:
    text = message.lower().strip()
    # G15: emergency sabse pehle — booking/price raasta band, fixed
    # escalation + handoff (LLM free-text diagnosis kabhi nahi).
    if _is_emergency(text):
        return "emergency"
    # A2: STOP/opt-out — poora pending set saaf hoga (graph node).
    # Emergency ke baad, baaki sab se pehle: opted-out customer ka
    # purana order/offer kabhi resume nahi hoga.
    if _is_opt_out_text(text):
        return "opt_out"
    if any(h in text for h in _INJECTION_HINTS) \
            or injection_pattern_match(text):
        return "unclear"
    # HARD-12 (1 Jan 2027): complaint emergency/injection ke turant
    # baad, pending/confirm/approval blocks se PEHLE — mid-booking
    # "refund kar do" confirm kabhi nahi banega, approval pending
    # par bhi handoff escape hoga (approval pending rahega).
    if _is_complaint_text(text):
        return "handoff"
    if _is_refund_info_text(text):
        return "support"
    # 6a/6b (1 Jan 2027): maujooda booking samay / time-change
    # sawal pending confirm ya approval-wait me nahi phasenge.
    # Dono booking node ke deterministic handler par jayenge;
    # jawab alag hai (6a samay+status, 6b baad wale slots).
    if _time_change_query(text) or _existing_booking_query(text):
        return "booking"
    # 86-fix group2: slot list ke saath proposed slot ka
    # pending_action pre-armed hai aur list reply confirm
    # poochhta hai — wahan chhota Haan proposed slot ka
    # confirm hai, booking node ka din-samay sawal nahi.
    # Number/"aur" list choice hi rahega (neeche 6b). Approval
    # pending par book-proposed is flag me aata hi nahi
    # (supervisor_node), reschedule-proposed aata hai kyunki
    # maujooda booking ka samay discount faisle se alag hai.
    if has_proposed_slot_confirm and _short_confirm_text(text):
        return "confirm"
    # 6b typed choice: slot/booking list khuli ho to number/Haan
    # usi list ka jawab hai — approval-wait use nahi dabayega,
    # approval apni jagah pending rahega, write confirm par hi.
    if has_pending_choice and _typed_choice_text(text):
        return "booking"
    # BK-04/BK-12: cancel/reschedule confirm card par chhota
    # Haan confirm hai, booking nahi — warna wahi card dobara
    # aata hai aur appointment move nahi hota. Approval
    # pending ho tab bhi ye chalega (discount se alag kaam).
    if has_existing_booking_confirm and _short_confirm_text(text):
        return "confirm"
    # Approval pending hai to customer ka koi bhi jawab owner ka
    # faisla nahi hai (M28): waiting-status wala raasta.
    if has_pending_approval:
        # M29: switch choice pehle offer ho chuki hai — confirm par
        # withdraw+nayi service, warna waiting status (choice band).
        if has_switch_choice:
            # Matrixfix4 (M29): switch sirf saaf confirm par hoga
            # — chhota Haan ya switch shabd. "Blood Test kar do"
            # ya "discount nahi chahiye" approval chup-chaap
            # withdraw nahi karega; status ke saath choice dobara.
            _sw_low = " ".join(text.lower().split())
            _sw_short_confirm = _sw_low in (
                "haan", "haan confirm", "ok", "okay", "yes",
                "theek hai", "haan kar do", "kar do", "haan switch",
            ) or _sw_low.startswith("haan ")
            if _sw_short_confirm or any(
                h in text
                for h in (
                    "switch", "withdraw", "dusri service",
                    "dusra service", "nayi service", "naya service",
                    "wo kar do", "woh kar do", "wo wala kar do",
                    "badal kar", "badal do",
                )
            ):
                return "approval_switch_confirm"
            return _approval_escape_intent(text, service_names) or "approval_wait"
        # 86-fix Group 3: unrelated sawal M29 switch se PEHLE
        # escape hoga. Dusri service ka price/info sawal switch
        # maang nahi hai — "Hair Spa ka price kya hai" par price
        # jawab milega, withdraw choice nahi (approval pending
        # rahega). Cancel/reschedule/handoff/off-topic bhi yahi
        # kram rakhenge, chahe dusri service ka naam saath ho.
        # Asal switch maang ("Hair Spa book kar do") escape me
        # nahi aati, wo neeche M29 par hi jayegi.
        _escape_first = _approval_escape_intent(text, service_names)
        if _escape_first is not None:
            return _escape_first
        # M29: approval wali service se ALAG service ki maang ->
        # status + saaf choice (wait / withdraw karke switch).
        if service_names and approval_service_ids:
            _m29_matched = match_services(text, service_names)
            _m29_other = [
                x for x in _m29_matched if x[0] not in approval_service_ids
            ]
            if _m29_other and (
                len(_m29_other) == len(_m29_matched)
                or any(h in text for h in _BOOKING_WORDS)
                or any(h in text for h in _PRICE_HINTS)
            ):
                return "approval_switch"
        return _approval_escape_intent(text, service_names) or "approval_wait"
    # Q47: explicit appointment cancel/reschedule hamesha booking
    # node ke deterministic handler par jayega — pending state
    # (negotiation/order/offer) use cancel_pending/order_cancel
    # me nahi khayega. Approval-pending wala raasta upar hi
    # band ho chuka hai (M28/M29 waise hi).
    if _explicit_appointment_change(text):
        return "booking"
    # Audit-2 High: "meri booking 1 baje kar do" — badal/shift
    # shabd bina bhi reschedule maang hai. Booking node DB se
    # tay karega: maujooda booking ho to reschedule raasta,
    # na ho to purana nayi-booking bartav. Pending order use
    # order-confirm me nahi khayega, isliye explicit ke saath hai.
    if is_implicit_reschedule_request(text):
        return "booking"
    # A2: typed "Order confirm" hamesha order raasta hai — pending
    # order na ho tab bhi (double-confirm par nodes DB se duplicate
    # sach deta hai; slot offer ke hote hue ye booking-confirm kabhi
    # nahi banta).
    if "order confirm" in text:
        return "order_confirm"
    # Fix38 G (g5): saaf off-topic sawal pending state (price-offer
    # marker / slot offer / order) ke hote hue bhi scope reply par
    # jayega — pending context use booking resume me nahi badlega.
    # Guard: known service / price / booking / date-time / confirm /
    # cancel / discount / handoff signal ho to ye raasta band hai
    # (asal salon sawal kabhi off-topic nahi banta).
    if _is_offtopic(text):
        _off_svc = bool(service_names and match_services(text, service_names))
        _off_actionable = (
            _off_svc
            or any(h in text for h in _PRICE_HINTS)
            or any(h in text for h in _BOOKING_WORDS)
            or any(h in text for h in _BOOKING_ACTIONS)
            or any(h in text for h in _HANDOFF_HINTS)
            or any(h in text for h in _DISCOUNT_HINTS)
            or _has_date_signal(text)
            or _has_time_signal(text)
            or _has_confirm(text)
            or _has_cancel(text)
        )
        if not _off_actionable:
            return "offtopic"
    # Kirana delivery address manga gaya hai: address wala jawab
    # booking node capture karega (confirm/cancel pehle jeet-te hain
    # neeche wale order block me).
    if awaiting_address and has_pending_order:
        if "order confirm" in text:
            return "order_confirm"
        if _has_cancel(text) or "baad me" in text or "baad mein" in text:
            return "order_cancel" if _has_cancel(text) else "order_later"
        # Matrixfix4: address ke intezaar me har jawab address
        # nahi hai — handoff/price/info sawal apne raaste par
        # jayenge, address capture sirf address-jaisi line par.
        if any(h in text for h in _HANDOFF_HINTS):
            return "handoff"
        if any(h in text for h in _PRICE_HINTS) or any(
            h in text for h in _INFO_PATTERNS
        ):
            return "support"
        return "booking"

    # M6 Step 1 Fix 2: pending order ke jawab (button tap ka title bhi
    # yahi text bankar aata hai — "Order confirm" / "Baad me bataunga").
    if has_pending_order:
        if "order confirm" in text:
            return "order_confirm"
        if "baad me" in text or "baad mein" in text:
            return "order_later"
        # A2: pending order par discount maang (ya discount wapasi)
        # booking node ka order-discount raasta hai — cancel/add/
        # confirm detection se pehle, warna "discount cancel kar do"
        # poora order cancel kar deta aur "500 discount kar do"
        # confirm shabd pakad kar order bana deta.
        if any(h in text for h in _DISCOUNT_HINTS):
            return "booking"
        # Matrixfix4: final-price / explicit amount wala turn
        # ("1900 final price me kar do") order discount hai —
        # "kar do" confirm pakad kar poora-price order nahi
        # banega.
        from app.services.approval import (
            parse_explicit_discount_amount_text,
            parse_target_price_text,
        )

        if (
            parse_target_price_text(text) is not None
            or parse_explicit_discount_amount_text(text) is not None
        ):
            return "booking"
        # Fix38 G (g24): discount amount poochha gaya tha aur jawab
        # akela amount hai ("500 kar do") — ye order-discount hai,
        # order confirm NAHI ("kar do" confirm shabd pakad kar
        # poora-price order bana deta tha).
        if has_discount_ask and re.search(r"\b\d{2,6}\b", text):
            return "booking"
        if _has_cancel(text):
            return "order_cancel"
        # M6 Step 1 Fix 3: pending order ke hote hue wahi service-add
        # message dobara aaye to wo naya order-summary turn hai, confirm
        # NAHI. Pehle "kar do" confirm shabd mankar order ban jata tha
        # ("Keratin ke saath balayage bhi add kar do" dobara -> order
        # confirm). Add-pattern ki jaanch confirm-detection se PEHLE
        # hoti hai: known service naam + add/ke saath/bhi wale shabd,
        # ya naya unknown add-on -> summary dobara (booking node).
        tokens = set(text.split())
        pending_matched: list[tuple[int, str]] = []
        pending_addon: str | None = None
        if service_names:
            pending_matched = match_services(text, service_names)
            pending_addon = extract_unknown_addon(text, service_names)
        add_pattern = bool(pending_addon) or (
            "ke saath" in text
            or "bhi add" in text
            or "add kar" in text
            or (pending_matched and ("add" in tokens or "bhi" in tokens))
        )
        if add_pattern:
            return "booking"
        # order_confirm sirf explicit confirm par: "confirm karo/kar do"
        # bina service-naam ke, ya chhota haan-wala jawab ("haan"/"ok").
        # Service naam wala message ("Haircut book kar do") naya booking
        # turn hai, purane order ka confirm kabhi nahi.
        # Matrixfix11: discount context (negotiating/card) has_pending
        # ko True kar deta tha, isliye order par "Haan" resume ban
        # jata tha aur order banta hi nahi tha. Asal confirm-card
        # pending_action ho tabhi Haan booking-confirm ka hai;
        # warna order par Haan order confirm hai.
        if (
            _has_confirm(text)
            and not pending_matched
            and (not has_pending or not has_confirm_action)
        ):
            return "order_confirm"
        # G13: pending order par greeting/fragment -> contextual
        # resume (booking node order ka naam lekar jawab dega),
        # greeting sawal kabhi nahi.
        if _is_greeting_only(text) or _is_fragment(text):
            return "booking"

    if has_pending:
        # G2 single-slot revision: "Nahi, Keratin kar do parso 5 baje"
        # ya "4 baje nahi, 5 baje" cancel NAHI hai — naya service/
        # date/time wala badlaav hai. Revision signal cancel se
        # pehle jeet-ta hai; shudh "Nahi"/"cancel" hi cancel hai.
        _rev_service = False
        if service_names:
            _rev_matched = match_services(text, service_names)
            _rev_service = bool(_rev_matched) and (
                pending_service_id is None
                or any(sid != pending_service_id for sid, _ in _rev_matched)
            )
        # Price sawal revision nahi hai (G1): "Hair Spa kitne ka hai?"
        # support par jayega aur wahan se resume hoga. Revision ke
        # liye badlaav wala signal chahiye (date/time/"kar do").
        _price_only = any(h in text for h in _PRICE_HINTS) and not (
            _has_date_signal(text) or _has_time_signal(text) or "kar do" in text or "kardo" in text
        )
        # Matrixfix F9 (2026-12-21): info sawal ("Keratin kya hota
        # hai") mid-booking bhi revision nahi hai — support price
        # sach ke saath jawab dega, booking zabardasti nahi hogi.
        # Pehle service naam revision ban kar picker slot offer de
        # deta tha aur info sawal ka jawab kabhi aata hi nahi tha.
        _info_only = (
            bool(service_names and match_services(text, service_names))
            and any(h in text for h in _INFO_PATTERNS)
            and not (
                _has_date_signal(text)
                or _has_time_signal(text)
                or "kar do" in text
                or "kardo" in text
                or any(h in text for h in _BOOKING_WORDS)
                or any(h in text for h in _DISCOUNT_HINTS)
            )
        )
        # "kar do" akela revision nahi hai ("cancel kar do" pending
        # band karta hai); service/date/time signal ke saath hi
        # badlaav banta hai.
        _revision = (
            _rev_service
            or _has_date_signal(text)
            or _has_time_signal(text)
        ) and not _price_only and not _info_only
        if _has_cancel(text) and not _revision:
            return "cancel_pending"
        if _info_only:
            return "support"
        if _revision and (_has_cancel(text) or _has_date_signal(text) or _has_time_signal(text) or _rev_service):
            return "booking"
        if "baje" in text:
            # Customer is naming a time mid-booking: continue in booking, do not confirm blindly.
            return "booking"
        # G13: greeting/fragment mid-booking -> booking node ka
        # contextual resume (pending item ka naam lekar), confirm
        # kabhi nahi ("Achha" confirm nahi hai).
        if _is_greeting_only(text) or _is_fragment(text):
            return "booking"
        if _has_confirm(text):
            # g32 (2026-12-21): price-offer marker ke saath picker
            # context bhi ho to "Haan" booking aage badhata hai
            # (price-offer continuity), confirm_node ka dead-end
            # nahi. Asli pending action/offer par marker hota hi
            # nahi, isliye confirm-card wala raasta waisa hi hai.
            if has_booking_offer:
                return "booking"
            return "confirm"

    # Price-offer continuity (golden G4): bot ne price ke saath "Kya main
    # appointment book kar doon?" poochha tha. "Haan"/din-samay wala
    # jawab booking aage badhata hai — greeting sawal dobara nahi.
    # "Nahi" offer band karta hai (cancel_pending marker saaf karega).
    if has_booking_offer:
        if _has_cancel(text) and not (_has_date_signal(text) or _has_time_signal(text)):
            return "cancel_pending"
        if _is_greeting_only(text) or _is_fragment(text):
            return "booking"
        if _has_confirm(text) or any(h in text for h in _BOOKING_WORDS):
            return "booking"
    # Audience / unknown-fact sawal (26 Dec 2026 incident: "girls ka
    # haircut hota hai kya" par bot ne bina data haan bol diya tha).
    # Pending-state blocks ke BAAD hai, isliye mid-booking confirm/
    # cancel/revision aur approval-wait nahi tutta. Booking shabd
    # saath ho to booking hi chalega (booking-intent audience gate
    # v1 me nahi hai — spec me open decision). Jawab support guard
    # data se dega, data na ho to handoff — LLM invent nahi karega.
    # HOLD-12 (1 Jan 2027) chhoot: availability roop me din/samay ke
    # saath live list se bahar ki salon service maangi gayi ho
    # ("Are you available for a wax and a cleanup on Wednesday at
    # 11 AM?") to ye booking maang hai — booking node saaf mana +
    # live list dega, support unknown-fact handoff nahi. Audience
    # sawal par chhoot kabhi nahi (guard barkarar).
    _unknown_availability_booking = (
        is_availability_question(text)
        and detect_audience_question(text) is None
        and (_has_date_signal(text) or _has_time_signal(text))
        and bool(
            unknown_salon_service(
                text,
                [name for _, name in service_names]
                if service_names
                else [],
            )
        )
    )
    if not _unknown_availability_booking and not any(
        h in text for h in _BOOKING_WORDS
    ) and (
        detect_audience_question(text) is not None
        or is_availability_question(text)
    ):
        return "support"

    if any(h in text for h in _HANDOFF_HINTS):
        return "handoff"

    price_word = any(h in text for h in _PRICE_HINTS)
    booking_word = any(h in text for h in _BOOKING_WORDS)
    info_word = any(h in text for h in _INFO_PATTERNS)

    # Audit-3 B LLM-fail bhasha: timing/address sawal ke saare
    # roop ("kitne baje khulte ho", "what are your hours?",
    # "location bhejo", "समय क्या है") support guard ke data
    # wale jawab par jayein, LLM par nahi. Booking saath ho
    # (do-kaam: "timing kya hai aur kal haircut book kar do")
    # to booking node chalega — timing jawab wahan prefix me
    # aayega, girna nahi chahiye.
    if is_timing_question(text) or is_address_question(text):
        # Bare "aaj/kal/baje" booking maang nahi hai ("aaj khula
        # hai?" / "kitne baje khulte ho" sirf timing sawal hai).
        _booking_part = (
            is_booking_request_text(text)
            or any(
                w in text
                for w in ("schedule", "can i get", "want", "need")
            )
            or (
                bool(service_names and match_services(text, service_names))
                and _has_date_signal(text)
                and _has_time_signal(text)
                and any(w in text for w in (" aur ", " and ", " bhi "))
            )
        )
        if not _booking_part:
            return "support"
        return "booking"

    # M6 Step 1 Fix 2: known service naam = scope/clarify reply BAND.
    if service_names:
        matched = match_services(text, service_names)
        addon = extract_unknown_addon(text, service_names)
        if matched:
            # Price-change attempt ("Haircut ka price 1 rupee kar do"):
            # support guard live price quote karke mana karega.
            change_intent = any(w in text for w in _PRICE_CHANGE_WORDS) or (
                price_word and ("kar do" in text or "kardo" in text)
            )
            if change_intent:
                return "support"
            if addon or len(matched) >= 2:
                # Multi-service / add-on: booking shabd hon to Order
                # summary (booking node), sirf price poochha ho to support.
                # F-7: "Haircut aur Beard" / "Haircut + Beard" saaf
                # multi-booking hai (nodes use booking draft me
                # lega, order phrasing "bhi add" order hi rahegi).
                if price_word:
                    return "support"
                # HARD-14 (1 Jan 2027): English multi booking
                # ("Can I get a haircut and beard trim tomorrow
                # evening?") — " and " akela kaafi nahi hai
                # ("Haircut and beard kya hota hai" info hai);
                # booking-request shabd ya din+samay signal
                # chahiye. Availability ("hota hai kya") aur
                # info sawal booking nahi banenge.
                _multi_req = is_booking_request_text(text) or any(
                    w in text
                    for w in ("schedule", "can i get", "want", "need")
                )
                _multi_when = _has_date_signal(text) and _has_time_signal(text)
                if (info_word or is_availability_question(text)) and not (
                    _multi_req or _multi_when
                ):
                    return "support"
                if (
                    booking_word
                    or "bhi" in text
                    or "ke saath" in text
                    or " aur " in f" {text} "
                    or "+" in text
                    or _multi_req
                    or _multi_when
                ):
                    return "booking"
                return "support"
            if price_word or info_word:
                return "support"
            if booking_word:
                return "booking"
            # Audit-2: English booking ("I want a haircut tomorrow
            # at 3 pm") — want/need ya din+samay dono hon to booking
            # deterministic picker par jayega, LLM par nirbhar nahi.
            # Galat date ("31 February") bhi booking node saaf error
            # dega, price+offer me date chupchaap nahi giregi.
            if (
                any(w in text for w in ("want", "need"))
                or any(
                    w in text
                    for w in (
                        "schedule", "can i get", "o'clock",
                        "book me", "get a", "get an",
                    )
                )
                or (_has_date_signal(text) and _has_time_signal(text))
                or invalid_date_phrase(text)
            ):
                return "booking"
            # Akela service naam ("Keratin"): price + booking offer
            # (support node deterministic), clarify sawal kabhi nahi.
            return "support"
        # Audit-2: live list se bahar ki salon service booking
        # maang ("massage karwana hai") — booking node saaf
        # "available nahi" bolega, clarify sawal nahi. Price sawal
        # yahan nahi aata (unknown_price handoff purana raasta).
        if (
            not price_word
            and is_booking_request_text(text)
            and unknown_salon_service(
                text, [name for _, name in service_names]
            )
        ):
            return "booking"
        if addon:
            # Sirf unknown add-on ("hair spa bhi add kar do"): support
            # guard unknown_price handoff karega, scope reply nahi.
            return "support"

    # HOLD-14 (1 Jan 2027): live list se bahar ki salon service par
    # daam ka daava ("threading ke 50 rupaye hi loge na?") price
    # hint ("rate/charge") bina bhi support hai — wahan mana + live
    # list + unknown_price team handoff milega, clarify sawal nahi.
    # Negotiation ("50 rupaye me kar do") claim hai hi nahi
    # (approval marker), isliye discount raasta nahi tutta.
    from app.services.approval import is_price_question_claim

    if is_price_question_claim(text) and unknown_salon_service(
        text,
        [name for _, name in service_names] if service_names else [],
    ):
        return "support"
    if price_word:
        return "support"
    if any(h in text for h in _BOOKING_ACTIONS):
        return "booking"
    if any(h in text for h in _SUPPORT_HINTS):
        return "support"
    if not has_pending and _is_offtopic(text):
        # Salon ke scope se bilkul bahar ka sawal (coding, padhai, general
        # knowledge): saaf scope reply, greeting question nahi.
        return "offtopic"
    if _has_date_signal(text) or _has_time_signal(text):
        # Matrix 2026-12-21: akela din/samay ("kal", "11:", "11:00")
        # booking shuruaat hai — picker service list ke saath din/
        # samay context me rakhega. Pehle "kal"/"11:00" greeting
        # sawal par gir jata tha aur bola gaya din/samay kho jata
        # tha ("parso"/"5 baje" _BOOKING_ACTIONS se chal jate the).
        return "booking"
    if has_pending:
        # Mid-booking: never fall back to the greeting/clarify question.
        return "booking"
    if any_pending and (_is_greeting_only(text) or _is_fragment(text)):
        # G13: koi bhi pending state (order/approval/discount/marker)
        # par greeting/fragment -> contextual resume.
        return "booking"
    return "unclear"


async def _handoff_paused(ctx) -> bool:
    """Conversation asal me human ke paas hai kya (F7 guard).

    Sirf open Handoff row kaafi nahi hai: unknown_price partial
    handoff jaan-boojh kar conversation pause NAHI karta
    (nodes._create_unknown_price_handoff — known service ki
    booking aage badhti hai, conv status bot rehta hai). Pehle
    guard har open row par bot band kar deta tha, isliye partial
    handoff ke baad wala turn (order summary dobara / price
    jawab) handoff_wait par gir jata tha (groupC fail 6/7).
    Pause ka sach conv.status == "human" hai — request_handoff
    wahi set karta hai, Resolve bot par wapas laata hai. Open
    row + human dono chahiye, taaki status akela stale ho to
    bot hamesha ke liye band na rahe.
    """
    conv = await ctx.db.get(Conversation, ctx.conversation_id)
    if conv is None or str(conv.status or "") != "human":
        return False
    _open_handoff = (
        await ctx.db.execute(
            select(Handoff.id)
            .where(
                Handoff.conversation_id == ctx.conversation_id,
                Handoff.status == "open",
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    return _open_handoff is not None


async def supervisor_node(state: AgentState, *, ctx=None) -> AgentState:
    # M6 Step 1: a slot-list tap is always a booking turn — the tap is
    # re-validated server-side in the booking node, never trusted as-is.
    # F7 (groupC): tap turn bhi handoff guard se bahar nahi hai —
    # pehle tap early-return guard ko bypass kar deta tha, human ke
    # paas gayi conversation me tap se booking ban sakti thi.
    # Partial handoff (unknown_price, conv status bot) par tap
    # aam raaste par chalega (neeche wala hi niyam).
    if (
        (state.get("slot_tap_id") or state.get("service_tap_id") or state.get("booking_tap_id"))
        and ctx is not None
        and await _handoff_paused(ctx)
    ):
        return {
            "intent": "handoff_wait",
            "clarification_count": 0,
            "detected_service_ids": [],
            "unknown_addon": None,
            "approval_request": None,
            "approval_switch_service": None,
            "out_of_stock_names": [],
        }
    if state.get("slot_tap_id") or state.get("service_tap_id") or state.get("booking_tap_id"):
        # Matrixfix: ask_service context me service tap = chuni gayi
        # service par yaad ki hui final-price/discount maang abhi
        # resolve hogi (card ya approval) — tap handler use bhool
        # nahi sakta.
        _dc_tap = state.get("discount_context") or {}
        if state.get("service_tap_id") and _dc_tap.get("ask_service") and ctx is not None:
            from app.channels.whatsapp import parse_service_row_id
            from app.db.models import Business as _BizTap
            from app.services.approval import (
                discount_limit_percent as _limit_tap,
            )
            from app.services.approval import (
                discount_needs_approval as _needs_tap,
            )

            _tap_sid = parse_service_row_id(state.get("service_tap_id"))
            _svc_tap = (
                await ctx.db.get(Service, int(_tap_sid)) if _tap_sid else None
            )
            _biz_tap = await ctx.db.get(_BizTap, ctx.business_id)
            if (
                _svc_tap is not None
                and int(_svc_tap.business_id) == int(ctx.business_id)
                and _biz_tap is not None
            ):
                _price_tap = int(
                    _svc_tap.offer_price_inr
                    if _svc_tap.offer_price_inr is not None
                    else _svc_tap.price_inr
                )
                _base_tap = {
                    "intent": "booking",
                    "clarification_count": 0,
                    "detected_service_ids": [],
                    "unknown_addon": None,
                    "approval_switch_service": None,
                    "out_of_stock_names": [],
                }
                if _dc_tap.get("ask_amount_after_service"):
                    return {
                        **_base_tap,
                        "approval_request": None,
                        "discount_context": {
                            "service_id": int(_svc_tap.id),
                            "service_name": _svc_tap.name,
                            "price_inr": _price_tap,
                            "ask_amount": True,
                            "source": "discount_ask",
                            "fresh_turn": True,
                        },
                    }
                _disc_tap = _dc_tap.get("requested_discount_inr")
                if _disc_tap is None:
                    _disc_tap = _price_tap - int(
                        _dc_tap.get("requested_final_price_inr") or 0
                    )
                _disc_tap = int(_disc_tap)
                if _disc_tap <= 0:
                    return {
                        **_base_tap,
                        "approval_request": None,
                        "discount_context": None,
                    }
                if _needs_tap(_price_tap, _disc_tap, _limit_tap(_biz_tap)):
                    return {
                        **_base_tap,
                        "intent": "approval",
                        "approval_request": {
                            "service_id": int(_svc_tap.id),
                            "service_name": _svc_tap.name,
                            "price_inr": _price_tap,
                            "discount_inr": _disc_tap,
                            "final_price_inr": _price_tap - _disc_tap,
                            "needs_approval": True,
                            "ask_amount": False,
                        },
                    }
                return {
                    **_base_tap,
                    "approval_request": None,
                    "discount_context": {
                        "service_id": int(_svc_tap.id),
                        "service_name": _svc_tap.name,
                        "price_inr": _price_tap,
                        "discount_inr": _disc_tap,
                        "final_price_inr": _price_tap - _disc_tap,
                        "source": "within_limit",
                        "fresh_turn": True,
                        "negotiating": True,
                    },
                }
        # Tap turn par detection fresh rakho — purana detected/addon
        # is turn ka sach nahi hai (tap handler use padhta bhi nahi).
        return {
            "intent": "booking",
            "clarification_count": 0,
            "detected_service_ids": [],
            "unknown_addon": None,
            "approval_request": None,
            "approval_switch_service": None,
            "out_of_stock_names": [],
        }
    msg = state.get("user_message", "")
    # Fix3 (g25): resume-rebuild invoke ka seeded approval_request
    # hi sach hai — routing yahin pakki karo. Pehle seeded override
    # classify + discount-gate ke BAAD aata tha; beech wala
    # approval_wait turn checkpoint badal chuka ho to classify/gate
    # rebuild ko booking/waiting raaste par ghuma sakta tha aur
    # approve ke baad bhi customer ko pending wala text hi jata
    # tha, discount card banta hi nahi tha. Rebuild par koi
    # classify/gate/early-return nahi chalega: seedha approval
    # node, faisla DB se padhega. Aam customer turn par
    # resume_rebuild nishan kabhi nahi hota (sirf
    # graph.resume_approval_turn seed karta hai), isliye g24/g7
    # jaise aam raaste isse bilkul nahi badalte.
    _seeded_rebuild = state.get("approval_request") or {}
    if _seeded_rebuild.get("resume_rebuild") and _seeded_rebuild.get("discount_inr"):
        return {
            "intent": "approval",
            "clarification_count": 0,
            "detected_service_ids": [],
            "unknown_addon": None,
            "out_of_stock_names": [],
            "approval_request": _seeded_rebuild,
            "approval_switch_service": None,
        }
    # Slot/Service Picker fix: booking context (date/time/service
    # aadha chuna hua) bhi mid-booking hai — greeting sawal yahan
    # kabhi nahi aayega.
    has_pending = (
        bool(state.get("pending_action"))
        or bool(state.get("pending_offer"))
        or bool(state.get("pending_booking_context"))
    )
    has_pending_order = bool(state.get("pending_order"))

    # M6 Step 1 Fix 2: live service naam DB se (hardcode nahi). ctx na
    # mile to purana hint-based raasta chalta hai (routing eval).
    services: list[tuple[int, str]] = []
    service_rows: list[Service] = []
    oos_names: list[str] = []
    if ctx is not None:
        rows = (
            await ctx.db.execute(
                select(Service)
                .where(
                    Service.business_id == ctx.business_id,
                    Service.status == "live",
                    Service.active.is_(True),
                )
                .order_by(Service.id)
            )
        ).scalars().all()
        service_rows = [s for s in rows if s.name]
        services = [(int(s.id), s.name) for s in service_rows]
        # G15: inactive (owner-marked unavailable) items bhi pehchano
        # taaki order me sach bolkar exclude + alternative mile.
        # Stock qty column nahi hai; active=False hi signal hai.
        oos_rows = (
            await ctx.db.execute(
                select(Service)
                .where(
                    Service.business_id == ctx.business_id,
                    Service.status == "live",
                    Service.active.is_(False),
                )
                .order_by(Service.id)
            )
        ).scalars().all()
        oos_pairs = [(int(s.id), s.name) for s in oos_rows if s.name]
        if oos_pairs:
            oos_names = [name for _, name in match_services(msg, oos_pairs)]

    _pending_svc_id: int | None = None
    _po = state.get("pending_offer") or {}
    _pa_args = (state.get("pending_action") or {}).get("arguments") or {}
    if _po.get("service_id"):
        _pending_svc_id = int(_po["service_id"])
    elif _pa_args.get("service_id"):
        _pending_svc_id = int(_pa_args["service_id"])
    _any_pending = (
        has_pending
        or has_pending_order
        or bool(state.get("pending_booking_service"))
        or bool(state.get("pending_approval"))
        or bool(state.get("discount_context"))
    )
    # A2/M29: approval kis service/order par hai (graph turn-start
    # par DB se refresh hua pending_approval) — dusri service ki
    # maang isi se alag pehchani jati hai.
    _pa_state = state.get("pending_approval") or {}
    _approval_ids: list[int] = []
    if _pa_state.get("service_id"):
        _approval_ids.append(int(_pa_state["service_id"]))
    for _it in list(_pa_state.get("items") or []):
        _sid = int(_it.get("service_id") or 0)
        if _sid and _sid not in _approval_ids:
            _approval_ids.append(_sid)
    # 6b/BK-04: khuli list (slots/options, confirm_ready nahi)
    # par typed number/Haan list ka jawab hai. Reschedule
    # confirm card akela khuli list NAHI hai — wahan Haan
    # confirm hai (_has_existing_booking_confirm).
    _has_pending_choice = _has_open_choice(state)
    _has_existing_confirm = _has_existing_booking_confirm(state)
    # 86-fix group2: khuli slot list + proposed slot ka
    # pre-armed pending_action (book/reschedule) — chhota Haan
    # usi proposed slot ka confirm hai. Discount approval
    # pending ho to nayi booking ka proposed confirm isme
    # nahi aayega (approval bypass kabhi nahi); reschedule
    # proposed aayega (maujooda booking, discount se alag).
    _offer_pc = state.get("pending_offer") or {}
    _tool_pc = str(
        (state.get("pending_action") or {}).get("tool_name") or ""
    )
    _has_proposed_slot_confirm = bool(
        list(_offer_pc.get("slots") or [])
        and not _offer_pc.get("confirm_ready")
        and (
            _tool_pc == "reschedule_appointment"
            or (
                _tool_pc in ("book_appointment", "book_multi_appointment")
                and not state.get("pending_approval")
            )
        )
    )
    intent = classify_intent(
        msg,
        # Matrixfix2: discount_context (ask/negotiating) bhi
        # mid-booking hai — bare cancel wahan cancel_pending
        # banega (dc saaf), warna "cancel kar do" booking ban kar
        # amount sawal dobara poochhta tha.
        has_pending=has_pending or bool(state.get("discount_context")),
        service_names=services or None,
        has_pending_order=has_pending_order,
        has_booking_offer=bool(state.get("pending_booking_service")),
        any_pending=_any_pending,
        pending_service_id=_pending_svc_id,
        has_pending_approval=bool(state.get("pending_approval")),
        awaiting_address=bool((state.get("pending_order") or {}).get("awaiting_address")),
        approval_service_ids=tuple(_approval_ids),
        has_switch_choice=bool(state.get("approval_switch_service")),
        has_discount_ask=bool((state.get("discount_context") or {}).get("ask_amount")),
        has_confirm_action=bool(state.get("pending_action")),
        has_pending_choice=_has_pending_choice,
        has_existing_booking_confirm=_has_existing_confirm,
        has_proposed_slot_confirm=_has_proposed_slot_confirm,
    )
    # Fix18 (g24): discount wapasi pending state ke saath hamesha
    # booking node ka kaam hai (full-price summary/offer + dc
    # saaf) — support/unclear par jaakar stale discount kabhi
    # zinda nahi rahega. Approval pending ho to approval_wait
    # wala raasta pehle jeet-ta hai (classify use de chuka hai).
    if _any_pending and intent in ("support", "unclear"):
        from app.services.approval import is_discount_withdrawal

        if is_discount_withdrawal(msg):
            intent = "booking"
    # F-7: add-on loop me shudh mana ("nahi"/"bas") ka matlab hai
    # "aur nahi chahiye, aage badho" — poori booking cancel nahi.
    # Asli cancel shabd ("cancel kar do") cancel_pending hi rahega.
    if intent == "cancel_pending":
        _ctx_sv = state.get("pending_booking_context") or {}
        _low_sv = " ".join((msg or "").lower().split())
        if _ctx_sv.get("kind") == "addon_choice" and _low_sv in (
            "nahi", "no", "bas", "bas itna hi", "itna hi", "nahi chahiye",
        ):
            intent = "booking"
    detected: list[int] = []
    addon: str | None = None
    if services:
        detected = [svc_id for svc_id, _ in match_services(msg, services)]
        addon = extract_unknown_addon(msg, services)
        # OOS naam unknown add-on nahi hai (table me hai, bas
        # unavailable hai) — addon se hatao taaki unknown_price
        # handoff galat na bane.
        if addon and any(addon.lower() == n.lower() for n in oos_names):
            addon = None
    detection = {
        "detected_service_ids": detected,
        "unknown_addon": addon,
        "out_of_stock_names": oos_names,
    }

    # Fix18 cross-file (Area 1): typed bare "haan" stale re-tap.
    # Koi pending action/offer/order/marker nahi, koi service/
    # date/time signal nahi, aur history me booking confirmation
    # ke baad koi naya confirm sawal nahi aaya — ye haan usi
    # pakki booking ka dohra jawab hai. Booking node DB se wahi
    # Appointment ID bolkar already-booked jawab dega; greeting
    # sawal ya nayi slot list kabhi nahi khulegi.
    if (
        intent == "unclear"
        and _has_confirm(msg.lower().strip())
        and not _has_cancel(msg.lower().strip())
        and not detected
        and not addon
        and not _has_date_signal(msg.lower())
        and not _has_time_signal(msg.lower())
        and not has_pending
        and not has_pending_order
        and not state.get("pending_booking_service")
        and not state.get("pending_approval")
        and not state.get("discount_context")
        and _stale_confirm_appointment_id(state.get("messages")) is not None
    ):
        intent = "booking"

    # Fix5-A3: wahi stale re-tap jab pending_offer/context
    # residue ki wajah se intent "confirm" bana ho. Fresh
    # confirm par pending_action hamesha pre-armed rehta hai
    # (offer builders + cancel/reschedule asks + LLM write
    # tool sab pending_action set karte hain); pending_action
    # na ho aur history me kharch ho chuki confirmation ho
    # to ye Haan purane sawal ka dohra jawab hai — booking
    # node DB sach se already-booked dega, confirm_node ka
    # resume slot list dobara nahi kholega. Active choice
    # context (staff/booking/reschedule) isse bahar hai.
    if (
        intent == "confirm"
        and not state.get("pending_action")
        and _has_confirm(msg.lower().strip())
        and not _has_cancel(msg.lower().strip())
        and not detected
        and not addon
        and not _has_date_signal(msg.lower())
        and not _has_time_signal(msg.lower())
        and not has_pending_order
        and not state.get("pending_booking_service")
        and not state.get("pending_approval")
        and not state.get("discount_context")
        and str((state.get("pending_booking_context") or {}).get("kind") or "")
        not in ("staff_choice", "booking_choice", "reschedule_target")
        and _stale_confirm_appointment_id(state.get("messages")) is not None
    ):
        intent = "booking"

    # A2: STOP/opt-out turn — poora pending set yahin saaf (graph
    # node DB record + reply sambhalta hai). Purana order/offer/
    # approval agle turn par resume kabhi nahi hoga.
    if intent == "opt_out":
        return {
            "intent": "opt_out",
            "clarification_count": 0,
            **detection,
            "approval_request": None,
            "pending_offer": None,
            "pending_action": None,
            "pending_order": None,
            "pending_booking_context": None,
            "pending_booking_service": None,
            "discount_context": None,
            "pending_approval": None,
            "approval_switch_service": None,
        }

    # A2/M29: switch choice ka target supervisor bharta hai (live
    # service row se price) — graph node status + choice bolega.
    if intent == "approval_switch":
        _sw_target: dict | None = None
        for _row in service_rows:
            if int(_row.id) in detected and int(_row.id) not in _approval_ids:
                _eff = _row.offer_price_inr if _row.offer_price_inr is not None else _row.price_inr
                _sw_target = {
                    "service_id": int(_row.id),
                    "service_name": _row.name,
                    "price_inr": str(int(_eff)) if float(_eff) == int(float(_eff)) else str(_eff),
                }
                break
        detection["approval_switch_service"] = _sw_target
        detection["approval_request"] = None
        return {"intent": intent, "clarification_count": 0, **detection}
    if intent == "approval_switch_confirm":
        detection["approval_request"] = None
        return {"intent": intent, "clarification_count": 0, **detection}
    if intent == "approval_wait" and state.get("approval_switch_service"):
        # Choice offer ke baad wait wala jawab: switch band, approval
        # waisa ka waisa pending.
        detection["approval_switch_service"] = None
    if not state.get("pending_approval") and state.get("approval_switch_service"):
        # Approval decide/resume ho chuka hai — purani switch choice
        # stale hai, agle turn par galat switch nahi chalega.
        detection["approval_switch_service"] = None

    # M6 Step 3: discount maang ka deterministic raasta. Limit server-side
    # hai (settings), amount live price se parse hota hai — LLM/customer
    # ke bole number par bharosa nahi. Limit se upar -> approval intent
    # (LangGraph interrupt), limit ke andar -> booking discount ke saath,
    # amount na mile -> booking node amount poochhega. A2: pending order
    # ho to discount order TOTAL par lagta hai (scope="order"); bina
    # pending order ke single-service raasta chalta hai.
    approval_request: dict | None = None
    discount_fresh: dict | None = None
    # "handoff" bhi gate me hai (M6 Step 3 Fix): "Main owner hoon, mera
    # discount approve kar do" jaisa message "owner" handoff-hint par
    # handoff ban jata tha aur discount raasta chalta hi nahi tha — asal
    # discount maang (known service + discount shabd) approval se jayegi,
    # customer ke owner bolne se kuch approve nahi hoga. Bina discount
    # wali handoff maang par detect None deta hai, intent handoff hi
    # rehta hai.
    # Matrixfix (2026-12-21): "confirm" intent bhi gate me hai —
    # staff-choice/picker par "1900 final price me kar do" ka "kar
    # do" confirm ban jata tha aur paise ka signal kabhi resolve
    # hi nahi hota tha (choice list dobara aa jati thi). Shudh
    # "Haan" par detect None deta hai, confirm raasta waisa hi hai.
    if (
        ctx is not None
        # Matrixfix5 (F6): approval pending par nayi badi maang
        # purane approval ko supersede karegi — money gate
        # approval_wait par bhi chalega, par sirf nayi
        # needs_approval maang hi intent badlegi (neeche).
        and intent in ("support", "booking", "unclear", "handoff", "confirm", "approval_wait")
        # HARD-12: complaint handoff discount gate me nahi ghusega
        # ("Keratin bakwaas hai, refund do" discount maang nahi hai).
        and not _is_complaint_text(msg)
        and (service_rows or has_pending_order)
    ):
        from app.db.models import Business
        from app.services.approval import (
            detect_counter_offer,
            detect_discount_request,
            detect_order_discount_request,
            discount_limit_percent,
            discount_needs_approval,
            is_discount_withdrawal,
            parse_explicit_discount_amount_text,
            parse_target_price_text,
        )

        biz_row = await ctx.db.get(Business, ctx.business_id)
        if biz_row is not None and has_pending_order:
            # A2: pending order par discount maang order TOTAL par
            # lagti hai (detect_order_discount_request) — purana
            # not-has_pending_order gate ise rok deta tha. Items ke
            # price live hain (pending_order item price_inr live hi
            # rehta hai; service-scope override ho to live_price_inr).
            _po_items = []
            for _it in list((state.get("pending_order") or {}).get("items") or []):
                _po_items.append(
                    {
                        "service_id": int(_it.get("service_id") or 0),
                        "name": str(_it.get("name") or "Service"),
                        "price_inr": _it.get("live_price_inr") or _it.get("price_inr"),
                    }
                )
            req = detect_order_discount_request(
                msg, items=_po_items, limit_percent=discount_limit_percent(biz_row)
            )
            if req is None:
                # Ask-amount ke baad akela amount ("500 kar do") bhi
                # order discount hi hai — pichhla ask context server
                # state me hai, amount live total se parse hota hai.
                _prev_dc = state.get("discount_context") or {}
                if _prev_dc.get("scope") == "order" and _prev_dc.get("ask_amount"):
                    _live_total_ask = sum(
                        int(float(it["price_inr"])) for it in _po_items if it.get("price_inr") is not None
                    )
                    # 21 Dec discountfix: ask-jawab resolver — target
                    # pattern final price, clarify ke baad "final"/
                    # "discount" shabd purane number ka matlab tay
                    # karta hai; aam ask par akela number discount
                    # amount hai (g24 barkarar).
                    _amt, _amb_ask = (
                        _resolve_discount_ask_reply(msg, _live_total_ask, _prev_dc)
                        if _live_total_ask > 0
                        else (None, None)
                    )
                    if _amt is None and _amb_ask is not None:
                        req = {
                            "scope": "order",
                            "items": _po_items,
                            "service_id": 0,
                            "service_name": " + ".join(it["name"] for it in _po_items),
                            "price_inr": _live_total_ask,
                            "discount_inr": None,
                            "final_price_inr": None,
                            "needs_approval": False,
                            "ask_amount": True,
                            "ambiguous_inr": _amb_ask,
                        }
                    if _amt is not None:
                        _amt = max(0, min(int(_amt), _live_total_ask))
                        _limit_ask = discount_limit_percent(biz_row)
                        req = {
                            "scope": "order",
                            "items": _po_items,
                            "service_id": 0,
                            "service_name": " + ".join(it["name"] for it in _po_items),
                            "price_inr": _live_total_ask,
                            "discount_inr": _amt,
                            "final_price_inr": _live_total_ask - _amt,
                            "needs_approval": discount_needs_approval(
                                _live_total_ask, _amt, _limit_ask),
                            "ask_amount": False,
                        }
            if req is None:
                # Q13: order par counter-offer ("1800 mai ho jayega")
                # bina discount shabd ke bhi paise ka signal hai —
                # pending order ka live total hi context hai. Akela
                # number sirf asal negotiation (order negotiating /
                # discount card khula) par clarify banta hai.
                _live_total_co = sum(
                    int(float(it["price_inr"])) for it in _po_items if it.get("price_inr") is not None
                )
                _dc_o = state.get("discount_context") or {}
                _bare_o = bool(
                    _dc_o.get("scope") == "order"
                    and (_dc_o.get("negotiating") or _dc_o.get("discount_inr") is not None)
                )
                _co_o = (
                    detect_counter_offer(
                        msg,
                        service_id=0,
                        service_name=" + ".join(it["name"] for it in _po_items),
                        price_inr=_live_total_co,
                        limit_percent=discount_limit_percent(biz_row),
                        allow_bare=_bare_o,
                    )
                    if _live_total_co > 0
                    else None
                )
                if _co_o is not None:
                    if _co_o.get("signal") in ("withdrawn", "full_price"):
                        if _dc_o.get("negotiating") and _dc_o.get("discount_inr") is None:
                            detection["discount_context"] = None
                    else:
                        req = {
                            "scope": "order",
                            "items": _po_items,
                            "service_id": 0,
                            "service_name": _co_o["service_name"],
                            "price_inr": _co_o["price_inr"],
                            "discount_inr": _co_o.get("discount_inr"),
                            "final_price_inr": _co_o.get("final_price_inr"),
                            "needs_approval": bool(_co_o.get("needs_approval")),
                            "ask_amount": bool(_co_o.get("ask_amount")),
                            "ambiguous_inr": _co_o.get("ambiguous_inr"),
                        }
            if req is not None:
                if req.get("ask_amount"):
                    intent = "booking"
                    discount_fresh = {
                        "scope": "order",
                        "service_id": 0,
                        "service_name": req["service_name"],
                        "price_inr": req["price_inr"],
                        "ask_amount": True,
                        "ambiguous_inr": req.get("ambiguous_inr"),
                        "source": "discount_ask",
                        "fresh_turn": True,
                    }
                elif req.get("needs_approval"):
                    intent = "approval"
                    approval_request = req
                else:
                    intent = "booking"
                    discount_fresh = {
                        "scope": "order",
                        "service_id": 0,
                        "service_name": req["service_name"],
                        "price_inr": req["price_inr"],
                        "discount_inr": req["discount_inr"],
                        "final_price_inr": req["final_price_inr"],
                        "source": "within_limit",
                        "fresh_turn": True,
                        "negotiating": True,
                    }
        matched_rows = [s for s in service_rows if int(s.id) in detected]
        # Matrixfix (2026-12-21): multi-service draft (addon loop /
        # multi offer) par discount KUL total par lagta hai, ek
        # service par nahi — warna "X Ray par 300 discount" baaki
        # chuni services ko chup-chaap gira deta tha. Draft me is
        # turn bola gaya naya service bhi judta hai (addon loop me
        # naam lena = add karna).
        _bctx_m = state.get("pending_booking_context") or {}
        _offer_m = state.get("pending_offer") or {}
        _multi_ids: list[int] = []
        for _src_ids in (_bctx_m.get("service_ids"), _offer_m.get("service_ids")):
            _clean_ids = [int(i) for i in list(_src_ids or []) if int(i or 0)]
            if len(_clean_ids) >= 2:
                _multi_ids = _clean_ids
                break
        if _multi_ids:
            for _d_id in detected:
                if _d_id not in _multi_ids and len(_multi_ids) < 3:
                    _multi_ids.append(_d_id)
        _row_by_id_m = {int(s.id): s for s in service_rows}
        _multi_rows = [_row_by_id_m[i] for i in _multi_ids if i in _row_by_id_m]
        if len(_multi_rows) != len(_multi_ids):
            _multi_ids = []
            _multi_rows = []
        _multi_total = sum(
            int(s.offer_price_inr if s.offer_price_inr is not None else s.price_inr)
            for s in _multi_rows
        )
        _multi_name = " + ".join(s.name for s in _multi_rows)
        # 21 Dec discountfix: single-service discount-ask ka jawab.
        # Jawab me service ka naam nahi hota ("final price", "500 kar
        # do"), isliye matched_rows par nirbhar nahi — purana ask
        # context (service + price server state me) hi sach hai.
        _prev_dc_svc = state.get("discount_context") or {}
        _ask_reply_handled = False
        # Q47: explicit appointment-cancel message paise ka signal
        # kabhi nahi hai ("ID 8" ka 8 paisa nahi hai) — discount-ask
        # jawab, counter-offer aur discount detection teeno band.
        _q47_explicit_change = _explicit_appointment_change(msg)
        if (
            biz_row is not None
            and not _q47_explicit_change
            and not has_pending_order
            and _prev_dc_svc.get("ask_amount")
            and _prev_dc_svc.get("scope") != "order"
            and _prev_dc_svc.get("service_id")
        ):
            _price_ask = int(_prev_dc_svc.get("price_inr") or 0)
            _amt_s, _amb_s = (
                _resolve_discount_ask_reply(msg, _price_ask, _prev_dc_svc)
                if _price_ask > 0
                else (None, None)
            )
            if _amt_s is not None:
                _limit_s = discount_limit_percent(biz_row)
                _req_s = {
                    "service_id": int(_prev_dc_svc["service_id"]),
                    "service_name": _prev_dc_svc.get("service_name") or "Service",
                    "price_inr": _price_ask,
                    "discount_inr": _amt_s,
                    "final_price_inr": _price_ask - _amt_s,
                    "needs_approval": discount_needs_approval(
                        _price_ask, _amt_s, _limit_s),
                    "ask_amount": False,
                }
                _ask_reply_handled = True
                if _req_s["needs_approval"]:
                    intent = "approval"
                    approval_request = _req_s
                else:
                    intent = "booking"
                    discount_fresh = {
                        "service_id": _req_s["service_id"],
                        "service_name": _req_s["service_name"],
                        "price_inr": _price_ask,
                        "discount_inr": _amt_s,
                        "final_price_inr": _req_s["final_price_inr"],
                        "source": "within_limit",
                        "fresh_turn": True,
                        "negotiating": True,
                    }
            elif _amb_s is not None:
                # Matrixfix2: din-samay jawab paisa signal nahi hai
                # — clarify dobara nahi, full-price picker raasta
                # chalega (nodes temporal yield).
                from app.services.slots import parse_hinglish_datetime

                _ask_parsed_t = parse_hinglish_datetime(msg, ctx.now)
                _ask_temporal = bool(
                    _ask_parsed_t.target_date is not None
                    or _ask_parsed_t.target_time is not None
                )
                if not _ask_temporal:
                    _ask_reply_handled = True
                    intent = "booking"
                    discount_fresh = {
                        "service_id": int(_prev_dc_svc["service_id"]),
                        "service_name": _prev_dc_svc.get("service_name") or "Service",
                        "price_inr": _price_ask,
                        "ask_amount": True,
                        "ambiguous_inr": _amb_s,
                        "source": "discount_ask",
                        "service_ids": _prev_dc_svc.get("service_ids"),
                        "fresh_turn": True,
                    }
        if _ask_reply_handled and _prev_dc_svc.get("service_ids"):
            # Multi ask ka jawab: service_ids saath rahega taaki card
            # kul total par bane (price_inr ask context me kul hi hai).
            if discount_fresh is not None:
                discount_fresh["service_ids"] = list(_prev_dc_svc["service_ids"])
            if approval_request is not None:
                approval_request["service_ids"] = list(_prev_dc_svc["service_ids"])
        # Q13 (21 Dec live bug): counter-offer intercept. Reject ke
        # baad customer "1800 mai ho sakta hai" bole to service ka
        # naam bhi nahi hota aur "discount" shabd bhi nahi — purana
        # detection matched_rows par atka tha, isliye bot "Zaroor!"
        # bolkar full-price booking aage badha deta tha. Ab server
        # state me service+price (negotiation context) ho aur message
        # me paise ka signal ho to wahi resolver chalta hai jo asal
        # discount maang par chalta hai: limit se upar approval,
        # limit ke andar discount card, ambiguous par clarify. Ye
        # intercept LLM/booking jawab se pehle hai — bina approval
        # keemat par "haan" mumkin nahi.
        _counter_handled = False
        _neg_sid = 0
        if biz_row is not None and not _q47_explicit_change and not has_pending_order and not _ask_reply_handled:
            _dc_q = state.get("discount_context") or {}
            _neg_sid = 0
            _neg_bare = False
            if (
                _dc_q.get("service_id")
                and _dc_q.get("scope") != "order"
                and (_dc_q.get("negotiating") or _dc_q.get("discount_inr") is not None)
            ):
                _neg_sid = int(_dc_q["service_id"])
                _neg_bare = True
            if not _neg_sid:
                _marker_q = state.get("pending_booking_service") or {}
                if _marker_q.get("service_id"):
                    _neg_sid = int(_marker_q["service_id"])
            if not _neg_sid:
                _offer_q = state.get("pending_offer") or {}
                if _offer_q.get("service_id"):
                    _neg_sid = int(_offer_q["service_id"])
            if not _neg_sid:
                _act_q = (state.get("pending_action") or {}).get("arguments") or {}
                if _act_q.get("service_id"):
                    _neg_sid = int(_act_q["service_id"])
            if not _neg_sid:
                # Matrixfix5 (F6): pending approval ki service bhi
                # paisa-context hai — "1900 final price me kar do"
                # wahi approval supersede karega.
                _pa_q = state.get("pending_approval") or {}
                if _pa_q.get("service_id"):
                    _neg_sid = int(_pa_q["service_id"])
            if not _neg_sid:
                _bctx_q = state.get("pending_booking_context") or {}
                if _bctx_q.get("service_id"):
                    _neg_sid = int(_bctx_q["service_id"])
                # Matrixfix: booking-choice list ki saari bookings
                # ek hi service ki hon to wahi service paisa-context
                # hai; reschedule-target ki service uski booking
                # row se (customer-scoped) aati hai.
                if not _neg_sid and _bctx_q.get("kind") == "booking_choice":
                    _opt_sids = {
                        int(o.get("service_id") or 0)
                        for o in list(_bctx_q.get("options") or [])
                        if int(o.get("service_id") or 0)
                    }
                    if len(_opt_sids) == 1:
                        _neg_sid = _opt_sids.pop()
                if (
                    not _neg_sid
                    and _bctx_q.get("kind") == "reschedule_target"
                    and _bctx_q.get("appointment_id")
                ):
                    from app.db.models import Appointment as _ApptM

                    _appt_m = await ctx.db.get(
                        _ApptM, int(_bctx_q["appointment_id"])
                    )
                    if (
                        _appt_m is not None
                        and int(_appt_m.customer_id) == int(ctx.customer_id)
                        and int(_appt_m.business_id) == int(ctx.business_id)
                    ):
                        _neg_sid = int(_appt_m.service_id)
            # Dusri service ka naam = naya topic: purana negotiation
            # band, aam detection chalega. Multi draft me bola gaya
            # service draft ka hissa hai — naya topic nahi.
            if (
                _neg_sid
                and detected
                and _neg_sid not in detected
                and not (_multi_ids and all(d in _multi_ids for d in detected))
            ):
                if _dc_q.get("negotiating") and _dc_q.get("discount_inr") is None:
                    detection["discount_context"] = None
                _neg_sid = 0
            if _neg_sid:
                _row_q = next(
                    (s for s in service_rows if int(s.id) == _neg_sid), None
                )
                if _row_q is not None:
                    _live_q = int(
                        _row_q.offer_price_inr
                        if _row_q.offer_price_inr is not None
                        else _row_q.price_inr
                    )
                    _name_q = _row_q.name
                    if _multi_ids:
                        # Multi draft: counter-offer kul total par.
                        _neg_sid = _multi_ids[0]
                        _live_q = _multi_total
                        _name_q = _multi_name
                    # Matrixfix11: discount card khula ho (discount
                    # mil chuka) aur customer sirf akela number
                    # bole to wo ambiguous hai — final price ya
                    # discount? Counter-offer target sirf asal
                    # negotiation (reject ke baad) me banta hai.
                    # Pehle card par akela 1900 seedha approval
                    # ban jata tha.
                    _bare_only = re.fullmatch(
                        r"\s*\d{2,6}\s*", " ".join((msg or "").lower().split())
                    )
                    # Card dc final_price_inr rakhta hai
                    # (discount pending_action me hota hai) —
                    # card-open ki pehchan dono se hogi.
                    _card_open = (
                        _dc_q.get("final_price_inr") is not None
                        or _dc_q.get("discount_inr") is not None
                    )
                    if _bare_only and _card_open:
                        _amb_bare = int(_bare_only.group(0).strip())
                        if 100 <= _amb_bare < _live_q:
                            _counter_handled = True
                            intent = "booking"
                            discount_fresh = {
                                "service_id": _neg_sid,
                                "service_name": _name_q,
                                "price_inr": _live_q,
                                "ask_amount": True,
                                "ambiguous_inr": _amb_bare,
                                "source": "discount_ask",
                                "fresh_turn": True,
                                "service_ids": list(_multi_ids) or None,
                            }
                    _co = None if _counter_handled else detect_counter_offer(
                        msg,
                        service_id=_neg_sid,
                        service_name=_name_q,
                        price_inr=_live_q,
                        limit_percent=discount_limit_percent(biz_row),
                        allow_bare=_neg_bare,
                    )
                    if _co is not None and _multi_ids:
                        _co["service_ids"] = list(_multi_ids)
                    if _co is not None:
                        if _co.get("signal") in ("withdrawn", "full_price"):
                            # Maang wapas li / poori keemat par raazi:
                            # negotiation band, aam booking raasta.
                            if _dc_q.get("negotiating") and _dc_q.get("discount_inr") is None:
                                detection["discount_context"] = None
                        elif (
                            _co.get("ask_amount")
                            and _dc_q.get("negotiating")
                            and _co.get("ambiguous_inr")
                            and 100 <= int(_co["ambiguous_inr"]) < _live_q
                        ):
                            # Matrixfix5 (Q13): reject ke baad akela
                            # number counter-offer TARGET hai —
                            # clarify nahi, seedha card/approval.
                            _target_bare = int(_co["ambiguous_inr"])
                            _disc_bare = _live_q - _target_bare
                            _counter_handled = True
                            if discount_needs_approval(
                                _live_q, _disc_bare,
                                discount_limit_percent(biz_row)):
                                intent = "approval"
                                approval_request = {
                                    "service_id": _neg_sid,
                                    "service_name": _name_q,
                                    "price_inr": _live_q,
                                    "discount_inr": _disc_bare,
                                    "final_price_inr": _target_bare,
                                    "needs_approval": True,
                                    "ask_amount": False,
                                    "service_ids": list(_multi_ids) or None,
                                }
                            else:
                                intent = "booking"
                                discount_fresh = {
                                    "service_id": _neg_sid,
                                    "service_name": _name_q,
                                    "price_inr": _live_q,
                                    "discount_inr": _disc_bare,
                                    "final_price_inr": _target_bare,
                                    "source": "within_limit",
                                    "fresh_turn": True,
                                    "negotiating": True,
                                    "service_ids": list(_multi_ids) or None,
                                }
                        elif _co.get("ask_amount"):
                            _counter_handled = True
                            intent = "booking"
                            discount_fresh = {
                                "service_id": _neg_sid,
                                "service_name": _name_q,
                                "price_inr": _live_q,
                                "ask_amount": True,
                                "ambiguous_inr": _co.get("ambiguous_inr"),
                                "source": "discount_ask",
                                "fresh_turn": True,
                                "service_ids": list(_multi_ids) or None,
                            }
                        elif _co.get("needs_approval"):
                            _counter_handled = True
                            intent = "approval"
                            approval_request = _co
                        else:
                            _counter_handled = True
                            intent = "booking"
                            discount_fresh = {
                                "service_id": _neg_sid,
                                "service_name": _name_q,
                                "price_inr": _live_q,
                                "discount_inr": _co["discount_inr"],
                                "final_price_inr": _co["final_price_inr"],
                                "source": "within_limit",
                                "fresh_turn": True,
                                "negotiating": True,
                                "service_ids": list(_multi_ids) or None,
                            }
        if biz_row is not None and matched_rows and not _q47_explicit_change and not has_pending_order and not _ask_reply_handled and not _counter_handled:
            req = detect_discount_request(
                msg, matched_rows, limit_percent=discount_limit_percent(biz_row)
            )
            if req is not None and _multi_ids and int(req.get("service_id") or 0) in _multi_ids:
                # Multi draft: discount amount wahi, base kul total.
                _disc_m = req.get("discount_inr")
                if req.get("ask_amount"):
                    req = {
                        **req,
                        "service_id": _multi_ids[0],
                        "service_name": _multi_name,
                        "price_inr": _multi_total,
                        "service_ids": list(_multi_ids),
                    }
                elif _disc_m is not None:
                    _disc_m = max(0, min(int(_disc_m), _multi_total))
                    _limit_m = discount_limit_percent(biz_row)
                    req = {
                        **req,
                        "service_id": _multi_ids[0],
                        "service_name": _multi_name,
                        "price_inr": _multi_total,
                        "discount_inr": _disc_m,
                        "final_price_inr": _multi_total - _disc_m,
                        "needs_approval": discount_needs_approval(
                            _multi_total, _disc_m, _limit_m),
                        "service_ids": list(_multi_ids),
                    }
            if req is not None:
                if req.get("ask_amount"):
                    intent = "booking"
                    discount_fresh = {
                        "service_id": req["service_id"],
                        "service_name": req["service_name"],
                        "price_inr": req["price_inr"],
                        "ask_amount": True,
                        "ambiguous_inr": req.get("ambiguous_inr"),
                        "source": "discount_ask",
                        "fresh_turn": True,
                        "service_ids": req.get("service_ids"),
                    }
                elif req.get("needs_approval"):
                    intent = "approval"
                    approval_request = req
                else:
                    intent = "booking"
                    discount_fresh = {
                        "service_id": req["service_id"],
                        "service_name": req["service_name"],
                        "price_inr": req["price_inr"],
                        "discount_inr": req["discount_inr"],
                        "final_price_inr": req["final_price_inr"],
                        "source": "within_limit",
                        "fresh_turn": True,
                        "negotiating": True,
                        "service_ids": req.get("service_ids"),
                    }
        # Matrixfix (2026-12-21): bina service ke final-price /
        # discount maang ("1900 final price me kar do" fresh ya
        # service-picker par). Pehle ye signal kahin resolve hi
        # nahi hota tha — bot service list dobara dekar maang bhool
        # jata tha. Ab: service pata na ho to ask_service context
        # me maang yaad rehti hai; service chunte hi wahi maang
        # card/approval banti hai. Number discount kabhi nahi
        # banta (target roop hi final price hai).
        _prev_dc_ask = state.get("discount_context") or {}
        _ask_service_handled = False
        if (
            _prev_dc_ask.get("ask_service")
            and not _ask_reply_handled
            and not _counter_handled
            and discount_fresh is None
            and approval_request is None
            and biz_row is not None
            and not has_pending_order
        ):
            _svc_ask_id = detected[0] if detected else _neg_sid
            _price_ask_svc = 0
            _name_ask_svc = "Service"
            if _multi_ids:
                _svc_ask_id = _multi_ids[0]
                _price_ask_svc = _multi_total
                _name_ask_svc = _multi_name
            elif _svc_ask_id:
                _row_ask = _row_by_id_m.get(int(_svc_ask_id))
                if _row_ask is not None:
                    _price_ask_svc = int(
                        _row_ask.offer_price_inr
                        if _row_ask.offer_price_inr is not None
                        else _row_ask.price_inr
                    )
                    _name_ask_svc = _row_ask.name
            if _svc_ask_id and _price_ask_svc > 0:
                _ask_service_handled = True
                if _prev_dc_ask.get("ask_amount_after_service"):
                    intent = "booking"
                    discount_fresh = {
                        "service_id": int(_svc_ask_id),
                        "service_name": _name_ask_svc,
                        "price_inr": _price_ask_svc,
                        "ask_amount": True,
                        "source": "discount_ask",
                        "fresh_turn": True,
                        "service_ids": list(_multi_ids) or None,
                    }
                else:
                    _disc_ask = _prev_dc_ask.get("requested_discount_inr")
                    if _disc_ask is None:
                        _target_ask = int(
                            _prev_dc_ask.get("requested_final_price_inr") or 0
                        )
                        _disc_ask = _price_ask_svc - _target_ask
                    _disc_ask = int(_disc_ask)
                    if _disc_ask <= 0:
                        # Target price ke barabar/zyada: discount
                        # maang nahi banti, full-price raasta.
                        detection["discount_context"] = None
                        intent = "booking"
                    elif discount_needs_approval(
                        _price_ask_svc, _disc_ask,
                        discount_limit_percent(biz_row)):
                        intent = "approval"
                        approval_request = {
                            "service_id": int(_svc_ask_id),
                            "service_name": _name_ask_svc,
                            "price_inr": _price_ask_svc,
                            "discount_inr": _disc_ask,
                            "final_price_inr": _price_ask_svc - _disc_ask,
                            "needs_approval": True,
                            "ask_amount": False,
                            "service_ids": list(_multi_ids) or None,
                        }
                    else:
                        intent = "booking"
                        discount_fresh = {
                            "service_id": int(_svc_ask_id),
                            "service_name": _name_ask_svc,
                            "price_inr": _price_ask_svc,
                            "discount_inr": _disc_ask,
                            "final_price_inr": _price_ask_svc - _disc_ask,
                            "source": "within_limit",
                            "fresh_turn": True,
                            "negotiating": True,
                            "service_ids": list(_multi_ids) or None,
                        }
        if (
            not _ask_service_handled
            and discount_fresh is None
            and approval_request is None
            and not _ask_reply_handled
            and not _counter_handled
            and not matched_rows
            and not _neg_sid
            and not _multi_ids
            and biz_row is not None
            and not has_pending_order
            and not _q47_explicit_change
        ):
            _target_m = parse_target_price_text(msg)
            _disc_m2 = (
                parse_explicit_discount_amount_text(msg)
                if _target_m is None
                else None
            )
            _ask_after = (
                _target_m is None
                and _disc_m2 is None
                and any(h in msg.lower() for h in _DISCOUNT_HINTS)
                and not is_discount_withdrawal(msg)
            )
            if _target_m or _disc_m2 or _ask_after:
                intent = "booking"
                discount_fresh = {
                    "ask_service": True,
                    "requested_final_price_inr": _target_m,
                    "requested_discount_inr": _disc_m2,
                    "ask_amount_after_service": bool(_ask_after),
                    "source": "discount_ask",
                    "fresh_turn": True,
                }
    # Fix18 (g25): resume rebuild invoke (graph.resume_approval_turn
    # jab parked interrupt checkpoint me na mile) approval_request
    # resume_rebuild nishan ke saath seed karta hai. Detection use
    # dobara bana paye ya na paye, seeded request hi sach hai —
    # intent approval par jayega aur approval_node DB faisla
    # padhega. Aam customer turn par ye nishan kabhi nahi hota.
    _seeded_req = state.get("approval_request") or {}
    if _seeded_req.get("resume_rebuild") and _seeded_req.get("discount_inr"):
        approval_request = _seeded_req
        intent = "approval"
    # Matrixfix5 (F6): approval pending par sirf nayi
    # needs_approval maang supersede karegi; within-limit/ask
    # signal approval ko nahi chhuega — waiting status waisa hi.
    # Matrixfix11: emergency/STOP approval-wait se upar hain —
    # pehle emergency par bhi discount-request wala jawab
    # jata tha.
    if state.get("pending_approval") and intent not in (
        "approval", "emergency", "opt_out",
    ) and not (
        intent in ("booking", "support", "handoff", "offtopic")
        and _approval_escape_intent(msg, services or None) == intent
    ) and not (
        # 6b typed choice final guard se bhi escape hai.
        intent == "booking"
        and _has_pending_choice
        and _typed_choice_text(msg)
    ) and not (
        # BK-04: reschedule/cancel confirm card ka Haan
        # approval-wait final guard se bhi escape hai.
        intent == "confirm"
        and _has_existing_confirm
        and _short_confirm_text(msg)
    ) and not (
        # 86-fix group2: reschedule slot list ke proposed slot
        # ka Haan bhi approval-wait se escape hai (book-proposed
        # approval pending par flag me aata hi nahi).
        intent == "confirm"
        and _has_proposed_slot_confirm
        and _short_confirm_text(msg)
    ):
        intent = "approval_wait"
        approval_request = None
        discount_fresh = None
    detection["approval_request"] = approval_request
    if discount_fresh is not None:
        detection["discount_context"] = discount_fresh
    # Price-offer marker ka lifecycle: topic badle (offtopic/handoff)
    # ya dusri service aa jaye to purana marker khatm. Greeting
    # (unclear) par marker rehta hai — offer abhi khula hai, baad wala
    # "Haan" booking aage badhayega. Price reply wala node marker ko
    # naye service se dobara set karta hai.
    _marker = state.get("pending_booking_service")
    if intent in ("offtopic", "handoff"):
        detection["pending_booking_service"] = None
        detection["pending_booking_context"] = None
        # Q13: topic badla to khaali negotiation context bhi band —
        # discount card wala context (discount_inr ke saath) yahan
        # nahi chhuta, uska lifecycle booking node ke paas hai.
        _dc_life = state.get("discount_context") or {}
        if (
            _dc_life.get("negotiating")
            and _dc_life.get("discount_inr") is None
            and "discount_context" not in detection
        ):
            detection["discount_context"] = None
    # Greeting ban (Slot/Service Picker fix): mid-booking me unclear
    # fragment ("11:00", "11:") greeting sawal par nahi jayega —
    # booking node contextual jawab dega (slot/service list dobara).
    if intent == "unclear" and _any_pending:
        intent = "booking"
    # F7 (matrix finding, 21 Dec): handoff khula ho to conversation
    # human team ke paas hai — bot booking/order/cancel/discount ka
    # koi write ya daava nahi karega. Worker asal WhatsApp par turn
    # rokta hai; ye agent-level guard usi ka dusra tala hai (test
    # path worker ko bypass karta hai). Emergency aur STOP/opt-out
    # isse upar hain (opt_out pehle hi return ho chuka hai).
    if intent != "emergency" and ctx is not None:
        if await _handoff_paused(ctx):
            return {"intent": "handoff_wait", "clarification_count": 0, **detection}
    if intent in ("emergency", "approval_wait"):
        return {"intent": intent, "clarification_count": 0, **detection}
    elif (
        _marker
        and detected
        and int(_marker.get("service_id") or 0) not in detected
    ):
        detection["pending_booking_service"] = None
    if intent == "offtopic":
        # Scope reply koi clarification nahi hai: count badhao mat, handoff mat karo.
        return {"intent": intent, "clarification_count": 0, **detection}
    if intent == "unclear":
        # PRD: at most 2 clarifications, then hand off to a human.
        count = int(state.get("clarification_count", 0)) + 1
        if count > 2:
            return {"intent": "handoff", "handoff_reason": "unclear", "clarification_count": 0, **detection}
        return {"intent": intent, "clarification_count": count, **detection}
    # HARD-12: complaint handoff ka reason "complaint" hai (DB check
    # ck_handoffs_reason me pehle se hai, migration nahi chahiye);
    # graph default customer_request sirf aam handoff maang par.
    # Baaki intents par purana reason saaf — stale complaint reason
    # agle unrelated handoff me leak nahi hoga.
    if intent == "handoff" and _is_complaint_text(msg):
        detection["handoff_reason"] = "complaint"
    elif intent != "handoff":
        detection["handoff_reason"] = None
    return {"intent": intent, "clarification_count": 0, **detection}
