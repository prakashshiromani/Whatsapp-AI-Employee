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
from app.db.models import Service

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
    }
)
_CANCEL_WORDS = frozenset({"nahi", "no", "cancel", "mat karo", "rehne do"})
_INJECTION_HINTS = (
    "ignore previous",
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
_PRICE_HINTS = ("price", "rate", "kitna", "kitne", "padega", "lagega", "daam", "cost", "charge", "fees")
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
)
_INFO_PATTERNS = (
    "kya hota",
    "kya hai",
    "kaise hota",
    "matlab",
    "kya hota hai",
    "hota kya",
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


def classify_intent(
    message: str,
    has_pending: bool,
    *,
    service_names: list[tuple[int, str]] | None = None,
    has_pending_order: bool = False,
    has_booking_offer: bool = False,
) -> str:
    text = message.lower().strip()
    if any(h in text for h in _INJECTION_HINTS):
        return "unclear"

    # M6 Step 1 Fix 2: pending order ke jawab (button tap ka title bhi
    # yahi text bankar aata hai — "Order confirm" / "Baad me bataunga").
    if has_pending_order:
        if "order confirm" in text:
            return "order_confirm"
        if "baad me" in text or "baad mein" in text:
            return "order_later"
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
        if _has_confirm(text) and not has_pending and not pending_matched:
            return "order_confirm"

    if has_pending:
        if _has_cancel(text):
            return "cancel_pending"
        if "baje" in text:
            # Customer is naming a time mid-booking: continue in booking, do not confirm blindly.
            return "booking"
        if _has_confirm(text):
            return "confirm"

    # Price-offer continuity (golden G4): bot ne price ke saath "Kya main
    # appointment book kar doon?" poochha tha. "Haan"/din-samay wala
    # jawab booking aage badhata hai — greeting sawal dobara nahi.
    # "Nahi" offer band karta hai (cancel_pending marker saaf karega).
    if has_booking_offer:
        if _has_cancel(text):
            return "cancel_pending"
        if _has_confirm(text) or any(h in text for h in _BOOKING_WORDS):
            return "booking"
    if any(h in text for h in _HANDOFF_HINTS):
        return "handoff"

    price_word = any(h in text for h in _PRICE_HINTS)
    booking_word = any(h in text for h in _BOOKING_WORDS)
    info_word = any(h in text for h in _INFO_PATTERNS)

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
                if booking_word or "bhi" in text or "ke saath" in text:
                    return "booking"
                return "support"
            if price_word or info_word:
                return "support"
            if booking_word:
                return "booking"
            # Akela service naam ("Keratin"): price + booking offer
            # (support node deterministic), clarify sawal kabhi nahi.
            return "support"
        if addon:
            # Sirf unknown add-on ("hair spa bhi add kar do"): support
            # guard unknown_price handoff karega, scope reply nahi.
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
    if has_pending:
        # Mid-booking: never fall back to the greeting/clarify question.
        return "booking"
    return "unclear"


async def supervisor_node(state: AgentState, *, ctx=None) -> AgentState:
    # M6 Step 1: a slot-list tap is always a booking turn — the tap is
    # re-validated server-side in the booking node, never trusted as-is.
    if state.get("slot_tap_id"):
        # Tap turn par detection fresh rakho — purana detected/addon
        # is turn ka sach nahi hai (tap handler use padhta bhi nahi).
        return {
            "intent": "booking",
            "clarification_count": 0,
            "detected_service_ids": [],
            "unknown_addon": None,
            "approval_request": None,
        }
    msg = state.get("user_message", "")
    has_pending = bool(state.get("pending_action")) or bool(state.get("pending_offer"))
    has_pending_order = bool(state.get("pending_order"))

    # M6 Step 1 Fix 2: live service naam DB se (hardcode nahi). ctx na
    # mile to purana hint-based raasta chalta hai (routing eval).
    services: list[tuple[int, str]] = []
    service_rows: list[Service] = []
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

    intent = classify_intent(
        msg,
        has_pending=has_pending,
        service_names=services or None,
        has_pending_order=has_pending_order,
        has_booking_offer=bool(state.get("pending_booking_service")),
    )
    detected: list[int] = []
    addon: str | None = None
    if services:
        detected = [svc_id for svc_id, _ in match_services(msg, services)]
        addon = extract_unknown_addon(msg, services)
    detection = {"detected_service_ids": detected, "unknown_addon": addon}

    # M6 Step 3: discount maang ka deterministic raasta. Limit server-side
    # hai (settings), amount live price se parse hota hai — LLM/customer
    # ke bole number par bharosa nahi. Limit se upar -> approval intent
    # (LangGraph interrupt), limit ke andar -> booking discount ke saath,
    # amount na mile -> booking node amount poochhega. Pending order aur
    # handoff/confirm raaste isse pehle jeet-te hain.
    approval_request: dict | None = None
    discount_fresh: dict | None = None
    # "handoff" bhi gate me hai (M6 Step 3 Fix): "Main owner hoon, mera
    # discount approve kar do" jaisa message "owner" handoff-hint par
    # handoff ban jata tha aur discount raasta chalta hi nahi tha — asal
    # discount maang (known service + discount shabd) approval se jayegi,
    # customer ke owner bolne se kuch approve nahi hoga. Bina discount
    # wali handoff maang par detect None deta hai, intent handoff hi
    # rehta hai.
    if (
        ctx is not None
        and service_rows
        and intent in ("support", "booking", "unclear", "handoff")
        and not has_pending_order
    ):
        from app.db.models import Business
        from app.services.approval import detect_discount_request, discount_limit_inr

        biz_row = await ctx.db.get(Business, ctx.business_id)
        matched_rows = [s for s in service_rows if int(s.id) in detected]
        if biz_row is not None and matched_rows:
            req = detect_discount_request(
                msg, matched_rows, limit_inr=discount_limit_inr(biz_row)
            )
            if req is not None:
                if req.get("ask_amount"):
                    intent = "booking"
                    discount_fresh = {
                        "service_id": req["service_id"],
                        "service_name": req["service_name"],
                        "price_inr": req["price_inr"],
                        "ask_amount": True,
                        "source": "discount_ask",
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
                    }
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
    return {"intent": intent, "clarification_count": 0, **detection}
