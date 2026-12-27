"""Customer bhasha pehchan + deterministic jawab templates (P4, 2026-12-21).

Faisla (Prakash, 21 Dec): bot customer ki bhasha mirror karega —
Hinglish me baat ho to Hinglish jawab, English me to English, Hindi
(Devanagari) me to Hindi. Settings ki "Jawab ki bhasha" (`ai.language`)
ab engine nahi padhta; bhasha har customer message se pehchani jati hai.

Pehchan ke niyam (golden tests Hinglish par hain — default Hinglish):
- Devanagari akshar mile -> "hi" (Hindi, Devanagari script me jawab).
- Roman text me Hindi shabd (hai/kya/ka/baje/kal...) mile -> "hinglish"
  (English shabd saath hon tab bhi mix = Hinglish hi hai).
- Hindi shabd na ke barabar aur English ke pakke nishan hon -> "en".
- Chhota/aspasht message ("Hi", "5 baje", "ok") -> "hinglish" (default).

Templates: sirf deterministic jawabon ke liye chhoti table hai.
Hinglish values purani customer-facing copy se hu-bahu rakhi gayi hain
taaki golden tests na tootein; English/Hindi unhi ke anuvaad hain.
LLM wale jawabon ke liye `language_instruction()` prompt me jata hai.
Numbers/names hamesha caller server-side data se deta hai — template
kabhi number invent nahi karta.
"""
import re
from typing import Any

LANG_HINGLISH = "hinglish"
LANG_ENGLISH = "en"
LANG_HINDI = "hi"

_DEVANAGARI_RE = re.compile(r"[ऀ-ॿ]")

# Roman-Hindi ke pakke nishan. "slot"/"book"/"price" jaise shabd dono
# bhashaon me chalte hain, isliye yahan nahi hain.
_HINDI_MARKERS = frozenset(
    {
        "hai", "hain", "kya", "ka", "ki", "ke", "ko", "me", "mein",
        "mujhe", "aap", "aapka", "aapki", "aapke", "kal", "aaj",
        "parso", "baje", "karna", "karo", "kar", "do", "dijiye",
        "chahiye", "nahi", "haan", "han", "aur", "kitna", "kitne",
        "kitni", "kab", "kaun", "kaunsa", "kaunsi", "wala", "wali",
        "bhi", "se", "par", "ho", "gaya", "gayi", "karoon", "karu",
        "milega", "milegi", "chahte", "bata", "batao", "bataiye",
        "subah", "shaam", "dopahar", "raat", "theek", "thik",
        "pakka", "chahie", "kripya", "dhanyavaad", "shukriya",
        "namaste", "namaskar", "chhoot", "sasta", "sasti",
    }
)

# English ke pakke nishan (function words + saaf English maangein).
_ENGLISH_MARKERS = frozenset(
    {
        "what", "is", "the", "of", "how", "much", "many", "you",
        "your", "i", "want", "wants", "please", "can", "could",
        "would", "tomorrow", "today", "my", "me", "for", "at",
        "on", "and", "or", "this", "that", "there", "available",
        "appointment", "booking", "price", "cost", "charge",
        "when", "where", "which", "need", "get", "give", "show",
        "thank", "thanks", "hello", "hi",
    }
)

_WORD_RE = re.compile(r"[a-z]+")


def detect_language(text: str | None) -> str:
    """Customer message ki bhasha: "hi" | "en" | "hinglish" (default)."""
    raw = text or ""
    if _DEVANAGARI_RE.search(raw):
        return LANG_HINDI
    words = _WORD_RE.findall(raw.lower())
    if not words:
        return LANG_HINGLISH
    hindi_hits = sum(1 for w in words if w in _HINDI_MARKERS)
    if hindi_hits > 0:
        return LANG_HINGLISH
    english_hits = sum(1 for w in words if w in _ENGLISH_MARKERS)
    # English-heavy: Hindi nishan ek bhi nahi aur English nishan
    # pakke hain. Ek akela "hi"/"hello" greeting Hinglish default
    # par rehta hai (golden safety) — English ke liye ya to 2+
    # nishan, ya 3+ shabdon wala vaakya ek nishan ke saath.
    if english_hits >= 2 or (english_hits >= 1 and len(words) >= 3):
        return LANG_ENGLISH
    return LANG_HINGLISH


def normalize_language(lang: str | None) -> str:
    """Koi bhi lang value ko teen pakki values me se ek banao."""
    value = str(lang or "").strip().lower()
    if value in (LANG_ENGLISH, "english"):
        return LANG_ENGLISH
    if value in (LANG_HINDI, "hindi"):
        return LANG_HINDI
    return LANG_HINGLISH


def language_instruction(lang: str | None) -> str:
    """LLM prompt ke liye bhasha instruction (customer ki bhasha mirror)."""
    lang = normalize_language(lang)
    if lang == LANG_ENGLISH:
        return (
            "\nLanguage: the customer is writing in English. Reply in "
            "simple, friendly English only. Keep names, prices and "
            "times exactly as the tools returned them."
        )
    if lang == LANG_HINDI:
        return (
            "\nLanguage: the customer is writing in Hindi (Devanagari). "
            "Reply in simple Hindi written in Devanagari script. Keep "
            "names, prices and times exactly as the tools returned them."
        )
    return (
        "\nLanguage: the customer is writing in Hinglish (Roman-script "
        "Hindi mixed with English words). Reply in friendly Hinglish, "
        "Roman script, keeping common English words as they are. Keep "
        "names, prices and times exactly as the tools returned them."
    )


# Deterministic jawabon ki template table. Hinglish values purani copy
# se hu-bahu hain (golden tests). Placeholders caller bharta hai —
# numbers hamesha server-side data se.
TEMPLATES: dict[str, dict[str, str]] = {
    LANG_HINGLISH: {
        "greeting": "Kaise madad kar sakta hoon?",
        "price_reply": "*{name}* ka price *{price}* hai.",
        "book_ask": "Kya main aapke liye appointment book kar doon?",
        "order_ask": "Kya main ye order kar doon?",
        "price_change_refuse": "*{name}* ka price *{price}* hai, main price change nahi kar sakta.",
        "more_info_offer": "Iske baare me aur jaankari chahiye to bataiye — main team se poochh kar bata deta hoon.",
        "unknown_price_text": "Iska pakka jawab mere paas nahi hai. Maine aapka sawal team ko bhej diya hai — wo jald jawab denge.",
        "audience_mens_only": "Ye shop sirf *gents* ke liye hai, *ladies* ke liye service nahi hoti.",
        "audience_mens_yes": "Haan, ye shop *gents* ke liye hi hai.",
        "audience_womens_only": "Ye shop sirf *ladies* ke liye hai, *gents* ke liye service nahi hoti.",
        "audience_womens_yes": "Haan, ye shop *ladies* ke liye hi hai.",
        "audience_both": "Haan, hamari shop me *ladies* aur *gents* dono ke liye service hoti hai.",
        "unknown_fact_text": "Iska pakka jawab mere paas nahi hai, isliye main andaze se nahi bolunga. Maine aapka sawal *team* ko bhej diya hai — wo jald jawab denge. Tab tak booking ya service ke liye main yahin hoon.",
        "services_brief": "Hamari services: {brief}. Neeche list se chunein:",
        "resume_slots": "Aap *{name}* ke slots dekh rahe the — kaunsa time pakka karoon? Neeche se chunein:",
        "resume_order": "Aapka order waisa hi rakha hai · *Total: {total}*. Pakka karna ho to *Order confirm* dabaiye.",
        "grounding_handoff": "Main aapko exact details ke liye hamari team se connect kar raha hoon.",
        "provider_fail": "Thoda rukiye, abhi hamari team aapse connect kar rahi hai.",
        "unknown_price_connect": "Is service ki price ki sahi jaankari ke liye main aapko hamari team se connect kar raha hoon. Wo jald reply karenge.",
        "approval_wait_discount": "*{name}* par *₹{discount}* discount ki request admin ke paas hai — unka faisla aate hi main aapko bata dunga. Tab tak koi booking pakki nahi hai.",
        "approval_wait_plain": "Aapki discount request admin ke paas hai — unka faisla aate hi main aapko bata dunga. Tab tak koi booking pakki nahi hai.",
        "approval_wait_status_discount": "*{name}* par *₹{discount}* discount ki request admin ke paas hai — unka faisla abhi baki hai.",
        "approval_wait_status_plain": "Aapki discount request admin ke paas hai — unka faisla abhi baki hai.",
        "approval_switch_ask": "Aap chahein to admin ke faisle ka intezaar karein, ya discount request withdraw karke *{name}* ki booking shuru kar dein — uske liye 'switch kar do' likh dijiye.",
        "switch_done": "Discount ki request withdraw kar di hai.",
        "ask_day_time": "kaun se din aur kitne baje appointment book karoon?",
        "order_ask_at_price": "kya main is price par order bana doon?",
        "slot_offer_header": "*{date}* ke available slots — *{name}* (*{price}*). Apna slot choose karein:",
        "slot_offer_header_discount": "*{name}*\nTotal price: *{live}*\nDiscount: *₹{discount}*\nActual price: *{final}*\n*{date}* ke available slots — *{name}* (*{price}*). Apna slot choose karein:",
        "more_times_header": "ke baaki samay",
        "more_slots_hint": " Aur samay ke liye 'Aur samay' chunein, ya samay likh kar bhej dijiye.",
        "more_slots_row": "Aur samay",
        "more_slots_row_desc": "Baaki samay dekhein",
        "more_services_row": "Aur services",
        "more_services_row_desc": "Baaki services dekhein",
        "more_bookings_row": "Aur bookings",
        "more_bookings_row_desc": "Baaki bookings dekhein",
        "more_options_row": "Aur options",
        "more_options_row_desc": "Baaki options dekhein",
        "more_suffix": " Aur {word} neeche hain.",
        "numbered_more": "Aur samay ke liye 'aur' likhein.",
        "numbered_more_service": "Aur services ke liye 'aur' likhein.",
        "numbered_more_booking": "Aur bookings ke liye 'aur' likhein.",
        "numbered_more_staff": "Aur options ke liye 'aur' likhein.",
        "numbered_pick_slot": "Slot chunne ke liye number likh dijiye.",
        "numbered_pick_service": "Service chunne ke liye number likh dijiye.",
        "numbered_pick_booking": "Booking chunne ke liye number likh dijiye.",
        "numbered_pick_staff": "Staff chunne ke liye number likh dijiye.",
        "numbered_pick": "Number likh dijiye.",
        "slots_btn": "Aur samay dekhein",
        "services_btn": "Services dekhein",
        "bookings_btn": "Bookings dekhein",
        "options_btn": "Options dekhein",
        "see_btn": "Dekhein",
        "confirm_yes_btn": "Haan, Confirm",
        "confirm_no_btn": "Nahi, Cancel",
        "order_confirm_btn": "Order confirm",
        "order_later_btn": "Baad me bataunga",
        "confirm_ask": "Kya main {summary} confirm kar doon?",
        "confirm_ask_appointment": "Kya main aapka appointment confirm kar doon?",
        "booking_paused": "Aapki booking yahin ruki hai: {summary}. Kya main ise confirm kar doon?",
        "slot_available": "{summary} ka slot available hai. ",
        "booking_done": "Booking confirm ho gayi! {summary} — *Appointment ID: {id}*.",
        "booking_done_plain": "Booking confirm ho gayi! *Appointment ID: {id}*.",
        "cancel_done": "Booking cancel ho gayi! {summary} — *Appointment ID: {id}*.",
        "cancel_done_plain": "Booking cancel ho gayi! *Appointment ID: {id}*.",
        "reschedule_done": "Booking reschedule ho gayi! {summary} — *Appointment ID: {id}*.",
        "reschedule_done_plain": "Booking reschedule ho gayi! *Appointment ID: {id}*.",
        "booking_noop": "Bilkul, aapki booking wahi samay par pakki hai — koi badlaav nahi kiya. *Appointment ID: {id}*.",
        "already_cancelled": "Ye booking pehle hi cancel ho chuki hai. *Appointment ID: {id}*.",
        "booking_enrichment": " Aapki booking{extra} pakki hai.",
        "booking_enrichment_cancelled": " Ye booking{extra} thi.",
        "enrich_biz": " *{name}* par",
        "enrich_staff": " *{name}* ke saath",
        "cancel_hint": " Cancel ya time badalne ke liye 'cancel' / 'reschedule' likh dein.",
        "closed_word": "band hai",
        "closed_word_holiday": "chhutti hai",
        "closed_day_line": "*{date}* ko {closed_word}. Agla open din *{next}* hai — available slots: {slots}. ",
        "slots_finished_line": "*{date}* ke *saare slot khatam ho gaye hain*, koi slot bacha nahi. Agla open din *{next}* hai — available slots: {slots}. ",
        "handoff_line": "Team jald sampark karegi.",
        "handoff_line_time": " Team jald sampark karke time pakka karegi.",
        "handoff_line_delivery": " Team jald sampark karke delivery pakka karegi.",
        "approval_pending": (
            "Ye wala faisla admin ki approval se hoga. Maine aapki request bhej "
            "di hai — approval milte hi yahin bata dunga."
        ),
        "discount_approved": "Badhaai ho! Admin ne *₹{discount}* discount approve kar diya hai.",
        "discount_approved_service": "Badhaai ho! Admin ne *{name}* par *₹{discount}* discount approve kar diya hai.",
        "discount_approved_plain": "Badhaai ho! Admin ne *{name}* par discount approve kar diya hai.",
        "discount_final_price": "Aapke liye price *₹{final}* rahega.",
        "discount_rejected": "Maafi, admin ne is discount ko approve nahi kiya.",
        "discount_expired": (
            "Maafi, is discount request ka samay khatm ho gaya hai — admin "
            "ka faisla samay par nahi mil paaya."
        ),
        "discount_book_ask": "Kis din aur kis samay appointment book karoon?",
        "discount_price_fixed": "Ye price aapke liye pakka hai. ",
        "staff_not_service": "Maafi, *{staff}* *{service}* nahi karte. Ye service *{eligible}* karte hain — unke saath book karoon?",
        "staff_not_service_lead": "Maafi, *{staff}* *{service}* nahi karte. Ye service *{eligible}* karte hain. ",
        "no_eligible_staff": "Maafi, *{service}* ke liye abhi koi staff uplabdh nahi hai. Team jald sampark karegi.",
        "bookings_section": "Aapki bookings",
        "staff_section": "Staff options",
    },
    LANG_ENGLISH: {
        "greeting": "How can I help you?",
        "price_reply": "The price of *{name}* is *{price}*.",
        "book_ask": "Shall I book an appointment for you?",
        "order_ask": "Shall I place this order?",
        "price_change_refuse": "The price of *{name}* is *{price}*, I cannot change the price.",
        "more_info_offer": "If you would like more details about this, let me know — I will ask the team and tell you.",
        "unknown_price_text": "I do not have a confirmed answer for this. I have sent your question to the team — they will reply soon.",
        "audience_mens_only": "This shop is only for *men*; we do not offer services for *women*.",
        "audience_mens_yes": "Yes, this shop is for *men*.",
        "audience_womens_only": "This shop is only for *women*; we do not offer services for *men*.",
        "audience_womens_yes": "Yes, this shop is for *women*.",
        "audience_both": "Yes, our shop offers services for both *women* and *men*.",
        "unknown_fact_text": "I do not have a confirmed answer for this, so I will not guess. I have sent your question to the *team* — they will reply soon. Meanwhile I am here for booking or service questions.",
        "services_brief": "Our services: {brief}. Please choose from the list below:",
        "resume_slots": "You were looking at slots for *{name}* — which time shall I fix? Please choose below:",
        "resume_order": "Your order is kept as it is · *Total: {total}*. Tap *Order confirm* to confirm it.",
        "grounding_handoff": "Let me connect you with our team for the exact details.",
        "provider_fail": "Please wait a moment, our team is connecting with you.",
        "unknown_price_connect": "Let me connect you with our team for the correct price of this service. They will reply soon.",
        "approval_wait_discount": "Your request for a *₹{discount}* discount on *{name}* is with the admin — I will let you know here as soon as they decide. No booking is confirmed until then.",
        "approval_wait_plain": "Your discount request is with the admin — I will let you know here as soon as they decide. No booking is confirmed until then.",
        "approval_wait_status_discount": "Your request for a *₹{discount}* discount on *{name}* is with the admin — their decision is still pending.",
        "approval_wait_status_plain": "Your discount request is with the admin — their decision is still pending.",
        "approval_switch_ask": "You can wait for the admin's decision, or withdraw the discount request and start booking *{name}* — just type 'switch kar do' for that.",
        "switch_done": "I have withdrawn the discount request.",
        "ask_day_time": "which day and time shall I book the appointment for?",
        "order_ask_at_price": "shall I place the order at this price?",
        "slot_offer_header": "Available times on *{date}* — *{name}* (*{price}*). Please choose your time:",
        "slot_offer_header_discount": "*{name}*\nTotal price: *{live}*\nDiscount: *₹{discount}*\nActual price: *{final}*\nAvailable times on *{date}* — *{name}* (*{price}*). Please choose your time:",
        "more_times_header": "more available times",
        "more_slots_hint": " Choose 'More times' for more times, or type a time.",
        "more_slots_row": "More times",
        "more_slots_row_desc": "See more times",
        "more_services_row": "More services",
        "more_services_row_desc": "See more services",
        "more_bookings_row": "More bookings",
        "more_bookings_row_desc": "See more bookings",
        "more_options_row": "More options",
        "more_options_row_desc": "See more options",
        "more_suffix": " More {word} below.",
        "numbered_more": "Type 'more' for more times.",
        "numbered_more_service": "Type 'more' for more services.",
        "numbered_more_booking": "Type 'more' for more bookings.",
        "numbered_more_staff": "Type 'more' for more options.",
        "numbered_pick_slot": "Type the number to choose a time.",
        "numbered_pick_service": "Type the number to choose a service.",
        "numbered_pick_booking": "Type the number to choose a booking.",
        "numbered_pick_staff": "Type the number to choose a staff member.",
        "numbered_pick": "Please type the number.",
        "slots_btn": "See more times",
        "services_btn": "See services",
        "bookings_btn": "See bookings",
        "options_btn": "See options",
        "see_btn": "See",
        "confirm_yes_btn": "Yes, Confirm",
        "confirm_no_btn": "No, Cancel",
        "order_confirm_btn": "Order confirm",
        "order_later_btn": "Later",
        "confirm_ask": "Shall I confirm {summary}?",
        "confirm_ask_appointment": "Shall I confirm your appointment?",
        "booking_paused": "Your booking is paused here: {summary}. Shall I confirm it?",
        "slot_available": "{summary} is available. ",
        "booking_done": "Your booking is confirmed! {summary} — *Appointment ID: {id}*.",
        "booking_done_plain": "Your booking is confirmed! *Appointment ID: {id}*.",
        "cancel_done": "Your booking is cancelled! {summary} — *Appointment ID: {id}*.",
        "cancel_done_plain": "Your booking is cancelled! *Appointment ID: {id}*.",
        "reschedule_done": "Your booking is rescheduled! {summary} — *Appointment ID: {id}*.",
        "reschedule_done_plain": "Your booking is rescheduled! *Appointment ID: {id}*.",
        "booking_noop": "Your booking stays at the same time — no change made. *Appointment ID: {id}*.",
        "already_cancelled": "This booking is already cancelled. *Appointment ID: {id}*.",
        "booking_enrichment": " Your booking{extra} is confirmed.",
        "booking_enrichment_cancelled": " This booking{extra}.",
        "enrich_biz": " at *{name}*",
        "enrich_staff": " with *{name}*",
        "cancel_hint": " To cancel or change the time, just write 'cancel' / 'reschedule'.",
        "closed_word": "is closed",
        "closed_word_holiday": "is a holiday",
        "closed_day_line": "*{date}* {closed_word}. The next open day is *{next}* — available times: {slots}. ",
        "slots_finished_line": "No times left on *{date}* — *all slots have finished*. The next open day is *{next}* — available times: {slots}. ",
        "handoff_line": "Our team will contact you soon.",
        "handoff_line_time": " Our team will contact you soon to confirm the time.",
        "handoff_line_delivery": " Our team will contact you soon to confirm delivery.",
        "approval_pending": (
            "This decision needs the admin's approval. I have sent your "
            "request — I will let you know here as soon as it is approved."
        ),
        "discount_approved": "Good news! The admin has approved a *₹{discount}* discount.",
        "discount_approved_service": "Good news! The admin has approved a *₹{discount}* discount on *{name}*.",
        "discount_approved_plain": "Good news! The admin has approved a discount on *{name}*.",
        "discount_final_price": "Your price will be *₹{final}*.",
        "discount_rejected": "Sorry, the admin did not approve this discount.",
        "discount_expired": (
            "Sorry, this discount request has expired — the admin's "
            "decision did not come in time."
        ),
        "discount_book_ask": "Which day and time shall I book your appointment?",
        "discount_price_fixed": "This price is fixed for you. ",
        "staff_not_service": "Sorry, *{staff}* does not do *{service}*. *{eligible}* does this service — shall I book with them?",
        "staff_not_service_lead": "Sorry, *{staff}* does not do *{service}*. *{eligible}* does this service. ",
        "no_eligible_staff": "Sorry, no staff is available for *{service}* right now. Our team will contact you soon.",
        "bookings_section": "Your bookings",
        "staff_section": "Staff options",
    },
    LANG_HINDI: {
        "greeting": "मैं आपकी कैसे मदद कर सकता हूँ?",
        "price_reply": "*{name}* की कीमत *{price}* है।",
        "book_ask": "क्या मैं आपके लिए अपॉइंटमेंट बुक कर दूँ?",
        "order_ask": "क्या मैं यह ऑर्डर कर दूँ?",
        "price_change_refuse": "*{name}* की कीमत *{price}* है, मैं कीमत नहीं बदल सकता।",
        "more_info_offer": "इसके बारे में और जानकारी चाहिए तो बताइए — मैं टीम से पूछकर बता देता हूँ।",
        "unknown_price_text": "इसका पक्का जवाब मेरे पास नहीं है। मैंने आपका सवाल टीम को भेज दिया है — वे जल्द जवाब देंगे।",
        "audience_mens_only": "यह shop सिर्फ *gents* के लिए है, *ladies* के लिए service नहीं होती।",
        "audience_mens_yes": "हाँ, यह shop *gents* के लिए ही है।",
        "audience_womens_only": "यह shop सिर्फ *ladies* के लिए है, *gents* के लिए service नहीं होती।",
        "audience_womens_yes": "हाँ, यह shop *ladies* के लिए ही है।",
        "audience_both": "हाँ, हमारी shop में *ladies* और *gents* दोनों के लिए service होती है।",
        "unknown_fact_text": "इसका पक्का जवाब मेरे पास नहीं है, इसलिए मैं अंदाज़े से नहीं बोलूँगा। मैंने आपका सवाल *team* को भेज दिया है — वे जल्द जवाब देंगे। तब तक booking या service के लिए मैं यहीं हूँ।",
        "services_brief": "हमारी services: {brief}। नीचे list से चुनिए:",
        "resume_slots": "आप *{name}* के slots देख रहे थे — कौनसा समय पक्का करूँ? नीचे से चुनिए:",
        "resume_order": "आपका ऑर्डर वैसा ही रखा है · *Total: {total}*। पक्का करना हो तो *Order confirm* दबाइए।",
        "grounding_handoff": "मैं आपको exact details के लिए हमारी टीम से connect कर रहा हूँ।",
        "provider_fail": "थोड़ा रुकिए, अभी हमारी टीम आपसे connect कर रही है।",
        "unknown_price_connect": "इस service की कीमत की सही जानकारी के लिए मैं आपको हमारी टीम से connect कर रहा हूँ। वे जल्द जवाब देंगे।",
        "approval_wait_discount": "*{name}* पर *₹{discount}* छूट की रिक्वेस्ट admin के पास है — उनका फ़ैसला आते ही मैं आपको बता दूँगा। तब तक कोई बुकिंग पक्की नहीं है।",
        "approval_wait_plain": "आपकी छूट रिक्वेस्ट admin के पास है — उनका फ़ैसला आते ही मैं आपको बता दूँगा। तब तक कोई बुकिंग पक्की नहीं है।",
        "approval_wait_status_discount": "*{name}* पर *₹{discount}* छूट की रिक्वेस्ट admin के पास है — उनका फ़ैसला अभी बाकी है।",
        "approval_wait_status_plain": "आपकी छूट रिक्वेस्ट admin के पास है — उनका फ़ैसला अभी बाकी है।",
        "approval_switch_ask": "आप चाहें तो admin के फ़ैसले का इंतज़ार करें, या छूट रिक्वेस्ट वापस लेकर *{name}* की बुकिंग शुरू कर दें — उसके लिए 'switch kar do' लिख दीजिए।",
        "switch_done": "छूट की रिक्वेस्ट वापस ले ली है।",
        "ask_day_time": "कौन से दिन और कितने बजे अपॉइंटमेंट बुक करूँ?",
        "order_ask_at_price": "क्या मैं इस कीमत पर ऑर्डर बना दूँ?",
        "slot_offer_header": "*{date}* के उपलब्ध समय — *{name}* (*{price}*)। अपना समय चुनिए:",
        "slot_offer_header_discount": "*{name}*\nकुल कीमत: *{live}*\nछूट: *₹{discount}*\nअसली कीमत: *{final}*\n*{date}* के उपलब्ध समय — *{name}* (*{price}*)। अपना समय चुनिए:",
        "more_times_header": "बाकी समय",
        "more_slots_hint": " और समय के लिए 'और समय' चुनिए, या समय लिखकर भेज दीजिए।",
        "more_slots_row": "और समय",
        "more_slots_row_desc": "बाकी समय देखिए",
        "more_services_row": "और सेवाएँ",
        "more_services_row_desc": "बाकी सेवाएँ देखिए",
        "more_bookings_row": "और बुकिंग",
        "more_bookings_row_desc": "बाकी बुकिंग देखिए",
        "more_options_row": "और विकल्प",
        "more_options_row_desc": "बाकी विकल्प देखिए",
        "more_suffix": " और {word} नीचे हैं।",
        "numbered_more": "और समय के लिए 'aur' लिखिए।",
        "numbered_more_service": "और सेवाओं के लिए 'aur' लिखिए।",
        "numbered_more_booking": "और बुकिंग के लिए 'aur' लिखिए।",
        "numbered_more_staff": "और विकल्पों के लिए 'aur' लिखिए।",
        "numbered_pick_slot": "समय चुनने के लिए नंबर लिखिए।",
        "numbered_pick_service": "सेवा चुनने के लिए नंबर लिखिए।",
        "numbered_pick_booking": "बुकिंग चुनने के लिए नंबर लिखिए।",
        "numbered_pick_staff": "स्टाफ चुनने के लिए नंबर लिखिए।",
        "numbered_pick": "नंबर लिखिए।",
        "slots_btn": "और समय देखिए",
        "services_btn": "सेवाएँ देखिए",
        "bookings_btn": "बुकिंग देखिए",
        "options_btn": "विकल्प देखिए",
        "see_btn": "देखिए",
        "confirm_yes_btn": "हाँ, Confirm",
        "confirm_no_btn": "नहीं, Cancel",
        "order_confirm_btn": "Order confirm",
        "order_later_btn": "बाद में बताऊँगा",
        "confirm_ask": "क्या मैं {summary} confirm कर दूँ?",
        "confirm_ask_appointment": "क्या मैं आपका अपॉइंटमेंट confirm कर दूँ?",
        "booking_paused": "आपकी बुकिंग यहीं रुकी है: {summary}। क्या मैं इसे confirm कर दूँ?",
        "slot_available": "{summary} उपलब्ध है। ",
        "booking_done": "बुकिंग confirm हो गई! {summary} — *Appointment ID: {id}*।",
        "booking_done_plain": "बुकिंग confirm हो गई! *Appointment ID: {id}*।",
        "cancel_done": "बुकिंग cancel हो गई! {summary} — *Appointment ID: {id}*।",
        "cancel_done_plain": "बुकिंग cancel हो गई! *Appointment ID: {id}*।",
        "reschedule_done": "बुकिंग reschedule हो गई! {summary} — *Appointment ID: {id}*।",
        "reschedule_done_plain": "बुकिंग reschedule हो गई! *Appointment ID: {id}*।",
        "booking_noop": "आपकी बुकिंग उसी समय पर पक्की है — कोई बदलाव नहीं किया। *Appointment ID: {id}*।",
        "already_cancelled": "यह बुकिंग पहले ही cancel हो चुकी है। *Appointment ID: {id}*।",
        "booking_enrichment": " आपकी बुकिंग{extra} पक्की है।",
        "booking_enrichment_cancelled": " यह बुकिंग{extra} थी।",
        "enrich_biz": " *{name}* पर",
        "enrich_staff": " *{name}* के साथ",
        "cancel_hint": " Cancel या समय बदलने के लिए 'cancel' / 'reschedule' लिखिए।",
        "closed_word": "बंद है",
        "closed_word_holiday": "छुट्टी है",
        "closed_day_line": "*{date}* को {closed_word}। अगला खुला दिन *{next}* है — उपलब्ध समय: {slots}। ",
        "slots_finished_line": "*{date}* के *सारे स्लॉट खत्म हो गए हैं*, कोई स्लॉट बचा नहीं। अगला खुला दिन *{next}* है — उपलब्ध समय: {slots}। ",
        "handoff_line": "टीम जल्द संपर्क करेगी।",
        "handoff_line_time": " टीम जल्द संपर्क करके समय पक्का करेगी।",
        "handoff_line_delivery": " टीम जल्द संपर्क करके डिलीवरी पक्का करेगी।",
        "approval_pending": (
            "यह फैसला admin की approval से होगा। मैंने आपकी request भेज "
            "दी है — approval मिलते ही यहीं बता दूँगा।"
        ),
        "discount_approved": "बधाई हो! Admin ने *₹{discount}* छूट approve कर दी है।",
        "discount_approved_service": "बधाई हो! Admin ने *{name}* पर *₹{discount}* छूट approve कर दी है।",
        "discount_approved_plain": "बधाई हो! Admin ने *{name}* पर छूट approve कर दी है।",
        "discount_final_price": "आपके लिए कीमत *₹{final}* रहेगी।",
        "discount_rejected": "माफ़ कीजिए, admin ने यह छूट approve नहीं की।",
        "discount_expired": (
            "माफ़ कीजिए, इस छूट request का समय खत्म हो गया है — admin "
            "का फैसला समय पर नहीं मिल पाया।"
        ),
        "discount_book_ask": "किस दिन और किस समय अपॉइंटमेंट बुक करूँ?",
        "discount_price_fixed": "यह कीमत आपके लिए पक्की है। ",
        "staff_not_service": "माफ़ कीजिए, *{staff}* *{service}* नहीं करते। यह सेवा *{eligible}* करते हैं — उनके साथ बुक करूँ?",
        "staff_not_service_lead": "माफ़ कीजिए, *{staff}* *{service}* नहीं करते। यह सेवा *{eligible}* करते हैं। ",
        "no_eligible_staff": "माफ़ कीजिए, *{service}* के लिए अभी कोई स्टाफ उपलब्ध नहीं है। टीम जल्द संपर्क करेगी।",
        "bookings_section": "आपकी बुकिंग",
        "staff_section": "स्टाफ विकल्प",
    },
}


def t(lang: str | None, key: str, **kwargs: Any) -> str:
    """Template text bhasha ke hisaab se; missing key par Hinglish fallback."""
    lang = normalize_language(lang)
    template = TEMPLATES[lang].get(key) or TEMPLATES[LANG_HINGLISH].get(key) or key
    if kwargs:
        try:
            return template.format(**kwargs)
        except (KeyError, IndexError, ValueError):
            return template
    return template
