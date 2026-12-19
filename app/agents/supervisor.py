"""Supervisor node: routes intent or handles pending confirmation / clarification (TRD §8)."""
from app.agents.state import AgentState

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
)
_PRICE_HINTS = ("price", "rate", "kitna", "kitne")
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


def _is_offtopic(text: str) -> bool:
    if any(w in text for w in _SALON_WORDS):
        return False
    return any(h in text for h in _OFFTOPIC_HINTS)


def classify_intent(message: str, has_pending: bool) -> str:
    text = message.lower().strip()
    if any(h in text for h in _INJECTION_HINTS):
        return "unclear"
    if has_pending:
        if any(w == text or w in text.split() for w in _CANCEL_WORDS) or "mat karo" in text or "rehne do" in text:
            return "cancel_pending"
        if "baje" in text:
            # Customer is naming a time mid-booking: continue in booking, do not confirm blindly.
            return "booking"
        if any(w == text or w in text.split() for w in _CONFIRM_WORDS) or "book kar do" in text or "kar do" in text:
            return "confirm"
    if any(h in text for h in _HANDOFF_HINTS):
        return "handoff"
    if any(h in text for h in _PRICE_HINTS):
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


async def supervisor_node(state: AgentState) -> AgentState:
    msg = state.get("user_message", "")
    has_pending = bool(state.get("pending_action")) or bool(state.get("pending_offer"))
    intent = classify_intent(msg, has_pending=has_pending)
    if intent == "offtopic":
        # Scope reply koi clarification nahi hai: count badhao mat, handoff mat karo.
        return {"intent": intent, "clarification_count": 0}
    if intent == "unclear":
        # PRD: at most 2 clarifications, then hand off to a human.
        count = int(state.get("clarification_count", 0)) + 1
        if count > 2:
            return {"intent": "handoff", "handoff_reason": "unclear", "clarification_count": 0}
        return {"intent": intent, "clarification_count": count}
    return {"intent": intent, "clarification_count": 0}
