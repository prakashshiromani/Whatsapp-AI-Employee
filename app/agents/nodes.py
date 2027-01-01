"""Booking and Support agent nodes with max 4 tool loops and confirm_node (TRD §8)."""
import asyncio
import hashlib
import json
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.agents.state import MAX_TOOL_LOOPS, AgentState
from app.channels.whatsapp import build_slot_row_id, parse_service_row_id, parse_slot_row_id
from app.db.models import Appointment, Business, Customer, Handoff, Lead, Order, OrderItem, Service, Staff
from app.services.approval import (
    claimed_price_amount,
    is_discount_withdrawal,
    is_price_question_claim,
)
from app.services.audience_core import (
    audience_from_settings,
    audience_reply_key,
    detect_audience_question,
    is_availability_question,
)
from app.providers.llm import AllProvidersFailedError, LLMProvider
from app.services.booking import (
    BookingError,
    SlotTakenError,
    _booking_settings,
    _check_customer_overlap,
    _day_bounds,
    _validate_slot_time,
    booking_horizon_days,
    staff_eligible_for_service,
    staff_service_mapped_ids,
)
from app.services.lang import detect_language, language_instruction, normalize_language, t as _lt
from app.agents.supervisor import (
    _existing_booking_query,
    _explicit_appointment_change,
    _has_cancel,
    _has_confirm,
    _is_fragment,
    _is_greeting_only,
    _stale_confirm_appointment_id,
    _time_change_query,
)
from app.services.audit2_core import (
    corrected_invalid_time_text,
    format_opening_hours,
    has_positive_action,
    horizon_reply,
    invalid_date_phrase,
    is_address_question,
    is_booking_request_text,
    is_implicit_reschedule_request,
    is_price_question,
    is_timing_question,
    negated_actions,
    unknown_salon_service,
)
from app.services.slots import (
    format_human_datetime,
    invalid_time_phrase,
    normalize_digits,
    overlaps,
    parse_day_window,
    parse_hinglish_datetime,
    parse_time_phrase,
)
from app.security.grounding import extract_price_amounts
from app.tools.registry import (
    BOOKING_BUSINESS_TYPES,
    ToolContext,
    allowed_tools_for_business,
    execute_tool,
)

_PROMPT_PATH = Path(__file__).resolve().parents[2] / "prompts" / "system_v1.txt"
_WRITE_TOOLS = frozenset({"book_appointment", "cancel_appointment", "reschedule_appointment"})
IST = ZoneInfo("Asia/Kolkata")


def _q47b_explicit_id(text: str) -> int | None:
    """Message me bola gaya Appointment ID number (ho to)."""
    t = " ".join((text or "").lower().split())
    m = re.search(r"appointment\s*id\s*:?\s*(\d+)", t)
    if m is None:
        m = re.search(r"\bid\s*:?\s*(\d+)\b", t)
    return int(m.group(1)) if m is not None else None


def _q47b_bypass_decision(text: str, pending_action: dict | None) -> str:
    """Q47b (matrix F1): confirm card pending hote hue explicit
    appointment cancel/reschedule aaye to kya ho?

    - "none": purana raasta (Haan/Nahi/bare cancel/discount
      cancel/order cancel sab waise hi).
    - "keep_card": pending card khud usi Appointment ID ka
      cancel confirm hai aur customer wahi cancel dohra raha
      hai — wahi card dobara dikhao, doosra card/execute nahi.
    - "discard_and_handle": purana card (booking/discount/
      doosri ID ka cancel) phenko aur deterministic cancel/
      reschedule handler chalao.
    """
    if not pending_action:
        return "none"
    # Audit-2: implicit reschedule ("meri booking 1 baje kar do")
    # bhi purana card phenk kar reschedule handler par jayega.
    if not _explicit_appointment_change(text or "") and not (
        is_implicit_reschedule_request(text or "")
    ):
        return "none"
    t = " ".join((text or "").lower().split())
    has_cancel = any(w in t for w in ("cancel", "radd", "रद्द", "कैंसल"))
    has_resched = any(
        w in t
        for w in (
            "reschedule", "shift", "badal", "badlo", "change kar",
            "aage kar", "peeche kar", "time badal",
        )
    ) or is_implicit_reschedule_request(t)
    if (
        str(pending_action.get("tool_name") or "") == "cancel_appointment"
        and has_cancel
        and not has_resched
    ):
        pending_id = (pending_action.get("arguments") or {}).get("appointment_id")
        explicit_id = _q47b_explicit_id(text)
        if explicit_id is None or (
            pending_id is not None and int(pending_id) == explicit_id
        ):
            return "keep_card"
    return "discard_and_handle"


# G8: booking horizon — isse aage ki date par polite limit + sabse
# najdeek bookable date ka offer (absurd future booking kabhi nahi).
BOOKING_HORIZON_DAYS = 30


def _booking_idem_key(
    conversation_id: int,
    service_id: int,
    staff_id: int,
    starts_at_iso: str,
    prefix: str = "chat",
) -> str:
    """Booking idempotency key = booking ki pehchan (service+staff+slot).

    Purana key sirf conversation+timestamp+step tha: ek hi conversation
    me dusri booking (alag slot) par bhi wahi key ban jata tha jab
    timestamp/step repeat hue, aur book_appointment purani booking ka
    ID lauta deta tha — nayi row banti hi nahi thi (golden run 1, F1).
    Ab key slot se bandha hai: wahi slot dobara = wahi key (retry par
    purani booking, duplicate row nahi); alag slot = alag key (nayi
    booking pakki).
    """
    try:
        _dt = datetime.fromisoformat(str(starts_at_iso))
        if _dt.tzinfo is None:
            _dt = _dt.replace(tzinfo=IST)
        compact = _dt.astimezone(IST).strftime("%Y%m%d%H%M")
    except ValueError:
        compact = "".join(ch for ch in str(starts_at_iso) if ch.isalnum())[:16]
    return f"{prefix}-{conversation_id}-{int(service_id)}-{int(staff_id)}-{compact}"


def _iso_to_ist_dt(iso: Any) -> datetime | None:
    """Slot iso ko IST-aware datetime me badlo (Fix8 g19).

    Registry slots UTC-aware iso dete hain, kuch raaste IST iso
    banate hain, aur kabhi naive IST wall-time bhi aa sakta hai.
    Naive ko IST hi maano (product ke saare samay IST hain —
    _booking_idem_key wala hi niyam); aware ko IST me badlo.
    Instant compare isse format-independent ho jata hai, aur
    naive-vs-aware comparison crash kabhi nahi hota.
    """
    try:
        dt = datetime.fromisoformat(str(iso))
    except (TypeError, ValueError):
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=IST)
    return dt.astimezone(IST)


def _safe_int_id(value: Any) -> int | None:
    """Staff/service id ko surakshit int me badlo; None/galat -> None.

    Fix-g19: staff-choice flow me int(None) crash hua — check_slots
    ke kuch raaston (horizon/past early-return, tool error dict) par
    staff_id None/missing aata hai, aur builders seedha
    int(offer.get("staff_id")) kar dete the. Ab har id conversion
    yahin se guzarta hai: sahi positive id mile to int, warna None —
    caller option drop karega ya asal staff row se id lega, crash
    kabhi nahi.
    """
    if value is None or isinstance(value, bool):
        return None
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def _lang(state: AgentState) -> str:
    """Is turn ke customer message ki bhasha (P4)."""
    return detect_language(state.get("user_message", ""))


def _offer_lang(offer: dict[str, Any], lang: str | None = None) -> str:
    """Offer ki bhasha: caller di hui, warna offer me rakhi, warna Hinglish."""
    return normalize_language(lang or (offer or {}).get("lang"))


def _slot_staff_map(
    offer: dict[str, Any], *, prefer_staff_id: int | None = None
) -> dict[str, int]:
    """Slot iso -> us slot ke asal staff ka id (P7 FixFull).

    check_slots ke slot_options (har start par staff_ids) aur
    slots_by_staff (har staff ke slots) dono se banta hai. Ek hi
    samay par kai staff free hon to prefer_staff_id (customer ka
    manga hua / offer staff) jeetega, warna pehla staff. Map khaali
    ho to caller purane ek-staff behavior par rehta hai.
    """
    def _key(value: Any) -> str | None:
        # Key hamesha IST isoformat: slot_options ka starts_at
        # datetime object ya UTC iso bhi ho sakta hai — str() wali
        # key offer ke IST iso se miss ho jati thi aur owner
        # chup-chaap fallback par gir jata tha.
        dt = _iso_to_ist_dt(value)
        return dt.isoformat() if dt is not None else None

    out: dict[str, int] = {}
    for opt in list((offer or {}).get("slot_options") or []):
        if not isinstance(opt, dict):
            continue
        key = _key(opt.get("starts_at"))
        ids = [
            sid
            for sid in (_safe_int_id(v) for v in list(opt.get("staff_ids") or []))
            if sid is not None
        ]
        if key is None or not ids:
            continue
        chosen = prefer_staff_id if prefer_staff_id in ids else ids[0]
        out[key] = int(chosen)
    # MT-01: band din ke next-open slots ka staff map registry
    # se aata hai (slot_options us din ke hote hain, agle din ke
    # nahi) — bina iske shaam ka slot galat staff ko ja sakta tha.
    for iso, sid_raw in dict(
        (offer or {}).get("next_open_slot_staff") or {}
    ).items():
        key = _key(iso)
        sid = _safe_int_id(sid_raw)
        if key is not None and sid is not None:
            out.setdefault(key, int(sid))
    for pic in list((offer or {}).get("slots_by_staff") or []):
        if not isinstance(pic, dict):
            continue
        sid = _safe_int_id(pic.get("staff_id"))
        if sid is None:
            continue
        for iso in list(pic.get("slots") or []):
            key = _key(iso)
            if key is not None:
                out.setdefault(key, int(sid))
    return out


def _slot_owner(
    slot_staff: dict[str, int], iso: str, fallback_staff_id: int
) -> int:
    """Chune gaye slot ka staff: map se, warna offer staff (purana)."""
    owner = slot_staff.get(str(iso))
    if owner is None:
        dt = _iso_to_ist_dt(iso)
        if dt is not None:
            owner = slot_staff.get(dt.isoformat())
    return int(owner) if owner is not None else int(fallback_staff_id)


async def _resolve_offer_staff_id(ctx: ToolContext, offer: dict[str, Any]) -> int | None:
    """Offer ke liye asal staff row ka id pakka karo (Fix-g19).

    Pehle offer ka apna staff_id; na mile to check_slots ke real
    staff rows wale hisse (requested_staff_id, slots_by_staff,
    available_staff — sab DB Staff rows se bane hain); aakhir me DB
    se pehla active staff. Koi asal row hi na mile to None — caller
    offer nahi banayega (text fallback), int(None) kabhi nahi.
    """
    # FixLast (2026-12-20): har candidate id DB se business-scope
    # verify hoga — offer dict purana/forged ho to dusre business
    # ka staff_id kabhi offer me nahi jayega (multi-tenant guard;
    # book_appointment bhi aakhir me yahi check karta hai).
    _own_staff_ids = {
        int(_sid)
        for _sid in (
            await ctx.db.execute(
                select(Staff.id)
                .where(Staff.business_id == ctx.business_id, Staff.active.is_(True))
                .order_by(Staff.id)
            )
        ).scalars().all()
        if _safe_int_id(_sid) is not None
    }
    if not _own_staff_ids:
        return None
    # P7: offer ki service pata ho to sirf wahi staff chalega jo
    # wo service karta hai (mapping na ho to purana behavior).
    _svc_for_staff = _safe_int_id(offer.get("service_id"))
    if _svc_for_staff is not None:
        _mapped = await staff_service_mapped_ids(
            ctx.db, business_id=ctx.business_id, service_id=_svc_for_staff
        )
        if _mapped is not None:
            _own_staff_ids = {sid for sid in _own_staff_ids if sid in _mapped}
            if not _own_staff_ids:
                return None
    sid = _safe_int_id(offer.get("staff_id"))
    if sid is not None and sid in _own_staff_ids:
        return sid
    sid = _safe_int_id(offer.get("requested_staff_id"))
    if sid is not None and sid in _own_staff_ids:
        return sid
    for key in ("slots_by_staff", "available_staff"):
        for row in list(offer.get(key) or []):
            if isinstance(row, dict):
                sid = _safe_int_id(row.get("staff_id"))
                if sid is not None and sid in _own_staff_ids:
                    return sid
    return min(_own_staff_ids)


def _order_idem_key(
    conversation_id: int,
    items: list[dict[str, Any]],
    summary_version: int,
    discount_inr: int | None,
) -> str:
    """Order idempotency key = order summary ki pehchan (A2).

    Key conversation + items (service+live price) hash + summary
    version + discount se bandha hai: wahi summary dobara confirm
    ho (double-tap/typed repeat/worker guard bypass) to wahi key
    banta hai aur DB unique constraint dusra Order rokta hai. Items
    ya discount badle to summary_version badhta hai — naya key, naya
    asal order. Random UUID wala purana key har confirm par naya
    Order bana deta tha.
    """
    canonical = json.dumps(
        {
            "items": sorted(
                [int(it.get("service_id") or 0), str(it.get("price_inr"))] for it in items
            ),
            "v": int(summary_version or 1),
            "d": int(discount_inr or 0),
        },
        sort_keys=True,
    )
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
    return f"order-{int(conversation_id)}-{digest}"


def _order_discount_sources(
    items: list[dict[str, Any]], live_total: int, discount: int, final_total: int
) -> list[str]:
    """Order discount card ke grounding sources (sab server numbers)."""
    sources = [f"{it.get('name')} {it.get('price_inr')}" for it in items]
    sources.append(f"Total {live_total}")
    sources.append(f"discount {discount}")
    sources.append(f"Total {final_total}")
    return sources


async def _attach_delivery_context(
    ctx: ToolContext, pending_order: dict[str, Any]
) -> dict[str, Any]:
    """Delivery-type order par Customer ka saved last_location jodo (A2).

    Worker location message par preferences.last_location rakhta hai
    ({text, at}). Delivery order ke pending_order me delivery_context
    bankar jata hai taaki address maangte samay saved location ka
    sach dikhe aur Lead me bhi jaye. Address apne aap nahi banta —
    location pin postal address nahi hai, customer poora address
    bhejega tabhi delivery_address set hoga (G15 niyam waisa hi).
    """
    if not (
        pending_order.get("delivery_requested")
        or ctx.business_type not in BOOKING_BUSINESS_TYPES
    ):
        return pending_order
    cust = await ctx.db.get(Customer, ctx.customer_id)
    loc = dict(((cust.preferences or {}).get("last_location") or {})) if cust is not None else {}
    text = str(loc.get("text") or "").strip()
    if text:
        pending_order["delivery_context"] = {
            "last_location_text": text[:200],
            "last_location_at": loc.get("at"),
        }
    return pending_order


def _full_price_pending_order(
    items: list[dict[str, Any]],
    prev: dict[str, Any] | None,
    *,
    live_total_str: str,
) -> dict[str, Any]:
    """Discount hatne ke baad full-price pending_order (withdrawn/rejected).

    Items live price par, discount field saaf, summary_version +1
    (nayi summary = naya idempotency key, purana discounted confirm
    isse takrayega nahi). Delivery/requested-date prev se carry.
    """
    prev = prev or {}
    return {
        "items": items,
        "unknown_addon": prev.get("unknown_addon"),
        "total_inr": live_total_str,
        "live_total_inr": live_total_str,
        "discount_inr": None,
        "summary_version": int(prev.get("summary_version") or 0) + 1,
        "requested_date": prev.get("requested_date"),
        "order_id": None,
        "out_of_stock_names": list(prev.get("out_of_stock_names") or []),
        "delivery_requested": bool(prev.get("delivery_requested")),
        "delivery_address": prev.get("delivery_address"),
        "awaiting_address": bool(prev.get("awaiting_address")),
        "delivery_context": prev.get("delivery_context"),
    }


def load_system_prompt(
    business_name: str,
    business_type: str,
    now: datetime | None = None,
    customer_language: str | None = None,
) -> str:
    template = _PROMPT_PATH.read_text(encoding="utf-8")
    base = template.format(business_name=business_name, business_type=business_type)
    # P4: jawab customer ki bhasha me — settings ki ai.language ab
    # nahi padhti; bhasha customer message se pehchani jati hai.
    base += language_instruction(customer_language)
    if now is not None:
        now_ist = now.astimezone(ZoneInfo("Asia/Kolkata"))
        base += (
            f"\nCurrent date/time (Asia/Kolkata): {now_ist.strftime('%Y-%m-%d %H:%M %A')}."
            "\nRelative dates: 'aaj' = today, 'kal' = tomorrow, 'parso' = day after tomorrow. "
            "Use +05:30 timezone for starts_at ISO timestamps."
        )
    return base


async def _resolve_prefetch_service_id(ctx: ToolContext, state: AgentState) -> int | None:
    """Resolve the service for the server-side check_slots prefetch.

    Mirrors how the booking flow already resolves it: pending offer/action first
    (mid-booking continuity), otherwise the live service named in the customer's
    message (the same names get_live_prices exposes to the LLM). No match -> None,
    and the LLM loop proceeds as before.
    """
    pending_offer = state.get("pending_offer") or {}
    if pending_offer.get("service_id"):
        return int(pending_offer["service_id"])
    pending_action = state.get("pending_action") or {}
    args = pending_action.get("arguments") or {}
    if args.get("service_id"):
        return int(args["service_id"])
    text = (state.get("user_message") or "").lower()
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
    # C-13: substring ki jagah word-boundary — naam poora shabd mile
    # tabhi match ("suraj" me "raj" wala galat match band).
    matches = [s for s in rows if s.name and _word_match(s.name, text)]
    if matches:
        # Longest name wins if names overlap (e.g. 'Beard trim' vs a shorter name).
        return int(max(matches, key=lambda s: len(s.name)).id)
    # Variant fix (22 Dec): supervisor ka match_services vowel-drop
    # / alias likhawat pehchanta hai ("krtn", "bal katne hai") par
    # yahan sirf exact naam milta tha — clarify reply generic ho
    # jata tha aur context me service kho jati thi. Ek hi detected
    # service ho to wahi sach hai (table se aayi hai, invent nahi).
    _detected = [int(i) for i in (state.get("detected_service_ids") or [])]
    if len(_detected) == 1 and any(int(s.id) == _detected[0] for s in rows):
        return _detected[0]
    # HARD-19 (1 Jan 2027): aadhi booking ka context service bhi
    # sach hai. "Hair Spa book karna hai" ke baad context me
    # service_id rehta hai; agla "Parking hai kya?" use na dekhne
    # se unknown-fact guard KB se pehle handoff kar deta tha.
    # Is turn bola gaya naya service upar jeet chuka hai, isliye
    # stale context naye naam ko kabhi nahi katega. ID live rows
    # se verify hoga — purana/gayab id sach nahi banta.
    _bctx_r = state.get("pending_booking_context") or {}
    _ctx_ids_r: list[int] = []
    if _bctx_r.get("service_id"):
        _ctx_ids_r.append(int(_bctx_r["service_id"]))
    for _cid_r in list(_bctx_r.get("service_ids") or []):
        if int(_cid_r or 0) and int(_cid_r) not in _ctx_ids_r:
            _ctx_ids_r.append(int(_cid_r))
    for _cid_r in _ctx_ids_r:
        if any(int(s.id) == _cid_r for s in rows):
            return _cid_r
    # Price-offer continuity: price jawab ke baad "Haan"/din-samay aaya
    # ho to service wahi hai jo price jawab me offer hui thi.
    marker = state.get("pending_booking_service") or {}
    if marker.get("service_id"):
        return int(marker["service_id"])
    return None


# --- Hard-fix pack (1 Jan 2027): HARD-11/14/19 + 6a/6b helpers ---

_DAYPART_WINDOWS = {
    # daypart -> (start_hour, end_hour_exclusive, Hinglish label)
    "subah": (0, 12, "subah"),
    "dopahar": (12, 16, "dopahar"),
    "shaam": (16, 24, "shaam"),
    "raat": (19, 24, "raat"),
}


def _pick_daypart_slot(
    slots: list[str], daypart: str | None
) -> tuple[str | None, bool]:
    """Daypart ke andar ka pehla slot; na mile to najdeek + False.

    HARD-14: "tomorrow evening" par subah ka pehla slot chupchaap
    proposed nahi hoga. Shaam slot ho to wahi; na ho to daypart
    shuru hone ke sabse najdeek slot aur caller sach bolega.
    """
    if not slots or not daypart or daypart not in _DAYPART_WINDOWS:
        return (slots[0] if slots else None), True
    start_h, end_h, _label = _DAYPART_WINDOWS[daypart]
    parsed: list[tuple[datetime, str]] = []
    for iso in slots:
        dt = _iso_to_ist_dt(iso)
        if dt is not None:
            parsed.append((dt, iso))
    if not parsed:
        return None, False
    for dt, iso in parsed:
        if start_h <= dt.hour < end_h:
            return iso, True
    # Najdeek: daypart shuru hone se pehle ka aakhri, warna pehla.
    before = [(dt, iso) for dt, iso in parsed if dt.hour < start_h]
    if before:
        return before[-1][1], False
    return parsed[0][1], False


def _pick_requested_time_slot(
    slots: list[str], target_time: Any
) -> str | None:
    """Maange samay ka slot: exact, warna nearest-after, warna aakhri pehle.

    MT-01 (1 Jan 2027): band din par shaam 5 manga tha, proposal
    subah 10 aa gaya kyunki next_open_slots sirf pehle 6 the aur
    builder exact na mile to pehla slot utha leta tha. Ab poori
    din ki list aati hai aur yahi niyam chalta hai: 5 baje manga
    to 5, na ho to uske baad ka sabse najdeek, baad wala hi na
    ho to usse pehle ka aakhri — din ka pehla slot kabhi nahi.
    """
    parsed: list[tuple[datetime, str]] = []
    for iso in slots or []:
        dt = _iso_to_ist_dt(iso)
        if dt is not None:
            parsed.append((dt, dt.isoformat()))
    if not parsed:
        return None
    parsed.sort(key=lambda x: x[0])
    if target_time is None:
        return parsed[0][1]
    want = (int(target_time.hour), int(target_time.minute))
    for dt, iso in parsed:
        if (dt.hour, dt.minute) == want:
            return iso
    for dt, iso in parsed:
        if (dt.hour, dt.minute) > want:
            return iso
    return parsed[-1][1]


def _human_slots_around(
    slot_isos: list[str], chosen_iso: str, limit: int = 4
) -> list[str]:
    """Chosen slot ke aas-paas ke human labels (display window).

    Band-din reply me pehle 4 subah ke slot dikhte the jabki
    proposal shaam ka tha — customer confuse hota tha. Ab window
    chosen ko shaamil karke usi ke aas-paas rehta hai.
    """
    dts = [_iso_to_ist_dt(i) for i in slot_isos or []]
    labels = [
        dt.strftime("%I:%M %p").lstrip("0") if dt is not None else ""
        for dt in dts
    ]
    if len(labels) <= limit:
        return [x for x in labels if x]
    chosen_dt = _iso_to_ist_dt(chosen_iso)
    idx = 0
    for i, dt in enumerate(dts):
        if dt is not None and chosen_dt is not None and dt == chosen_dt:
            idx = i
            break
    start = max(0, min(idx, len(labels) - limit))
    return [x for x in labels[start:start + limit] if x]


def _earliest_any_intent(text: str) -> bool:
    """Sabse-jaldi / kisi-bhi-stylist iraada (HARD-11), phrase-based."""
    low = " ".join((text or "").lower().split())
    return any(
        p in low
        for p in (
            "jaldi se jaldi", "sabse jaldi", "sabse pehla slot",
            "sabse pehle wala slot", "jo sabse pehle", "earliest",
            "first available", "kisi bhi stylist", "kisi bhi staff",
            "koi bhi stylist", "koi bhi staff", "any stylist",
            "any staff", "जल्दी से जल्दी", "सबसे जल्दी",
            "किसी भी स्टाइलिस्ट",
        )
    )


# Facility sawal (HARD-19): topic -> KB me dhoondhne wale shabd.
# List sangri hai; audience sawal yahan nahi aata (uska guard
# settings fact se chalta hai, KB shortcut kabhi nahi).
_FACILITY_TOPICS: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("parking", "पार्किंग"), ("parking",)),
    (
        ("card payment", "card chalega", "card chalta", "card accept",
         "debit card", "credit card", "card se", "cards", "upi",
         "payment", "cash"),
        ("card", "upi", "cash", "payment"),
    ),
    (("wifi", "wi-fi", "internet"), ("wifi", "wi-fi", "internet")),
    (("washroom", "toilet", "bathroom"), ("washroom", "toilet", "bathroom")),
    (("lift", "elevator"), ("lift", "elevator")),
    (("wheelchair",), ("wheelchair",)),
    (("waiting area", "baithne ki jagah", "waiting"), ("waiting",)),
    (("ac hai", "air conditioner", "air conditioning"), ("ac", "air")),
    (("swimming pool", "pool hai"), ("pool", "swimming")),
)


def _facility_keywords(text: str) -> tuple[str, ...] | None:
    low = " ".join((text or "").lower().split())
    for phrases, keywords in _FACILITY_TOPICS:
        if any(p in low for p in phrases):
            return keywords
    return None


def _kb_fact_sentence(
    chunks: list[dict[str, Any]], keywords: tuple[str, ...]
) -> str | None:
    """KB chunk ki wahi line jisme topic ka sach hai; invent nahi.

    Chunk mile par topic shabd wali line na mile to None — caller
    unknown-fact handoff karega, andaze se haan/na kabhi nahi.
    """
    for chunk in chunks or []:
        text = str((chunk or {}).get("text") or "").strip()
        if not text:
            continue
        # Line/sentence tod kar topic wali hi line lo.
        parts = re.split(r"[\n.;]+", text)
        for part in parts:
            clean = " ".join(part.split()).strip(" -•")
            if clean and any(
                re.search(rf"\b{re.escape(k)}s?\b", clean.lower())
                for k in keywords
            ):
                return clean
    return None


def _approval_status_line(state: AgentState) -> tuple[str, list[str]]:
    """Pending discount approval ka sach (6a/6b jawab ke saath)."""
    pa = state.get("pending_approval") or {}
    if not pa:
        return "", []
    svc = str(pa.get("service_name") or "Service")
    disc = pa.get("discount_inr")
    if disc:
        line = f" Saath me, *{svc}* ₹{int(disc)} discount request pending hai."
        return line, [f"{svc} discount {int(disc)}"]
    line = f" Saath me, *{svc}* discount request pending hai."
    return line, [svc]


async def _upcoming_appointments(ctx: ToolContext) -> list[Appointment]:
    return list(
        (
            await ctx.db.execute(
                select(Appointment)
                .where(
                    Appointment.business_id == ctx.business_id,
                    Appointment.customer_id == ctx.customer_id,
                    Appointment.status == "confirmed",
                    Appointment.starts_at >= ctx.now,
                )
                .order_by(Appointment.starts_at, Appointment.id)
                .limit(10)
            )
        ).scalars().all()
    )


async def _appt_names(
    ctx: ToolContext, appt: Appointment
) -> tuple[str, str]:
    svc = await ctx.db.get(Service, int(appt.service_id))
    staff = await ctx.db.get(Staff, int(appt.staff_id))
    svc_name = (
        svc.name
        if svc is not None and int(svc.business_id) == int(ctx.business_id)
        else "Service"
    )
    staff_name = (
        staff.name
        if staff is not None
        and int(staff.business_id) == int(ctx.business_id)
        else "Staff"
    )
    return svc_name, staff_name


async def _existing_booking_answer(
    ctx: ToolContext,
    state: AgentState,
    *,
    appt: Appointment | None = None,
) -> dict[str, Any]:
    """6a: maujooda booking samay + approval status, koi write nahi."""
    appts = [appt] if appt is not None else await _upcoming_appointments(ctx)
    status_line, status_src = _approval_status_line(state)
    if not appts:
        _offer_ex = state.get("pending_offer") or {}
        _prop_ex = _iso_to_ist_dt(_offer_ex.get("proposed_starts_at"))
        if _prop_ex is not None:
            reply = (
                "Aapki koi upcoming confirmed booking nahi mili. "
                f"Chuna gaya slot *{format_human_datetime(_prop_ex, ctx.now)}* "
                "abhi confirm nahi hai — pakka karne ke liye Haan "
                "bol dijiye."
            ) + status_line
            return {
                "reply": reply,
                "reply_kind": "slot_list",
                "pending_action": state.get("pending_action"),
                "pending_offer": state.get("pending_offer"),
                "context": state.get("pending_booking_context"),
                "extra": status_src + [reply],
            }
        reply = (
            "Aapki koi upcoming confirmed booking nahi mili."
            + status_line
            + " Nayi booking karni ho to service ka naam bata dijiye."
        )
        return {
            "reply": reply,
            "reply_kind": None,
            "pending_action": state.get("pending_action"),
            "pending_offer": state.get("pending_offer"),
            "context": state.get("pending_booking_context"),
            "extra": status_src + [reply],
        }
    lines: list[str] = []
    extra: list[str] = []
    for appt in appts[:5]:
        svc_name, staff_name = await _appt_names(ctx, appt)
        when = format_human_datetime(appt.starts_at, ctx.now)
        lines.append(
            f"*{svc_name}* booking *{when}* par hai "
            f"({staff_name} ke saath, Appointment ID: {int(appt.id)})"
        )
        extra.append(
            f"Appointment ID {int(appt.id)} {svc_name} {when} {staff_name}"
        )
    if len(lines) == 1:
        reply = "Aapki " + lines[0] + "."
    else:
        reply = "Aapki upcoming bookings:\n" + "\n".join(
            f"{i + 1}. {line}." for i, line in enumerate(lines)
        )
    reply += status_line
    reply += " Samay badalna ho to 'time change ho sakta hai' likh dijiye."
    extra += status_src + [reply]
    return {
        "reply": reply,
        "reply_kind": None,
        "pending_action": state.get("pending_action"),
        "pending_offer": state.get("pending_offer"),
        "context": state.get("pending_booking_context"),
        "extra": extra,
    }


async def _time_change_offer(
    ctx: ToolContext,
    state: AgentState,
    step_no: int,
    *,
    appt: Appointment | None = None,
) -> dict[str, Any]:
    """6b: maujooda booking ke BAAD wale khaali slots, seedha list.

    "Naya samay bata dijiye" kabhi nahi poochha jayega. Slots sirf
    existing booking starts_at ke baad ke aur abhi ke baad ke hain;
    usi din na mile to aage ke din (14 din tak) check honge.
    Approval pending apni jagah rahega; koi DB write nahi.
    """
    check_outputs: list[str] = []
    check_events: list[dict[str, Any]] = []
    status_line, status_src = _approval_status_line(state)

    def _out(reply, *, reply_kind=None, pending_action=None,
             pending_offer=None, context=None, extra=None):
        return {
            "reply": reply,
            "reply_kind": reply_kind,
            "pending_action": pending_action,
            "pending_offer": pending_offer,
            "context": context,
            "extra": list(extra or []),
            "check_outputs": check_outputs,
            "check_events": check_events,
            "step_no": step_no,
        }

    appts = [appt] if appt is not None else await _upcoming_appointments(ctx)
    if not appts:
        _offer_tc = state.get("pending_offer") or {}
        if list(_offer_tc.get("slots") or []):
            reply = (
                "Aapki koi upcoming confirmed booking nahi mili. "
                "Chune jaane wale slots ye hain — neeche list se "
                "samay chunein:"
            ) + status_line
            return _out(
                reply,
                reply_kind="slot_list",
                pending_action=state.get("pending_action"),
                pending_offer=state.get("pending_offer"),
                context=state.get("pending_booking_context"),
                extra=status_src + [reply],
            )
        reply = (
            "Aapki koi upcoming confirmed booking nahi mili, isliye "
            "samay badalne ke liye koi booking hai hi nahi."
            + status_line
            + " Nayi booking karni ho to service ka naam bata dijiye."
        )
        return _out(
            reply,
            pending_action=state.get("pending_action"),
            pending_offer=state.get("pending_offer"),
            context=state.get("pending_booking_context"),
            extra=status_src + [reply],
        )
    if len(appts) > 1:
        options: list[dict[str, Any]] = []
        for row in appts[:10]:
            svc_name, _staff_name = await _appt_names(ctx, row)
            options.append(
                {
                    "appointment_id": int(row.id),
                    "service_id": int(row.service_id),
                    "service_name": svc_name,
                    "starts_at": row.starts_at.astimezone(IST).isoformat(),
                    "human": format_human_datetime(row.starts_at, ctx.now),
                }
            )
        lines = "\n".join(
            f"{i + 1}. *{o['service_name']}* — *{o['human']}* "
            f"(Appointment ID: {o['appointment_id']})"
            for i, o in enumerate(options)
        )
        reply = (
            f"Aapki {len(options)} bookings hain:\n{lines}\n"
            "Kaunsi booking ka samay badalna hai? Number likh dijiye "
            "ya list se chunein — uske baad wale khaali slots "
            "dikha dunga:"
        ) + status_line
        return _out(
            reply,
            reply_kind="booking_list",
            context={
                "kind": "booking_choice",
                "action": "reschedule",
                "after_existing_slots": True,
                "options": options,
            },
            extra=[f"Appointment ID {o['appointment_id']} {o['human']}" for o in options]
            + status_src + [reply],
        )

    target = appts[0]
    svc_name, staff_name = await _appt_names(ctx, target)
    when = format_human_datetime(target.starts_at, ctx.now)
    svc_obj = await ctx.db.get(Service, int(target.service_id))
    duration_min = int(
        (target.ends_at - target.starts_at).total_seconds() // 60
    ) if target.ends_at and target.starts_at else int(
        (svc_obj.duration_min if svc_obj else 0) or 0
    )
    parsed = parse_hinglish_datetime(state.get("user_message", ""), ctx.now)
    booking_date = target.starts_at.astimezone(IST).date()
    start_date = booking_date
    if parsed.target_date is not None and parsed.target_date > start_date:
        start_date = parsed.target_date

    found_slots: list[str] = []
    found_human: list[str] = []
    found_date = None
    for offset in range(15):
        day = start_date + timedelta(days=offset)
        res = await execute_tool(
            ctx, role="booking", step_no=step_no,
            tool_name="check_slots",
            raw_args={
                "service_id": int(target.service_id),
                "target_date": day.isoformat(),
                "staff_id": int(target.staff_id),
            },
            confirmed=False,
        )
        step_no += 1
        check_outputs.append(json.dumps(res, ensure_ascii=False))
        if res.get("human_summary"):
            check_outputs.append(str(res["human_summary"]))
        check_events.append(
            {"tool": "check_slots",
             "status": "done" if res.get("ok") else "error",
             "summary": "time change after-existing slots"}
        )
        if not (res.get("ok") and res.get("slots")):
            continue
        human_by_iso = {
            str(iso): str(h)
            for iso, h in zip(
                list(res.get("slots") or []),
                list(res.get("human_slots") or []),
            )
        }
        day_slots: list[str] = []
        for iso in list(res.get("slots") or []):
            dt = _iso_to_ist_dt(iso)
            # Asal niyam: sirf maujooda booking samay ke BAAD,
            # beeta samay kabhi nahi.
            if dt is None or dt <= target.starts_at.astimezone(IST):
                continue
            if dt <= ctx.now.astimezone(IST):
                continue
            day_slots.append(dt.isoformat())
        if day_slots and duration_min > 0:
            # Kul duration fit bhi sach ho (multi/lambi booking).
            day_slots = await _filter_multi_slots(
                ctx, day_slots,
                first_service_id=int(target.service_id),
                staff_id=int(target.staff_id),
                total_duration=duration_min,
            )
            day_slots = [
                iso for iso in day_slots
                if (_iso_to_ist_dt(iso) or ctx.now)
                > target.starts_at.astimezone(IST)
            ]
        if day_slots:
            found_slots = day_slots
            found_date = day
            found_human = [
                human_by_iso.get(iso)
                or format_human_datetime(_iso_to_ist_dt(iso), ctx.now)
                for iso in day_slots
            ]
            break

    if not found_slots or found_date is None:
        reply = (
            f"Aapki *{svc_name}* booking *{when}* par hai "
            f"(Appointment ID: {int(target.id)}). Uske baad ke "
            "khaali slots abhi nahi mil rahe — booking waisi hi "
            "pakki hai, kuch badla nahi."
        ) + status_line
        return _out(
            reply,
            context={"kind": "reschedule_target",
                     "appointment_id": int(target.id)},
            extra=[f"Appointment ID {int(target.id)} {svc_name} {when}"]
            + status_src + [reply],
        )

    chosen_iso = found_slots[0]
    chosen_dt = _iso_to_ist_dt(chosen_iso)
    summary = (
        f"*Appointment ID {int(target.id)}* (*{svc_name}*, *{when}*) ko "
        f"*{format_human_datetime(chosen_dt, ctx.now)}* par reschedule"
    )
    price_str = _svc_price_str(svc_obj) if svc_obj is not None else ""
    pending_offer = {
        "service_id": int(target.service_id),
        "service_name": svc_name,
        "price_inr": price_str,
        "date": found_date.isoformat(),
        "human_date": _human_date_label(found_date, ctx.now),
        "slots": found_slots,
        "human_slots": found_human[:4],
        "proposed_starts_at": chosen_iso,
        "staff_id": int(target.staff_id),
        "slot_staff": {iso: int(target.staff_id) for iso in found_slots},
        "lang": _lang(state),
        "confirm_ready": False,
    }
    slot_lines = ", ".join(
        f"*{h}*" for h in found_human[:4]
    )
    reply = (
        f"Aapki *{svc_name}* booking *{when}* par hai "
        f"({staff_name} ke saath, Appointment ID: {int(target.id)}). "
        f"Uske baad ke khaali slots "
        f"(*{_human_date_label(found_date, ctx.now)}*) ye hain: "
        f"{slot_lines}. Neeche list se samay chunein:"
    ) + status_line
    extra = [
        f"Appointment ID {int(target.id)} {svc_name} {when} {staff_name}",
        summary,
    ] + status_src + [reply]
    if price_str:
        extra.insert(0, f"{svc_name} {price_str}")
    return _out(
        reply,
        reply_kind="slot_list",
        pending_action={
            "tool_name": "reschedule_appointment",
            "arguments": {
                "appointment_id": int(target.id),
                "new_starts_at": chosen_iso,
            },
            "human_summary": summary,
        },
        pending_offer=pending_offer,
        context={"kind": "reschedule_target",
                 "appointment_id": int(target.id)},
        extra=extra,
    )


def _prefetch_staff_id(state: AgentState) -> int | None:
    pending_offer = state.get("pending_offer") or {}
    if pending_offer.get("staff_id"):
        return int(pending_offer["staff_id"])
    pending_action = state.get("pending_action") or {}
    args = pending_action.get("arguments") or {}
    if args.get("staff_id"):
        return int(args["staff_id"])
    return None


async def _eligible_staff_names(ctx: ToolContext, service_id: int) -> list[str] | None:
    """Service karne wale staff ke naam (P7); mapping na ho to None.

    None = koi mapping nahi (saare staff eligible, purana
    behavior). List khaali = mapping hai par koi mapped staff
    active nahi — is service ke liye abhi koi staff nahi hai.
    """
    mapped = await staff_service_mapped_ids(
        ctx.db, business_id=ctx.business_id, service_id=int(service_id)
    )
    if mapped is None:
        return None
    rows = (
        await ctx.db.execute(
            select(Staff)
            .where(Staff.business_id == ctx.business_id, Staff.active.is_(True))
            .order_by(Staff.id)
        )
    ).scalars().all()
    return [str(r.name) for r in rows if int(r.id) in mapped and r.name]


async def _named_staff_id(ctx: ToolContext, text: str) -> int | None:
    """Staff id when the customer named a staff member in the message."""
    low = (text or "").lower()
    rows = (
        await ctx.db.execute(
            select(Staff)
            .where(Staff.business_id == ctx.business_id, Staff.active.is_(True))
            .order_by(Staff.id)
        )
    ).scalars().all()
    # C-13: word-boundary match + longest naam jeetega — "Suraj ke
    # paas" par Raj match nahi hoga, aur "Raj Kumar" bola ho to
    # poora naam wala staff hi chuna jayega (chhota naam nahi).
    _hits: list[tuple[int, int]] = []
    for s in rows:
        _sid = _safe_int_id(getattr(s, "id", None))
        if _sid is not None and s.name and _word_match(s.name, low):
            _hits.append((len(s.name), _sid))
    if _hits:
        _hits.sort(key=lambda x: -x[0])
        return _hits[0][1]
    return None



# --- M6 Step 1 Fix 2: service detection + Order/Lead flow ---------------
# Preview ka "Order + Lead" flow: multi-service add intent par order
# summary (har item alag line, live price, Total) + [Order confirm]
# [Baad me bataunga] buttons. Confirm ke bina Order/Lead create nahi
# hota; pending order sirf agent state me rehta hai. Prices hamesha
# services table se, Total deterministic yog — LLM kabhi nahi.

def _svc_price_str(svc: Service) -> str:
    eff = svc.offer_price_inr if svc.offer_price_inr is not None else svc.price_inr
    return str(int(eff)) if eff == int(eff) else str(eff)


def _fmt_inr(price_str: str) -> str:
    """Preview jaisa Indian comma format (₹3,399). Grounding commas
    normalize kar deta hai, aur sources me plain number bhi rehta hai."""
    try:
        n = int(float(price_str))
    except (TypeError, ValueError):
        return price_str
    s = str(abs(n))
    if len(s) <= 3:
        return s
    head, tail = s[:-3], s[-3:]
    parts = []
    while len(head) > 2:
        parts.insert(0, head[-2:])
        head = head[:-2]
    if head:
        parts.insert(0, head)
    return ",".join(parts + [tail])


def _price_disp(value: Any) -> str:
    """Customer-facing price: 0 ho to "Free" (₹0 kabhi nahi).

    Engine pack WS-B contract: confirm card aur price jawab dono me
    0-price service "Free" dikhegi. Grounding sources me asal number
    (0) alag se jata hai, isliye reply me number na hona grounding
    nahi todta.
    """
    try:
        n = float(value)
    except (TypeError, ValueError):
        return f"₹{value}"
    if n == 0:
        return "Free"
    return f"₹{_fmt_inr(str(int(n)) if n == int(n) else str(n))}"


def _word_match(name: str, text_low: str) -> bool:
    """Naam text me POORA shabd/phrase mile tabhi True (C-13).

    Substring match "suraj" ke andar "raj" pakad leta tha. Ab naam
    ke aas-paas word-character nahi hona chahiye; multi-word naam
    ("Raj Kumar") ke beech ka whitespace flexible hai. Pure
    function — VM par alag runner se verify hota hai.
    """
    nm = " ".join(str(name or "").lower().split())
    if not nm:
        return False
    pattern = r"(?<!\w)" + r"\s+".join(re.escape(w) for w in nm.split(" ")) + r"(?!\w)"
    return re.search(pattern, text_low or "") is not None


def _clean_service_ids(raw: Any) -> list[int]:
    """Service id list saaf karo: positive int, dedupe, kram wahi."""
    out: list[int] = []
    for v in list(raw or []):
        sid = _safe_int_id(v)
        if sid is not None and sid not in out:
            out.append(sid)
    return out


# F-7: ek booking me zyada se zyada itni services (add-on loop cap).
MAX_BOOKING_SERVICES = 3
ADDON_DONE_ROW_ID = "addon_done"


def _is_addon_done_text(text_low: str) -> bool:
    """Add-on loop band karne wala text ("Bas, aage badho" jaisa).

    Typed-bas (27 Dec, Prakash): user dhyaan na de to list tap ke
    bajaye "bas" type kar dega — bot ko khud aage badhna chahiye.
    Isliye punctuation ("Bas.", "bas!"), filler ("ok bas",
    "theek hai bas", "bas bhai") aur "ho gaya/done hai" variants
    bhi proceed hain. Suraksha: sirf chhota exact jawab; "bas
    haircut chahiye" ya "booking ho gaya kya" proceed nahi hai.
    """
    low = " ".join((text_low or "").lower().split()).strip(" .,!?")
    if not low:
        return False
    if any(
        phrase in low
        for phrase in (
            "aage badho", "aage badh", "bas karo", "bas itna", "itna hi kaafi",
            "aur nahi", "no more", "bas, aage", "bas aage",
        )
    ):
        return True
    # Filler shabd hata kar exact match ("ok theek hai bas bhai").
    words = [
        w.strip(" .,!?")
        for w in low.split()
        if w.strip(" .,!?") not in ("ok", "okay", "theek", "thik", "hai", "bhai", "ji", "please")
    ]
    core = " ".join(words)
    return core in (
        "bas", "bas bas", "bas itna hi", "itna hi", "done", "done hai",
        "nahi", "no", "nahi chahiye", "nahi bas", "bas nahi",
        "ho gaya", "ho gya", "bas ho gaya", "bas ho gya",
    )


def _multi_idem_key(
    conversation_id: int, service_ids: list[int], staff_id: int, starts_at_iso: str
) -> str:
    """Multi booking idempotency key: saari services + staff + slot."""
    try:
        _dt = datetime.fromisoformat(str(starts_at_iso))
        if _dt.tzinfo is None:
            _dt = _dt.replace(tzinfo=IST)
        compact = _dt.astimezone(IST).strftime("%Y%m%d%H%M")
    except ValueError:
        compact = "".join(ch for ch in str(starts_at_iso) if ch.isalnum())[:16]
    ids = "-".join(str(int(i)) for i in service_ids)
    return f"chat-{conversation_id}-multi-{ids}-{int(staff_id)}-{compact}"


def _is_booking_multi_text(state: AgentState, business_type: str) -> bool:
    """Booking-type par "X aur Y" jaisa multi-service booking text.

    Order phrasing ("ke saath ... bhi add kar do", "order") Order/Lead
    flow ki hai (g2/category contract) — wo yahan nahi aayegi. Kirana
    (non-booking type) kabhi nahi: wahan order flow hi sach hai.
    """
    if business_type not in BOOKING_BUSINESS_TYPES:
        return False
    detected = [int(i) for i in (state.get("detected_service_ids") or [])]
    if len(detected) < 2:
        return False
    if state.get("unknown_addon") or state.get("pending_order"):
        return False
    if state.get("intent") in ("order_confirm", "order_later", "order_cancel"):
        return False
    low = " ".join((state.get("user_message", "") or "").lower().split())
    # "bhi" poora shabd ho tabhi order phrasing hai ("abhi" me
    # chhupa "bhi" multi-booking ko order nahi banayega).
    if re.search(r"\bbhi\b", low) or any(
        w in low for w in ("add kar", "add kardo", "order")
    ):
        return False
    return True


async def _load_live_services(ctx: ToolContext, ids: list[int]) -> list[Service]:
    """Live services diye gaye id order me (gayab/inactive chhoot jate hain)."""
    if not ids:
        return []
    rows = (
        await ctx.db.execute(
            select(Service).where(
                Service.business_id == ctx.business_id,
                Service.id.in_(ids),
                Service.status == "live",
                Service.active.is_(True),
            )
        )
    ).scalars().all()
    by_id = {int(s.id): s for s in rows}
    return [by_id[i] for i in ids if i in by_id]


async def _create_unknown_price_handoff(
    ctx: ToolContext, addon_name: str
) -> bool:
    """unknown_price handoff banao BINA conversation pause kiye.

    Order flow me known-service ki booking aage badhti rehti hai, isliye
    request_handoff service (jo conv.status='human' kar deta hai) yahan
    nahi chalega — sirf Handoff row banta hai, team add-on ka jawab
    degi. Dedup: is conversation me usi add-on ka open unknown_price
    handoff pehle se ho to naya nahi banta (spam guard).
    Returns True jab naya row bana.
    """
    existing = (
        await ctx.db.execute(
            select(Handoff).where(
                Handoff.conversation_id == ctx.conversation_id,
                Handoff.reason == "unknown_price",
                Handoff.status == "open",
            )
        )
    ).scalars().all()
    for h in existing:
        if addon_name.lower() in (h.summary or "").lower():
            return False
    ctx.db.add(
        Handoff(
            conversation_id=ctx.conversation_id,
            reason="unknown_price",
            summary=f"Unknown add-on service: {addon_name} (order flow)",
            status="open",
        )
    )
    await ctx.db.flush()
    return True


async def _create_unknown_fact_handoff(ctx: ToolContext, question: str) -> bool:
    """Unknown-fact sawal ka handoff BINA conversation pause kiye.

    26 Dec 2026: "girls ka haircut hota hai kya" par bot ne bina
    data haan bol diya tha. Ab data me jawab na ho to Handoff row
    banta hai (reason rag_miss — maujooda DB check me hai, migration
    nahi chahiye), owner alert jata hai, par booking baat-cheet
    chalti rehti hai. Dedup: wahi sawal ka open row ho to naya nahi.
    Returns True jab naya row bana.
    """
    summary = f"Unknown-fact sawal: {question[:180]}"
    existing = (
        await ctx.db.execute(
            select(Handoff).where(
                Handoff.conversation_id == ctx.conversation_id,
                Handoff.reason == "rag_miss",
                Handoff.status == "open",
            )
        )
    ).scalars().all()
    for h in existing:
        if question.strip().lower() in (h.summary or "").lower():
            return False
    ctx.db.add(
        Handoff(
            conversation_id=ctx.conversation_id,
            reason="rag_miss",
            summary=summary,
            status="open",
        )
    )
    await ctx.db.flush()
    _biz = await ctx.db.get(Business, ctx.business_id)
    if _biz is not None:
        from app.services.approval import record_owner_alert

        await record_owner_alert(
            ctx.db,
            business=_biz,
            kind="handoff",
            details={"summary": summary},
            customer_id=ctx.customer_id,
        )
    return True


async def _create_provider_fail_handoff(ctx: ToolContext) -> bool:
    """LLM down wala handoff BINA conversation pause kiye.

    Audit-2: pehle request_handoff conv.status='human' kar deta
    tha, isliye provider fail ke baad agla booking message bhi
    handoff_wait par atak jata tha — booking band. Ab unknown-fact
    wala hi partial raasta hai: Handoff row + owner alert banta
    hai, par bot chalta rehta hai aur agla booking message aam
    deterministic raaste par jata hai. Dedup: khula provider_fail
    row pehle se ho to naya nahi (spam guard).
    Returns True jab naya row bana.
    """
    existing = (
        await ctx.db.execute(
            select(Handoff.id).where(
                Handoff.conversation_id == ctx.conversation_id,
                Handoff.reason == "provider_fail",
                Handoff.status == "open",
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return False
    ctx.db.add(
        Handoff(
            conversation_id=ctx.conversation_id,
            reason="provider_fail",
            summary="All LLM providers failed",
            status="open",
        )
    )
    await ctx.db.flush()
    _biz = await ctx.db.get(Business, ctx.business_id)
    if _biz is not None:
        from app.services.approval import record_owner_alert

        await record_owner_alert(
            ctx.db,
            business=_biz,
            kind="handoff",
            details={"summary": "All LLM providers failed"},
            customer_id=ctx.customer_id,
        )
    return True


def _order_summary_text(
    business_name: str,
    items: list[dict[str, Any]],
    addon: str | None,
    total_str: str,
    handoff_line: str | None,
    oos_line: str | None = None,
    address_line: str | None = None,
    discount_inr: int | None = None,
    live_total_str: str | None = None,
) -> str:
    lines = [f"Main {business_name} ka AI assistant hu. Bilkul! Aapka order ye raha:"]
    for it in items:
        _unit = f" ({it['unit_label']})" if it.get("unit_label") else ""
        if it.get("price_override_inr") is not None:
            lines.append(
                f"• *{it['name']}* — *{_price_disp(it['price_override_inr'])}*{_unit} "
                f"(₹{_fmt_inr(it['live_price_inr'])} par discount ke saath)"
            )
        else:
            lines.append(f"• *{it['name']}* — *{_price_disp(it['price_inr'])}*{_unit}")
    if oos_line:
        lines.append(oos_line)
    if address_line:
        lines.append(address_line)
    if addon:
        lines.append(f"• {addon} — iski price ki pakki jaankari team confirm karegi")
    if discount_inr:
        # A2 order discount card: Total / Discount / Actual — teeno
        # number server se (live total − discount = actual). Discount
        # poore order total par hai, per-service kabhi nahi.
        _known_note = " (sirf upar wali services ka)" if addon else ""
        lines.append(f"Total price: *{_price_disp(live_total_str or total_str)}*{_known_note}")
        lines.append(f"Discount: *₹{_fmt_inr(str(discount_inr))}*")
        lines.append(f"Actual price: *{_price_disp(total_str)}*")
        lines.append(f"*Total: {_price_disp(total_str)}*")
    elif addon:
        lines.append(f"*Total: {_price_disp(total_str)}* (sirf upar wali services ka)")
    else:
        lines.append(f"*Total: {_price_disp(total_str)}*")
    if handoff_line:
        lines.append(handoff_line)
    lines.append(
        "Order pakka karne ke liye *Order confirm* dabaiye, "
        "ya baad me karna ho to *Baad me bataunga*."
    )
    return "\n".join(lines)


async def _handle_order_summary(
    ctx: ToolContext, state: AgentState, step_no: int, jtag: str
) -> dict[str, Any]:
    """Multi-service / add-on intent -> Order summary + pending_order.

    Known services live price ke saath, unknown add-on par sach +
    unknown_price handoff (price invent kabhi nahi). Order/Lead row
    yahan NAHI banta — wo sirf Order confirm par banta hai.
    """
    detected = [int(i) for i in (state.get("detected_service_ids") or [])]
    addon = state.get("unknown_addon")
    prev = state.get("pending_order") or {}
    # Pending order me nayi service add ho rahi ho to merge karo.
    merged_ids: list[int] = []
    for it in list(prev.get("items") or []):
        sid = int(it.get("service_id") or 0)
        if sid and sid not in merged_ids:
            merged_ids.append(sid)
    for sid in detected:
        if sid not in merged_ids:
            merged_ids.append(sid)
    services = await _load_live_services(ctx, merged_ids)
    items = [
        {
            "service_id": int(s.id),
            "name": s.name,
            "price_inr": _svc_price_str(s),
            "unit_label": (s.unit_label or "").strip() or None,
        }
        for s in services
    ]
    # Discount override (kirana discount-order): server-side
    # discount_context jis service par hai, us item ka price final
    # price hota hai; live price sach ke roop me saath rehta hai.
    # Override sirf tab jab final live se kam ho (asli discount).
    _dc = state.get("discount_context") or {}
    if _dc.get("final_price_inr") is not None and _dc.get("service_id"):
        for it in items:
            if int(it["service_id"]) == int(_dc["service_id"]):
                live_v = float(it["price_inr"])
                final_v = float(_dc["final_price_inr"])
                if 0 <= final_v < live_v:
                    it["live_price_inr"] = it["price_inr"]
                    it["price_override_inr"] = str(int(final_v)) if final_v == int(final_v) else str(final_v)
                    it["price_inr"] = it["price_override_inr"]
    total = sum(float(it["price_inr"]) for it in items)
    total_str = str(int(total)) if total == int(total) else str(total)

    # A2: order-scope discount. discount_context scope="order" ho to
    # discount live total par lagta hai (supervisor/approval server
    # numbers). Items na badle hon to prev discount carry hota hai;
    # customer discount wapas le ("discount nahi chahiye") to
    # discount saaf aur summary full price par dobara banti hai.
    _withdraw = is_discount_withdrawal(state.get("user_message", ""))
    _order_dc = _dc if _dc.get("scope") == "order" else {}
    _prev_ids = [
        int(it.get("service_id") or 0) for it in list(prev.get("items") or [])
    ]
    _order_discount: int | None = None
    if _withdraw:
        _order_discount = None
    elif _order_dc.get("discount_inr") is not None and _order_dc.get("final_price_inr") is not None:
        _order_discount = int(_order_dc["discount_inr"])
    elif prev.get("discount_inr") and _prev_ids == merged_ids:
        _order_discount = int(prev["discount_inr"])
    _live_total = total
    if _order_discount:
        _order_discount = max(0, min(_order_discount, int(_live_total)))
        _final_total = max(0.0, _live_total - _order_discount)
        total_str = str(int(_final_total)) if _final_total == int(_final_total) else str(_final_total)
    _live_total_str = str(int(_live_total)) if _live_total == int(_live_total) else str(_live_total)
    # Summary version: items ya discount badle to +1 (naya idempotency
    # key), wahi summary dobara bane to wahi version (double-confirm
    # ek hi Order par rukta hai).
    _prev_version = int(prev.get("summary_version") or 0)
    _summary_changed = (
        not prev
        or _prev_ids != merged_ids
        or (int(prev.get("discount_inr") or 0) != int(_order_discount or 0))
    )
    _summary_version = _prev_version + 1 if _summary_changed else _prev_version
    if _summary_version <= 0:
        _summary_version = 1

    parsed = parse_hinglish_datetime(state.get("user_message", ""), ctx.now)
    requested_date = (
        parsed.target_date.isoformat()
        if parsed.target_date is not None
        else prev.get("requested_date")
    )

    handoff = False
    handoff_created = False
    handoff_line = None
    if addon:
        handoff_created = await _create_unknown_price_handoff(ctx, addon)
        handoff = True
        if _lang(state) == "hinglish":
            handoff_line = (
                "Iska pakka jawab mere paas nahi hai. Maine aapka sawal team "
                "ko bhej diya hai — wo jald jawab denge."
                if handoff_created
                else f"{addon} ke baare me team ko pehle hi bhej diya hai — wo jald jawab denge."
            )
        elif _lang(state) == "en":
            handoff_line = (
                "I do not have a confirmed answer for this. I have sent your "
                "question to our team — they will reply soon."
                if handoff_created
                else f"I have already sent your question about {addon} to our team — they will reply soon."
            )
        else:
            handoff_line = (
                "इसका पक्का जवाब मेरे पास नहीं है। मैंने आपका सवाल टीम "
                "को भेज दिया है — वे जल्द जवाब देंगे।"
                if handoff_created
                else f"{addon} के बारे में टीम को पहले ही भेज दिया है — वे जल्द जवाब देंगे।"
            )

    # G15: out-of-stock (inactive) item sach ke saath exclude +
    # live alternative suggestion; total sirf available items ka.
    _oos_names = [str(n) for n in (state.get("out_of_stock_names") or [])]
    _oos_line = None
    _oos_extra: list[str] = []
    if _oos_names:
        _alt_rows = (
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
        _alt_names = [s.name for s in _alt_rows if int(s.id) not in merged_ids][:3]
        _oos_line = (
            f"• {', '.join(_oos_names)} — ye abhi available nahi hai, order me nahi joda."
            + (f" Iske badle ye mil sakta hai: {', '.join(_alt_names)}." if _alt_names else "")
        )
        for s in _alt_rows:
            if int(s.id) not in merged_ids:
                _oos_extra.append(f"{s.name} {_svc_price_str(s)}")
    # G15: delivery order bina address ke confirm nahi hota.
    _msg_low_os = (state.get("user_message", "") or "").lower()
    _delivery_req = bool(
        prev.get("delivery_requested")
        or any(w in _msg_low_os for w in ("delivery", "ghar par bhej", "ghar pe bhej", "ghar bhej", "bhej do", "bhej dena"))
    )
    _delivery_addr = prev.get("delivery_address")
    _awaiting_addr = bool(_delivery_req and not _delivery_addr and ctx.business_type not in BOOKING_BUSINESS_TYPES)
    _address_line = None
    if _delivery_addr:
        _address_line = f"Delivery address: *{_delivery_addr}*"
    elif _awaiting_addr:
        _address_line = "Delivery ke liye apna poora address bhej dijiye — address milte hi order pakka kar dunga."
    # A2: delivery-type order par saved last_location pending_order
    # ke delivery_context me jata hai; address maangte samay uska
    # sach dikhta hai (address apne aap nahi banta).
    _pending_new: dict[str, Any] = {
        "items": items,
        "unknown_addon": addon,
        "total_inr": total_str,
        "live_total_inr": _live_total_str,
        "discount_inr": _order_discount,
        "summary_version": _summary_version,
        "requested_date": requested_date,
        "order_id": None,
        "out_of_stock_names": _oos_names,
        "delivery_requested": _delivery_req,
        "delivery_address": _delivery_addr,
        "awaiting_address": _awaiting_addr,
        "lang": _lang(state),
    }
    _pending_new = await _attach_delivery_context(ctx, _pending_new)
    _saved_loc = str((_pending_new.get("delivery_context") or {}).get("last_location_text") or "")
    if _awaiting_addr and _saved_loc:
        _address_line = (
            f"Aapka saved location mila: *{_saved_loc}*. Delivery ke liye "
            "apna poora address bhej dijiye — address milte hi order pakka kar dunga."
        )
    reply = _order_summary_text(
        state.get("business_name") or "Salon", items, addon, total_str, handoff_line,
        oos_line=_oos_line, address_line=_address_line,
        discount_inr=_order_discount,
        live_total_str=_live_total_str if _order_discount else None,
    )
    if _withdraw and prev.get("discount_inr"):
        reply = "Discount ki request cancel kar di hai. Aapka order poore price par ye raha:\n" + reply
    extra = [f"{it['name']} {it['price_inr']}" for it in items]
    for it in items:
        if it.get("live_price_inr"):
            extra.append(f"{it['name']} {it['live_price_inr']}")
            extra.append(
                f"discount {int(float(it['live_price_inr']) - float(it['price_inr']))}"
            )
    if _order_discount:
        extra.extend(
            _order_discount_sources(items, int(_live_total), int(_order_discount), int(float(total_str)))
        )
    extra.append(f"Total {total_str}")
    extra.extend(_oos_extra)
    extra.append(reply)
    print(
        f"{jtag}order_summary items={[it['name'] for it in items]} "
        f"addon={addon!r} total={total_str} handoff_created={handoff_created}",
        flush=True,
    )
    return {
        "reply": reply,
        "pending_order": _pending_new,
        # Withdrawal par discount context saaf; warna jo context
        # discount laya tha wahi rehta hai (confirm par verify hoga).
        "discount_context": None if _withdraw else state.get("discount_context"),
        "extra_outputs": extra,
        "handoff": handoff,
        "handoff_reason": "unknown_price" if handoff else None,
        "handoff_created": handoff_created,
    }


async def _handle_order_confirm(
    ctx: ToolContext, state: AgentState, step_no: int, jtag: str
) -> dict[str, Any]:
    """Order confirm -> Order + Lead banao, phir slot step (time pakka).

    Prices confirm ke samay fresh services table se (purani summary ka
    price andha bharosa nahi). Order = garam lead: Lead row score=hot.
    Slot step pehli service ke liye existing offer builders se banta
    hai — booking tabhi hogi jab customer slot confirm kare.
    """
    pending = state.get("pending_order") or {}
    # G15: delivery order bina address ke confirm nahi hota —
    # pehle address maango, order tabhi bane jab address mile.
    if pending.get("delivery_requested") and not pending.get("delivery_address"):
        return {
            "reply": (
                "Order pakka karne se pehle delivery ka poora address "
                "bhej dijiye — address milte hi main order confirm kar dunga."
            ),
            "pending_order": {**pending, "awaiting_address": True},
            "pending_action": None,
            "pending_offer": None,
            "reply_kind": None,
            "extra_outputs": [],
            "tool_json": None,
            "tool_ran": None,
            "writes": 0,
            "changes": 0,
        }
    item_ids = [int(it.get("service_id") or 0) for it in list(pending.get("items") or [])]
    item_ids = [i for i in item_ids if i]
    addon = pending.get("unknown_addon")
    services = await _load_live_services(ctx, item_ids)
    if not services:
        return {
            "reply": (
                "Maafi, order wali services ab available nahi hain. "
                "Koi aur service book karni ho to bata dijiye."
            ),
            "pending_order": None,
            "pending_action": None,
            "pending_offer": None,
            "reply_kind": None,
            "extra_outputs": [],
            "tool_json": None,
            "tool_ran": None,
            "writes": 0,
            "changes": 0,
        }
    if len(services) != len(item_ids):
        # Ek service gayab ho gayi: summary taaza karke dobara confirm maango.
        items = [
            {"service_id": int(s.id), "name": s.name, "price_inr": _svc_price_str(s)}
            for s in services
        ]
        total = sum(float(it["price_inr"]) for it in items)
        total_str = str(int(total)) if total == int(total) else str(total)
        _gone_discount = int(pending.get("discount_inr") or 0) or None
        _gone_live = total
        if _gone_discount:
            _gone_discount = max(0, min(_gone_discount, int(_gone_live)))
            _gone_final = max(0.0, _gone_live - _gone_discount)
            total_str = str(int(_gone_final)) if _gone_final == int(_gone_final) else str(_gone_final)
        reply = (
            "Ek service ab available nahi hai, order update kar diya hai:\n"
            + _order_summary_text(
                state.get("business_name") or "Salon", items, addon, total_str, None,
                discount_inr=_gone_discount,
                live_total_str=str(int(_gone_live)) if _gone_discount else None,
            )
        )
        extra = [f"{it['name']} {it['price_inr']}" for it in items]
        if _gone_discount:
            extra.extend(_order_discount_sources(items, int(_gone_live), int(_gone_discount), int(float(total_str))))
        extra.append(f"Total {total_str}")
        extra.append(reply)
        return {
            "reply": reply,
            "pending_order": {
                "items": items,
                "unknown_addon": addon,
                "total_inr": total_str,
                "live_total_inr": str(int(_gone_live)) if _gone_live == int(_gone_live) else str(_gone_live),
                "discount_inr": _gone_discount,
                "summary_version": int(pending.get("summary_version") or 0) + 1,
                "requested_date": pending.get("requested_date"),
                "order_id": None,
                "delivery_requested": bool(pending.get("delivery_requested")),
                "delivery_address": pending.get("delivery_address"),
                "awaiting_address": bool(pending.get("awaiting_address")),
                "delivery_context": pending.get("delivery_context"),
            },
            "pending_action": None,
            "pending_offer": None,
            # Updated summary dobara confirm maangta hai — order buttons.
            "reply_kind": "order",
            "extra_outputs": extra,
            "tool_json": None,
            "tool_ran": None,
            "writes": 0,
            "changes": 0,
        }

    # Discount override: pending item par server-side final price ho
    # aur discount_context abhi bhi usi service/final par ho to wahi
    # price lagega; warna live price (override andha bharosa nahi).
    _dc = state.get("discount_context") or {}
    _pending_items = {
        int(it.get("service_id") or 0): it for it in list(pending.get("items") or [])
    }

    def _item_price(svc_row) -> float:
        live_v = float(_svc_price_str(svc_row))
        pit = _pending_items.get(int(svc_row.id)) or {}
        ov = pit.get("price_override_inr")
        if (
            ov is not None
            and int(_dc.get("service_id") or 0) == int(svc_row.id)
            and _dc.get("final_price_inr") is not None
            and float(_dc["final_price_inr"]) == float(ov)
            and 0 <= float(ov) < live_v
        ):
            return float(ov)
        return live_v

    total = sum(_item_price(s) for s in services)
    # A2: order-scope discount — pending_order ka discount tabhi
    # lagega jab discount_context abhi bhi wahi scope/amount par ho
    # (override andha bharosa nahi). Final total live total se
    # dobara banta hai: ₹3,399 − ₹500 = ₹2,899.
    _order_discount: int | None = None
    _live_total = sum(float(_svc_price_str(s)) for s in services)
    if (
        _dc.get("scope") == "order"
        and pending.get("discount_inr")
        and int(_dc.get("discount_inr") or 0) == int(pending["discount_inr"])
    ):
        _order_discount = max(0, min(int(pending["discount_inr"]), int(_live_total)))
        total = max(0.0, _live_total - _order_discount)
    total_str = str(int(total)) if total == int(total) else str(total)
    _live_total_str = str(int(_live_total)) if _live_total == int(_live_total) else str(_live_total)
    # A2: deterministic idempotency key (conversation + items hash +
    # summary version + discount). Wahi summary dobara confirm ho to
    # wahi key — pehle se bana Order milega, dusra Order kabhi nahi
    # (worker double-tap guard bypass ho tab bhi).
    _idem_items = [
        {"service_id": int(s.id), "price_inr": _svc_price_str(s)} for s in services
    ]
    _idem_key = _order_idem_key(
        ctx.conversation_id,
        _idem_items,
        int(pending.get("summary_version") or 1),
        _order_discount,
    )
    _existing_order = (
        await ctx.db.execute(select(Order).where(Order.idempotency_key == _idem_key))
    ).scalars().first()
    if _existing_order is not None:
        _dup_reply = (
            "Aapka order pehle hi confirm ho gaya hai. "
            f"*Order ID: {int(_existing_order.id)}* · "
            f"*Total {_price_disp(str(int(float(_existing_order.total_inr))))}*. "
            + _lt(_lang(state), "handoff_line")
        )
        return {
            "reply": _dup_reply,
            "pending_order": None,
            "pending_action": None,
            "pending_offer": None,
            "reply_kind": None,
            "extra_outputs": [f"Order {int(_existing_order.id)}", f"Total {int(float(_existing_order.total_inr))}", _dup_reply],
            "tool_json": None,
            "tool_ran": None,
            "writes": 0,
            "changes": 0,
        }
    order = Order(
        business_id=ctx.business_id,
        customer_id=ctx.customer_id,
        total_inr=total,
        status="confirmed",
        idempotency_key=_idem_key,
    )
    ctx.db.add(order)
    try:
        await ctx.db.flush()
    except IntegrityError:
        # Ek saath do confirm race kar gaye: unique key ne dusra
        # roka — pehla Order hi sach hai, duplicate jawab do.
        await ctx.db.rollback()
        _raced = (
            await ctx.db.execute(select(Order).where(Order.idempotency_key == _idem_key))
        ).scalars().first()
        _dup_reply = (
            "Aapka order pehle hi confirm ho gaya hai. "
            + (
                f"*Order ID: {int(_raced.id)}* · *Total {_price_disp(str(int(float(_raced.total_inr))))}*. "
                if _raced is not None
                else ""
            )
            + _lt(_lang(state), "handoff_line")
        )
        return {
            "reply": _dup_reply,
            "pending_order": None,
            "pending_action": None,
            "pending_offer": None,
            "reply_kind": None,
            "extra_outputs": [_dup_reply],
            "tool_json": None,
            "tool_ran": None,
            "writes": 0,
            "changes": 0,
        }
    for s in services:
        ctx.db.add(
            OrderItem(
                order_id=int(order.id),
                service_id=int(s.id),
                qty=1,
                unit_price_inr=_item_price(s),
            )
        )
    names = [s.name for s in services]
    interest_names = list(names) + ([addon] if addon else [])
    _lead_interest = "Order: " + " + ".join(interest_names)
    if _order_discount:
        _lead_interest += f" | Discount ₹{_order_discount} (₹{_live_total_str} → ₹{total_str})"
    if pending.get("delivery_address"):
        _lead_interest += f" | Delivery address: {pending['delivery_address']}"
    _saved_loc = str((pending.get("delivery_context") or {}).get("last_location_text") or "")
    if _saved_loc:
        _lead_interest += f" | Saved location: {_saved_loc}"
    # Lead ka sahi matlab (Shivam 2027-01-01): order confirm ho
    # gaya to customer ban gaya, lead nahi. Khula lead converted
    # hoga, naya lead NAHI banega.
    await ctx.db.flush()
    try:
        from app.services.leads import convert_open_leads

        await convert_open_leads(ctx.db, customer_id=ctx.customer_id)
    except Exception:
        await ctx.db.rollback()
    # M6 Step 3: naya order -> owner alert (notifications toggle gate).
    _biz_alert = await ctx.db.get(Business, ctx.business_id)
    if _biz_alert is not None:
        from app.services.approval import record_owner_alert

        await record_owner_alert(
            ctx.db,
            business=_biz_alert,
            kind="lead",
            details={"order_id": int(order.id), "interest": " + ".join(interest_names)},
            customer_id=ctx.customer_id,
        )
    print(
        f"{jtag}order_confirm order_id={order.id} total={total_str} "
        f"items={names} addon={addon!r}",
        flush=True,
    )

    confirm_text = (
        f"Order mil gaya hai. Dhanyavaad! *{' + '.join(interest_names)}* · "
        f"*Total {_price_disp(total_str)}*."
    )
    if _order_discount:
        confirm_text += (
            f" (₹{_fmt_inr(_live_total_str)} par ₹{_fmt_inr(str(_order_discount))} discount ke saath.)"
        )
    if addon:
        confirm_text += f" ({addon} ki price team confirm karegi.)"
    _is_booking_type = ctx.business_type in BOOKING_BUSINESS_TYPES
    confirm_text += _lt(
        _lang(state),
        "handoff_line_time" if _is_booking_type else "handoff_line_delivery",
    )
    extra = [f"{s.name} {_svc_price_str(s)}" for s in services]
    extra.extend(f"{s.name} {_item_price(s)}" for s in services)
    if _order_discount:
        extra.extend(_order_discount_sources(_idem_items, int(_live_total), int(_order_discount), int(float(total_str))))
    extra.append(f"Total {total_str}")
    extra.append(f"Order {int(order.id)}")
    if not _is_booking_type:
        # Kirana: slot step nahi hai — order hi asal kaam hai. Lead
        # delivery pakka karega (preview ka kirana raasta).
        extra.append(confirm_text)
        return {
            "reply": confirm_text,
            "pending_order": None,
            "pending_action": None,
            "pending_offer": None,
            "reply_kind": None,
            "extra_outputs": extra,
            "tool_json": None,
            "tool_ran": None,
            "writes": 1,
            "changes": 1,
        }

    # Slot step: pehli service ke liye slots (requested date ya kal).
    first = services[0]
    req_date = pending.get("requested_date")
    if req_date:
        target_date = str(req_date)
    else:
        target_date = (ctx.now.astimezone(IST) + timedelta(days=1)).date().isoformat()
    slots_res = await execute_tool(
        ctx,
        role="booking",
        step_no=step_no,
        tool_name="check_slots",
        raw_args={"service_id": int(first.id), "target_date": target_date},
        confirmed=False,
    )
    tool_json = json.dumps(slots_res, ensure_ascii=False)
    if slots_res.get("ok") and _needs_next_day_offer(slots_res):
        offer_built = await _build_closed_day_offer(
            ctx, {**slots_res, "service_id": int(first.id)}, "", step_no, lang=_lang(state)
        )
        if offer_built is not None:
            reply = confirm_text + "\n" + offer_built["reply"]
            extra.extend(offer_built["extra_outputs"])
            extra.append(reply)
            return {
                "reply": reply,
                "pending_order": None,
                "pending_action": offer_built["pending_action"],
                "pending_offer": offer_built["pending_offer"],
                "reply_kind": "slot_list",
                "extra_outputs": extra,
                "tool_json": tool_json,
                "tool_ran": "check_slots",
                "writes": 1,
                "changes": 1,
            }
    if slots_res.get("ok") and list(slots_res.get("slots") or []):
        offer_built = await _build_open_day_offer(
            ctx,
            {**slots_res, "service_id": int(first.id)},
            str(slots_res["slots"][0]),
            step_no,
            lead_text=confirm_text + " Ab time pakka kar lete hain: ",
            lang=_lang(state),
        )
        if offer_built is not None:
            extra.extend(offer_built["extra_outputs"])
            extra.append(offer_built["reply"])
            return {
                "reply": offer_built["reply"],
                "pending_order": None,
                "pending_action": offer_built["pending_action"],
                "pending_offer": offer_built["pending_offer"],
                "reply_kind": "slot_list",
                "extra_outputs": extra,
                "tool_json": tool_json,
                "tool_ran": "check_slots",
                "writes": 1,
                "changes": 1,
            }
    # Slots na milein to lead hi time pakka karega (preview ka raasta).
    extra.append(confirm_text)
    return {
        "reply": confirm_text,
        "pending_order": None,
        "pending_action": None,
        "pending_offer": None,
        "reply_kind": None,
        "extra_outputs": extra,
        "tool_json": tool_json,
        "tool_ran": "check_slots",
        "writes": 1,
        "changes": 1,
    }

async def _build_closed_day_offer(
    ctx: ToolContext,
    offer: dict[str, Any],
    user_message: str,
    step_no: int,
    price_override_inr: int | None = None,
    lead_text: str | None = None,
    lang: str | None = None,
) -> dict[str, Any] | None:
    """Deterministic closed-day offer: next-open slots WITH price + confirmation ask.

    Stores pending_offer + pending_action so a short 'karo'/'haan' next turn books
    it via confirm_node. All numbers come from the check_slots result and the
    Service row, so grounding stays strict. Returns None if the service is gone.
    """
    svc_id_offer = _safe_int_id(offer.get("service_id"))
    svc_offer = await ctx.db.get(Service, svc_id_offer) if svc_id_offer else None
    # Audit2: confirm card ki service isi business ki ho — dusre
    # business ki service ka naam/price card par kabhi nahi.
    if svc_offer is None or int(svc_offer.business_id) != int(ctx.business_id):
        return None
    # Fix-g19: horizon/past par check_slots pictures khaali hote hain
    # isliye offer staff_id None aata tha aur int(None) crash hota
    # tha. Staff id asal staff row se pakka karo; row hi na mile to
    # offer mat banao (caller text fallback dega).
    staff_id_offer = await _resolve_offer_staff_id(ctx, offer)
    if staff_id_offer is None:
        return None
    eff_price = svc_offer.offer_price_inr if svc_offer.offer_price_inr is not None else svc_offer.price_inr
    live_price_str = str(int(eff_price)) if eff_price == int(eff_price) else str(eff_price)
    # M6 Step 3: discount offer me price server-side final price hota hai
    # (live price - limit-ke-andar/owner-approved discount). Dono numbers
    # price_outputs me jate hain taaki grounding sach par rahe.
    price_str = str(int(price_override_inr)) if price_override_inr is not None else live_price_str
    extra_outputs = [f"{svc_offer.name} {live_price_str}", f"{svc_offer.name} {price_str}"]
    slot_isos = list(offer.get("next_open_slots") or [])
    if not slot_isos:
        return None
    chosen_iso = slot_isos[0]
    parsed_req = parse_hinglish_datetime(user_message, ctx.now)
    if parsed_req.target_time is not None:
        # MT-01: exact, warna nearest-after (5 manga to 5 ya
        # uske baad ka najdeek) — pehla subah slot kabhi nahi.
        _picked_req = _pick_requested_time_slot(
            slot_isos, parsed_req.target_time
        )
        if _picked_req:
            chosen_iso = _picked_req
    elif parsed_req.daypart:
        # HARD-14: band din par agla open din bhi wahi daypart
        # (shaam manga to shaam slot; na mile to najdeek).
        _dp_iso, _dp_ok = _pick_daypart_slot(slot_isos, parsed_req.daypart)
        if _dp_iso:
            chosen_iso = _dp_iso
            if not _dp_ok:
                _dp_label = _DAYPART_WINDOWS[parsed_req.daypart][2]
                lead_text = (lead_text or "") + (
                    f"{_dp_label} ka slot nahi mila, sabse najdeek "
                    "samay ye hai. "
                )
    chosen_dt = datetime.fromisoformat(chosen_iso)
    chosen_human = format_human_datetime(chosen_dt, ctx.now)
    human_date = offer.get("human_date") or offer.get("target_date", "")
    next_open = offer.get("human_next_open") or offer.get("next_open_date", "")
    human_slots = _human_slots_around(slot_isos, chosen_iso)
    # M6 Step 1: main words bold (WhatsApp *text*); grounding strips the
    # markers before checking numbers, so facts stay verified.
    human_summary = f"*{chosen_human}* *{svc_offer.name}* (*{_price_disp(price_str)}*)"
    # P7 FixFull: booking usi staff ko jayegi jis ka chuna gaya
    # slot hai (slot_staff map); map na mile to offer staff.
    _lang_b = _offer_lang(offer, lang)
    _slot_staff_b = _slot_staff_map(offer, prefer_staff_id=staff_id_offer)
    _owner_b = _slot_owner(_slot_staff_b, chosen_iso, staff_id_offer)
    pending_action = {
        "tool_name": "book_appointment",
        "arguments": {
            "service_id": svc_id_offer,
            "staff_id": _owner_b,
            "starts_at": chosen_iso,
            "idempotency_key": _booking_idem_key(ctx.conversation_id, svc_id_offer, _owner_b, chosen_iso),
        },
        "human_summary": human_summary,
    }
    pending_offer = {
        "service_id": svc_id_offer,
        "service_name": svc_offer.name,
        "price_inr": price_str,
        "date": offer.get("next_open_date"),
        "human_date": next_open,
        "slots": slot_isos,
        "human_slots": human_slots,
        "proposed_starts_at": chosen_iso,
        "staff_id": _owner_b,
        "slot_staff": {iso: _slot_staff_b[iso] for iso in slot_isos if iso in _slot_staff_b},
        # HARD-10: customer ne staff naam se manga tha to wahi
        # bandhan pending me rahega — typed-time par silent
        # switch kabhi nahi, staff_choice aayega.
        "named_staff_id": _safe_int_id(offer.get("named_staff_id")),
        "lang": _lang_b,
        # Fix38 G (g12/g16): pending_action har slot-list offer ke
        # saath pre-armed rehta hai (proposed slot), lekin customer
        # abhi list step par hai. confirm_ready sirf tab True hota
        # hai jab customer slot pakka chun chuka ho (tap / typed
        # match / discount card confirm) — resume/G1 isi se tay
        # karte hain ki Haan/Nahi dikhe ya slot list dobara jaye.
        "confirm_ready": False,
    }
    extra_outputs.append(human_summary)
    reply_text = (
        f"{lead_text or ''}"
        + _lt(
            _lang_b,
            "slots_finished_line" if _is_slots_finished_check(offer) else "closed_day_line",
            date=human_date,
            closed_word=_lt(
                _lang_b, "closed_word_holiday" if offer.get("holiday") else "closed_word"
            ),
            next=next_open,
            slots=", ".join(human_slots),
        )
        + _lt(_lang_b, "confirm_ask", summary=human_summary)
    )
    extra_outputs.append(reply_text)
    return {
        "reply": reply_text,
        "pending_action": pending_action,
        "pending_offer": pending_offer,
        "extra_outputs": extra_outputs,
    }


async def _build_open_day_offer(
    ctx: ToolContext,
    offer: dict[str, Any],
    chosen_iso: str,
    step_no: int,
    lead_text: str | None = None,
    price_override_inr: int | None = None,
    lang: str | None = None,
) -> dict[str, Any] | None:
    """Deterministic open-day offer: requested slot available -> confirm ask.

    Mirrors _build_closed_day_offer for the open-day case. Without this,
    pending_action is only set when the LLM happens to call
    book_appointment; a text-only LLM offer ('slot available hai, book
    kar doon?') leaves no pending state, so the customer's 'kardo'/'haan'
    next turn routes to clarify and the booking never happens. All
    numbers come from the check_slots result and the Service row, so
    grounding stays strict. Returns None if the service is gone.
    """
    svc_id_offer = _safe_int_id(offer.get("service_id"))
    svc_offer = await ctx.db.get(Service, svc_id_offer) if svc_id_offer else None
    # Audit2: confirm card ki service isi business ki ho — dusre
    # business ki service ka naam/price card par kabhi nahi.
    if svc_offer is None or int(svc_offer.business_id) != int(ctx.business_id):
        return None
    # Fix-g19: staff id asal staff row se pakka karo (closed-day
    # builder wala hi niyam) — tool error dict / staff_id echo
    # missing par bhi int(None) kabhi nahi.
    staff_id_offer = await _resolve_offer_staff_id(ctx, offer)
    if staff_id_offer is None:
        return None
    eff_price = svc_offer.offer_price_inr if svc_offer.offer_price_inr is not None else svc_offer.price_inr
    live_price_str = str(int(eff_price)) if eff_price == int(eff_price) else str(eff_price)
    # M6 Step 3: discount final price (server-side) — dekho closed-day builder.
    price_str = str(int(price_override_inr)) if price_override_inr is not None else live_price_str
    extra_outputs = [f"{svc_offer.name} {live_price_str}", f"{svc_offer.name} {price_str}"]
    slot_isos = list(offer.get("slots") or [])
    human_slots = list(offer.get("human_slots") or [])[:4]
    # Fix8 (g19): chosen slot hamesha IST-aware iso me rakho —
    # pending_action starts_at ka instant har raaste par ek hi
    # sach rahe (UTC iso / IST iso / naive wall-time sab yahin
    # normalize hote hain).
    chosen_dt = _iso_to_ist_dt(chosen_iso)
    if chosen_dt is None:
        return None
    chosen_iso = chosen_dt.isoformat()
    chosen_human = format_human_datetime(chosen_dt, ctx.now)
    human_summary = f"*{chosen_human}* *{svc_offer.name}* (*{_price_disp(price_str)}*)"
    # P7 FixFull: pending_action ka staff chune gaye slot ka asal
    # staff hai (slot_staff map), offer ka ek staff nahi — slot
    # jis staff ka hai booking usi ko jayegi.
    _lang_b = _offer_lang(offer, lang)
    _slot_staff_b = _slot_staff_map(offer, prefer_staff_id=staff_id_offer)
    _owner_b = _slot_owner(_slot_staff_b, chosen_iso, staff_id_offer)
    pending_action = {
        "tool_name": "book_appointment",
        "arguments": {
            "service_id": svc_id_offer,
            "staff_id": _owner_b,
            "starts_at": chosen_iso,
            "idempotency_key": _booking_idem_key(ctx.conversation_id, svc_id_offer, _owner_b, chosen_iso),
        },
        "human_summary": human_summary,
    }
    pending_offer = {
        "service_id": svc_id_offer,
        "service_name": svc_offer.name,
        "price_inr": price_str,
        "date": offer.get("target_date"),
        "human_date": offer.get("human_date"),
        "slots": slot_isos,
        "human_slots": human_slots,
        "proposed_starts_at": chosen_iso,
        "staff_id": _owner_b,
        "slot_staff": {iso: _slot_staff_b[iso] for iso in slot_isos if iso in _slot_staff_b},
        # HARD-10: customer ne staff naam se manga tha to wahi
        # bandhan pending me rahega — typed-time par silent
        # switch kabhi nahi, staff_choice aayega.
        "named_staff_id": _safe_int_id(offer.get("named_staff_id")),
        "lang": _lang_b,
        # Fix38 G (g12/g16): list step ka default False hai; tap /
        # typed-match / discount-confirm raaste ise True karte hain.
        "confirm_ready": False,
    }
    extra_outputs.append(human_summary)
    # G3: confirm text me stray "Haan," nahi — seedha sach wala
    # slot + confirm sawal. P4: shabdon ki bhasha customer ki hai.
    reply_text = (
        f"{lead_text or ''}"
        + _lt(_lang_b, "slot_available", summary=human_summary)
        + _lt(_lang_b, "confirm_ask_appointment")
    )
    extra_outputs.append(reply_text)
    return {
        "reply": reply_text,
        "pending_action": pending_action,
        "pending_offer": pending_offer,
        "extra_outputs": extra_outputs,
    }


# --- F-7 multi-service booking builders (2026-12-21) -------------------
# Ek hi appointment samay par back-to-back services: pehli service
# chune hue samay par, baaki uske turant baad. Confirm card me saare
# naam, kul price (0 wala "Free"), kul samay aur ek hi Haan Confirm.
# Booking sirf confirm par book_multi_appointment se banti hai (ek
# transaction — ek fail to koi booking nahi).


def _multi_totals(services: list[Service]) -> tuple[str, int, list[str]]:
    total = sum(float(_svc_price_str(s)) for s in services)
    total_str = str(int(total)) if total == int(total) else str(total)
    total_duration = sum(int(s.duration_min or 0) for s in services)
    return total_str, total_duration, [s.name for s in services]


def _multi_service_lines(services: list[Service]) -> str:
    return "\n".join(
        f"• *{s.name}* — *{_price_disp(_svc_price_str(s))}* ({int(s.duration_min or 0)} min)"
        for s in services
    )


async def _filter_multi_slots(
    ctx: ToolContext,
    slots: list[str],
    *,
    first_service_id: int,
    staff_id: int,
    total_duration: int,
) -> list[str]:
    """Sirf wo start samay jahan KUL duration fit ho aur clash na ho."""
    out: list[str] = []
    for iso in slots:
        dt = _iso_to_ist_dt(iso)
        if dt is None:
            continue
        if await _requested_slot_bookable(
            ctx,
            service_id=int(first_service_id),
            staff_id=int(staff_id),
            req_dt=dt,
            duration_min=int(total_duration),
        ):
            out.append(dt.isoformat())
    return out


def _multi_pending(
    ctx: ToolContext,
    services: list[Service],
    *,
    staff_id: int,
    chosen_iso: str,
    slot_isos: list[str],
    human_slots: list[str],
    date_value: Any,
    human_date: Any,
    lang: str | None = None,
    named_staff_id: int | None = None,
) -> tuple[dict[str, Any], dict[str, Any], str, list[str]]:
    total_str, total_duration, names = _multi_totals(services)
    service_ids = [int(s.id) for s in services]
    chosen_dt = _iso_to_ist_dt(chosen_iso)
    chosen_human = format_human_datetime(chosen_dt, ctx.now) if chosen_dt else ""
    human_summary = (
        f"*{chosen_human}* *{' + '.join(names)}* (*{_price_disp(total_str)}*)"
    )
    pending_action = {
        "tool_name": "book_multi_appointment",
        "arguments": {
            "service_ids": service_ids,
            "staff_id": int(staff_id),
            "starts_at": chosen_dt.isoformat() if chosen_dt else str(chosen_iso),
            "idempotency_key": _multi_idem_key(
                ctx.conversation_id, service_ids, int(staff_id),
                chosen_dt.isoformat() if chosen_dt else str(chosen_iso),
            ),
        },
        "human_summary": human_summary,
    }
    pending_offer = {
        "service_id": service_ids[0],
        "service_ids": service_ids,
        "service_name": " + ".join(names),
        "service_names": names,
        "price_inr": total_str,
        "total_price_inr": total_str,
        "total_duration_min": total_duration,
        "date": date_value,
        "human_date": human_date,
        "slots": slot_isos,
        "human_slots": human_slots,
        "proposed_starts_at": chosen_dt.isoformat() if chosen_dt else str(chosen_iso),
        "staff_id": int(staff_id),
        # Multi slots ek hi staff ke liye kul-fit validate hue
        # hain — har slot ka staff wahi hai (P7 FixFull).
        "slot_staff": {iso: int(staff_id) for iso in slot_isos},
        "named_staff_id": _safe_int_id(named_staff_id),
        "lang": normalize_language(lang),
        "confirm_ready": False,
    }
    extra = [f"{s.name} {_svc_price_str(s)}" for s in services]
    extra.append(f"Total {total_str}")
    extra.append(human_summary)
    return pending_action, pending_offer, human_summary, extra


async def _build_multi_open_day_offer(
    ctx: ToolContext,
    offer: dict[str, Any],
    chosen_iso: str,
    step_no: int,
    lead_text: str | None = None,
    lang: str | None = None,
) -> dict[str, Any] | None:
    """Multi confirm card: saare naam + kul price + kul samay."""
    service_ids = _clean_service_ids(offer.get("service_ids"))
    services = await _load_live_services(ctx, service_ids)
    if len(services) < 2:
        return None
    staff_id_offer = await _resolve_offer_staff_id(ctx, offer)
    if staff_id_offer is None:
        return None
    chosen_dt = _iso_to_ist_dt(chosen_iso)
    if chosen_dt is None:
        return None
    total_str, total_duration, _names = _multi_totals(services)
    _lang_b = _offer_lang(offer, lang)
    pending_action, pending_offer, human_summary, extra = _multi_pending(
        ctx, services,
        staff_id=staff_id_offer,
        chosen_iso=chosen_dt.isoformat(),
        slot_isos=list(offer.get("slots") or []),
        human_slots=list(offer.get("human_slots") or [])[:4],
        date_value=offer.get("target_date"),
        human_date=offer.get("human_date"),
        lang=_lang_b,
        named_staff_id=_safe_int_id(offer.get("named_staff_id")),
    )
    reply_text = (
        f"{lead_text or ''}"
        + _lt(_lang_b, "slot_available", summary=human_summary).rstrip()
        + f"\n{_multi_service_lines(services)}\n"
        f"Total: *{_price_disp(total_str)}* · Kul samay: *{total_duration} min*\n"
        + _lt(_lang_b, "confirm_ask_appointment")
    )
    extra.append(reply_text)
    return {
        "reply": reply_text,
        "pending_action": pending_action,
        "pending_offer": pending_offer,
        "extra_outputs": extra,
    }


async def _build_multi_closed_day_offer(
    ctx: ToolContext,
    offer: dict[str, Any],
    user_message: str,
    step_no: int,
    lead_text: str | None = None,
    lang: str | None = None,
) -> dict[str, Any] | None:
    """Band din par multi offer: agla open din + kul-fit slots."""
    service_ids = _clean_service_ids(offer.get("service_ids"))
    services = await _load_live_services(ctx, service_ids)
    if len(services) < 2:
        return None
    staff_id_offer = await _resolve_offer_staff_id(ctx, offer)
    if staff_id_offer is None:
        return None
    slot_isos = list(offer.get("next_open_slots") or [])
    if not slot_isos:
        return None
    total_str, total_duration, _names = _multi_totals(services)
    chosen_iso = slot_isos[0]
    parsed_req = parse_hinglish_datetime(user_message, ctx.now)
    if parsed_req.target_time is not None:
        _picked_req_m = _pick_requested_time_slot(
            slot_isos, parsed_req.target_time
        )
        if _picked_req_m:
            chosen_iso = _picked_req_m
    elif parsed_req.daypart:
        # HARD-14: kal band (Sunday) ho to agla open din shaam.
        _dp_iso, _dp_ok = _pick_daypart_slot(slot_isos, parsed_req.daypart)
        if _dp_iso:
            chosen_iso = _dp_iso
            if not _dp_ok:
                _dp_label = _DAYPART_WINDOWS[parsed_req.daypart][2]
                lead_text = (lead_text or "") + (
                    f"{_dp_label} ka slot nahi mila, sabse najdeek "
                    "samay ye hai. "
                )
    human_date = offer.get("human_date") or offer.get("target_date", "")
    next_open = offer.get("human_next_open") or offer.get("next_open_date", "")
    human_slots = _human_slots_around(slot_isos, chosen_iso)
    _lang_b = _offer_lang(offer, lang)
    pending_action, pending_offer, human_summary, extra = _multi_pending(
        ctx, services,
        staff_id=staff_id_offer,
        chosen_iso=chosen_iso,
        slot_isos=slot_isos,
        human_slots=human_slots,
        date_value=offer.get("next_open_date"),
        human_date=next_open,
        lang=_lang_b,
        named_staff_id=_safe_int_id(offer.get("named_staff_id")),
    )
    reply_text = (
        f"{lead_text or ''}"
        + _lt(
            _lang_b,
            "slots_finished_line" if _is_slots_finished_check(offer) else "closed_day_line",
            date=human_date,
            closed_word=_lt(
                _lang_b, "closed_word_holiday" if offer.get("holiday") else "closed_word"
            ),
            next=next_open,
            slots=", ".join(human_slots),
        ).rstrip()
        + f"\n{_multi_service_lines(services)}\n"
        f"Total: *{_price_disp(total_str)}* · Kul samay: *{total_duration} min*\n"
        + _lt(_lang_b, "confirm_ask", summary=human_summary)
    )
    extra.append(reply_text)
    return {
        "reply": reply_text,
        "pending_action": pending_action,
        "pending_offer": pending_offer,
        "extra_outputs": extra,
    }


def _draft_snapshot(services: list[Service]) -> list[dict[str, Any]]:
    return [
        {
            "id": int(s.id),
            "name": s.name,
            "price_inr": _svc_price_str(s),
            "duration_min": int(s.duration_min or 0),
        }
        for s in services
    ]


def _draft_context(
    services: list[Service],
    *,
    date_iso: str | None = None,
    time_cand: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Multi draft context: service_ids hi sach hai (order-flow ke
    items pattern jaisa snapshot saath me, resume ke liye)."""
    total_str, _dur, _names = _multi_totals(services)
    return {
        "service_id": int(services[0].id) if services else None,
        "service_ids": [int(s.id) for s in services],
        "chosen": _draft_snapshot(services),
        "total_inr": total_str,
        "date_iso": date_iso,
        "time_cand": time_cand,
    }


async def _addon_choice_context(
    ctx: ToolContext,
    services: list[Service],
    *,
    date_iso: str | None = None,
    time_cand: dict[str, Any] | None = None,
    origin: str | None = None,
) -> dict[str, Any]:
    """Add-on loop context: chuni services + baaki options + Bas row.

    services list worker ki service-list rendering ka sach hai;
    aakhri pseudo row "Bas, aage badho" hai (row_id addon_done —
    worker use wahi id de, warna service_0 tap bhi nodes me done
    hi samjha jata hai).
    """
    chosen_ids = [int(s.id) for s in services]
    options = await _live_service_options(ctx)
    remaining = [o for o in options if int(o["id"]) not in chosen_ids]
    remaining.append(
        {
            "id": 0,
            "name": "Bas, aage badho",
            "price_inr": 0,
            "duration_min": 0,
            "row_id": ADDON_DONE_ROW_ID,
        }
    )
    total_str, _dur, _names = _multi_totals(services)
    return {
        "kind": "addon_choice",
        # g32 (groupC): service-info list tap se khula loop —
        # wahan sawal "book kar doon?" tha, isliye Haan aage
        # badhayega. Multi-booking text se khule loop me origin
        # nahi hota, wahan Haan list dobara hi dega (matrix).
        "origin": origin,
        "service_id": chosen_ids[0] if chosen_ids else None,
        "service_ids": chosen_ids,
        "chosen": _draft_snapshot(services),
        "total_inr": total_str,
        "services": remaining,
        "date_iso": date_iso,
        "time_cand": time_cand,
    }


def _addon_reply(services: list[Service], *, lead: str = "") -> tuple[str, list[str]]:
    total_str, total_duration, names = _multi_totals(services)
    reply = (
        f"{lead}Ab tak: *{' + '.join(names)}* · Total: *{_price_disp(total_str)}*"
        f" · Kul samay: *{total_duration} min*. "
        "Kuch aur add karein? Neeche list se chunein, ya *Bas, aage badho* dabaiye:"
    )
    extra = [f"{s.name} {_svc_price_str(s)}" for s in services]
    extra.append(f"Total {total_str}")
    extra.append(reply)
    return reply, extra


def _is_closed_check(check: dict[str, Any]) -> bool:
    """check_slots ka band-din sach (WS-A: status="closed" + holiday).

    Registry result ke har roop ko pakdo: closed flag, holiday flag,
    availability_status/status/reason me "closed" wala status.
    """
    if check.get("closed") or check.get("holiday"):
        return True
    for key in ("availability_status", "status", "reason"):
        if str(check.get(key) or "") in (
            "closed", "closed_date", "business_closed", "closed_day"
        ):
            return True
    return False


def _is_slots_finished_check(check: dict[str, Any]) -> bool:
    """Khula din, par slot khatam (lead/close/full) — band din nahi.

    Step6-bug1 (25 Dec): 18:43 par Friday khula tha, 30-min lead +
    7 PM close se aaj ka slot bacha nahi, bot ne "band hai" kaha.
    Registry ab slots_finished alag bhejta hai; wording sach wali
    hogi, offer (kal ke slot) waisa hi jayega.
    """
    if check.get("slots_finished"):
        return True
    return str(check.get("availability_status") or check.get("status") or "") == "no_slots"


def _needs_next_day_offer(check: dict[str, Any]) -> bool:
    """Agla-din offer kab bane: asal band din YA slot khatam."""
    return _is_closed_check(check) or _is_slots_finished_check(check)


async def _multi_slot_offer(
    ctx: ToolContext,
    *,
    service_ids: list[int],
    target_date: Any,
    time_cand: dict[str, Any] | None,
    explicit_time: bool,
    slot_ask: bool,
    user_message: str,
    step_no: int,
    lead_text: str | None = None,
) -> dict[str, Any] | None:
    """Multi draft ke liye deterministic slot offer (branch-2 ka multi roop).

    Slots pehli service ke check_slots se aate hain, phir kul
    duration fit/clash se filter hote hain. Typed samay grid se
    bahar ho par kul-fit bookable ho to wahi samay confirm card
    banta hai (F-6 wala hi sach). Return None jab multi na bane
    (service gayab/duration nahi) — caller single raaste par jayega.
    """
    services = await _load_live_services(ctx, service_ids)
    if len(services) < 2:
        return None
    total_str, total_duration, names = _multi_totals(services)
    if total_duration <= 0:
        return None
    first_id = int(services[0].id)
    check_outputs: list[str] = []
    check_events: list[dict[str, Any]] = []

    async def _check(args: dict[str, Any], summary: str) -> dict[str, Any]:
        nonlocal step_no
        res = await execute_tool(
            ctx, role="booking", step_no=step_no, tool_name="check_slots",
            raw_args=args, confirmed=False,
        )
        step_no += 1
        check_outputs.append(json.dumps(res, ensure_ascii=False))
        if res.get("human_summary"):
            check_outputs.append(str(res["human_summary"]))
        check_events.append(
            {"tool": "check_slots", "status": "done" if res.get("ok") else "error", "summary": summary}
        )
        return res

    def _out(reply, *, reply_kind=None, pending_action=None, pending_offer=None, context=None, extra=None):
        return {
            "reply": reply,
            "reply_kind": reply_kind,
            "pending_action": pending_action,
            "pending_offer": pending_offer,
            "context": context,
            "extra": list(extra or []),
            "check_outputs": check_outputs,
            "check_events": check_events,
            "step_no": step_no,
        }

    named_id = await _named_staff_id(ctx, user_message)
    check_args: dict[str, Any] = {"service_id": first_id, "target_date": target_date.isoformat()}
    named_name: str | None = None
    if named_id is not None:
        named_obj = await ctx.db.get(Staff, int(named_id))
        named_name = named_obj.name if named_obj else None
        if named_name:
            check_args["staff_name"] = named_name
        else:
            check_args["staff_id"] = named_id
    check = await _check(check_args, "multi picker slots")
    check = {**check, "named_staff_id": named_id}
    status = str(check.get("availability_status") or "")
    names_joined = " + ".join(names)
    # Step 7 regression fix (26 Dec): lead_text discount card hai —
    # har raaste par reply ke saath jayega. Pehle sirf open-day
    # builder ko milta tha; band din (Sunday) par closed-day offer
    # card bina banta tha aur matrix addon_choice discount cell
    # girta tha. Card girna kabhi nahi chahiye.
    _lead_m = lead_text or ""
    if status in ("horizon_exceeded", "past_date", "staff_not_found"):
        nearest_h = str(check.get("human_nearest_bookable_date") or "")
        if status == "horizon_exceeded":
            # Audit-2 (14): door ki date par ek saaf jawab —
            # nearest date/slot offer ka uljha mix nahi.
            reply_h = _lead_m + horizon_reply(
                str(check.get("human_date") or ""), check.get("horizon_days")
            )
            return _out(
                reply_h,
                context=_draft_context(services, time_cand=time_cand),
                extra=[f"{names_joined} {total_str}", reply_h],
            )
        elif status == "past_date":
            lead_h = f"*{check.get('human_date')}* beet chuka hai. Sabse najdeek bookable date *{nearest_h}* hai. "
        else:
            avail_names = ", ".join(str(s.get("staff_name")) for s in list(check.get("available_staff") or []))
            lead_h = f"Maafi, ye staff nahi mila. Available staff: {avail_names}. "
        reply_h = _lead_m + lead_h + f"*{names_joined}* ke liye wahi date pakki karoon?"
        ctx_h = _draft_context(services, time_cand=time_cand)
        if check.get("nearest_bookable_date"):
            ctx_h["date_iso"] = str(check["nearest_bookable_date"])
        return _out(reply_h, context=ctx_h, extra=[f"{names_joined} {total_str}", reply_h])

    staff_id = await _resolve_offer_staff_id(ctx, check)
    if staff_id is None:
        return None
    if check.get("ok") and _needs_next_day_offer(check) and check.get("next_open_slots"):
        next_slots = await _filter_multi_slots(
            ctx, list(check.get("next_open_slots") or []),
            first_service_id=first_id, staff_id=staff_id, total_duration=total_duration,
        )
        if next_slots:
            built = await _build_multi_closed_day_offer(
                ctx,
                {**check, "service_id": first_id, "service_ids": service_ids, "staff_id": staff_id, "next_open_slots": next_slots},
                user_message, step_no, lead_text=_lead_m or None,
                lang=detect_language(user_message),
            )
            if built is not None:
                return _out(
                    built["reply"], reply_kind="slot_list",
                    pending_action=built["pending_action"], pending_offer=built["pending_offer"],
                    extra=built["extra_outputs"],
                )
        reply_f = _lead_m + f"Maafi, *{_human_date_label(target_date, ctx.now)}* ko *{names_joined}* ke liye samay nahi mil raha. Koi aur din bata dijiye?"
        return _out(reply_f, context=_draft_context(services, time_cand=time_cand), extra=[reply_f])

    if not (check.get("ok") and check.get("slots")):
        reply_f = _lead_m + f"Maafi, *{_human_date_label(target_date, ctx.now)}* ko *{names_joined}* ke saare slots full hain. Koi aur din bata dijiye?"
        return _out(reply_f, context=_draft_context(services, time_cand=time_cand), extra=[reply_f])

    raw_slots = list(check["slots"])
    human_by_iso = {
        str(iso): str(h)
        for iso, h in zip(raw_slots, list(check.get("human_slots") or []))
    }
    slots = await _filter_multi_slots(
        ctx, raw_slots, first_service_id=first_id, staff_id=staff_id,
        total_duration=total_duration,
    )
    if not slots:
        reply_f = _lead_m + f"Maafi, *{_human_date_label(target_date, ctx.now)}* ko *{names_joined}* ke liye kul {total_duration} min ka samay nahi mil raha. Koi aur din bata dijiye?"
        return _out(reply_f, context=_draft_context(services, time_cand=time_cand), extra=[reply_f])

    chosen = slots[0]
    exact = False
    lead = None
    if time_cand is None:
        # HARD-14: "tomorrow evening" — shaam ka pehla slot
        # proposed hoga, subah ka pehla slot chupchaap nahi.
        # Shaam slot na mile to najdeek + sach wala lead.
        _dp_multi = parse_hinglish_datetime(user_message, ctx.now).daypart
        if _dp_multi:
            _dp_iso, _dp_ok = _pick_daypart_slot(slots, _dp_multi)
            if _dp_iso:
                chosen = _dp_iso
            if not _dp_ok:
                _dp_label = _DAYPART_WINDOWS[_dp_multi][2]
                lead = (
                    f"{_dp_label} ka slot nahi mila, sabse najdeek "
                    "samay ye hai. "
                )
    offer_check = {**check, "slots": slots, "staff_id": staff_id,
                   "human_slots": [human_by_iso.get(i, "") for i in slots]}
    if time_cand is not None:
        matches = _match_typed_time(slots, time_cand)
        if len(matches) == 1:
            chosen = matches[0]
            exact = True
        elif len(matches) > 1:
            built = await _build_multi_open_day_offer(
                ctx, {**offer_check, "service_id": first_id, "service_ids": service_ids},
                slots[0], step_no, lang=detect_language(user_message),
            )
            if built is not None:
                labels = sorted({datetime.fromisoformat(i).astimezone(IST).strftime("%I:%M %p").lstrip("0") for i in matches})
                reply_c = _lead_m + f"Aap *{labels[0]}* bol rahe hain ya *{labels[-1]}*? Neeche se chunein:"
                return _out(
                    reply_c, reply_kind="time_choice",
                    pending_action=built["pending_action"],
                    pending_offer={**built["pending_offer"], "time_choices": labels},
                    extra=built["extra_outputs"] + [reply_c],
                )
        else:
            req_dt = _resolve_requested_dt(target_date, time_cand)
            primary_staff = int(named_id) if named_id is not None else int(staff_id)
            direct_ok = False
            if req_dt is not None and primary_staff:
                direct_ok = await _requested_slot_bookable(
                    ctx, service_id=first_id, staff_id=primary_staff,
                    req_dt=req_dt, duration_min=total_duration,
                )
            if direct_ok and req_dt is not None:
                chosen = req_dt.isoformat()
                exact = True
                slots = sorted(set(slots + [chosen]), key=lambda i: datetime.fromisoformat(i))
                offer_check = {**offer_check, "slots": slots, "staff_id": primary_staff}
            else:
                alt_found = None
                if named_id is None and req_dt is not None:
                    staff_rows = (
                        await ctx.db.execute(
                            select(Staff.id)
                            .where(Staff.business_id == ctx.business_id, Staff.active.is_(True))
                            .order_by(Staff.id)
                        )
                    ).scalars().all()
                    for sid in staff_rows:
                        if int(sid) == int(staff_id):
                            continue
                        alt = await _check(
                            {"service_id": first_id, "target_date": target_date.isoformat(), "staff_id": int(sid)},
                            "multi picker alt staff",
                        )
                        if not (alt.get("ok") and not _needs_next_day_offer(alt)):
                            continue
                        alt_slots = await _filter_multi_slots(
                            ctx, list(alt.get("slots") or []),
                            first_service_id=first_id, staff_id=int(sid),
                            total_duration=total_duration,
                        )
                        m3 = _match_typed_time(alt_slots, time_cand)
                        if len(m3) == 1:
                            alt_found = ({**alt, "slots": alt_slots, "staff_id": int(sid)}, m3[0])
                            break
                        if await _requested_slot_bookable(
                            ctx, service_id=first_id, staff_id=int(sid),
                            req_dt=req_dt, duration_min=total_duration,
                        ):
                            alt_iso = req_dt.isoformat()
                            alt_found = (
                                {**alt, "slots": sorted(set(alt_slots + [alt_iso]), key=lambda i: datetime.fromisoformat(i)), "staff_id": int(sid)},
                                alt_iso,
                            )
                            break
                if alt_found is not None:
                    offer_check, chosen = alt_found
                    offer_check = {**offer_check, "service_id": first_id, "service_ids": service_ids}
                    slots = list(offer_check.get("slots") or slots)
                    exact = True
                elif named_id is not None:
                    # Named staff busy: silent switch kabhi nahi —
                    # wahi staff ka najdeek slot + sach wala lead.
                    lead = (
                        f"Maafi, *{named_name or 'Staff'}* ke saath "
                        f"*{time_cand['hour12']}:{int(time_cand['minute']):02d}* ka slot bhara hai. "
                    )
                    after = [i for i in slots if req_dt is not None and (_iso_to_ist_dt(i) or req_dt) >= req_dt]
                    chosen = after[0] if after else slots[-1]
                else:
                    if req_dt is not None and req_dt <= ctx.now:
                        lead = f"*{format_human_datetime(req_dt, ctx.now)}* beet chuka hai — aage ke slots ye hain. "
                    else:
                        lead = f"Maafi, *{time_cand['hour12']}:{int(time_cand['minute']):02d}* ka slot in services ke liye available nahi hai. "
                    after = [i for i in slots if req_dt is not None and (_iso_to_ist_dt(i) or req_dt) >= req_dt]
                    chosen = after[0] if after else slots[-1]
    built = await _build_multi_open_day_offer(
        ctx, {**offer_check, "service_id": first_id, "service_ids": service_ids},
        chosen, step_no, lead_text=(lead_text or "") + (lead or ""),
        lang=detect_language(user_message),
    )
    if built is None:
        return None
    confirm_ready = bool(exact and explicit_time and not slot_ask)
    pending_offer = built["pending_offer"]
    if confirm_ready:
        pending_offer = {**pending_offer, "confirm_ready": True}
    return _out(
        built["reply"],
        reply_kind="confirm" if confirm_ready else "slot_list",
        pending_action=built["pending_action"],
        pending_offer=pending_offer,
        extra=built["extra_outputs"],
    )


# --- Slot/Service Picker fix (2026-12-20): typed time + service list ---
_HINDI_HOUR_WORDS = {
    "ek": 1, "do": 2, "teen": 3, "char": 4, "paanch": 5, "chhe": 6,
    "saat": 7, "aath": 8, "nau": 9, "das": 10, "gyarah": 11, "barah": 12,
}
_TYPED_TIME_RE = re.compile(
    r"\b(\d{1,2})(?::(\d{0,2}))?\s*(am|pm|baje)?\b"
)
_TYPED_TIME_WORD_RE = re.compile(
    r"\b(ek|do|teen|char|paanch|chhe|saat|aath|nau|das|gyarah|barah)\s*baje\b"
)


def _parse_typed_time(text: str) -> dict[str, Any] | None:
    """Customer ke type kiye time ko pakdo (G5/G14 parser pack).

    "11:", "11.30", "saade gyarah", "paune chaar", "dedh baje",
    "12 baje" (dopahar), Devanagari digits — sab slots.py ke
    parse_time_phrase se. Return {hour12, minute, ampm}: ampm sirf
    tab pakka jab marker bola gaya ho ya 12/0 wala case ho; warna
    offered slots hi AM/PM tay karte hain (_match_typed_time).
    """
    low = " ".join(normalize_digits(text or "").lower().split())
    if not low:
        return None
    # Audit-2 (13): galat samay ("25 baje") typed-time kabhi nahi
    # banta — purane offered slot se chupchaap match nahi hoga.
    # Saaf error wala jawab booking guard invalid_time se deta hai.
    # "25 baje nahi, 4 baje" sudhra hua hai, slots signal use
    # galat nahi maanta, isliye 4 baje wala raasta waisa hi hai.
    if invalid_time_phrase(low) is not None:
        return None
    # Negation: "4 baje nahi, 5 baje" me chuna gaya samay "nahi" ke
    # BAAD wala hai; pehle wala radd hai.
    if "nahi" in low:
        _after_nahi = low.rsplit("nahi", 1)[-1]
        _t_after, _dp_after = parse_time_phrase(_after_nahi)
        if _t_after is not None:
            parsed_time, daypart = _t_after, _dp_after or parse_time_phrase(low)[1]
            hour12 = parsed_time.hour % 12 or 12
            explicit = daypart is not None or bool(re.search(r"\b(am|pm)\b", low))
            if parsed_time.hour == 12:
                ampm = "pm"
            elif parsed_time.hour == 0:
                ampm = "am"
            elif explicit:
                ampm = "pm" if parsed_time.hour >= 12 else "am"
            else:
                ampm = None
            return {"hour12": hour12, "minute": parsed_time.minute, "ampm": ampm}
    parsed_time, daypart = parse_time_phrase(low)
    if parsed_time is None:
        return None
    hour12 = parsed_time.hour % 12 or 12
    explicit = daypart is not None or bool(re.search(r"\b(am|pm)\b", low))
    if parsed_time.hour == 12:
        ampm: str | None = "pm"
    elif parsed_time.hour == 0:
        ampm = "am"
    elif explicit:
        ampm = "pm" if parsed_time.hour >= 12 else "am"
    else:
        ampm = None
    return {"hour12": hour12, "minute": parsed_time.minute, "ampm": ampm}


def _match_typed_time(slots: list[str], cand: dict[str, Any]) -> list[str]:
    """Typed time ko offered slots se milao (AM/PM offered set se)."""
    hour12 = int(cand["hour12"])
    minute = int(cand["minute"])
    ampm = cand.get("ampm")
    matches: list[str] = []
    for iso in slots:
        dt = _iso_to_ist_dt(iso)
        if dt is None:
            continue
        if ampm:
            want24 = (hour12 % 12) + (12 if ampm == "pm" else 0)
            ok = dt.hour == want24 and dt.minute == minute
        else:
            ok = (dt.hour % 12 or 12) == hour12 and dt.minute == minute
        if ok:
            matches.append(iso)
    return matches


def _resolve_requested_dt(target_date: Any, cand: dict[str, Any] | None) -> datetime | None:
    """Typed time candidate ko asal IST datetime me badlo.

    AM/PM pakka na ho to parser wala niyam (slots._apply_daypart):
    12 -> 12, 1-7 -> dopahar/shaam (+12), 8-11 -> subah. Pehle
    branch2 else-path ampm=None par ghanta seedha AM maan leta
    tha — "5 baje" ka req_dt 05:00 ban jata tha aur nearest-slot
    hisaab din ke pehle slot (10:00) par gir jata tha (g13).
    """
    if target_date is None or not cand:
        return None
    try:
        hour12 = int(cand["hour12"])
        minute = int(cand["minute"])
    except (KeyError, TypeError, ValueError):
        return None
    ampm = cand.get("ampm")
    if ampm == "pm":
        hour24 = (hour12 % 12) + 12
    elif ampm == "am":
        hour24 = hour12 % 12
    elif hour12 == 12:
        hour24 = 12
    elif 1 <= hour12 <= 7:
        hour24 = hour12 + 12
    else:
        hour24 = hour12
    return datetime.combine(target_date, datetime.min.time(), tzinfo=IST).replace(
        hour=hour24, minute=minute
    )


async def _requested_slot_bookable(
    ctx: ToolContext,
    *,
    service_id: int,
    staff_id: int,
    req_dt: datetime,
    duration_min: int | None = None,
) -> bool:
    """Maanga gaya samay asal me bookable hai kya (grid se pare bhi).

    check_slots ke slots fixed 30-min grid par bante hain (WS-A) —
    grid se bahar ka samay (17:15 jaisa) bhi bookable ho sakta hai
    jab service band hone se pehle poori ho aur koi booking
    takraye nahi. Typed-time booking grid enforce nahi karta:
    sirf working-hours + overlap validation hoti hai.
    Yahan wahi sach check hota hai jo book_appointment confirm
    par dobara check karega: lead-time, chhutti wala din nahi,
    din ke bounds + breaks, service-fit, past nahi, aur us
    staff ki confirmed booking se overlap nahi — card aisa
    samay nahi dega jo Haan par fail ho.
    """
    if req_dt <= ctx.now:
        return False
    svc = await ctx.db.get(Service, int(service_id))
    staff = await ctx.db.get(Staff, int(staff_id))
    biz = await ctx.db.get(Business, ctx.business_id)
    if svc is None or staff is None or biz is None:
        return False
    # Audit2: service/staff isi business ke hon, warna bookable nahi.
    if int(svc.business_id) != int(ctx.business_id) or int(staff.business_id) != int(
        ctx.business_id
    ):
        return False
    # P7: staff ye service karta hi nahi to samay bookable nahi —
    # card aisa samay nahi dega jo Haan par booking guard se fail ho.
    if not await staff_eligible_for_service(
        ctx.db,
        business_id=ctx.business_id,
        staff_id=int(staff_id),
        service_id=int(service_id),
    ):
        return False
    # F-7 multi: duration_min override = saari services ka kul samay;
    # fit/overlap wahi sach hai jo book_multi_appointment confirm par
    # dobara check karega (ek hi helper, duplicate logic nahi).
    _dur = int(duration_min) if duration_min else int(svc.duration_min or 0)
    if _dur <= 0:
        return False
    bset = _booking_settings(biz)
    if req_dt < ctx.now + timedelta(minutes=bset["min_lead_minutes"]):
        return False
    if req_dt.date().isoformat() in bset["closed_dates"]:
        return False
    parsed = parse_day_window(staff.working_hours, req_dt.date(), biz.timezone)
    if parsed is None:
        return False
    day_start, day_end, breaks = parsed
    req_end = req_dt + timedelta(minutes=_dur)
    if req_dt < day_start or req_end > day_end:
        return False
    if any(overlaps(req_dt, req_end, bs, be) for bs, be in breaks):
        return False
    clash = (
        await ctx.db.execute(
            select(Appointment.id)
            .where(
                Appointment.staff_id == int(staff_id),
                Appointment.status == "confirmed",
                Appointment.starts_at < req_end,
                Appointment.ends_at > req_dt,
            )
            .limit(1)
        )
    ).scalars().first()
    return clash is None


def _human_date_label(target_date: Any, now: datetime) -> str:
    today = now.astimezone(IST).date()
    delta = (target_date - today).days
    rel = {0: "aaj", 1: "kal", 2: "parso"}.get(delta)
    base = f"{target_date.day} {target_date.strftime('%b')}"
    return f"{rel}, {base}" if rel else base


def _unit_suffix(svc: Service) -> str:
    """G15: price ke saath unit sach (per kg / packet) table se."""
    unit = (getattr(svc, "unit_label", None) or "").strip()
    return f" ({unit})" if unit else ""


_ORDINAL_WORDS = {
    "pehla": 0, "pehli": 0, "first": 0, "1st": 0,
    "dusra": 1, "dusri": 1, "second": 1, "2nd": 1,
    "teesra": 2, "teesri": 2, "third": 2, "3rd": 2,
    "chautha": 3, "fourth": 3, "4th": 3,
    "paanchva": 4, "fifth": 4, "5th": 4,
}


# Samay/tareekh wale shabd ke andar ka ank list-choice number nahi hota.
# Bug (matrix, 22 Dec): list khuli ho aur customer bole "dopahar 1 baje"
# to "1" pehla option ban jata tha -> galat booking par cancel confirm.
_MONTHS_RE = (
    r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*"
)
_TIME_DATE_TOKEN_RE = re.compile(
    r"\b\d{1,2}(?::\d{2})?\s*(?:baje|bje|bajey|am|pm|a\.m\.|p\.m\.|o'?clock)\b"
    r"|\b\d{1,2}:\d{2}\b"
    r"|\b(?:subah|savere|dopahar|dophar|shaam|sham|raat|morning|afternoon|evening|night)\s+\d{1,2}\b"
    rf"|\b\d{{1,2}}\s*{_MONTHS_RE}\b"
    rf"|\b{_MONTHS_RE}\s*\d{{1,2}}\b"
    r"|\b\d{1,2}\s*(?:tarikh|tareekh|date)\b"
)


def _strip_time_date_tokens(low: str) -> str:
    """Samay/tareekh ke ank hata do, taaki wo option number na ban jayein."""
    return _TIME_DATE_TOKEN_RE.sub(" ", low)


def _choice_from_text(
    text: str, options: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """List choice parse karo: number ("2"), ordinal ("dusra wala"),
    service/staff naam, ya appointment id. Sirf diye gaye options
    me se hi chuna jata hai (server-side list hi sach hai)."""
    low = " ".join(normalize_digits(text or "").lower().split())
    if not low or not options:
        return None
    m = re.search(r"\b(\d{1,2})\b", _strip_time_date_tokens(low))
    # Appointment id seedha bola ho to wahi option (apni list se).
    for opt in options:
        aid = _safe_int_id(opt.get("appointment_id"))
        if aid is not None and re.search(rf"\b{aid}\b", low):
            return opt
    for word, idx in _ORDINAL_WORDS.items():
        if re.search(rf"\b{word}\b", low) and idx < len(options):
            return options[idx]
    if "aakhri" in low or "last" in low:
        return options[-1]
    if m:
        n = int(m.group(1))
        if 1 <= n <= len(options):
            return options[n - 1]
    for opt in options:
        for key in ("service_name", "staff_name", "name"):
            val = str(opt.get(key) or "").lower()
            # C-13: naam poora shabd mile tabhi choice ("suraj" par
            # Raj wala option kabhi nahi chuna jayega).
            if val and _word_match(val, low):
                return opt
        label = str(opt.get("label") or "").lower()
        if label and label in low:
            return opt
    return None


def _pending_resume_reply(state: AgentState) -> tuple[str, str | None, list[str]] | None:
    """G13: greeting/fragment par contextual resume (pending item ka
    naam lekar). Return (reply, reply_kind, price_sources) ya None
    jab koi pending state na ho. State yahan badalta nahi — caller
    pendings waisi ki waisi lautata hai, koi write nahi hota.
    """
    pending_action = state.get("pending_action") or {}
    pending_offer = state.get("pending_offer") or {}
    pending_order = state.get("pending_order") or {}
    discount = state.get("discount_context") or {}
    context = state.get("pending_booking_context") or {}
    marker = state.get("pending_booking_service") or {}

    # Fix38 G (g12/g16): pending_action slot-list offer ke saath bhi
    # pre-armed rehta hai (proposed slot). Confirm resume sirf tab
    # jab customer slot pakka chun chuka ho (confirm_ready) ya
    # action booking-slot wala na ho (cancel/reschedule). List step
    # par resume slot list hi dobara bhejta hai.
    _confirm_step = bool(pending_action) and (
        not pending_offer
        or bool(pending_offer.get("confirm_ready"))
        or str(pending_action.get("tool_name") or "") not in ("book_appointment", "book_multi_appointment")
    )
    if _confirm_step:
        summary = str(pending_action.get("human_summary") or "")
        if summary:
            reply = _lt(_lang(state), "booking_paused", summary=summary)
            _src_c = [summary, reply]
            if pending_offer.get("final_price_inr") is not None:
                # Discount confirm step par resume me card dobara
                # dikhta hai — keemat ka sach resume par bhi rahe.
                _svc_c = str(pending_offer.get("service_name") or "Service")
                _live_c = int(pending_offer.get("live_price_inr") or pending_offer.get("price_inr") or 0)
                _disc_c = int(pending_offer.get("discount_inr") or 0)
                _final_c = int(pending_offer.get("final_price_inr") or 0)
                reply = _discount_card_lines(_svc_c, _live_c, _disc_c, _final_c) + reply
                _src_c = _discount_price_sources(_svc_c, _live_c, _disc_c, _final_c) + _src_c + [reply]
            return reply, "confirm", _src_c
    if pending_offer:
        svc_name = str(pending_offer.get("service_name") or "Service")
        human_date = str(pending_offer.get("human_date") or "")
        price = str(pending_offer.get("price_inr") or "")
        reply = (
            f"Aap *{svc_name}*"
            + (f" (*{_price_disp(price)}*)" if price else "")
            + (f" ke liye *{human_date}* ke slots dekh rahe the" if human_date else " ke slots dekh rahe the")
            + " — kaunsa time pakka karoon? Neeche se chunein:"
        )
        sources = [f"{svc_name} {price}"] if price else []
        if pending_offer.get("final_price_inr") is not None:
            _live_o = int(pending_offer.get("live_price_inr") or price or 0)
            _disc_o = int(pending_offer.get("discount_inr") or 0)
            _final_o = int(pending_offer.get("final_price_inr") or 0)
            reply = _discount_card_lines(svc_name, _live_o, _disc_o, _final_o) + reply
            sources.extend(_discount_price_sources(svc_name, _live_o, _disc_o, _final_o))
        return reply, "slot_list", sources + [reply]
    if pending_order:
        items = list(pending_order.get("items") or [])
        names = ", ".join(f"*{it.get('name')}*" for it in items if it.get("name"))
        total = str(pending_order.get("total_inr") or "")
        _od = int(pending_order.get("discount_inr") or 0)
        _live_t = str(pending_order.get("live_total_inr") or total)
        reply = (
            f"Aapka order yahin rakha hai: {names}"
            + (f" · *Total: {_price_disp(total)}*" if total else "")
            + ". Pakka karna ho to *Order confirm* bol dijiye, "
            "ya kuch badalna ho to bata dijiye."
        )
        sources = [f"{it.get('name')} {it.get('price_inr')}" for it in items]
        if total:
            sources.append(f"Total {total}")
        if _od:
            # Discounted order resume par card dobara dikhta hai —
            # Total/Discount/Actual teeno server numbers se.
            reply = (
                f"Aapka order yahin rakha hai: {names}\n"
                f"Total price: *{_price_disp(_live_t)}*\n"
                f"Discount: *₹{_fmt_inr(str(_od))}*\n"
                f"Actual price: *{_price_disp(total)}*\n"
                "Pakka karna ho to *Order confirm* bol dijiye, "
                "ya kuch badalna ho to bata dijiye."
            )
            sources.extend(
                _order_discount_sources(items, int(float(_live_t or 0)), _od, int(float(total or 0)))
            )
        return reply, None, sources + [reply]
    if discount.get("final_price_inr") is not None:
        svc_name = str(discount.get("service_name") or "Service")
        live = int(discount.get("price_inr") or 0)
        disc = int(discount.get("discount_inr") or 0)
        final = int(discount.get("final_price_inr") or 0)
        reply = (
            "Aapka discount card yahin hai:\n"
            + _discount_card_lines(svc_name, live, disc, final)
            + "Is price par booking pakki karoon? Din aur time bata dijiye."
        )
        return reply, None, _discount_price_sources(svc_name, live, disc, final) + [reply]
    if context:
        if context.get("kind") == "booking_choice":
            options = list(context.get("options") or [])
            lines = "\n".join(
                f"{i + 1}. *{o.get('service_name')}* — *{o.get('human')}* (Appointment ID: {o.get('appointment_id')})"
                for i, o in enumerate(options)
            )
            action = "cancel" if context.get("action") == "cancel" else "reschedule"
            reply = f"Aapki bookings ye hain:\n{lines}\nKaunsi booking {action} karoon? Number likh dijiye:"
            sources = [f"Appointment ID {o.get('appointment_id')} {o.get('human')}" for o in options]
            return reply, "booking_list", sources + [reply]
        if context.get("kind") == "staff_choice":
            options = list(context.get("options") or [])
            lines = "\n".join(f"{i + 1}. {o.get('label')}" for i, o in enumerate(options))
            reply = f"Aapke paas ye options hain:\n{lines}\nKaunsa chunein? Naam ya number likh dijiye:"
            return reply, "staff_choice", [reply]
        if context.get("kind") == "reschedule_target":
            reply = (
                f"Aapki booking (Appointment ID: {context.get('appointment_id')}) "
                "reschedule karni hai — kaun se din aur kitne baje par karoon?"
            )
            return reply, None, [f"Appointment ID {context.get('appointment_id')}", reply]
        # F-7: add-on loop resume — wahi list dobara, greeting sawal
        # kabhi nahi, chuni hui services naam ke saath.
        if context.get("kind") == "addon_choice":
            chosen = list(context.get("chosen") or [])
            names = " + ".join(f"*{c.get('name')}*" for c in chosen if c.get("name"))
            total = str(context.get("total_inr") or "")
            reply = (
                f"Aap {names} chune hue hain"
                + (f" · Total: *{_price_disp(total)}*" if total else "")
                + ". Kuch aur add karein? Neeche list se chunein, ya *Bas, aage badho* dabaiye:"
            )
            sources = [f"{c.get('name')} {c.get('price_inr')}" for c in chosen]
            if total:
                sources.append(f"Total {total}")
            sources += [
                f"{o.get('name')} {o.get('price_inr')}"
                for o in list(context.get("services") or [])
                if o.get("name") and int(o.get("id") or 0)
            ]
            return reply, "service_list", sources + [reply]
        # F-7: multi draft (add-on band, din baki) resume.
        _draft_ids_r = _clean_service_ids(context.get("service_ids"))
        if len(_draft_ids_r) > 1:
            chosen = list(context.get("chosen") or [])
            names = " + ".join(f"*{c.get('name')}*" for c in chosen if c.get("name"))
            total = str(context.get("total_inr") or "")
            reply = (
                f"Aapki booking me {names} hai"
                + (f" · Total: *{_price_disp(total)}*" if total else "")
                + " — kaun se din aur kitne baje ka appointment book karoon?"
            )
            sources = [f"{c.get('name')} {c.get('price_inr')}" for c in chosen]
            if total:
                sources.append(f"Total {total}")
            return reply, None, sources + [reply]
        services = list(context.get("services") or [])
        if services:
            human_d = str(context.get("human_date") or "")
            reply = (
                (f"*{human_d}* ke liye kaunsi service chahiye? Neeche list se chunein:" if human_d
                 else "Kaunsi service chahiye? Neeche list se chunein:")
            )
            sources = [f"{o.get('name')} {o.get('price_inr')}" for o in services]
            return reply, "service_list", sources + [reply]
        if context.get("service_id"):
            # g32/matrix (2026-12-21): service ka naam jawab me —
            # marker hai to wahi sach (naam + price), warna generic.
            _mname = str(marker.get("service_name") or "")
            if _mname:
                _mprice = str(marker.get("price_inr") or "")
                reply = (
                    f"*{_mname}*"
                    + (f" (*{_price_disp(_mprice)}*)" if _mprice else "")
                    + " ke liye kaun se din aur kitne baje ka appointment book karoon?"
                )
                sources = [f"{_mname} {_mprice}"] if _mprice else []
                return reply, None, sources + [reply]
            reply = "Aapki booking aadhi bani hai — kaun se din aur kitne baje ka appointment book karoon?"
            return reply, None, [reply]
    if marker:
        svc_name = str(marker.get("service_name") or "Service")
        price = str(marker.get("price_inr") or "")
        reply = (
            f"*{svc_name}*"
            + (f" (*{_price_disp(price)}*)" if price else "")
            + " ke liye kaun se din aur kitne baje ka appointment book karoon?"
        )
        sources = [f"{svc_name} {price}"] if price else []
        return reply, None, sources + [reply]
    return None


async def _live_service_options(ctx: ToolContext) -> list[dict[str, Any]]:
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
    options: list[dict[str, Any]] = []
    for svc in rows:
        if not svc.name:
            continue
        eff = svc.offer_price_inr if svc.offer_price_inr is not None else svc.price_inr
        options.append(
            {
                "id": int(svc.id),
                "name": svc.name,
                "price_inr": int(eff),
                "duration_min": int(svc.duration_min or 0),
            }
        )
    return options


async def _handle_slot_tap(
    ctx: ToolContext,
    state: AgentState,
    step_no: int,
    jtag: str,
) -> dict[str, Any]:
    """M6 Step 1: interactive-list slot tap, re-validated server-side.

    Tap par bharosa nahi, DB par bharosa (hack pass): the tapped row id is
    only a pointer. The slot must (1) parse, (2) be one of the slots this
    conversation was actually offered (pending_offer lives in this
    customer's checkpointed state), (3) still be free in a FRESH
    check_slots call, and (4) not be in the past. All four pass -> the
    existing confirm flow (pending_action + Haan/Nahi). Anything fails ->
    fresh slots are offered instead; a tap never books directly.
    """
    tap_id = state.get("slot_tap_id")
    parsed = parse_slot_row_id(tap_id)
    pending_offer = state.get("pending_offer") or {}
    service_id = pending_offer.get("service_id") or await _resolve_prefetch_service_id(ctx, state)
    if parsed is None or service_id is None:
        print(f"{jtag}slot_tap invalid id={tap_id!r} service={service_id}", flush=True)
        return {
            "reply": (
                "Maafi, ye slot samajh nahi aaya. Kripya din aur time "
                "likh kar bhej dijiye, main slots check kar deta hoon."
            ),
            "pending_action": state.get("pending_action"),
            "pending_offer": state.get("pending_offer"),
            "reply_kind": None,
            "extra_outputs": [],
            "tool_json": None,
            "human_summary": None,
            "status": "error",
        }
    target_date, target_time, staff_id = parsed

    def _matches(iso: str) -> bool:
        try:
            dt = datetime.fromisoformat(iso).astimezone(IST)
        except ValueError:
            return False
        return dt.date() == target_date and (dt.hour, dt.minute) == (
            target_time.hour,
            target_time.minute,
        )

    offer_staff = pending_offer.get("staff_id")
    _matched_iso = next(
        (iso for iso in list(pending_offer.get("slots") or []) if _matches(iso)),
        None,
    )
    # P7 FixFull: tap ka staff usi slot ka staff hona chahiye
    # (slot_staff map); purane offer par offer staff hi sach hai.
    _expected_staff = None
    if _matched_iso is not None:
        _expected_staff = _slot_owner(
            dict(pending_offer.get("slot_staff") or {}),
            str(_matched_iso),
            int(offer_staff) if offer_staff is not None else staff_id,
        )
    offer_match = _matched_iso is not None and (
        _expected_staff is None or int(_expected_staff) == staff_id
    )

    fresh = await execute_tool(
        ctx,
        role="booking",
        step_no=step_no,
        tool_name="check_slots",
        raw_args={
            "service_id": int(service_id),
            "target_date": target_date.isoformat(),
            "staff_id": staff_id,
        },
        confirmed=False,
    )
    fresh_isos = list(fresh.get("slots") or []) if fresh.get("ok") else []
    chosen_iso = next((iso for iso in fresh_isos if _matches(iso)), None)
    slot_dt = datetime.combine(target_date, target_time, tzinfo=IST)
    in_past = slot_dt <= ctx.now
    # F-7 multi tap: kul duration ka fit/clash hi sach hai — pehli
    # service ka grid slot free ho par dusri service ke hisse me
    # takraav ho to tap valid nahi (slot-taken raasta chalega).
    _multi_ids_t = _clean_service_ids(pending_offer.get("service_ids"))
    _is_multi_t = len(_multi_ids_t) > 1
    _multi_dur_t = int(pending_offer.get("total_duration_min") or 0)
    if _is_multi_t and _multi_dur_t <= 0:
        _multi_svcs_t = await _load_live_services(ctx, _multi_ids_t)
        _multi_dur_t = sum(int(s.duration_min or 0) for s in _multi_svcs_t)
    if _is_multi_t and chosen_iso is not None and not in_past:
        if not await _requested_slot_bookable(
            ctx,
            service_id=int(service_id),
            staff_id=int(staff_id),
            req_dt=slot_dt,
            duration_min=_multi_dur_t or None,
        ):
            chosen_iso = None
    # Fix18 (g13): grid se bahar ka offered slot (revision par
    # validated 17:00) fresh grid me nahi milega — tap tab bhi
    # valid hai jab offer me tha aur asal bookable sach
    # (bounds/fit/overlap) ab bhi pass ho. Tap par bharosa
    # phir bhi nahi: offer_match + DB sach dono chahiye.
    if chosen_iso is None and offer_match and not in_past:
        if await _requested_slot_bookable(
            ctx,
            service_id=int(service_id),
            staff_id=int(staff_id),
            req_dt=slot_dt,
            duration_min=_multi_dur_t if _is_multi_t else None,
        ):
            chosen_iso = slot_dt.isoformat()
            fresh = {
                **fresh,
                "slots": sorted(
                    set(fresh_isos + [chosen_iso]),
                    key=lambda i: datetime.fromisoformat(i),
                ),
            }
            fresh_isos = list(fresh["slots"])
    valid = offer_match and chosen_iso is not None and not in_past
    print(
        f"{jtag}slot_tap id={tap_id} offer_match={offer_match} "
        f"free={chosen_iso is not None} past={in_past} valid={valid}",
        flush=True,
    )
    base = {
        "tool_json": json.dumps(fresh, ensure_ascii=False),
        "human_summary": str(fresh["human_summary"]) if fresh.get("human_summary") else None,
        "status": "done" if fresh.get("ok") else "error",
    }

    if valid:
        # Matrixfix4: reschedule slot list ka tap reschedule
        # confirm banayega — nayi booking kabhi nahi.
        _pa_t = state.get("pending_action") or {}
        if _pa_t.get("tool_name") == "reschedule_appointment":
            _aid_t = int((_pa_t.get("arguments") or {}).get("appointment_id") or 0)
            _appt_t = await ctx.db.get(Appointment, _aid_t) if _aid_t else None
            if (
                _appt_t is not None
                and int(_appt_t.customer_id) == int(ctx.customer_id)
                and _appt_t.status == "confirmed"
            ):
                _svc_t = await ctx.db.get(Service, _appt_t.service_id)
                _summary_t = (
                    f"*Appointment ID {_aid_t}* (*{_svc_t.name if _svc_t else 'Service'}*, "
                    f"*{format_human_datetime(_appt_t.starts_at, ctx.now)}*) ko "
                    f"*{format_human_datetime(slot_dt, ctx.now)}* par reschedule"
                )
                _built_t = await _build_open_day_offer(
                    ctx, {**fresh, "service_id": int(service_id)}, chosen_iso, step_no,
                    lang=normalize_language(pending_offer.get("lang")) if pending_offer.get("lang") else _lang(state),
                )
                if _built_t is not None:
                    return {
                        "reply": _lt(_lang(state), "confirm_ask", summary=_summary_t),
                        "pending_action": {
                            "tool_name": "reschedule_appointment",
                            "arguments": {"appointment_id": _aid_t, "new_starts_at": slot_dt.isoformat()},
                            "human_summary": _summary_t,
                        },
                        "pending_offer": {**_built_t["pending_offer"], "confirm_ready": True},
                        "reply_kind": "confirm",
                        "extra_outputs": [_summary_t] + list(_built_t["extra_outputs"]),
                        **base,
                    }
        # M6 Step 3: discount offer ke tap par final price wahi rahe jo
        # offer me dikha tha (discount_context server-side hai).
        _dc = state.get("discount_context") or {}
        _override = (
            int(_dc["final_price_inr"])
            if _dc.get("final_price_inr") is not None
            and int(_dc.get("service_id") or 0) == int(service_id)
            else None
        )
        _tap_lang = normalize_language(pending_offer.get("lang")) if pending_offer.get("lang") else _lang(state)
        if _is_multi_t:
            # Multi par single-service discount override nahi lagta
            # (discount card single service ka hai) — kul price sach.
            offer_built = await _build_multi_open_day_offer(
                ctx,
                {**fresh, "service_id": int(service_id), "service_ids": _multi_ids_t, "staff_id": int(staff_id)},
                chosen_iso, step_no, lang=_tap_lang,
            )
        else:
            offer_built = await _build_open_day_offer(
                ctx, {**fresh, "service_id": int(service_id)}, chosen_iso, step_no,
                price_override_inr=_override, lang=_tap_lang,
            )
        if offer_built is not None and _override is not None:
            offer_built["pending_offer"] = {
                **offer_built["pending_offer"],
                "live_price_inr": int(_dc.get("price_inr") or _override),
                "discount_inr": int(_dc.get("discount_inr") or 0),
                "final_price_inr": _override,
            }
        if offer_built is not None:
            # Tap pakka: ab Haan/Nahi confirm jayega, slot list dobara
            # nahi (Step 8 repeat-list leak yahin band hota hai).
            offer_built["pending_offer"] = {
                **offer_built["pending_offer"],
                "confirm_ready": True,
                # HARD-10: tap revalidation fresh check_slots se
                # banta hai — named bandhan purane offer se
                # waisa hi rahega, alt staff named nahi banega.
                "named_staff_id": _safe_int_id(
                    pending_offer.get("named_staff_id")
                ),
            }
            return {
                "reply": offer_built["reply"],
                "pending_action": offer_built["pending_action"],
                "pending_offer": offer_built["pending_offer"],
                "reply_kind": "confirm",
                "extra_outputs": offer_built["extra_outputs"],
                **base,
            }

    # Stale / forged / filled slot: offer fresh slots, never book the tap.
    if _is_multi_t and fresh_isos:
        fresh_isos = await _filter_multi_slots(
            ctx, fresh_isos,
            first_service_id=int(service_id),
            staff_id=int(staff_id),
            total_duration=_multi_dur_t,
        )
        fresh = {**fresh, "slots": fresh_isos}
    if fresh_isos:
        pick = fresh_isos[0]
        for iso in fresh_isos:
            dt = datetime.fromisoformat(iso).astimezone(IST)
            if (dt.hour, dt.minute) >= (target_time.hour, target_time.minute):
                pick = iso
                break
        _tap_lang = normalize_language(pending_offer.get("lang")) if pending_offer.get("lang") else _lang(state)
        if _is_multi_t:
            offer_built = await _build_multi_open_day_offer(
                ctx,
                {**fresh, "service_id": int(service_id), "service_ids": _multi_ids_t, "staff_id": int(staff_id)},
                pick,
                step_no,
                lead_text="Maafi, wo slot abhi bhar gaya hai. ",
                lang=_tap_lang,
            )
        else:
            offer_built = await _build_open_day_offer(
                ctx,
                {**fresh, "service_id": int(service_id)},
                pick,
                step_no,
                lead_text="Maafi, wo slot abhi bhar gaya hai. ",
                lang=_tap_lang,
            )
        if offer_built is not None:
            offer_built["pending_offer"]["list_lead"] = "Maafi, wo slot abhi bhar gaya hai."
            offer_built["pending_offer"]["named_staff_id"] = _safe_int_id(
                pending_offer.get("named_staff_id")
            )
            return {
                "reply": offer_built["reply"],
                "pending_action": offer_built["pending_action"],
                "pending_offer": offer_built["pending_offer"],
                "reply_kind": "slot_list",
                "extra_outputs": offer_built["extra_outputs"],
                **base,
            }
    if fresh.get("ok") and fresh.get("next_open_slots"):
        if _is_multi_t:
            _next_m = await _filter_multi_slots(
                ctx, list(fresh.get("next_open_slots") or []),
                first_service_id=int(service_id),
                staff_id=int(staff_id),
                total_duration=_multi_dur_t,
            )
            fresh = {**fresh, "next_open_slots": _next_m}
            offer_built = await _build_multi_closed_day_offer(
                ctx,
                {**fresh, "service_id": int(service_id), "service_ids": _multi_ids_t, "staff_id": int(staff_id)},
                state.get("user_message", ""), step_no, lang=_lang(state),
            ) if _next_m else None
        else:
            offer_built = await _build_closed_day_offer(
                ctx, {**fresh, "service_id": int(service_id)}, state.get("user_message", ""), step_no, lang=_lang(state)
            )
        if offer_built is not None:
            offer_built["pending_offer"]["named_staff_id"] = _safe_int_id(
                pending_offer.get("named_staff_id")
            )
            po = offer_built["pending_offer"]
            pa = offer_built["pending_action"]
            reply = (
                "Maafi, wo slot abhi bhar gaya hai. "
                f"Agla open din *{po.get('human_date', '')}* hai — "
                f"available slots: {', '.join(po.get('human_slots') or [])}. "
                + _lt(_lang(state), "confirm_ask", summary=pa.get("human_summary", ""))
            )
            return {
                "reply": reply,
                "pending_action": pa,
                "pending_offer": po,
                "reply_kind": "confirm",
                "extra_outputs": offer_built["extra_outputs"] + [reply],
                **base,
            }
    return {
        "reply": (
            "Maafi, wo slot abhi bhar gaya hai. Koi aur din check karoon? "
            "Kripya din likh kar bhej dijiye."
        ),
        "pending_action": None,
        "pending_offer": None,
        "reply_kind": None,
        "extra_outputs": [],
        **base,
    }


# ---------------------------------------------------------------------------
# M6 Step 3: owner approval (discount) — LangGraph interrupt par turn rukta
# hai, owner dashboard se decide karta hai, phir wahi turn resume hokar
# asal kaam (discount booking) poora karta hai.
# ---------------------------------------------------------------------------


def _discount_price_sources(name: str, live_price: int, discount: int, final_price: int) -> list[str]:
    return [f"{name} {live_price}", f"{name} {final_price}", f"discount {discount}"]


def _discount_card_lines(name: str, live_price: int, discount: int, final_price: int) -> str:
    """Discount card: Total / Discount / Actual — teeno number server se.

    Prakash ka required format (2026-12-20): customer ko pehle poora
    card dikhe, phir Confirm button aaye; booking sirf customer ke
    Haan Confirm ke baad bane, Appointment ID uske baad jaye.
    """
    return (
        f"*{name}*\n"
        f"Total price: *{_price_disp(live_price)}*\n"
        f"Discount: *₹{discount}*\n"
        f"Actual price: *{_price_disp(final_price)}*\n"
    )


async def _build_discount_offer(
    ctx: ToolContext,
    state: AgentState,
    *,
    service_id: int,
    discount_inr: int,
    final_price_inr: int,
    lead_text: str,
    step_no: int,
    requested_iso: str | None = None,
    service_ids: list[int] | None = None,
) -> dict[str, Any]:
    """Discount card ke saath slot offer banao (booking kabhi seedhi nahi).

    Owner approve kare ya discount limit ke andar ho — dono me pehle
    Discount Card (Total / Discount / Actual) + slot offer jata hai,
    booking sirf customer ke Haan Confirm ke baad banti hai
    (Resolve-Requeue + Discount Card Confirm fix, 2026-12-20).
    Maanga gaya slot free ho to wahi slot confirm ke liye chuna jata
    hai; warna pehla free slot / slot list jata hai.
    """
    svc = await ctx.db.get(Service, int(service_id))
    tools_ran: list[str] = []
    tool_outputs: list[str] = []
    tool_events: list[dict[str, Any]] = []
    _lang_d = _lang(state)
    # Audit2: discount confirm card sirf isi business ki service par.
    if svc is not None and int(svc.business_id) != int(ctx.business_id):
        svc = None
    if svc is None:
        return {
            "reply": "Maafi, ye service abhi uplabdh nahi hai.",
            "tools_ran": tools_ran,
            "tool_outputs": tool_outputs,
            "price_outputs": [],
            "tool_events": tool_events,
            "pending_action": None,
            "pending_offer": None,
            "writes_attempted": 0,
            "changes_made": 0,
        }
    live_price = int(svc.offer_price_inr if svc.offer_price_inr is not None else svc.price_inr)
    sources = _discount_price_sources(svc.name, live_price, discount_inr, final_price_inr)
    if ctx.business_type not in BOOKING_BUSINESS_TYPES:
        # Kirana: slot nahi hota — discount wala order summary banta
        # hai, Order confirm par final price par Order banta hai
        # (override order confirm me discount_context se verify hota
        # hai). "Appointment book karoon" kirana par jhooth hoga.
        item = {
            "service_id": int(svc.id),
            "name": svc.name,
            "price_inr": str(final_price_inr),
            "live_price_inr": str(live_price),
            "price_override_inr": str(final_price_inr),
        }
        reply = (
            f"{lead_text}Main {state.get('business_name') or 'Store'} ka AI assistant hu. "
            f"Bilkul! Aapka order ye raha:\n"
            f"• *{svc.name}*\n"
            f"Total price: *{_price_disp(str(live_price))}*\n"
            f"Discount: *₹{_fmt_inr(str(discount_inr))}*\n"
            f"Actual price: *{_price_disp(str(final_price_inr))}*\n"
            f"*Total: {_price_disp(str(final_price_inr))}*\n"
            "Order pakka karne ke liye *Order confirm* dabaiye, "
            "ya baad me karna ho to *Baad me bataunga*."
        )
        _kirana_order = await _attach_delivery_context(
            ctx,
            {
                "items": [item],
                "unknown_addon": None,
                "total_inr": str(final_price_inr),
                "live_total_inr": str(live_price),
                "discount_inr": None,
                "summary_version": 1,
                "requested_date": None,
                "order_id": None,
                # Delivery customer ne maangi nahi hai — address gate
                # nahi lagega; delivery_context phir bhi judta hai
                # (kirana delivery-type hai, saved location sach hai).
                "delivery_requested": False,
                "delivery_address": None,
                "awaiting_address": False,
                "lang": _lang(state),
            },
        )
        return {
            "reply": reply,
            "tools_ran": tools_ran,
            "tool_outputs": tool_outputs + sources + [reply],
            "price_outputs": sources + [reply],
            "tool_events": tool_events,
            "pending_action": None,
            "pending_offer": None,
            "pending_order": _kirana_order,
            "writes_attempted": 0,
            "changes_made": 0,
        }
    # Matrixfix: multi-service discount — card kul total par,
    # offer kul duration par (multi slot raasta). Booking sirf
    # Haan Confirm par; snapshot confirm node dc se leta hai.
    _multi_ids_d = _clean_service_ids(service_ids)
    if len(_multi_ids_d) > 1:
        _multi_svcs_d = await _load_live_services(ctx, _multi_ids_d)
        if len(_multi_svcs_d) > 1:
            _total_d, _dur_d, _names_d = _multi_totals(_multi_svcs_d)
            _live_d = int(float(_total_d))
            _name_d = " + ".join(_names_d)
            _sources_d = [f"{s.name} {_svc_price_str(s)}" for s in _multi_svcs_d]
            _sources_d += [
                f"Total {_live_d}",
                f"discount {discount_inr}",
                f"{_name_d} {final_price_inr}",
            ]
            _card_d = lead_text + _discount_card_lines(
                _name_d, _live_d, discount_inr, final_price_inr
            )
            _parsed_d = parse_hinglish_datetime(state.get("user_message", ""), ctx.now)
            _time_cand_d = None
            _req_dt_d = _iso_to_ist_dt(requested_iso) if requested_iso else None
            if _req_dt_d is not None:
                _time_cand_d = {
                    "hour12": _req_dt_d.hour % 12 or 12,
                    "minute": _req_dt_d.minute,
                    "ampm": "pm" if _req_dt_d.hour >= 12 else "am",
                }
            elif _parsed_d.target_time is not None:
                _time_cand_d = {
                    "hour12": _parsed_d.target_time.hour % 12 or 12,
                    "minute": _parsed_d.target_time.minute,
                    "ampm": "pm" if _parsed_d.target_time.hour >= 12 else "am",
                }
            _dates_d: list[Any] = []
            if _req_dt_d is not None:
                _dates_d.append(_req_dt_d.date())
            if _parsed_d.target_date and _parsed_d.target_date not in _dates_d:
                _dates_d.append(_parsed_d.target_date)
            _now_d = ctx.now.astimezone(IST)
            for _add_d in (1, 2, 3):
                _dd = _now_d.date() + timedelta(days=_add_d)
                if _dd not in _dates_d:
                    _dates_d.append(_dd)
            for _date_d in _dates_d:
                _mres_d = await _multi_slot_offer(
                    ctx,
                    service_ids=[int(s.id) for s in _multi_svcs_d],
                    target_date=_date_d,
                    time_cand=_time_cand_d,
                    explicit_time=_time_cand_d is not None,
                    slot_ask=False,
                    user_message=state.get("user_message", ""),
                    step_no=step_no,
                    lead_text=_card_d,
                )
                if _mres_d is None:
                    continue
                step_no = int(_mres_d["step_no"])
                _offer_d = _mres_d.get("pending_offer")
                if _offer_d:
                    _offer_d = {
                        **_offer_d,
                        "live_price_inr": _live_d,
                        "discount_inr": discount_inr,
                        "final_price_inr": final_price_inr,
                        "price_inr": str(final_price_inr),
                        "total_price_inr": str(final_price_inr),
                    }
                    _action_d = dict(_mres_d.get("pending_action") or {})
                    if _action_d.get("human_summary"):
                        _action_d["human_summary"] = str(
                            _action_d["human_summary"]
                        ).replace(
                            _price_disp(_total_d), _price_disp(str(final_price_inr))
                        )
                    return {
                        "reply": _mres_d["reply"],
                        "tools_ran": ["check_slots"] * len(_mres_d["check_events"]),
                        "tool_outputs": list(_mres_d["check_outputs"]) + list(_mres_d["extra"]) + _sources_d,
                        "price_outputs": list(_mres_d["extra"]) + _sources_d,
                        "tool_events": list(_mres_d["check_events"]),
                        "pending_action": _action_d,
                        "pending_offer": _offer_d,
                        "pending_booking_context": _mres_d.get("context"),
                        "writes_attempted": 0,
                        "changes_made": 0,
                    }
                return {
                    "reply": _card_d + _mres_d["reply"],
                    "tools_ran": ["check_slots"] * len(_mres_d["check_events"]),
                    "tool_outputs": list(_mres_d["check_outputs"]) + list(_mres_d["extra"]) + _sources_d,
                    "price_outputs": list(_mres_d["extra"]) + _sources_d,
                    "tool_events": list(_mres_d["check_events"]),
                    "pending_action": None,
                    "pending_offer": None,
                    "pending_booking_context": _mres_d.get("context"),
                    "writes_attempted": 0,
                    "changes_made": 0,
                }
            _reply_d = (
                _card_d
                + _lt(_lang_d, "discount_price_fixed")
                + _lt(_lang_d, "discount_book_ask")
            )
            return {
                "reply": _reply_d,
                "tools_ran": [],
                "tool_outputs": _sources_d + [_reply_d],
                "price_outputs": _sources_d + [_reply_d],
                "tool_events": [],
                "pending_action": None,
                "pending_offer": None,
                "pending_booking_context": _draft_context(_multi_svcs_d),
                "writes_attempted": 0,
                "changes_made": 0,
            }
    now_ist = ctx.now.astimezone(IST)
    dates: list[Any] = []
    if requested_iso:
        try:
            dates.append(datetime.fromisoformat(requested_iso).astimezone(IST).date())
        except ValueError:
            pass
    parsed = parse_hinglish_datetime(state.get("user_message", ""), ctx.now)
    if parsed.target_date and parsed.target_date not in dates:
        dates.append(parsed.target_date)
    # Matrixfix2: card ke saath nearest slots ek hafte ke andar
    # dhundho — sirf 3 din dekhne par bhare dinon me card bina
    # offer ke reh jata tha (dc final par offer hona hi chahiye).
    for add in (1, 2, 3, 4, 5, 6, 7):
        d = now_ist.date() + timedelta(days=add)
        if d not in dates:
            dates.append(d)

    # Matrixfix5: pehla staff bhara ho to baaki staff ke slots
    # bhi card ke saath jayenge — card bina offer ke nahi rahega.
    _staff_ids_d: list[int | None] = [None]
    _staff_rows_d = (
        await ctx.db.execute(
            select(Staff).where(Staff.business_id == ctx.business_id, Staff.active.is_(True)).order_by(Staff.id)
        )
    ).scalars().all()
    for _sr_d in _staff_rows_d:
        _sid_d = _safe_int_id(getattr(_sr_d, "id", None))
        if _sid_d is not None:
            _staff_ids_d.append(_sid_d)
    for target_date in dates:
      for _staff_try_d in _staff_ids_d:
        _raw_d: dict[str, Any] = {"service_id": int(service_id), "target_date": target_date.isoformat()}
        if _staff_try_d is not None:
            _raw_d["staff_id"] = _staff_try_d
        check = await execute_tool(
            ctx,
            role="booking",
            step_no=step_no,
            tool_name="check_slots",
            raw_args=_raw_d,
            confirmed=False,
        )
        step_no += 1
        tools_ran.append("check_slots")
        tool_outputs.append(json.dumps(check, ensure_ascii=False))
        if check.get("human_summary"):
            tool_outputs.append(str(check["human_summary"]))
        tool_events.append(
            {"tool": "check_slots", "status": "done" if check.get("ok") else "error", "summary": "discount offer"}
        )
        if not check.get("ok"):
            continue
        slots = list(check.get("slots") or [])
        if slots:
            # Maanga gaya slot datetime se milao, string se nahi (M6
            # Step 3 Fix): ISO format ka chhota fark (tz likhne ka
            # tareeka) free slot ko bhi "bhara" dikha sakta tha.
            matched_iso: str | None = None
            if requested_iso:
                try:
                    req_dt = datetime.fromisoformat(requested_iso).astimezone(IST)
                except ValueError:
                    req_dt = None
                if req_dt is not None:
                    for iso in slots:
                        try:
                            if datetime.fromisoformat(iso).astimezone(IST) == req_dt:
                                matched_iso = iso
                                break
                        except ValueError:
                            continue
            # WS-B #3: maanga gaya slot approve-time par gaya ho to
            # chup-chaap din ka pehla slot nahi — nearest available
            # slots ki list (slot-taken raasta: "Maafi, wo slot abhi
            # bhar gaya hai"). Off-grid maanga samay asal me bookable
            # ho to wahi pakka hoga (branch-2 wala hi sach).
            _slot_taken_lead = ""
            if matched_iso is None and requested_iso:
                _req_dt_d = None
                try:
                    _req_dt_d = datetime.fromisoformat(requested_iso).astimezone(IST)
                except ValueError:
                    _req_dt_d = None
                if _req_dt_d is not None and _req_dt_d.date() == target_date:
                    _staff_d = _safe_int_id(check.get("staff_id"))
                    if _staff_d is not None and await _requested_slot_bookable(
                        ctx,
                        service_id=int(service_id),
                        staff_id=_staff_d,
                        req_dt=_req_dt_d,
                    ):
                        matched_iso = _req_dt_d.isoformat()
                        slots = sorted(
                            set(slots + [matched_iso]),
                            key=lambda i: datetime.fromisoformat(i),
                        )
                        check = {**check, "slots": slots}
                    else:
                        _slot_taken_lead = "Maafi, wo slot abhi bhar gaya hai. "
            elif matched_iso is None and requested_iso:
                # Maanga din hi bhara/band nikla aur offer agle din
                # ka ban raha hai — sach wahi slot-taken wala hai.
                _slot_taken_lead = "Maafi, wo slot abhi bhar gaya hai. "
            if matched_iso:
                chosen_iso = matched_iso
            elif requested_iso:
                _req_dt_n = None
                try:
                    _req_dt_n = datetime.fromisoformat(requested_iso).astimezone(IST)
                except ValueError:
                    _req_dt_n = None
                _after_n = [
                    i for i in slots
                    if _req_dt_n is not None and (_iso_to_ist_dt(i) or _req_dt_n) >= _req_dt_n
                ]
                chosen_iso = _after_n[0] if _after_n else slots[-1]
            else:
                chosen_iso = slots[0]
            # Discount Card pehle, confirm baad me: card lead_text ke
            # saath jata hai; booking sirf customer ke Haan Confirm
            # par confirm_node banata hai (seedhi booking band).
            card_lead = lead_text + _discount_card_lines(
                svc.name, live_price, discount_inr, final_price_inr
            ) + _slot_taken_lead
            offer_built = await _build_open_day_offer(
                ctx,
                {**check, "service_id": int(service_id)},
                chosen_iso,
                step_no,
                lead_text=card_lead,
                price_override_inr=final_price_inr,
                lang=_lang_d,
            )
            if offer_built is not None:
                offer_built["pending_offer"] = {
                    **offer_built["pending_offer"],
                    "live_price_inr": live_price,
                    "discount_inr": discount_inr,
                    "final_price_inr": final_price_inr,
                }
                if _slot_taken_lead:
                    # List raaste par reply_text ki lead girti hai —
                    # slot-taken wajah list body me bhi jayegi.
                    offer_built["pending_offer"]["list_lead"] = _slot_taken_lead.strip()
                if matched_iso:
                    # Customer ne wahi slot maanga tha aur wo free hai:
                    # card ke saath seedha Haan/Nahi Confirm jaye, slot
                    # list dobara nahi. Booking Haan Confirm ke baad
                    # hi. Fix38 G: slots trim nahi hote (typed dusra
                    # samay bhi match hona chahiye) — confirm step
                    # confirm_ready flag se banta hai.
                    offer_built["pending_offer"]["confirm_ready"] = True
                return {
                    "reply": offer_built["reply"],
                    "tools_ran": tools_ran,
                    "tool_outputs": tool_outputs + offer_built["extra_outputs"] + sources,
                    "price_outputs": offer_built["extra_outputs"] + sources,
                    "tool_events": tool_events,
                    "pending_action": offer_built["pending_action"],
                    "pending_offer": offer_built["pending_offer"],
                    "writes_attempted": 0,
                    "changes_made": 0,
                }
        if _needs_next_day_offer(check) and check.get("next_open_slots"):
            offer_built = await _build_closed_day_offer(
                ctx,
                {**check, "service_id": int(service_id)},
                state.get("user_message", ""),
                step_no,
                price_override_inr=final_price_inr,
                lead_text=lead_text + _discount_card_lines(
                    svc.name, live_price, discount_inr, final_price_inr
                ),
                lang=_lang_d,
            )
            if offer_built is not None:
                offer_built["pending_offer"] = {
                    **offer_built["pending_offer"],
                    "live_price_inr": live_price,
                    "discount_inr": discount_inr,
                    "final_price_inr": final_price_inr,
                }
                return {
                    "reply": offer_built["reply"],
                    "tools_ran": tools_ran,
                    "tool_outputs": tool_outputs + offer_built["extra_outputs"] + sources,
                    "price_outputs": offer_built["extra_outputs"] + sources,
                    "tool_events": tool_events,
                    "pending_action": offer_built["pending_action"],
                    "pending_offer": offer_built["pending_offer"],
                    "writes_attempted": 0,
                    "changes_made": 0,
                }
    reply = (
        f"{lead_text}"
        + _discount_card_lines(svc.name, live_price, discount_inr, final_price_inr)
        + _lt(_lang_d, "discount_price_fixed")
        + _lt(_lang_d, "discount_book_ask")
    )
    return {
        "reply": reply,
        "tools_ran": tools_ran,
        "tool_outputs": tool_outputs + sources + [reply],
        "price_outputs": sources + [reply],
        "tool_events": tool_events,
        "pending_action": None,
        "pending_offer": None,
        "writes_attempted": 0,
        "changes_made": 0,
    }


async def approval_node(state: AgentState, *, ctx: ToolContext) -> AgentState:
    """Owner approval node: record banao, interrupt par ruko, resume par kaam karo.

    Resume par discount amount DB wale action se dobara padha jata hai —
    resume payload sirf faisla lata hai, amount kabhi nahi (hack pass:
    customer ya client amount badal nahi sakta).

    A2: order-scope approval (scope="order") bhi yahin chalta hai —
    discount order TOTAL par, items snapshot DB action se, card
    Total/Discount/Actual ke saath Order confirm buttons par jata
    hai. Withdrawn resume (customer ne request wapas li) ka alag
    sach wala raasta hai: discount residue kabhi nahi, full-price
    booking/order offer hamesha.
    """
    from langgraph.types import interrupt

    from app.db.models import Approval
    from app.services.approval import (
        approval_expired_reply,
        create_discount_approval,
    )

    req = state.get("approval_request") or {}
    # Fix5-B (g25): _fail_reply pehle docstring ke andar likha tha
    # — runtime par naam hi nahi banta tha aur fail branch par
    # NameError resume ko gira deta tha. Ab asal code hai, req ke
    # baad. Resume-rebuild invoke par generic fail text customer
    # tak kabhi nahi jayega — khali reply resume failure ka
    # nishan hai, caller (graph/admin) DB fallback se sach wala
    # jawab bhejega. Aam customer turn par wahi purana text.
    _fail_reply = (
        ""
        if req.get("resume_rebuild")
        else "Maafi, ye request abhi poori nahi ho paayi. Kripya dobara koshish karein."
    )
    scope = "order" if req.get("scope") == "order" else "service"
    biz = await ctx.db.get(Business, ctx.business_id)
    svc: Service | None = None
    order_items: list[dict[str, Any]] = []
    if scope == "order":
        _item_ids = [
            int(it.get("service_id") or 0)
            for it in list(req.get("items") or [])
            if int(it.get("service_id") or 0)
        ]
        _services = await _load_live_services(ctx, _item_ids)
        if biz is None or not req.get("discount_inr"):
            return {
                "reply": _fail_reply,
                "reply_kind": None,
            }
        if _services:
            order_items = [
                {
                    "service_id": int(s.id),
                    "name": s.name,
                    "price_inr": _svc_price_str(s),
                    "unit_label": (s.unit_label or "").strip() or None,
                }
                for s in _services
            ]
        else:
            # Fix8-C: resume context me service inactive/delete ho
            # gayi ho to bhi DB action ke items snapshot se card
            # banta hai (resume section wahi fallback rakhta hai)
            # — Maafi leak nahi hoga. Snapshot bhi na ho to hi
            # fail hai.
            _snap_items = [
                it
                for it in list(req.get("items") or [])
                if int(it.get("service_id") or 0)
            ]
            if not _snap_items:
                return {
                    "reply": _fail_reply,
                    "reply_kind": None,
                }
            order_items = [
                {
                    "service_id": int(it.get("service_id") or 0),
                    "name": str(it.get("name") or "Service"),
                    "price_inr": str(it.get("price_inr") or 0),
                    "unit_label": None,
                }
                for it in _snap_items
            ]
        live_price = sum(int(float(it["price_inr"])) for it in order_items)
        svc_name = " + ".join(it["name"] for it in order_items)
    else:
        svc = await ctx.db.get(Service, int(req.get("service_id") or 0))
        # Audit2: approval sirf isi business ki service par bane —
        # dusre business ki service ka price/naam approval me kabhi
        # nahi, aur req-price fallback se bhi cross-tenant record nahi.
        if svc is not None and int(svc.business_id) != int(ctx.business_id):
            return {
                "reply": _fail_reply,
                "reply_kind": None,
            }
        if biz is None or not req.get("discount_inr"):
            return {
                "reply": _fail_reply,
                "reply_kind": None,
            }
        if svc is None:
            # Fix8-C: service row gayab ho par resume context me
            # req ke paas DB action wala service_id/price hai —
            # decided record reuse hoga (service_id wahi rehta
            # hai), naya pending nahi banega. Bina resume data ke
            # hi fail hai.
            if not int(req.get("service_id") or 0) or not int(req.get("price_inr") or 0):
                return {
                    "reply": _fail_reply,
                    "reply_kind": None,
                }
            live_price = int(req.get("price_inr") or 0)
            svc_name = str(req.get("service_name") or "Service")
        else:
            live_price = int(svc.offer_price_inr if svc.offer_price_inr is not None else svc.price_inr)
            svc_name = svc.name
    # Matrixfix: multi-service approval — live price kul total,
    # naam saare services ke (approval card bhi kul par).
    _multi_ids_a = _clean_service_ids(req.get("service_ids"))
    if scope != "order" and len(_multi_ids_a) > 1:
        _multi_rows_a = await _load_live_services(ctx, _multi_ids_a)
        if len(_multi_rows_a) == len(_multi_ids_a):
            svc = _multi_rows_a[0]
            live_price = sum(
                int(s.offer_price_inr if s.offer_price_inr is not None else s.price_inr)
                for s in _multi_rows_a
            )
            svc_name = " + ".join(s.name for s in _multi_rows_a)
    discount = max(0, min(int(req["discount_inr"]), live_price))
    final_price = max(0, live_price - discount)
    parsed = parse_hinglish_datetime(state.get("user_message", ""), ctx.now)
    starts_at_iso: str | None = None
    if parsed.target_date is not None and parsed.target_time is not None:
        starts_at_iso = datetime.combine(parsed.target_date, parsed.target_time, tzinfo=IST).isoformat()
    _request = {
        **req,
        "scope": scope,
        # Fix8-C: svc row gayab ho to bhi req wala service_id
        # (DB action se) rehta hai — find_reusable decided record
        # wahi service_id se dhoondhta hai; 0 karne par naya
        # pending ban jata tha.
        "service_id": int(svc.id) if svc is not None else int(req.get("service_id") or 0),
        "service_name": svc_name,
        "price_inr": live_price,
        "discount_inr": discount,
        "final_price_inr": final_price,
    }
    if scope == "order":
        _request["items"] = [
            {"service_id": it["service_id"], "name": it["name"], "price_inr": int(float(it["price_inr"]))}
            for it in order_items
        ]
    appr = await create_discount_approval(
        ctx.db,
        conversation_id=ctx.conversation_id,
        business=biz,
        request=_request,
        customer_message=state.get("user_message", ""),
        starts_at_iso=starts_at_iso,
        now=ctx.now,
    )
    if scope == "order":
        pending_reply = (
            f"*{svc_name}* order par *₹{discount}* discount ki request admin ko bhej di hai — "
            f"Total ₹{live_price} se *₹{final_price}* ho jayega. "
            + _lt(_lang(state), "approval_pending")
        )
        sources = _order_discount_sources(order_items, live_price, discount, final_price)
    else:
        pending_reply = (
            f"*{svc_name}* par *₹{discount}* discount ki request admin ko bhej di hai — "
            f"₹{live_price} se *₹{final_price}* ho jayega. "
            + _lt(_lang(state), "approval_pending")
        )
        sources = _discount_price_sources(svc_name, live_price, discount, final_price)
    # Turn yahin rukta hai. Owner decide karega to graph yahi se resume
    # hoga; tab tak customer ko pending wala sach jawab milta hai.
    # Fix18 (g25): approval pehle se decided ho (resume replay, ya
    # beech wala customer turn parked interrupt ko checkpoint se
    # hata chuka ho aur resume fresh invoke se rebuild ho raha ho)
    # to interrupt dobara NAHI lagega — faisla DB se padhkar
    # seedha resume handling chalegi. Pending par hi rukna hai.
    if appr.status == "pending":
        interrupt(
            {
                "approval_id": appr.id,
                "reply": pending_reply,
                "price_sources": sources,
                "service_id": int(svc.id) if svc is not None else 0,
                "service_name": svc_name,
                "discount_inr": discount,
                "final_price_inr": final_price,
                "price_inr": live_price,
                "scope": scope,
                "items": _request.get("items") or [],
            }
        )
    # --- Resume: faisla DB se padho (payload par bharosa nahi) ---
    appr = await ctx.db.get(Approval, appr.id)
    await ctx.db.refresh(appr)
    action = dict(appr.action or {})
    scope = "order" if action.get("scope") == "order" else "service"
    if scope == "order":
        _item_ids = [
            int(it.get("service_id") or 0)
            for it in list(action.get("items") or [])
            if int(it.get("service_id") or 0)
        ]
        _services = await _load_live_services(ctx, _item_ids)
        if _services:
            order_items = [
                {
                    "service_id": int(s.id),
                    "name": s.name,
                    "price_inr": _svc_price_str(s),
                    "unit_label": (s.unit_label or "").strip() or None,
                }
                for s in _services
            ]
            live_price = sum(int(float(it["price_inr"])) for it in order_items)
            svc_name = " + ".join(it["name"] for it in order_items)
        else:
            order_items = [
                {
                    "service_id": int(it.get("service_id") or 0),
                    "name": str(it.get("name") or "Service"),
                    "price_inr": str(it.get("price_inr") or 0),
                }
                for it in list(action.get("items") or [])
            ]
            live_price = int(action.get("price_inr") or live_price)
            svc_name = str(action.get("service_name") or svc_name)
        discount = max(0, min(int(action.get("discount_inr") or discount), live_price)) if live_price else int(action.get("discount_inr") or discount)
        final_price = max(0, live_price - discount)
        sources = _order_discount_sources(order_items, live_price, discount, final_price)
    else:
        svc = await ctx.db.get(Service, int(action.get("service_id") or (svc.id if svc else 0)))
        # Audit2: resume par bhi dusre business ki service se
        # price/naam nahi — purana (approval wala) sach hi rahega.
        if svc is not None and int(svc.business_id) != int(ctx.business_id):
            svc = None
        live_price = int(svc.offer_price_inr if svc.offer_price_inr is not None else svc.price_inr) if svc else live_price
        svc_name = svc.name if svc else svc_name
        # Matrixfix: multi approval resume par bhi kul total sach.
        _multi_ids_r = _clean_service_ids(action.get("service_ids"))
        if len(_multi_ids_r) > 1:
            _multi_rows_r = await _load_live_services(ctx, _multi_ids_r)
            if len(_multi_rows_r) == len(_multi_ids_r):
                svc = _multi_rows_r[0]
                live_price = sum(
                    int(s.offer_price_inr if s.offer_price_inr is not None else s.price_inr)
                    for s in _multi_rows_r
                )
                svc_name = " + ".join(s.name for s in _multi_rows_r)
        discount = int(action.get("discount_inr") or discount)
        final_price = max(0, live_price - discount)
        sources = _discount_price_sources(svc_name, live_price, discount, final_price)
    # Fix8-C: resumed_at nishan yahan NAHI lagta. Pehle card
    # banne se pehle hi stamp + commit ho jata tha; uske baad
    # checkpoint write / card build / send me koi bhi fail aaye
    # to find_reusable aur rebuild guard dono resumed_at dekhkar
    # resume hamesha ke liye band kar dete the aur discount card
    # kabhi nahi aata tha. Ab caller (graph.resume_approval_turn
    # / run_agent_turn resume-clear) safal resume ke BAAD nishan
    # lagata hai; fail par nishan nahi lagta aur resume dobara
    # chal sakta hai.
    step_no = len(state.get("tools_ran", [])) + 1
    booking_type = ctx.business_type in BOOKING_BUSINESS_TYPES
    prev_order = state.get("pending_order") or {}

    def _base_return(reply: str, extra_sources: list[str]) -> dict[str, Any]:
        return {
            "reply": reply,
            "pending_approval": None,
            "discount_context": None,
            "approval_switch_service": None,
            "tools_ran": list(state.get("tools_ran", [])),
            "tool_outputs": list(state.get("tool_outputs", [])) + extra_sources + [reply],
            "price_outputs": list(state.get("price_outputs", [])) + extra_sources + [reply],
            "tool_events": list(state.get("tool_events", [])),
            "writes_attempted": int(state.get("writes_attempted", 0)),
            "changes_made": int(state.get("changes_made", 0)),
        }

    # A2: withdrawn resume — customer ne discount request wapas li.
    # Sach wala shabd "withdraw" hai; admin-mana/samay-khatm wale
    # shabd yahan jhooth honge. Discount residue kabhi nahi:
    # discount_context saaf, full-price raasta khula.
    if action.get("withdrawn"):
        if str(action.get("withdrawn_reason") or "") == "opt_out":
            # STOP ke baad koi offer nahi — poora pending set saaf.
            out = _base_return(
                "Theek hai, aapko marketing messages nahi bheje jayenge. "
                "Booking ya service ke liye kabhi bhi message kar sakte hain.",
                [],
            )
            out.update(
                {
                    "reply_kind": None,
                    "pending_offer": None,
                    "pending_action": None,
                    "pending_order": None,
                    "pending_booking_context": None,
                    "pending_booking_service": None,
                    "opt_out_cleared_at": str(action.get("withdrawn_at") or ctx.now.isoformat()),
                }
            )
            return out
        sw = state.get("approval_switch_service") or {}
        if sw.get("service_id"):
            # M29 switch: nayi service ka full-price raasta.
            sw_name = str(sw.get("service_name") or "Service")
            sw_price = str(sw.get("price_inr") or "")
            reply = "Discount ki request withdraw kar di hai."
            if sw_price:
                reply += f" *{sw_name}* ka price *{_price_disp(sw_price)}* hai — "
            reply += (
                "kaun se din aur kitne baje appointment book karoon?"
                if booking_type
                else "kya main is price par order bana doon?"
            )
            out = _base_return(reply, [f"{sw_name} {sw_price}"] if sw_price else [])
            out.update(
                {
                    "reply_kind": None,
                    "pending_offer": None,
                    "pending_action": None,
                    "pending_order": None,
                    "pending_booking_context": None,
                    "pending_booking_service": {
                        "service_id": int(sw["service_id"]),
                        "service_name": sw_name,
                        "price_inr": sw_price,
                    },
                }
            )
            return out
        if scope == "order":
            # Order-scope wapasi: full-price order summary wapas,
            # Order confirm buttons ke saath (discount residue nahi).
            pending_full = _full_price_pending_order(
                order_items, prev_order, live_total_str=str(live_price)
            )
            pending_full = await _attach_delivery_context(ctx, pending_full)
            reply = (
                "Discount ki request withdraw kar di hai. Aapka order poore price par ye raha:\n"
                + _order_summary_text(
                    state.get("business_name") or "Salon",
                    order_items,
                    prev_order.get("unknown_addon"),
                    str(live_price),
                    None,
                )
            )
            out = _base_return(reply, sources)
            out.update(
                {
                    "reply_kind": "order",
                    "pending_order": pending_full,
                    "pending_offer": None,
                    "pending_action": None,
                    "pending_booking_context": None,
                    "pending_booking_service": None,
                }
            )
            return out
        reply = (
            "Discount ki request withdraw kar di hai. "
            + _lt(_lang(state), "price_reply", name=svc_name, price=_price_disp(live_price))
            + (
                " — kya main is price par appointment book kar doon?"
                if booking_type
                else " — kya main is price par order bana doon?"
            )
        )
        out = _base_return(reply, sources)
        out.update(
            {
                "reply_kind": None,
                "pending_booking_service": {
                    "service_id": int(svc.id) if svc else int(action.get("service_id") or 0),
                    "service_name": svc_name,
                    "price_inr": str(live_price),
                },
            }
        )
        return out

    if appr.status == "expired":
        # Sach: samay khatm hua, admin ne mana nahi kiya. Reject wale
        # shabd yahan kabhi nahi — wo jhooth hoga.
        expired_reply = approval_expired_reply(
            svc_name,
            live_price,
            booking_type=booking_type and scope != "order",
            lang=_lang(state),
        )
        out = _base_return(expired_reply, sources)
        # Q13: samay khatm hone ke baad bhi negotiation context rehta
        # hai — customer counter-offer kare to supervisor wahi
        # resolver chalaye (bina approval keemat par haan kabhi nahi).
        _neg_ctx_exp = {
            "scope": "order",
            "service_id": 0,
            "service_name": svc_name,
            "price_inr": live_price,
            "negotiating": True,
            "source": "expired",
        } if scope == "order" else {
            "service_id": int(svc.id) if svc else int(action.get("service_id") or 0),
            "service_name": svc_name,
            "price_inr": live_price,
            "negotiating": True,
            "source": "expired",
        }
        if scope != "order" and action.get("service_ids"):
            _neg_ctx_exp["service_ids"] = list(action["service_ids"])
        if scope == "order":
            pending_full = _full_price_pending_order(
                order_items, prev_order, live_total_str=str(live_price)
            )
            pending_full = await _attach_delivery_context(ctx, pending_full)
            out.update(
                {
                    "reply_kind": "order",
                    "pending_order": pending_full,
                    "pending_offer": None,
                    "pending_action": None,
                    "pending_booking_context": None,
                    "pending_booking_service": None,
                    "discount_context": _neg_ctx_exp,
                }
            )
        else:
            out.update(
                {
                    "reply_kind": None,
                    # Jawab booking offer karta hai — "Haan" par wahi
                    # service ki booking aage badhegi (price-offer
                    # continuity).
                    "pending_booking_service": {
                        "service_id": int(svc.id) if svc else int(action.get("service_id") or 0),
                        "service_name": svc_name,
                        "price_inr": str(live_price),
                    },
                    "discount_context": _neg_ctx_exp,
                }
            )
        return out
    if appr.status != "approved":
        _lang_r = _lang(state)
        if _lang_r == "hinglish":
            reply = (
                f"Maafi, admin ne is discount ko approve nahi kiya. "
                f"*{svc_name}* ka price *{_price_disp(live_price)}* hai — "
                + (
                    "kya main is price par appointment book kar doon?"
                    if booking_type and scope != "order"
                    else "kya main is price par order bana doon?"
                )
            )
        elif _lang_r == "en":
            reply = (
                _lt(_lang_r, "discount_rejected")
                + " "
                + _lt(_lang_r, "price_reply", name=svc_name, price=_price_disp(live_price))
                + (
                    " Shall I book the appointment at this price?"
                    if booking_type and scope != "order"
                    else " Shall I place the order at this price?"
                )
            )
        else:
            reply = (
                _lt(_lang_r, "discount_rejected")
                + " "
                + _lt(_lang_r, "price_reply", name=svc_name, price=_price_disp(live_price))
                + (
                    " क्या मैं इस कीमत पर अपॉइंटमेंट बुक कर दूँ?"
                    if booking_type and scope != "order"
                    else " क्या मैं इस कीमत पर ऑर्डर बना दूँ?"
                )
            )
        out = _base_return(reply, sources)
        # Q13 (21 Dec live bug): reject ke baad negotiation context
        # server state me rehta hai. Customer counter-offer kare
        # ("1800 mai ho sakta hai") to supervisor paise ka signal
        # pakadkar naya approval / discount card / clarify chalata
        # hai — bina context ke bot "Zaroor!" bolkar full-price
        # booking aage badha deta tha. Context me discount nahi hai,
        # isliye booking par koi purana discount nahi lag sakta.
        _neg_ctx = {
            "scope": "order",
            "service_id": 0,
            "service_name": svc_name,
            "price_inr": live_price,
            "negotiating": True,
            "source": "rejected",
        } if scope == "order" else {
            "service_id": int(svc.id) if svc else int(action.get("service_id") or 0),
            "service_name": svc_name,
            "price_inr": live_price,
            "negotiating": True,
            "source": "rejected",
        }
        if scope != "order" and action.get("service_ids"):
            _neg_ctx["service_ids"] = list(action["service_ids"])
        if scope == "order":
            pending_full = _full_price_pending_order(
                order_items, prev_order, live_total_str=str(live_price)
            )
            pending_full = await _attach_delivery_context(ctx, pending_full)
            out.update(
                {
                    "reply_kind": "order",
                    "pending_order": pending_full,
                    "pending_offer": None,
                    "pending_action": None,
                    "pending_booking_context": None,
                    "pending_booking_service": None,
                    "discount_context": _neg_ctx,
                }
            )
        else:
            out.update(
                {
                    "reply_kind": None,
                    "pending_booking_service": {
                        "service_id": int(svc.id) if svc else int(action.get("service_id") or 0),
                        "service_name": svc_name,
                        "price_inr": str(live_price),
                    },
                    "discount_context": _neg_ctx,
                }
            )
        return out
    if scope == "order":
        # Approved order discount: card (Total/Discount/Actual) +
        # Order confirm buttons. Order sirf customer ke Order
        # confirm par final total par banta hai (F4: reply_kind
        # "order" + pending_order saath jata hai).
        _prev_version = int(prev_order.get("summary_version") or 0)
        _same_summary = (
            int(prev_order.get("discount_inr") or 0) == discount
            and [int(it.get("service_id") or 0) for it in list(prev_order.get("items") or [])]
            == [int(it["service_id"]) for it in order_items]
        )
        pending_card: dict[str, Any] = {
            "items": order_items,
            "unknown_addon": prev_order.get("unknown_addon"),
            "total_inr": str(final_price),
            "live_total_inr": str(live_price),
            "discount_inr": discount,
            "summary_version": _prev_version if _same_summary and _prev_version else _prev_version + 1,
            "requested_date": prev_order.get("requested_date"),
            "order_id": None,
            "out_of_stock_names": list(prev_order.get("out_of_stock_names") or []),
            "delivery_requested": bool(prev_order.get("delivery_requested")),
            "delivery_address": prev_order.get("delivery_address"),
            "awaiting_address": bool(prev_order.get("awaiting_address")),
            "delivery_context": prev_order.get("delivery_context"),
            "lang": _lang(state),
        }
        pending_card = await _attach_delivery_context(ctx, pending_card)
        reply = (
            _lt(_lang(state), "discount_approved", discount=discount)
            + "\n"
            + _order_summary_text(
                state.get("business_name") or "Salon",
                order_items,
                prev_order.get("unknown_addon"),
                str(final_price),
                None,
                discount_inr=discount,
                live_total_str=str(live_price),
            )
        )
        out = _base_return(reply, sources)
        out.update(
            {
                "reply_kind": "order",
                "pending_order": pending_card,
                "pending_offer": None,
                "pending_action": None,
                "pending_booking_context": None,
                "pending_booking_service": None,
                "discount_context": {
                    "scope": "order",
                    "service_id": 0,
                    "service_name": svc_name,
                    "price_inr": live_price,
                    "discount_inr": discount,
                    "final_price_inr": final_price,
                    "source": "approved",
                    "approval_id": appr.id,
                    "negotiating": True,
                },
            }
        )
        return out
    built = await _build_discount_offer(
        ctx,
        state,
        service_id=int(action.get("service_id") or svc.id),
        discount_inr=discount,
        final_price_inr=final_price,
        lead_text=_lt(_lang(state), "discount_approved", discount=discount) + " ",
        step_no=step_no,
        requested_iso=action.get("starts_at"),
        service_ids=_clean_service_ids(action.get("service_ids")) or None,
    )
    return {
        "reply": built["reply"],
        "pending_approval": None,
        "approval_switch_service": None,
        "discount_context": {
            "service_id": int(action.get("service_id") or svc.id),
            "service_name": svc_name,
            "price_inr": live_price,
            "discount_inr": discount,
            "final_price_inr": final_price,
            "source": "approved",
            "approval_id": appr.id,
            "negotiating": True,
            "service_ids": _clean_service_ids(action.get("service_ids")) or None,
        },
        "pending_action": built["pending_action"],
        "pending_offer": built["pending_offer"],
        "pending_order": built.get("pending_order"),
        "pending_booking_context": built.get("pending_booking_context"),
        "reply_kind": (
            "order"
            if built.get("pending_order")
            else (
                "confirm"
                if (built["pending_offer"] or {}).get("confirm_ready")
                else (
                    "slot_list"
                    if built["pending_offer"]
                    else ("confirm" if built["pending_action"] else None)
                )
            )
        ),
        "pending_booking_service": None,
        "tools_ran": list(state.get("tools_ran", [])) + built["tools_ran"],
        "tool_outputs": list(state.get("tool_outputs", [])) + built["tool_outputs"],
        "price_outputs": list(state.get("price_outputs", [])) + built["price_outputs"],
        "tool_events": list(state.get("tool_events", [])) + built["tool_events"],
        "writes_attempted": int(state.get("writes_attempted", 0)) + built["writes_attempted"],
        "changes_made": int(state.get("changes_made", 0)) + built["changes_made"],
    }


async def _run_tool_loop_inner(
    state: AgentState,
    *,
    role: str,
    llm: LLMProvider,
    ctx: ToolContext,
) -> AgentState:
    system_prompt = load_system_prompt(
        state.get("business_name", "Salon"),
        state.get("business_type", "salon"),
        now=ctx.now,
        customer_language=detect_language(state.get("user_message", "")),
    )
    if role == "booking":
        parsed = parse_hinglish_datetime(state.get("user_message", ""), ctx.now)
        # M6 Step 1 Fix 2: order turn par datetime-clarify pehle nahi —
        # order summary deterministic handler neeche chalta hai.
        _order_first = state.get("intent") in (
            "order_confirm",
            "order_later",
            "order_cancel",
        ) or len(state.get("detected_service_ids") or []) >= 2 or bool(
            state.get("detected_service_ids") and state.get("unknown_addon")
        )
        if parsed.ambiguous and parsed.clarification_prompt and not _order_first:
            return {
                "reply": parsed.clarification_prompt,
                "tools_ran": list(state.get("tools_ran", [])),
                "tool_outputs": list(state.get("tool_outputs", [])),
                "tool_events": list(state.get("tool_events", [])),
                "writes_attempted": int(state.get("writes_attempted", 0)),
                "changes_made": int(state.get("changes_made", 0)),
                "llm_usage": list(state.get("llm_usage", [])),
            }
    tools = allowed_tools_for_business(ctx.business_type, role)
    convo: list[dict[str, Any]] = list(state.get("messages", []))

    tools_ran = list(state.get("tools_ran", []))
    tool_outputs = list(state.get("tool_outputs", []))
    # M3: prices may only come from the services table (get_live_prices /
    # Service rows). KB chunk prices are tracked separately so the price
    # guard can block an old price list leaking into a reply.
    price_outputs = list(state.get("price_outputs", []))
    kb_sources = list(state.get("kb_sources", []))
    kb_price_amounts = list(state.get("kb_price_amounts", []))
    tool_events = list(state.get("tool_events", []))
    llm_usage = list(state.get("llm_usage", []))
    writes_attempted = int(state.get("writes_attempted", 0))
    changes_made = int(state.get("changes_made", 0))
    no_change_reason = state.get("no_change_reason")
    pending_action = state.get("pending_action")
    pending_offer = state.get("pending_offer")
    handoff = bool(state.get("handoff", False))
    handoff_reason = state.get("handoff_reason")

    step_no = len(tools_ran) + 1
    # Is turn ka interactive reply type (worker buttons isi se bandhe
    # hain, stale pending state se nahi). Sirf offer/confirm banne par
    # set hota hai; baaki sab jawab plain text jate hain.
    loop_reply_kind: str | None = None
    jtag = f"job_id={ctx.job_id} " if ctx.job_id is not None else ""
    last_closed_offer: dict[str, Any] | None = None

    # M6 Step 1: interactive-list slot tap. Deterministic and LLM-free:
    # the tap is re-validated against the DB (see _handle_slot_tap), then
    # the normal confirm flow takes over. Typed replies never enter here.
    if role == "booking" and state.get("slot_tap_id"):
        tap = await _handle_slot_tap(ctx, state, step_no, jtag)
        if tap.get("tool_json"):
            tools_ran.append("check_slots")
            tool_outputs.append(tap["tool_json"])
            if tap.get("human_summary"):
                tool_outputs.append(tap["human_summary"])
            tool_events.append(
                {
                    "tool": "check_slots",
                    "status": tap.get("status", "done"),
                    "summary": "slot tap revalidate",
                }
            )
        tool_outputs.extend(tap["extra_outputs"])
        price_outputs.extend(tap["extra_outputs"])
        return {
            "reply": tap["reply"],
            "tools_ran": tools_ran,
            "tool_outputs": tool_outputs,
            "price_outputs": price_outputs,
            "kb_sources": kb_sources,
            "kb_price_amounts": kb_price_amounts,
            "tool_events": tool_events,
            "writes_attempted": writes_attempted,
            "changes_made": changes_made,
            "no_change_reason": no_change_reason,
            "pending_action": tap["pending_action"],
            "pending_offer": tap["pending_offer"],
            "reply_kind": tap.get("reply_kind"),
            "pending_booking_context": None,
            "pending_booking_service": None,
            "handoff": handoff,
            "handoff_reason": handoff_reason,
            "llm_usage": llm_usage,
        }


    # Q47b (matrix F1): confirm card pending hote hue explicit
    # appointment cancel/reschedule aaye to purana card haarega.
    # Supervisor intent "booking" bhejta hai, par neeche wala
    # cancel handler `not pending_action` par band tha — card
    # pending ho to asal cancel kabhi chalta hi nahi tha.
    # Same-ID cancel repeat par wahi card dobara dikhega (do
    # card/execute kabhi nahi); warna stale card + discount
    # context phenk kar handler tak raasta saaf hoga.
    if role == "booking" and pending_action:
        _q47b_decision = _q47b_bypass_decision(
            state.get("user_message", ""), pending_action
        )
        if _q47b_decision == "keep_card":
            _keep_summary = str(pending_action.get("human_summary") or "")
            if not _keep_summary:
                _keep_id = (pending_action.get("arguments") or {}).get(
                    "appointment_id"
                )
                _keep_summary = f"*Appointment ID {_keep_id}* ki booking cancel"
            _keep_reply = _lt(_lang(state), "confirm_ask", summary=_keep_summary)
            return {
                "reply": _keep_reply,
                "tools_ran": tools_ran,
                "tool_outputs": tool_outputs + [_keep_summary, _keep_reply],
                "price_outputs": price_outputs,
                "kb_sources": kb_sources,
                "kb_price_amounts": kb_price_amounts,
                "tool_events": tool_events,
                "writes_attempted": writes_attempted,
                "changes_made": changes_made,
                "no_change_reason": no_change_reason,
                "pending_action": pending_action,
                "pending_offer": pending_offer,
                "reply_kind": "confirm",
                "pending_booking_context": state.get("pending_booking_context"),
                "pending_booking_service": state.get("pending_booking_service"),
                "handoff": handoff,
                "handoff_reason": handoff_reason,
                "llm_usage": llm_usage,
            }
        if _q47b_decision == "discard_and_handle":
            pending_action = None
            pending_offer = None
            state = {
                **state,
                "pending_action": None,
                "pending_offer": None,
                "discount_context": None,
            }

    # --- Audit-2 deterministic guards (30 Dec 2026) ---
    # LLM se pehle, picker/prefetch se pehle: galat time/date par
    # purani date/slot se booking kabhi nahi, negation ulta kabhi
    # nahi, unknown service saaf mana, aur implicit reschedule
    # ("meri booking 1 baje kar do") maujooda booking ho to wahi
    # purana reschedule prefetch chalega. Tap turn isse bahar hai.
    _implicit_resched_existing = False
    if role == "booking" and not (
        state.get("slot_tap_id")
        or state.get("service_tap_id")
        or state.get("booking_tap_id")
    ):
        _a2_msg = state.get("user_message", "") or ""
        # "25 baje mat karna, 4 baje" sudhaar hai, galat samay
        # nahi — galat hissa hata kar aage ke saare parser
        # (scenario/picker/prefetch) sahi samay hi dekhenge.
        _a2_corrected = corrected_invalid_time_text(_a2_msg)
        if _a2_corrected:
            _a2_msg = _a2_corrected
            state = {**state, "user_message": _a2_corrected}
        _a2_parsed = parse_hinglish_datetime(_a2_msg, ctx.now)

        def _a2_return(reply, *, pending_action=pending_action,
                       pending_offer=pending_offer,
                       pending_order=state.get("pending_order"),
                       context=state.get("pending_booking_context"),
                       extra=None, handoff_flag=None,
                       handoff_reason_flag=None, writes=0,
                       reply_kind=None):
            extra = list(extra or [reply])
            return {
                "reply": reply,
                "tools_ran": tools_ran,
                "tool_outputs": tool_outputs + extra,
                "price_outputs": price_outputs + extra,
                "kb_sources": kb_sources,
                "kb_price_amounts": kb_price_amounts,
                "tool_events": tool_events,
                "writes_attempted": writes_attempted + writes,
                "changes_made": changes_made + writes,
                "no_change_reason": no_change_reason,
                "pending_action": pending_action,
                "pending_offer": pending_offer,
                "pending_order": pending_order,
                "pending_booking_context": context,
                "pending_booking_service": state.get("pending_booking_service"),
                "discount_context": state.get("discount_context"),
                "reply_kind": reply_kind,
                "handoff": handoff if handoff_flag is None else handoff_flag,
                "handoff_reason": (
                    handoff_reason if handoff_reason_flag is None
                    else handoff_reason_flag
                ),
                "llm_usage": llm_usage,
            }

        # 13: galat samay — order/multi raasta bhi purani slot se
        # booking nahi banayega; pending state waisa hi rehta hai.
        if _a2_parsed.invalid_time:
            return _a2_return(
                _a2_parsed.clarification_prompt
                or f'"{_a2_parsed.invalid_time}" sahi samay nahi hai. '
                "Sahi time batao, jaise shaam 4 baje."
            )
        # 15: na-hone-wali date ("31 February") saaf bolo.
        _bad_date = invalid_date_phrase(
            _a2_msg, year=ctx.now.astimezone(IST).year
        )
        if _bad_date:
            return _a2_return(
                f'"{_bad_date}" ki date hoti hi nahi hai — sahi date '
                "bata dijiye, jaise 15 February."
            )
        # 12: negation — mana wala action kabhi nahi hoga. Mixed
        # line me positive dusra action aage chalega (neeche
        # prefetch me mana wala hissa band rehta hai).
        _neg = negated_actions(_a2_msg)
        if _neg and not has_positive_action(_a2_msg, _neg):
            _pa_tool = str((pending_action or {}).get("tool_name") or "")
            _keep_action = pending_action
            if (
                ("cancel" in _neg and _pa_tool == "cancel_appointment")
                or ("reschedule" in _neg and _pa_tool == "reschedule_appointment")
                or ("book" in _neg and _pa_tool == "book_appointment")
            ):
                _keep_action = None
            if "cancel" in _neg:
                _ack = (
                    "Theek hai, cancel nahi kiya hai. "
                    "Aur koi madad chahiye?"
                )
            elif "reschedule" in _neg:
                _ack = (
                    "Theek hai, booking ka samay nahi badla hai. "
                    "Aur koi madad chahiye?"
                )
            else:
                _ack = (
                    "Theek hai, koi booking nahi ki hai. "
                    "Jab chahiye ho to bata dijiyega."
                )
            return _a2_return(
                _ack,
                pending_action=_keep_action,
                pending_offer=None if "book" in _neg else pending_offer,
                pending_order=(
                    None if "book" in _neg else state.get("pending_order")
                ),
            )
        # Audit-3 B do-kaam: timing/address sawal booking raaste
        # par aaye to girega nahi. Booking maang saath ho to jawab
        # _a2_do_kaam_prefix me jud chuka hai aur booking aage
        # chalegi; sirf timing/address ho to yahin data se jawab
        # (LLM-fail par bhi), data na ho to partial handoff.
        _a2_detected = [
            int(i) for i in (state.get("detected_service_ids") or [])
        ]
        if is_timing_question(_a2_msg) or is_address_question(_a2_msg):
            _a2_booking_part = (
                is_implicit_reschedule_request(_a2_msg)
                or is_booking_request_text(_a2_msg)
                or _explicit_appointment_change(_a2_msg)
            )
            if not _a2_booking_part:
                _biz_info_a2 = await ctx.db.get(Business, ctx.business_id)
                _info_parts_a2: list[str] = []
                _info_extra_a2: list[str] = []
                _info_missing_a2 = False
                if is_timing_question(_a2_msg):
                    _hours_a2 = format_opening_hours(
                        _biz_info_a2.opening_hours if _biz_info_a2 else None
                    )
                    if _hours_a2:
                        _info_parts_a2.append(_hours_a2)
                    else:
                        _info_missing_a2 = True
                if is_address_question(_a2_msg):
                    _addr_a2 = str(
                        ((_biz_info_a2.settings or {}).get("address") or "")
                        if _biz_info_a2 else ""
                    ).strip()
                    if _addr_a2:
                        _info_parts_a2.append(
                            f"Humara address hai: *{_addr_a2}*."
                        )
                        _info_extra_a2.append(_addr_a2)
                    else:
                        _info_missing_a2 = True
                if _info_missing_a2:
                    await _create_unknown_fact_handoff(
                        ctx, _a2_msg.strip()
                    )
                    _info_parts_a2.append(
                        "Maafi, iski pakki jaankari mere paas nahi "
                        "hai — maine team ko bhej diya hai, wo jald "
                        "bata degi. Booking ke liye yahin bata "
                        "dijiye, main madad kar dunga."
                    )
                # HOLD-20 (1 Jan 2027): aadhi booking ke beech timing
                # jawab ke baad wahi step resume — service ka naam
                # lekar (HARD-19 facility pattern), context waisa ka
                # waisa, koi write nahi. Slot/order/confirm step par
                # purana _pending_resume_reply hi sach hai.
                _resume_a2: str | None = None
                _resume_kind_a2: str | None = None
                _ctx_a2 = state.get("pending_booking_context") or {}
                _ctx_ids_a2: list[int] = []
                if _ctx_a2.get("service_id"):
                    _ctx_ids_a2.append(int(_ctx_a2["service_id"]))
                for _cid_a2 in list(_ctx_a2.get("service_ids") or []):
                    if int(_cid_a2 or 0) and int(_cid_a2) not in _ctx_ids_a2:
                        _ctx_ids_a2.append(int(_cid_a2))
                if (
                    _ctx_ids_a2
                    # Choice/list step (addon/booking/staff) par naam
                    # wala resume step badal dega — wahan neeche wala
                    # _pending_resume_reply hi sahi step dega.
                    and not _ctx_a2.get("kind")
                    and not _ctx_a2.get("services")
                    and not pending_offer
                    and not pending_action
                    and not state.get("pending_order")
                ):
                    _rows_a2 = await _load_live_services(ctx, _ctx_ids_a2)
                    if _rows_a2:
                        _names_a2 = " + ".join(r.name for r in _rows_a2)
                        _resume_a2 = (
                            f"Aapki *{_names_a2}* booking ke liye kaun "
                            "se din aur kitne baje ka appointment "
                            "book karoon?"
                        )
                        _info_extra_a2.append(_names_a2)
                if _resume_a2 is None:
                    _pr_a2 = _pending_resume_reply(state)
                    if _pr_a2 is not None:
                        _resume_a2 = _pr_a2[0]
                        _resume_kind_a2 = _pr_a2[1]
                        _info_extra_a2.extend(_pr_a2[2])
                if _resume_a2:
                    _info_parts_a2.append(_resume_a2)
                _info_reply_a2 = " ".join(_info_parts_a2)
                return _a2_return(
                    _info_reply_a2,
                    extra=_info_extra_a2 + [_info_reply_a2],
                    reply_kind=_resume_kind_a2,
                )
        # 15: live list se bahar ki salon service ki booking maang
        # ya price sawal ("massage price kitna hai") par saaf
        # "available nahi" + asal list. NA-02 (1 Jan 2027): sirf
        # booking maang par handoff nahi, par price sawal bhi ho
        # to PRD wala unknown_price partial handoff judega
        # (conversation pause nahi) — mana+list UX waisa hi. Sirf
        # fresh maang par — mid-booking/add-on ke purane raaste
        # waisi hi. Bridal/home jaisi catalog-bahar service is
        # shabd-list me hai hi nahi, unka g33 unknown_price
        # handoff waisa hi chalega. Known service saath boli ho
        # ("massage aur haircut") to ye return nahi chalega —
        # unknown ka mana prefix me aayega aur known ki booking
        # aage chalegi (Audit-3 B do-kaam).
        if (
            ctx.business_type == "salon"
            and not _a2_detected
            and not state.get("unknown_addon")
            and not pending_action
            and not pending_offer
            and not state.get("pending_order")
            and not state.get("pending_booking_context")
            and (
                is_booking_request_text(_a2_msg)
                or is_price_question(_a2_msg)
                or is_price_question_claim(_a2_msg)
            )
            and unknown_salon_service(_a2_msg, [])
        ):
            _live_names = [
                s.name
                for s in (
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
                if s.name
            ]
            _unknown_svc = unknown_salon_service(_a2_msg, _live_names)
            if _unknown_svc:
                _list_part = (
                    " Humari services hain: "
                    + ", ".join(f"*{n}*" for n in _live_names[:8])
                    + ". Inme se koi book karoon?"
                    if _live_names
                    else " Koi aur madad chahiye?"
                )
                # HOLD-14: rupaye/loge-na wala daava bhi price sawal
                # hai — unknown_price handoff judega, daam invent nahi.
                _price_ask_a2 = (
                    is_price_question(_a2_msg)
                    or is_price_question_claim(_a2_msg)
                )
                _team_part_a2 = ""
                _writes_a2 = 0
                if _price_ask_a2:
                    _created_a2 = await _create_unknown_price_handoff(
                        ctx, _unknown_svc
                    )
                    _writes_a2 = 1 if _created_a2 else 0
                    _team_part_a2 = (
                        " Maine team ko bhej diya hai — wo iski "
                        "pakki jaankari de degi."
                    )
                return _a2_return(
                    f"Maafi, *{_unknown_svc}* service humare yahan "
                    f"available nahi hai.{_team_part_a2}{_list_part}",
                    extra=_live_names + [_unknown_svc],
                    handoff_flag=True if _price_ask_a2 else None,
                    handoff_reason_flag=(
                        "unknown_price" if _price_ask_a2 else None
                    ),
                    writes=_writes_a2,
                )
        # 1: implicit reschedule — service naam saath bola ho
        # ("meri haircut booking 1 baje kar do") tab bhi yahi
        # raasta hai (Audit-3 B: detected service par gate band
        # tha, nayi booking picker khul jata tha). Asal booking
        # ho to reschedule raasta; booking hai hi nahi to saaf
        # jawab, chupchaap nayi booking picker nahi.
        if is_implicit_reschedule_request(_a2_msg):
            _existing_id = (
                await ctx.db.execute(
                    select(Appointment.id)
                    .where(
                        Appointment.business_id == ctx.business_id,
                        Appointment.customer_id == ctx.customer_id,
                        Appointment.status == "confirmed",
                        Appointment.starts_at >= ctx.now,
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()
            _implicit_resched_existing = _existing_id is not None
            if not _implicit_resched_existing:
                return _a2_return(
                    "Aapki koi upcoming booking nahi mili, isliye "
                    "samay badalne ke liye koi booking hai hi nahi. "
                    "Nayi booking karni ho to service ka naam aur "
                    "din/samaye bata dijiye, main book kar dunga.",
                    extra=[],
                )

    # --- Scenario pack (2026-12-20): choice handlers + G13 resume ---
    # Ye sab deterministic hai: LLM greeting/fragment par pending
    # state ko kabhi nahi todta, aur list choice sirf server ki
    # bheji hui options me se hoti hai.
    # Matrixfix7: explicit appointment cancel/reschedule par
    # scenario pack (picker/choice handlers) nahi chalega —
    # neeche wala deterministic cancel/reschedule prefetch hi
    # chalega. Pehle picker reschedule ke samay ko nayi
    # booking ka confirm card bana deta tha aur asal booking
    # ka samay badalta hi nahi tha (staff_choice /
    # order_discount_card salon cells). Choice/date jawabon
    # me explicit shabd hote hi nahi, isliye unke handler
    # waise hi chalte rahenge.
    if (
        role == "booking"
        and not _explicit_appointment_change(state.get("user_message", ""))
        and not _implicit_resched_existing
    ):
        _msg_low = " ".join((state.get("user_message", "") or "").lower().split())
        _pctx0 = dict(state.get("pending_booking_context") or {})
        _porder0 = state.get("pending_order") or {}

        def _scenario_return(reply, *, reply_kind=None, pending_action=None, pending_offer=None, pending_order=None, context=None, extra=None, writes=0, changes=0):
            extra = list(extra or [])
            return {
                "reply": reply,
                "tools_ran": tools_ran,
                "tool_outputs": tool_outputs + extra,
                "price_outputs": price_outputs + extra,
                "kb_sources": kb_sources,
                "kb_price_amounts": kb_price_amounts,
                "tool_events": tool_events,
                "writes_attempted": writes_attempted + writes,
                "changes_made": changes_made + changes,
                "no_change_reason": no_change_reason,
                "pending_action": pending_action,
                "pending_offer": pending_offer,
                "pending_order": pending_order,
                "pending_booking_context": context,
                "pending_booking_service": state.get("pending_booking_service"),
                "discount_context": state.get("discount_context"),
                "reply_kind": reply_kind,
                "handoff": handoff,
                "handoff_reason": handoff_reason,
                "llm_usage": llm_usage,
            }

        # 6a/6b (1 Jan 2027, Shivam live case): maujooda booking
        # samay sawal aur time-change sawal ke jawab ALAG hain.
        # 6a "Kya time ho sakta hai" = booking samay + approval
        # status. 6b "Kya time change ho sakta hai" = naya samay
        # NAHI poochhna, seedha booking ke BAAD wale slots ki list.
        # Approval pending dono me apni jagah; koi write nahi.
        if (
            ctx.business_type in BOOKING_BUSINESS_TYPES
            and state.get("intent") == "booking"
            and not state.get("slot_tap_id")
            and not state.get("service_tap_id")
            and not state.get("booking_tap_id")
            and (
                _time_change_query(state.get("user_message", ""))
                or _existing_booking_query(state.get("user_message", ""))
            )
        ):
            _explicit_aid = _q47b_explicit_id(state.get("user_message", ""))
            _target_appt = None
            if _explicit_aid is not None:
                _cand_appt = await ctx.db.get(Appointment, int(_explicit_aid))
                if (
                    _cand_appt is not None
                    and int(_cand_appt.customer_id) == int(ctx.customer_id)
                    and int(_cand_appt.business_id) == int(ctx.business_id)
                    and _cand_appt.status == "confirmed"
                    and _cand_appt.starts_at >= ctx.now
                ):
                    _target_appt = _cand_appt
                else:
                    _status_line_x, _status_src_x = _approval_status_line(state)
                    _reply_x = (
                        "Is Appointment ID ki koi upcoming confirmed "
                        "booking aapke naam par nahi mili."
                    ) + _status_line_x
                    return _scenario_return(
                        _reply_x,
                        pending_action=pending_action,
                        pending_offer=pending_offer,
                        pending_order=state.get("pending_order"),
                        context=state.get("pending_booking_context"),
                        extra=_status_src_x + [_reply_x],
                    )
            if _time_change_query(state.get("user_message", "")):
                _tc_res = await _time_change_offer(
                    ctx, state, step_no, appt=_target_appt
                )
                tools_ran.extend(
                    ["check_slots"] * len(_tc_res["check_events"])
                )
                tool_outputs.extend(_tc_res["check_outputs"])
                tool_events.extend(_tc_res["check_events"])
                step_no = int(_tc_res["step_no"])
                return _scenario_return(
                    _tc_res["reply"],
                    reply_kind=_tc_res["reply_kind"],
                    pending_action=_tc_res["pending_action"],
                    pending_offer=_tc_res["pending_offer"],
                    pending_order=state.get("pending_order"),
                    context=_tc_res["context"],
                    extra=_tc_res["extra"],
                )
            _ex_res = await _existing_booking_answer(
                ctx, state, appt=_target_appt
            )
            return _scenario_return(
                _ex_res["reply"],
                reply_kind=_ex_res["reply_kind"],
                pending_action=_ex_res["pending_action"],
                pending_offer=_ex_res["pending_offer"],
                pending_order=state.get("pending_order"),
                context=_ex_res["context"],
                extra=_ex_res["extra"],
            )

        # Fix18 cross-file (Area 1) + Fix8 (g18/g_haan_retap):
        # stale confirm re-tap (typed bare "haan" ya purana
        # Haan, Confirm button dobara). Guard SIRF tab chalta
        # hai jab message asal me sirf confirm ho — reschedule/
        # cancel/change shabd, date/time signal, service naam
        # ya tap ho to ye naya asal request hai aur guard
        # kabhi nahi katega (g18: "reschedule kar do" me
        # "kar do" confirm-shabd hai, purana guard use stale
        # haan samajh kar reschedule branch se pehle hi
        # already-booked jawab de deta tha; ab reschedule apne
        # branch me own-slot/atomic check ke saath jata hai).
        # Pending confirm sawal (pending_action/offer/order)
        # ho to haan asal jawab hai — guard band. Active
        # choice context (staff/booking/reschedule_target)
        # bhi guard se bahar hai; bina-kind wala picker
        # residue context ({service_id, date_iso}) stale tap
        # ko slot list me nahi badal sakta — guard use saaf
        # karke already-booked/clarify deta hai. Koi write
        # kabhi nahi hota.
        _stale_parsed = parse_hinglish_datetime(state.get("user_message", ""), ctx.now)
        _stale_ctx_kind = str(_pctx0.get("kind") or "")
        _stale_blocked_words = any(
            w in _msg_low
            for w in ("reschedule", "cancel", "radd", "shift", "badal", "change")
        )
        # Fix5-A3: history hint guard se pehle pakdo. Booking ke
        # baad pending_offer residue reh jaye (pending_action
        # kharch ho chuka hai) to purana guard `not pending_offer`
        # par band ho jata tha aur stale Haan slot list khol
        # deta tha. Ab: pending_action na ho aur history me
        # kharch ho chuki confirmation ho to offer residue ke
        # hote hue bhi guard DB sach se faisla karega. Fresh
        # confirm par pending_action hamesha pre-armed rehta
        # hai, isliye asal Haan kabhi nahi katega.
        _stale_id_hint = _stale_confirm_appointment_id(state.get("messages"))
        if (
            ctx.business_type in BOOKING_BUSINESS_TYPES
            and state.get("intent") == "booking"
            and _has_confirm(_msg_low)
            and not _has_cancel(_msg_low)
            and not _stale_blocked_words
            and _stale_parsed.target_date is None
            and _stale_parsed.target_time is None
            and _parse_typed_time(state.get("user_message", "")) is None
            and not pending_action
            and (not pending_offer or _stale_id_hint is not None)
            and not _porder0
            and _stale_ctx_kind not in ("staff_choice", "booking_choice", "reschedule_target", "addon_choice")
            and not state.get("pending_booking_service")
            and not state.get("pending_approval")
            and not state.get("discount_context")
            and not state.get("detected_service_ids")
            and not state.get("slot_tap_id")
            and not state.get("service_tap_id")
            and not state.get("booking_tap_id")
        ):
            _stale_appt = None
            _stale_id = _stale_id_hint
            if _stale_id is not None:
                _stale_cand = await ctx.db.get(Appointment, int(_stale_id))
                if (
                    _stale_cand is not None
                    and int(_stale_cand.customer_id) == int(ctx.customer_id)
                    and int(_stale_cand.business_id) == int(ctx.business_id)
                    and _stale_cand.status == "confirmed"
                    and _stale_cand.starts_at >= ctx.now
                ):
                    _stale_appt = _stale_cand
            if _stale_appt is None:
                # Fix8 + Fix5-A3: history candidate na mile ya
                # DB verify na ho paye (cancel/past/mismatch) to
                # DB sach: isi customer ki sabse taaza confirmed
                # aane wali booking. Pehle fallback sirf
                # _stale_id None par chalta tha — history id
                # milne par verify fail hote hi guard clarify
                # par gir jata tha, asal confirmed booking
                # hote hue bhi.
                _stale_appt = (
                    await ctx.db.execute(
                        select(Appointment)
                        .where(
                            Appointment.business_id == ctx.business_id,
                            Appointment.customer_id == ctx.customer_id,
                            Appointment.status == "confirmed",
                            Appointment.starts_at >= ctx.now,
                        )
                        .order_by(Appointment.id.desc())
                        .limit(1)
                    )
                ).scalars().first()
            if _stale_appt is not None:
                _stale_svc = await ctx.db.get(Service, int(_stale_appt.service_id))
                _stale_name = _stale_svc.name if _stale_svc else "Service"
                _stale_when = format_human_datetime(_stale_appt.starts_at, ctx.now)
                _stale_reply = (
                    f"Aapki booking pehle hi confirm hai — *{_stale_name}* "
                    f"*{_stale_when}* par pehle hi pakki hai. "
                    f"*Appointment ID: {int(_stale_appt.id)}*."
                )
                _enrich_s = await _booking_enrichment(ctx, state, int(_stale_appt.id))
                _src_s = [
                    f"Appointment ID {int(_stale_appt.id)}",
                    f"{_stale_name} {_stale_when}",
                ]
                if _enrich_s:
                    _stale_reply += _enrich_s[0]
                    _src_s.append(_enrich_s[1])
                _stale_reply += " Cancel ya time badalne ke liye 'cancel' / 'reschedule' likh dein."
                return _scenario_return(
                    _stale_reply,
                    reply_kind=None,
                    extra=_src_s + [_stale_reply],
                )
            # Fix5-A3: offer residue hai par koi verified
            # confirmed booking nahi (booking cancel ho chuki
            # hai ya history purani hai) — guard yahan faisla
            # nahi karega; asal pending step (resume/picker)
            # aage chalega. Clarify sirf bina-offer wale stale
            # tap par hai, warna zinda slot step clarify se
            # kat jata.
            if pending_offer:
                pass
            else:
                # Koi confirmed booking nahi: stale tap par slot
                # list hawa se kabhi nahi — safe clarify. Picker
                # residue context waisa hi rehta hai taaki agla
                # date/service jawab wahi se aage badhe.
                _stale_ctx_svc = _pctx0.get("service_id")
                _stale_clarify = "Zaroor! Kaunsi service ke liye aur kaun se din ka appointment book karoon?"
                _stale_extra = [_stale_clarify]
                if _stale_ctx_svc:
                    _stale_svc_obj = await ctx.db.get(Service, int(_stale_ctx_svc))
                    if _stale_svc_obj is not None and _stale_svc_obj.name:
                        _stale_clarify = (
                            f"Zaroor! *{_stale_svc_obj.name}* ke liye kaun se din "
                            "aur kitne baje ka appointment book karoon?"
                        )
                        _stale_extra = [
                            f"{_stale_svc_obj.name} {_svc_price_str(_stale_svc_obj)}",
                            _stale_clarify,
                        ]
                return _scenario_return(
                    _stale_clarify,
                    reply_kind=None,
                    context=state.get("pending_booking_context"),
                    extra=_stale_extra,
                )

        # Matrixfix (2026-12-21): "Baad me bataunga" booking ke
        # beech me deferral hai — request waisi hi rakho, list
        # dobara mat thopo. Pehle picker wahi service list phir
        # bhej deta tha (customer ne abhi mana kiya tha). Pending
        # order par ye branch nahi chalta (order_later ka apna
        # order-buttons wala raasta hai).
        _deferral = (
            state.get("intent") == "booking"
            and not _porder0
            and not state.get("detected_service_ids")
            and not state.get("slot_tap_id")
            and not state.get("service_tap_id")
            and not state.get("booking_tap_id")
            and (
                "baad me" in _msg_low
                or "baad mein" in _msg_low
                or _msg_low in ("later", "phir bataunga", "phir bataungi")
            )
            and not _has_confirm(_msg_low)
            and not _has_cancel(_msg_low)
            and _stale_parsed.target_date is None
            and _stale_parsed.target_time is None
            and _parse_typed_time(state.get("user_message", "")) is None
        )
        if _deferral:
            _defer_reply = (
                "Theek hai, koi jaldi nahi — aapki request yahin rakhi "
                "hai. Jab ready ho to bata dijiyega."
            )
            return _scenario_return(
                _defer_reply,
                pending_action=pending_action,
                pending_offer=pending_offer,
                pending_order=state.get("pending_order"),
                context=state.get("pending_booking_context"),
                extra=[_defer_reply],
            )

        # Matrixfix: ask_service context (bina service ke final
        # price/discount maang) — service list do, maang context
        # me yaad rakho. Service chunte hi supervisor wahi maang
        # card/approval me badal deta hai.
        _dc_ask_svc = state.get("discount_context") or {}
        _svc_resolvable = bool(
            state.get("detected_service_ids")
            or state.get("service_tap_id")
            or _pctx0.get("service_id")
            or (state.get("pending_booking_service") or {}).get("service_id")
            or (pending_offer or {}).get("service_id")
            or ((pending_action or {}).get("arguments") or {}).get("service_id")
        )
        if (
            state.get("intent") == "booking"
            and _dc_ask_svc.get("ask_service")
            and not _svc_resolvable
            and not _porder0
        ):
            _options_ask = await _live_service_options(ctx)
            if _options_ask:
                _target_ask = _dc_ask_svc.get("requested_final_price_inr")
                _disc_ask = _dc_ask_svc.get("requested_discount_inr")
                if _target_ask:
                    _lead_ask = (
                        f"Theek hai — *₹{int(_target_ask)}* final price ki "
                        "maang note kar li hai. "
                    )
                    _src_ask = [f"final price {int(_target_ask)}"]
                elif _disc_ask:
                    _lead_ask = (
                        f"Theek hai — *₹{int(_disc_ask)}* discount ki "
                        "maang note kar li hai. "
                    )
                    _src_ask = [f"discount {int(_disc_ask)}"]
                else:
                    _lead_ask = "Theek hai — discount ki maang note kar li hai. "
                    _src_ask = []
                _reply_ask = _lead_ask + "Kaunsi service ke liye chahiye? Neeche list se chunein:"
                _ctx_ask = {
                    "date_iso": (
                        _stale_parsed.target_date.isoformat()
                        if _stale_parsed.target_date
                        else _pctx0.get("date_iso")
                    ),
                    "time_cand": _pctx0.get("time_cand"),
                    "services": _options_ask,
                    "requested_final_price_inr": _target_ask,
                    "requested_discount_inr": _disc_ask,
                }
                _src_ask += [f"{o['name']} {o['price_inr']}" for o in _options_ask]
                _src_ask.append(_reply_ask)
                return _scenario_return(
                    _reply_ask,
                    reply_kind="service_list",
                    pending_action=pending_action,
                    pending_offer=pending_offer,
                    context=_ctx_ask,
                    extra=_src_ask,
                )

        # G15: delivery address capture (kirana). Address manga gaya
        # tha; ye jawab address hai — order par store karke summary
        # dobara confirm ke saath bhejo.
        if _porder0.get("awaiting_address") and state.get("intent") == "booking":
            # Matrixfix4: har jawab address nahi hai. Cancel/
            # discount/service turn neeche wale handler par
            # jayenge; greeting/fragment par address dobara
            # poochha jayega (order waisa hi pending).
            _addr_msg = state.get("user_message", "") or ""
            _addr_low = " ".join(_addr_msg.lower().split())
            _addr_dc = state.get("discount_context") or {}
            _addr_actionable = bool(
                any(
                    w in _addr_low
                    for w in ("cancel", "reschedule", "shift", "badal", "change", "radd")
                )
                or _explicit_appointment_change(_addr_msg)
                or _addr_dc.get("ask_amount")
                or (
                    _addr_dc.get("final_price_inr") is not None
                    and _addr_dc.get("fresh_turn")
                )
                or state.get("detected_service_ids")
            )
            _looks_addr = bool(
                re.search(r"\d", _addr_low)
                or ("," in _addr_low and len(_addr_low) >= 10)
                or any(
                    w in _addr_low
                    for w in (
                        "road", "street", "nagar", "colony", "gali",
                        "mohalla", "chowk", "sector", "house", "flat",
                        "block", "phase", "pin", "near", "paas",
                    )
                )
            )
            if _addr_actionable:
                pass
            elif not _looks_addr:
                _addr_reply = (
                    "Order ke liye delivery address chahiye — "
                    "apna pura address bata dijiye (house number, "
                    "area, sheher)."
                )
                return _scenario_return(
                    _addr_reply,
                    pending_order=_porder0,
                    pending_action=pending_action,
                    pending_offer=pending_offer,
                    context=state.get("pending_booking_context"),
                    extra=[_addr_reply],
                )
            else:
                _addr = " ".join(_addr_msg.split())[:300]
                _new_order = {**_porder0, "awaiting_address": False, "delivery_address": _addr}
                _items_a = list(_new_order.get("items") or [])
                _total_a = str(_new_order.get("total_inr") or "")
                _reply_a = (
                    f"Address mil gaya: *{_addr}*. Aapka order ye raha:\n"
                    + "\n".join(f"• *{it.get('name')}* — *{_price_disp(str(it.get('price_inr')))}*" for it in _items_a)
                    + f"\n*Total: {_price_disp(_total_a)}*\n"
                    "Order pakka karne ke liye *Order confirm* dabaiye, "
                    "ya baad me karna ho to *Baad me bataunga*."
                )
                _extra_a = [f"{it.get('name')} {it.get('price_inr')}" for it in _items_a]
                _extra_a.append(f"Total {_total_a}")
                _extra_a.append(_reply_a)
                return _scenario_return(
                    _reply_a, reply_kind="order", pending_order=_new_order,
                    pending_action=pending_action, pending_offer=pending_offer,
                    context=state.get("pending_booking_context"), extra=_extra_a,
                )

        # G6: multi-booking choice (tap ya typed number/naam).
        if _pctx0.get("kind") == "booking_choice":
            _options0 = list(_pctx0.get("options") or [])
            _chosen0 = None
            _tap_raw = str(state.get("booking_tap_id") or "")
            if _tap_raw.startswith("booking_"):
                try:
                    _tap_aid = int(_tap_raw.split("_", 1)[1])
                    _chosen0 = next((o for o in _options0 if int(o.get("appointment_id") or 0) == _tap_aid), None)
                except (ValueError, IndexError):
                    _chosen0 = None
            # Matrixfix: discount/add/nayi booking maang par service
            # naam milna choice jawab nahi hai ("Keratin par 300
            # discount do" par cancel card nahi banege).
            _dc0 = state.get("discount_context") or {}
            _bc_cancel_words = any(
                w in _msg_low
                for w in ("cancel", "reschedule", "shift", "badal", "change", "radd")
            )
            _bc_option_sids = {
                int(o.get("service_id") or 0)
                for o in _options0
                if int(o.get("service_id") or 0)
            }
            _bc_new_service = bool(
                state.get("detected_service_ids")
                and any(
                    int(d) not in _bc_option_sids
                    for d in (state.get("detected_service_ids") or [])
                )
                and not _bc_cancel_words
            )
            _bc_not_choice = bool(
                _dc0.get("ask_amount")
                or (_dc0.get("final_price_inr") is not None and _dc0.get("fresh_turn"))
                or _dc0.get("ask_service")
                or _bc_new_service
                or state.get("intent") in ("order_confirm", "order_later", "order_cancel")
                or (
                    state.get("detected_service_ids")
                    and any(w in _msg_low for w in ("book kar", "chahiye", "appointment"))
                    and not _bc_cancel_words
                )
                or (
                    state.get("detected_service_ids")
                    and any(w in _msg_low for w in ("bhi add", "add kar", "add kardo", "ke saath"))
                )
            )
            if _chosen0 is None and not _bc_not_choice:
                _chosen0 = _choice_from_text(state.get("user_message", ""), _options0)
            if _chosen0 is not None:
                _aid0 = int(_chosen0["appointment_id"])
                _appt0 = await ctx.db.get(Appointment, _aid0)
                if _appt0 is None or _appt0.customer_id != ctx.customer_id or int(_appt0.business_id) != int(ctx.business_id) or _appt0.status != "confirmed":
                    return _scenario_return(
                        "Maafi, ye booking ab available nahi hai. Koi aur madad chahiye?",
                        extra=[],
                    )
                _svc0 = await ctx.db.get(Service, _appt0.service_id)
                _svc_name0 = (
                    _svc0.name
                    if _svc0 and int(_svc0.business_id) == int(ctx.business_id)
                    else "Service"
                )
                _when0 = format_human_datetime(_appt0.starts_at, ctx.now)
                if _pctx0.get("action") == "cancel":
                    _summary0 = f"*Appointment ID {_aid0}* (*{_svc_name0}*, *{_when0}*) ki booking cancel"
                    return _scenario_return(
                        _lt(_lang(state), "confirm_ask", summary=_summary0),
                        reply_kind="confirm",
                        pending_action={"tool_name": "cancel_appointment", "arguments": {"appointment_id": _aid0}, "human_summary": _summary0},
                        extra=[_summary0],
                    )
                # 6b: booking chuni gayi aur iraada time-change
                # sawal tha — din-samay nahi poochhna, us booking
                # ke BAAD wale khaali slots seedha list me.
                if _pctx0.get("after_existing_slots"):
                    _tc_choice = await _time_change_offer(
                        ctx, state, step_no, appt=_appt0
                    )
                    tools_ran.extend(
                        ["check_slots"] * len(_tc_choice["check_events"])
                    )
                    tool_outputs.extend(_tc_choice["check_outputs"])
                    tool_events.extend(_tc_choice["check_events"])
                    step_no = int(_tc_choice["step_no"])
                    return _scenario_return(
                        _tc_choice["reply"],
                        reply_kind=_tc_choice["reply_kind"],
                        pending_action=_tc_choice["pending_action"],
                        pending_offer=_tc_choice["pending_offer"],
                        pending_order=state.get("pending_order"),
                        context=_tc_choice["context"],
                        extra=_tc_choice["extra"],
                    )
                # Reschedule: naya samay context me ho to seedha
                # confirm, warna samay poochho (booking chuni ja chuki).
                # Date bola hi na gaya ho to context me sirf samay
                # hai (new_time) — date chuni hui booking ki hi
                # lagegi, aaj ki kabhi nahi.
                _new_iso0 = _pctx0.get("new_starts_at")
                _new_dt0 = None
                if _new_iso0:
                    _new_dt0 = datetime.fromisoformat(str(_new_iso0))
                elif _pctx0.get("new_time"):
                    from datetime import time as _time0

                    _new_dt0 = datetime.combine(
                        _appt0.starts_at.astimezone(IST).date(),
                        _time0.fromisoformat(str(_pctx0["new_time"])),
                        tzinfo=IST,
                    )
                if _new_dt0 is not None:
                    # Door ki date par wajah horizon hai, slot
                    # bhara hona nahi — confirm card bhi nahi.
                    _biz0 = await ctx.db.get(Business, ctx.business_id)
                    _horizon0 = (
                        booking_horizon_days(_biz0) if _biz0 else 30
                    )
                    if _new_dt0.astimezone(IST).date() > (
                        ctx.now.astimezone(IST).date()
                        + timedelta(days=_horizon0)
                    ):
                        _reply_h0 = horizon_reply(
                            format_human_datetime(_new_dt0, ctx.now),
                            _horizon0,
                        ) + (
                            f" Aapki purani booking *{_when0}* par "
                            "waisi hi pakki hai."
                        )
                        return _scenario_return(
                            _reply_h0,
                            context={
                                "kind": "reschedule_target",
                                "appointment_id": _aid0,
                            },
                            extra=[
                                f"Appointment ID {_aid0} {_when0}",
                                _reply_h0,
                            ],
                        )
                    # Audit-3 B: list se booking chunne par bhi
                    # confirm card se pehle naya slot free hai ya
                    # nahi, ye jaanch hogi — single-booking raaste
                    # par thi, choice raaste par nahi thi. Bhara
                    # slot ho to purani booking waisi hi pakki,
                    # khaali samay ke saath saaf jawab.
                    if _new_dt0 <= ctx.now:
                        return _scenario_return(
                            f"Ye samay beet chuka hai. Aapki booking *{_when0}* par waisi hi pakki hai — aage ka koi samay bata dijiye?",
                            context={"kind": "reschedule_target", "appointment_id": _aid0},
                            extra=[f"Appointment ID {_aid0} {_when0}"],
                        )
                    _check0 = await execute_tool(ctx, role="booking", step_no=step_no, tool_name="check_slots", raw_args={"service_id": int(_appt0.service_id), "target_date": _new_dt0.astimezone(IST).date().isoformat(), "staff_id": int(_appt0.staff_id)}, confirmed=False)
                    step_no += 1
                    tools_ran.append("check_slots")
                    tool_outputs.append(json.dumps(_check0, ensure_ascii=False))
                    if _check0.get("human_summary"):
                        tool_outputs.append(str(_check0["human_summary"]))
                    tool_events.append({"tool": "check_slots", "status": "done" if _check0.get("ok") else "error", "summary": "booking choice reschedule check"})
                    _free0 = list(_check0.get("slots") or []) if _check0.get("ok") else []
                    _free_ok0 = any(
                        datetime.fromisoformat(i).astimezone(IST) == _new_dt0
                        for i in _free0
                    )
                    if not _free_ok0:
                        _staff0 = await ctx.db.get(Staff, int(_appt0.staff_id))
                        _biz0v = await ctx.db.get(Business, int(ctx.business_id))
                        if _staff0 is not None and _biz0v is not None:
                            _dur0 = int(
                                (_appt0.ends_at - _appt0.starts_at).total_seconds() // 60
                            )
                            try:
                                await _validate_slot_time(
                                    ctx.db,
                                    starts_at=_new_dt0,
                                    duration_min=_dur0,
                                    staff=_staff0,
                                    business=_biz0v,
                                    now=ctx.now,
                                    exclude_appointment_id=int(_appt0.id),
                                    staff_clash_message="New slot is already booked",
                                )
                                await _check_customer_overlap(
                                    ctx.db,
                                    business_id=int(ctx.business_id),
                                    customer_id=int(ctx.customer_id),
                                    starts_at=_new_dt0,
                                    ends_at=_new_dt0 + timedelta(minutes=_dur0),
                                    exclude_appointment_id=int(_appt0.id),
                                )
                                _free_ok0 = True
                            except BookingError:
                                _free_ok0 = False
                    if not _free_ok0:
                        _alts0 = list(_check0.get("human_slots") or [])[:6]
                        _reply_full0 = (
                            f"*{format_human_datetime(_new_dt0, ctx.now)}* ka slot bhara hai — "
                            f"aapki purani booking *{_when0}* par waisi hi pakki hai, kuch cancel nahi hua."
                            + (f" Khaali samay: {', '.join(_alts0)}. Inme se kaunsa karoon?" if _alts0 else " Koi aur din/samaye bata dijiye?")
                        )
                        return _scenario_return(
                            _reply_full0,
                            context={"kind": "reschedule_target", "appointment_id": _aid0},
                            extra=[f"Appointment ID {_aid0} {_when0}", _reply_full0],
                        )
                    _summary0 = f"*Appointment ID {_aid0}* (*{_svc_name0}*, *{_when0}*) ko *{format_human_datetime(_new_dt0, ctx.now)}* par reschedule"
                    return _scenario_return(
                        _lt(_lang(state), "confirm_ask", summary=_summary0),
                        reply_kind="confirm",
                        pending_action={"tool_name": "reschedule_appointment", "arguments": {"appointment_id": _aid0, "new_starts_at": _new_dt0.isoformat()}, "human_summary": _summary0},
                        extra=[_summary0],
                    )
                return _scenario_return(
                    f"Aapki booking *{_when0}* hai. Kaun se din aur kitne baje par reschedule karoon?",
                    context={"kind": "reschedule_target", "appointment_id": _aid0},
                    extra=[f"Appointment ID {_aid0} {_when0}"],
                )
            # Matrixfix: choice resume asal nayi maang ko nahi
            # khayega — discount turn, explicit cancel/reschedule
            # (list se bahar ki ID) aur service-add par neeche wale
            # handler chalenge, list dobara nahi aayegi.
            _dc0 = state.get("discount_context") or {}
            _bc_cancel_words = any(
                w in _msg_low
                for w in ("cancel", "reschedule", "shift", "badal", "change", "radd")
            )
            _bc_booking_req = bool(
                state.get("detected_service_ids")
                and any(w in _msg_low for w in ("book kar", "chahiye", "appointment"))
                and not _bc_cancel_words
            )
            _choice_preempt = bool(
                _dc0.get("ask_amount")
                or (_dc0.get("final_price_inr") is not None and _dc0.get("fresh_turn"))
                or _dc0.get("ask_service")
                or _bc_new_service
                or state.get("intent") in ("order_confirm", "order_later", "order_cancel")
                or _bc_booking_req
                or _explicit_appointment_change(state.get("user_message", ""))
                or (
                    state.get("detected_service_ids")
                    and any(
                        w in _msg_low
                        for w in ("bhi add", "add kar", "add kardo", "ke saath")
                    )
                )
            )
            if not _choice_preempt and not (_is_greeting_only(_msg_low) or _is_fragment(_msg_low)):
                _resume0 = _pending_resume_reply(state)
                if _resume0 is not None:
                    _r0, _k0, _s0 = _resume0
                    return _scenario_return(
                        _r0, reply_kind=_k0, pending_action=pending_action,
                        pending_offer=pending_offer, pending_order=state.get("pending_order"),
                        context=_pctx0, extra=_s0,
                    )

        # G6: reschedule target samay (booking chuni ja chuki hai).
        if _pctx0.get("kind") == "reschedule_target":
            _aid_r = int(_pctx0.get("appointment_id") or 0)
            _appt_r = await ctx.db.get(Appointment, _aid_r) if _aid_r else None
            # G5 IDOR: context ki booking sirf tabhi chalegi jab wo
            # is customer ki ho — dusre ki booking par reschedule
            # kabhi nahi (booking service bhi yahi rokta hai).
            if _appt_r is not None and int(_appt_r.customer_id) != int(ctx.customer_id):
                _appt_r = None
            _parsed_r = parse_hinglish_datetime(state.get("user_message", ""), ctx.now)
            # 6b typed choice: khuli slot list (pending_offer slots)
            # ho to bare number list ka index hai, ghanta nahi —
            # parser "1" ko dopahar 1 baje banata hai aur purani
            # booking bhi 1 baje ho to noop jawab aa jata tha,
            # slot kabhi chuna hi nahi jata tha. Aisa number
            # neeche wale typed-number slot handler par jayega
            # (tap revalidation + reschedule confirm card).
            _offer_slots_r = list(
                (state.get("pending_offer") or {}).get("slots") or []
            )
            _bare_slot_choice_r = bool(
                _offer_slots_r
                and re.fullmatch(r"\d{1,2}", _msg_low)
                and 1 <= int(_msg_low) <= len(_offer_slots_r)
            )
            if (
                _appt_r is not None
                and _parsed_r.target_time is not None
                and not _bare_slot_choice_r
            ):
                _svc_r = await ctx.db.get(Service, _appt_r.service_id)
                _svc_name_r = _svc_r.name if _svc_r else "Service"
                _when_r = format_human_datetime(_appt_r.starts_at, ctx.now)
                _new_date_r = _parsed_r.target_date or _appt_r.starts_at.astimezone(IST).date()
                _new_dt_r = datetime.combine(_new_date_r, _parsed_r.target_time, tzinfo=IST)
                if _new_dt_r == _appt_r.starts_at.astimezone(IST):
                    # g18 (2026-12-21): noop jawab bhi enriched —
                    # business/staff naam + cancel/reschedule hint,
                    # already-booked echoes jaisa hi contract.
                    _noop_r = (
                        f"Bilkul, aapki booking *{_when_r}* par waisi hi pakki hai — koi badlaav nahi kiya. *Appointment ID: {_aid_r}*."
                    )
                    _src_r = [f"Appointment ID {_aid_r} {_when_r}"]
                    _enrich_r = await _booking_enrichment(ctx, state, int(_aid_r))
                    if _enrich_r:
                        _noop_r += _enrich_r[0]
                        _src_r.append(_enrich_r[1])
                    _noop_r += " Cancel ya time badalne ke liye 'cancel' / 'reschedule' likh dein."
                    return _scenario_return(
                        _noop_r,
                        extra=_src_r + [_noop_r],
                    )
                if _new_dt_r <= ctx.now:
                    return _scenario_return(
                        f"Ye samay beet chuka hai. Aapki booking *{_when_r}* par waisi hi pakki hai — aage ka koi samay bata dijiye?",
                        context=_pctx0,
                        extra=[f"Appointment ID {_aid_r} {_when_r}"],
                    )
                # Door ki date: wajah horizon hai, "slot bhara" nahi.
                _biz_hr = await ctx.db.get(Business, int(ctx.business_id))
                _horizon_r = booking_horizon_days(_biz_hr) if _biz_hr else 30
                if _new_date_r > ctx.now.astimezone(IST).date() + timedelta(days=_horizon_r):
                    _reply_hr = horizon_reply(
                        format_human_datetime(_new_dt_r, ctx.now),
                        _horizon_r,
                    ) + f" Aapki purani booking *{_when_r}* par waisi hi pakki hai."
                    return _scenario_return(
                        _reply_hr,
                        context=_pctx0,
                        extra=[f"Appointment ID {_aid_r} {_when_r}", _reply_hr],
                    )
                _check_r = await execute_tool(ctx, role="booking", step_no=step_no, tool_name="check_slots", raw_args={"service_id": int(_appt_r.service_id), "target_date": _new_date_r.isoformat(), "staff_id": int(_appt_r.staff_id)}, confirmed=False)
                step_no += 1
                tools_ran.append("check_slots")
                tool_outputs.append(json.dumps(_check_r, ensure_ascii=False))
                if _check_r.get("human_summary"):
                    tool_outputs.append(str(_check_r["human_summary"]))
                tool_events.append({"tool": "check_slots", "status": "done" if _check_r.get("ok") else "error", "summary": "reschedule target check"})
                _free_r = list(_check_r.get("slots") or []) if _check_r.get("ok") else []
                _free_match = any(datetime.fromisoformat(i).astimezone(IST) == _new_dt_r for i in _free_r)
                if not _free_match:
                    # Matrixfix7: grid se bahar par asal validation
                    # (khud ki booking chhod kar) pass ho to free.
                    _staff_r = await ctx.db.get(Staff, int(_appt_r.staff_id))
                    _biz_r = await ctx.db.get(Business, int(ctx.business_id))
                    if _staff_r is not None and _biz_r is not None:
                        _dur_r = int(
                            (_appt_r.ends_at - _appt_r.starts_at).total_seconds() // 60
                        )
                        try:
                            await _validate_slot_time(
                                ctx.db,
                                starts_at=_new_dt_r,
                                duration_min=_dur_r,
                                staff=_staff_r,
                                business=_biz_r,
                                now=ctx.now,
                                exclude_appointment_id=int(_appt_r.id),
                                staff_clash_message="New slot is already booked",
                            )
                            await _check_customer_overlap(
                                ctx.db,
                                business_id=int(ctx.business_id),
                                customer_id=int(ctx.customer_id),
                                starts_at=_new_dt_r,
                                ends_at=_new_dt_r + timedelta(minutes=_dur_r),
                                exclude_appointment_id=int(_appt_r.id),
                            )
                            _free_match = True
                        except BookingError:
                            _free_match = False
                if _free_match:
                    _summary_r = f"*Appointment ID {_aid_r}* (*{_svc_name_r}*, *{_when_r}*) ko *{format_human_datetime(_new_dt_r, ctx.now)}* par reschedule"
                    return _scenario_return(
                        _lt(_lang(state), "confirm_ask", summary=_summary_r),
                        reply_kind="confirm",
                        pending_action={"tool_name": "reschedule_appointment", "arguments": {"appointment_id": _aid_r, "new_starts_at": _new_dt_r.isoformat()}, "human_summary": _summary_r},
                        extra=[_summary_r],
                    )
                _alts_r = list(_check_r.get("human_slots") or [])[:6]
                _reply_r = (
                    f"*{format_human_datetime(_new_dt_r, ctx.now)}* ka slot bhara hai — "
                    f"aapki purani booking *{_when_r}* par waisi hi pakki hai, kuch cancel nahi hua."
                    + (f" Khaali samay: {', '.join(_alts_r)}. Inme se kaunsa karoon?" if _alts_r else " Koi aur din/samaye bata dijiye?")
                )
                return _scenario_return(_reply_r, context=_pctx0, extra=[f"Appointment ID {_aid_r} {_when_r}", _reply_r])
            # Matrixfix4: sirf din bola gaya hai — usi din ke
            # reschedule slots list me aayenge (service list nahi).
            # Slot tap/Haan reschedule confirm banayega.
            if (
                _appt_r is not None
                and _parsed_r.target_date is not None
                and _parsed_r.target_time is None
            ):
                _svc_r2 = await ctx.db.get(Service, _appt_r.service_id)
                _svc_name_r2 = _svc_r2.name if _svc_r2 else "Service"
                _when_r2 = format_human_datetime(_appt_r.starts_at, ctx.now)
                _biz_hr2 = await ctx.db.get(Business, int(ctx.business_id))
                _horizon_r2 = booking_horizon_days(_biz_hr2) if _biz_hr2 else 30
                if _parsed_r.target_date > ctx.now.astimezone(IST).date() + timedelta(days=_horizon_r2):
                    _reply_hr2 = horizon_reply(
                        _human_date_label(_parsed_r.target_date, ctx.now),
                        _horizon_r2,
                    ) + f" Aapki purani booking *{_when_r2}* par waisi hi pakki hai."
                    return _scenario_return(
                        _reply_hr2,
                        context=_pctx0,
                        extra=[f"Appointment ID {_aid_r} {_when_r2}", _reply_hr2],
                    )
                _check_r2 = await execute_tool(ctx, role="booking", step_no=step_no, tool_name="check_slots", raw_args={"service_id": int(_appt_r.service_id), "target_date": _parsed_r.target_date.isoformat(), "staff_id": int(_appt_r.staff_id)}, confirmed=False)
                step_no += 1
                tools_ran.append("check_slots")
                tool_outputs.append(json.dumps(_check_r2, ensure_ascii=False))
                if _check_r2.get("human_summary"):
                    tool_outputs.append(str(_check_r2["human_summary"]))
                tool_events.append({"tool": "check_slots", "status": "done" if _check_r2.get("ok") else "error", "summary": "reschedule date slots"})
                _slots_r2 = list(_check_r2.get("slots") or []) if _check_r2.get("ok") else []
                if _slots_r2:
                    _built_r2 = await _build_open_day_offer(
                        ctx,
                        {**_check_r2, "service_id": int(_appt_r.service_id), "staff_id": int(_appt_r.staff_id)},
                        _slots_r2[0],
                        step_no,
                        lang=_lang(state),
                    )
                    if _built_r2 is not None:
                        _prop_r2 = str(_built_r2["pending_offer"].get("proposed_starts_at") or _slots_r2[0])
                        _prop_dt_r2 = _iso_to_ist_dt(_prop_r2)
                        _summary_r2 = (
                            f"*Appointment ID {_aid_r}* (*{_svc_name_r2}*, *{_when_r2}*) ko "
                            f"*{format_human_datetime(_prop_dt_r2, ctx.now) if _prop_dt_r2 else _prop_r2}* par reschedule"
                        )
                        _reply_r2 = (
                            f"*Appointment ID {_aid_r}* (*{_svc_name_r2}*) ko "
                            f"*{_human_date_label(_parsed_r.target_date, ctx.now)}* par reschedule "
                            "karne ke liye samay chunein:"
                        )
                        return _scenario_return(
                            _reply_r2,
                            reply_kind="slot_list",
                            pending_action={
                                "tool_name": "reschedule_appointment",
                                "arguments": {"appointment_id": _aid_r, "new_starts_at": _prop_r2},
                                "human_summary": _summary_r2,
                            },
                            pending_offer=_built_r2["pending_offer"],
                            context=_pctx0,
                            extra=[_summary_r2] + list(_built_r2["extra_outputs"]) + [_reply_r2],
                        )
                return _scenario_return(
                    f"Us din koi slot khaali nahi hai. Aapki booking *{_when_r2}* par waisi hi pakki hai — koi aur din bata dijiye?",
                    context=_pctx0,
                    extra=[f"Appointment ID {_aid_r} {_when_r2}"],
                )

        # G8: staff choice (Priya later vs Ravi now) — silent switch kabhi nahi.
        if _pctx0.get("kind") == "staff_choice":
            # Fix-g19: sirf wahi options zinda rahenge jinke paas asal
            # staff id hai — id-less option drop hoga, int(None) crash
            # kabhi nahi. Chuna gaya staff DB row se pakka hoga
            # (business + active), option ke echo par bharosa nahi.
            _options_s: list[dict[str, Any]] = []
            for _o in list(_pctx0.get("options") or []):
                if not isinstance(_o, dict):
                    continue
                _oid = _safe_int_id(_o.get("staff_id"))
                if _oid is None:
                    continue
                _orow = await ctx.db.get(Staff, _oid)
                if (
                    _orow is None
                    or _safe_int_id(getattr(_orow, "id", None)) is None
                    or int(_orow.business_id) != int(ctx.business_id)
                    or not bool(_orow.active)
                ):
                    continue
                _options_s.append({**_o, "staff_id": int(_orow.id), "staff_name": _orow.name})
            _pctx_s = {**_pctx0, "options": _options_s}
            _svc_id_s = _safe_int_id(_pctx0.get("service_id"))
            _chosen_s = _choice_from_text(state.get("user_message", ""), _options_s)
            _chosen_staff_s: int | None = (
                _safe_int_id(_chosen_s.get("staff_id")) if _chosen_s is not None else None
            )
            if _chosen_s is not None and _chosen_staff_s is not None and _svc_id_s is not None:
                _check_s = await execute_tool(ctx, role="booking", step_no=step_no, tool_name="check_slots", raw_args={"service_id": _svc_id_s, "target_date": str(_pctx0.get("date_iso") or ""), "staff_id": _chosen_staff_s}, confirmed=False)
                step_no += 1
                tools_ran.append("check_slots")
                tool_outputs.append(json.dumps(_check_s, ensure_ascii=False))
                if _check_s.get("human_summary"):
                    tool_outputs.append(str(_check_s["human_summary"]))
                tool_events.append({"tool": "check_slots", "status": "done" if _check_s.get("ok") else "error", "summary": "staff choice slots"})
                _target_s = str(_chosen_s.get("starts_at") or "")
                _free_s = list(_check_s.get("slots") or []) if _check_s.get("ok") else []
                # Fix8 (g19): chuna gaya samay instant se milao —
                # iso format (UTC/IST/naive) par nirbhar nahi.
                # Exact slot grid me na ho par asal me bookable
                # ho to wahi samay pakka hoga; warna maange gaye
                # samay ke BAAD wala sabse najdeek slot — din
                # ka pehla slot chup-chaap kabhi nahi.
                _target_dt_s = _iso_to_ist_dt(_target_s)
                _pick_s = None
                if _target_dt_s is not None:
                    _pick_s = next(
                        (i for i in _free_s if _iso_to_ist_dt(i) == _target_dt_s),
                        None,
                    )
                    if _pick_s is None and await _requested_slot_bookable(
                        ctx,
                        service_id=_svc_id_s,
                        staff_id=_chosen_staff_s,
                        req_dt=_target_dt_s,
                    ):
                        _pick_s = _target_dt_s.isoformat()
                    if _pick_s is None and _free_s:
                        _later_s = [
                            i for i in _free_s
                            if (_iso_to_ist_dt(i) or _target_dt_s) >= _target_dt_s
                        ]
                        _pick_s = _later_s[0] if _later_s else _free_s[-1]
                elif _free_s:
                    _pick_s = _free_s[0]
                if _pick_s is not None:
                    # Fix-g19: chuna gaya staff (DB row) offer me
                    # pehle se bandha hai — _check_s error dict ho ya
                    # staff_id echo missing, builder ko asal id hi
                    # milega, None kabhi nahi.
                    _built_s = await _build_open_day_offer(ctx, {**_check_s, "service_id": _svc_id_s, "staff_id": _chosen_staff_s}, _pick_s, step_no, lead_text=f"{_chosen_s.get('staff_name')} ke saath ", lang=_lang(state))
                    if _built_s is not None:
                        # Fix8 (g19): customer ne jo staff chuna
                        # hai wahi pending booking ka staff hoga —
                        # check_slots result ke staff_id echo par
                        # nirbhar nahi (silent switch kabhi nahi).
                        _pa_s = dict(_built_s["pending_action"] or {})
                        _pa_args_s = dict(_pa_s.get("arguments") or {})
                        _pa_args_s["staff_id"] = _chosen_staff_s
                        _pa_args_s["idempotency_key"] = _booking_idem_key(
                            ctx.conversation_id,
                            _svc_id_s,
                            _chosen_staff_s,
                            str(_pa_args_s.get("starts_at") or _pick_s),
                        )
                        _pa_s["arguments"] = _pa_args_s
                        _built_s["pending_action"] = _pa_s
                        _built_s["pending_offer"] = {
                            **_built_s["pending_offer"],
                            "staff_id": _chosen_staff_s,
                            "confirm_ready": True,
                            "named_staff_id": _chosen_staff_s,
                        }
                        return _scenario_return(
                            _built_s["reply"], reply_kind="confirm",
                            pending_action=_built_s["pending_action"], pending_offer=_built_s["pending_offer"],
                            extra=_built_s["extra_outputs"],
                        )
                return _scenario_return(
                    "Maafi, wo slot abhi bhar gaya hai. Koi aur samay bata dijiye?",
                    context=_pctx_s, extra=[],
                )
            # Fix8 (g19): choice samajh na aaye aur message me
            # nayi service/date/time bhi na ho (bare "haan"/
            # greeting/fragment) to wahi staff-choice dobara
            # dikhao — picker context se default-staff slot
            # list bana kar silent switch kabhi nahi karega.
            _parsed_s = parse_hinglish_datetime(state.get("user_message", ""), ctx.now)
            # Matrixfix: cancel/reschedule aur discount turn staff
            # choice ko nahi khayenge — neeche cancel/discount
            # handler chalega (pehle wahi staff list dobara aa
            # jati thi aur asal maang kho jati thi).
            _dc_s = state.get("discount_context") or {}
            _staff_preempt = bool(
                _explicit_appointment_change(state.get("user_message", ""))
                or any(
                    w in _msg_low
                    for w in ("cancel", "reschedule", "shift", "badal", "change", "radd")
                )
                or state.get("intent") in ("order_confirm", "order_later", "order_cancel")
                or _dc_s.get("ask_amount")
                or (_dc_s.get("final_price_inr") is not None and _dc_s.get("fresh_turn"))
                or _dc_s.get("ask_service")
            )
            if (
                not _staff_preempt
                and not state.get("detected_service_ids")
                and _parsed_s.target_date is None
                and _parsed_s.target_time is None
                and not state.get("slot_tap_id")
                and not state.get("service_tap_id")
            ):
                _resume_s = _pending_resume_reply({**state, "pending_booking_context": _pctx_s})
                if _resume_s is not None:
                    _r_s, _k_s, _src_s = _resume_s
                    return _scenario_return(
                        _r_s, reply_kind=_k_s, context=_pctx_s, extra=_src_s,
                    )

        # Typed number slot choice ("2" = dusra slot) — list tap ka
        # typed fallback (W07). Tap wala hi revalidation chalega.
        if pending_offer and re.fullmatch(r"\d{1,2}", _msg_low):
            _slots_n = list(pending_offer.get("slots") or [])
            _idx_n = int(_msg_low)
            if 1 <= _idx_n <= len(_slots_n):
                _dt_n = datetime.fromisoformat(str(_slots_n[_idx_n - 1]))
                _owner_n = _slot_owner(
                    dict(pending_offer.get("slot_staff") or {}),
                    str(_slots_n[_idx_n - 1]),
                    int(pending_offer.get("staff_id") or 0),
                )
                _tap_state_n = {**state, "slot_tap_id": build_slot_row_id(_dt_n, _owner_n)}
                tap = await _handle_slot_tap(ctx, _tap_state_n, step_no, jtag)
                if tap.get("tool_json"):
                    tools_ran.append("check_slots")
                    tool_outputs.append(tap["tool_json"])
                    if tap.get("human_summary"):
                        tool_outputs.append(tap["human_summary"])
                    tool_events.append({"tool": "check_slots", "status": tap.get("status", "done"), "summary": "typed number slot"})
                return _scenario_return(
                    tap["reply"], reply_kind=tap.get("reply_kind"),
                    pending_action=tap["pending_action"], pending_offer=tap["pending_offer"],
                    pending_order=state.get("pending_order"),
                    extra=list(tap["extra_outputs"]),
                )

        # G13: greeting/fragment par contextual resume. Pending
        # state waisa ka waisa, greeting sawal kabhi nahi, write nahi.
        # Fix38 G (g2): resume sirf booking intent par chalta hai —
        # "Baad me bataunga" jaisa explicit order_later/order_confirm
        # faisla fragment dikhne par bhi resume se nahi katega
        # (supervisor use pehle hi order_later classify karta hai).
        # Fix18 (g9/g11): tap turn aur typed service-naam resume
        # NAHI hai — "Haircut" akela shabd fragment jaisa dikhta
        # hai, lekin service tap/typed choice par picker slot list
        # dega, service list dobara nahi. Tap ya detected service
        # ho to resume band, picker faisla karega.
        _addon_resume_skip = bool(
            _pctx0.get("kind") == "addon_choice"
            and (
                _is_addon_done_text(_msg_low)
                or _has_confirm(_msg_low)
                or _parse_typed_time(state.get("user_message", "")) is not None
                or parse_hinglish_datetime(state.get("user_message", ""), ctx.now).target_date is not None
            )
        )
        if (
            state.get("intent") == "booking"
            and not _addon_resume_skip
            and not state.get("service_tap_id")
            and not state.get("slot_tap_id")
            and not state.get("booking_tap_id")
            and not state.get("detected_service_ids")
            and (_is_greeting_only(_msg_low) or _is_fragment(_msg_low))
        ):
            _resume = _pending_resume_reply(state)
            if _resume is not None:
                _reply_r, _kind_r, _src_r = _resume
                return _scenario_return(
                    _reply_r, reply_kind=_kind_r,
                    pending_action=pending_action, pending_offer=pending_offer,
                    pending_order=state.get("pending_order"),
                    context=state.get("pending_booking_context"), extra=_src_r,
                )

    # Slot/Service Picker fix (2026-12-20): service pehle, slots baad
    # me — availability service duration/staff par nirbhar hai, isliye
    # bina service chune slots kabhi nahi dikhte. Typed time ("11:00",
    # "11:") offered slots se match hokar wahi revalidation chalata
    # hai jo slot tap chalata hai; booking sirf Haan Confirm ke baad.
    if role == "booking" and ctx.business_type in BOOKING_BUSINESS_TYPES:
        _pctx = dict(state.get("pending_booking_context") or {})
        _pmsg = state.get("user_message", "") or ""
        _plow = _pmsg.lower()
        _parsed_p = parse_hinglish_datetime(_pmsg, ctx.now)
        _typed = _parse_typed_time(_pmsg)
        _detected_p = [int(i) for i in (state.get("detected_service_ids") or [])]
        # Bas-loop fix (31 Dec screenshot): "Bas, aage badho" row ka
        # asal WhatsApp id service_0 hai (worker build_service_row_id(0)
        # bhejta hai) — parse par 0 banta hai, jo "koi service tap
        # nahi" hai, add karne wali service nahi. Pehle 0 add-ids me
        # jaata tha aur neeche wala add-on-loop branch tap dekh kar
        # wahi list dobara khol deta tha (loop); typed "Bas" par tap
        # hota hi nahi, isliye wo chal jaata tha. 0 ko None rakho —
        # done ka faisla raw id (service_0/addon_done) se hota hai.
        _tap_service_id = parse_service_row_id(state.get("service_tap_id")) or None
        _dc_p = state.get("discount_context") or {}
        # 21 Dec discountfix (g43): ask_amount turn bhi discount turn
        # hai — warna upar wale booking branches ("1900" ko typed time
        # samajh kar) din-samay sawal pehle de dete the aur clarify
        # kabhi aata hi nahi tha.
        # Q13b: fresh discriminator ab supervisor ka explicit
        # fresh_turn nishan hai (is turn par money signal resolve
        # hua). Purana "discount shabd" wala test counter-offer
        # ("2100 me kar do") ko miss kar deta tha aur branch 3
        # full-price din-samay sawal de deta tha. Card dikh jaane
        # ke baad fresh_turn saaf ho jata hai (neeche returns me),
        # isliye baad wale slot-tap/explicit-time turn picker ke
        # discounted raaston (branch 1/2) se hi chalte hain, card
        # loop nahi hota.
        # Matrixfix5: ask state par din-samay jawab discount turn
        # nahi hai — picker full-price raasta chalega (pehle har
        # temporal turn LLM par gir jata tha).
        _dc_temporal_p = bool(
            _dc_p.get("ask_amount")
            and not _dc_p.get("fresh_turn")
            and (
                _parsed_p.target_date is not None
                or _parsed_p.target_time is not None
                or _typed is not None
            )
        )
        _discount_fresh_turn = bool(
            (_dc_p.get("ask_amount") and not _dc_temporal_p)
            or (
                _dc_p.get("final_price_inr") is not None
                and _dc_p.get("fresh_turn")
            )
        )
        _cancel_words = any(w in _plow for w in ("cancel", "reschedule", "shift", "badal", "change", "radd"))
        _slot_ask = any(w in _plow for w in ("slot", "available", "khali", "khaali", "time", "samay"))
        # HARD-11 (1 Jan 2027): "jaldi se jaldi / kisi bhi stylist"
        # iraada context me yaad rahega. Service bina slot nahi mil
        # sakta (duration/staff service se tay hai), isliye pehle
        # service list sahi hai — par service chunte hi din-samay
        # sawal ya add-on loop nahi, seedha sabse pehla slot.
        _earliest_p = _earliest_any_intent(_pmsg) or bool(
            _pctx.get("earliest_any")
        )
        # Order flow (multi-service/add-on/pending order faisle) picker
        # se pehle jeet-ta hai. F-7: booking-type par "X aur Y" jaisa
        # saaf multi-booking text order flow ka nahi hai — wo picker
        # ke multi draft me jayega (kirana/order phrasing waisa hi).
        _booking_multi_p = _is_booking_multi_text(state, ctx.business_type)
        _order_turn_p = (
            (len(_detected_p) >= 2 and not _booking_multi_p)
            or bool(state.get("unknown_addon"))
            or state.get("intent") in ("order_confirm", "order_later", "order_cancel")
            # A2: pending order ke hote hue picker single-service
            # raasta nahi chalega — order-discount/summary order
            # block ka kaam hai.
            or bool(state.get("pending_order"))
        )
        # F-7 draft: context ke service_ids (add-on loop / multi
        # draft) ya is turn ke multi text se. Pending offer wala
        # multi branch-1/tap se chalta hai, draft wahan nahi banta.
        _draft_ids_p = _clean_service_ids(_pctx.get("service_ids"))
        # Multi offer par "Aur samay dekhein" / offer ki hi service ka
        # naam: draft offer se hi rahega — single rebuild multi ko
        # chup-chaap single nahi banayega.
        _offer_ids_p = _clean_service_ids((pending_offer or {}).get("service_ids"))
        if len(_offer_ids_p) > 1 and (
            _slot_ask
            or (_detected_p and all(_d in _offer_ids_p for _d in _detected_p))
        ):
            _draft_ids_p = list(_offer_ids_p)
        if _booking_multi_p:
            _merged_draft = list(_draft_ids_p)
            for _sid_d in _detected_p:
                if _sid_d not in _merged_draft:
                    _merged_draft.append(_sid_d)
            _draft_ids_p = _merged_draft[:MAX_BOOKING_SERVICES]
        _ctx_date = None
        if _pctx.get("date_iso"):
            try:
                _ctx_date = datetime.fromisoformat(str(_pctx["date_iso"])).date()
            except ValueError:
                _ctx_date = None
        _eff_date = _parsed_p.target_date or _ctx_date
        # UX fix 1: confirm card ke "Aur samay dekhein" button (ya
        # "slots dikhao") par date pending offer se aati hai —
        # customer ne din dobara nahi bola, par offer wahi din ka
        # hai. Bina iske branch 2 kabhi chalta hi nahi tha aur
        # jawab LLM par chala jata tha.
        if _eff_date is None and _slot_ask and pending_offer:
            _offer_date_raw = pending_offer.get("date") or pending_offer.get("proposed_starts_at")
            if _offer_date_raw:
                try:
                    _eff_date = datetime.fromisoformat(str(_offer_date_raw)).astimezone(IST).date()
                except ValueError:
                    _eff_date = None
        # Matrix 2026-12-21: slot list / confirm card par dusri
        # service ka akela naam ("Hair spa") — din offer se inherit
        # hoga, warna branch 2 kabhi chalta hi nahi tha aur turn
        # LLM fallthrough par gir jata tha (service-switch kho
        # jata tha). Samay neeche G2 carry se proposed slot se aata
        # hai, isliye nayi service ki list wahi din + wahi samay
        # proposed ke saath aati hai.
        _rev_service_early = bool(
            pending_offer
            and _detected_p
            and any(_d not in _offer_ids_p for _d in _detected_p)
        ) if _offer_ids_p else bool(
            pending_offer
            and _detected_p
            and int(pending_offer.get("service_id") or 0) not in _detected_p
        )
        # Multi draft (offer se) par din offer se inherit hoga.
        if _eff_date is None and len(_draft_ids_p) > 1 and pending_offer:
            _offer_date_raw_m = pending_offer.get("date") or pending_offer.get("proposed_starts_at")
            if _offer_date_raw_m:
                try:
                    _eff_date = datetime.fromisoformat(str(_offer_date_raw_m)).astimezone(IST).date()
                except ValueError:
                    _eff_date = None
        if _eff_date is None and _rev_service_early:
            _offer_date_raw = pending_offer.get("date") or pending_offer.get("proposed_starts_at")
            if _offer_date_raw:
                try:
                    _eff_date = datetime.fromisoformat(str(_offer_date_raw)).astimezone(IST).date()
                except ValueError:
                    _eff_date = None
        if _earliest_p and _eff_date is None and not _cancel_words:
            # Sabse jaldi matlab aaj se shuru; aaj band/full ho to
            # branch-2 ka next-open offer wahi sach dega.
            _eff_date = ctx.now.astimezone(IST).date()
        _eff_time_cand = _typed or _pctx.get("time_cand")
        if _parsed_p.target_time is not None and _typed is None:
            _eff_time_cand = {
                "hour12": _parsed_p.target_time.hour % 12 or 12,
                "minute": _parsed_p.target_time.minute,
                "ampm": "pm" if _parsed_p.target_time.hour >= 12 else "am",
            }
        # G2: sirf date badla ho ("Kal nahi, parso") to purana samay
        # carry hota hai — pending confirm ka time hi naya time hai.
        if _eff_time_cand is None and (_parsed_p.target_date is not None or _rev_service_early):
            _carry_iso = None
            if pending_action:
                _carry_iso = (pending_action.get("arguments") or {}).get("starts_at")
            if not _carry_iso and pending_offer:
                _carry_iso = pending_offer.get("proposed_starts_at")
            if _carry_iso:
                try:
                    _carry_dt = datetime.fromisoformat(str(_carry_iso)).astimezone(IST)
                    _eff_time_cand = {
                        "hour12": _carry_dt.hour % 12 or 12,
                        "minute": _carry_dt.minute,
                        "ampm": "pm" if _carry_dt.hour >= 12 else "am",
                    }
                except ValueError:
                    pass

        _dc_keep_p: dict[str, Any] | None = None

        def _picker_return(reply, *, reply_kind=None, pending_action=None, pending_offer=None, context=None, extra=None, marker=None):
            extra = list(extra or [])
            return {
                "reply": reply,
                "tools_ran": tools_ran,
                "tool_outputs": tool_outputs + extra,
                "price_outputs": price_outputs + extra,
                "kb_sources": kb_sources,
                "kb_price_amounts": kb_price_amounts,
                "tool_events": tool_events,
                "writes_attempted": writes_attempted,
                "changes_made": changes_made,
                "no_change_reason": no_change_reason,
                "pending_action": pending_action,
                "pending_offer": pending_offer,
                "pending_booking_context": context,
                "reply_kind": reply_kind,
                "pending_booking_service": marker,
                "discount_context": _dc_keep_p,
                "handoff": handoff,
                "handoff_reason": handoff_reason,
                "llm_usage": llm_usage,
            }

        # 1) Typed time + pending_offer: tap wala hi revalidation.
        # Fix38 G (g13): revision wala message ("Nahi, Keratin kar
        # do parso 5 baje") typed-time fast path par NAHI jayega —
        # dusri service ya nayi date ho to branch 2 naya offer
        # banata hai. Sirf samay badla ho ("5 baje") to yahi raasta
        # sahi hai.
        _rev_service_p = (
            bool(_detected_p) and any(_d not in _offer_ids_p for _d in _detected_p)
            if _offer_ids_p
            else (bool(_detected_p) and int(pending_offer.get("service_id") or 0) not in _detected_p if pending_offer else False)
        )
        _rev_date_p = bool(
            pending_offer
            and _parsed_p.target_date is not None
            and str(pending_offer.get("date") or "")[:10] != _parsed_p.target_date.isoformat()
        )
        if pending_offer and _typed is not None and not _cancel_words and not _rev_service_p and not _rev_date_p:
            if _dc_p.get("final_price_inr") is not None and int(_dc_p.get("service_id") or 0) == int(pending_offer.get("service_id") or 0):
                _dc_keep_p = {k: v for k, v in _dc_p.items() if k != "fresh_turn"}
            _slots_p = list(pending_offer.get("slots") or [])
            _matches = _match_typed_time(_slots_p, _typed)
            _svc_name_p = str(pending_offer.get("service_name") or "Service")
            _price_p = str(pending_offer.get("price_inr") or "")
            _src_p = [f"{_svc_name_p} {_price_p}"] if _price_p else []
            async def _tap_return_p(_tap_state_p):
                tap = await _handle_slot_tap(ctx, _tap_state_p, step_no, jtag)
                if tap.get("tool_json"):
                    tools_ran.append("check_slots")
                    tool_outputs.append(tap["tool_json"])
                    if tap.get("human_summary"):
                        tool_outputs.append(tap["human_summary"])
                    tool_events.append({"tool": "check_slots", "status": tap.get("status", "done"), "summary": "typed time revalidate"})
                return _picker_return(
                    tap["reply"],
                    reply_kind=tap.get("reply_kind"),
                    pending_action=tap["pending_action"],
                    pending_offer=tap["pending_offer"],
                    context=None,
                    extra=list(tap["extra_outputs"]),
                )

            if len(_matches) > 1:
                _labels = sorted({datetime.fromisoformat(i).astimezone(IST).strftime("%I:%M %p").lstrip("0") for i in _matches})
                _reply_c = f"Aap *{_labels[0]}* bol rahe hain ya *{_labels[-1]}*? Neeche se chunein:"
                return _picker_return(
                    _reply_c,
                    reply_kind="time_choice",
                    pending_offer={**pending_offer, "time_choices": _labels},
                    context=None,
                    extra=_src_p + [_reply_c],
                )
            # HARD-10 (1 Jan 2027): pending-offer ek staff se
            # bandha tha — Sana 6 baje bhari thi to bot Ravi ko
            # check hi nahi karta tha aur "available nahi" bol
            # deta tha, jabki Ravi 6 baje khaali tha. Ab maanga
            # samay pehle pending/named staff par, phir baaki
            # eligible staff par wahi samay check hota hai.
            # Named staff ho to silent switch kabhi nahi —
            # staff_choice aayega. Mile to tap wala hi
            # revalidation reconfirm card banayega, write nahi.
            _offer_dt_b1 = _iso_to_ist_dt(
                pending_offer.get("date") or pending_offer.get("proposed_starts_at")
            )
            if len(_matches) == 1:
                _req_dt_b1 = _iso_to_ist_dt(_matches[0])
            else:
                _req_dt_b1 = (
                    _resolve_requested_dt(_offer_dt_b1.date(), _typed)
                    if _offer_dt_b1 is not None else None
                )
            _svc_b1 = _safe_int_id(pending_offer.get("service_id"))
            _dur_b1 = (
                int(pending_offer.get("total_duration_min") or 0)
                if len(_clean_service_ids(pending_offer.get("service_ids"))) > 1
                else None
            )
            _named_b1 = await _named_staff_id(ctx, _pmsg) or _safe_int_id(
                pending_offer.get("named_staff_id")
            )
            if _earliest_any_intent(_pmsg) and not await _named_staff_id(
                ctx, _pmsg
            ):
                # "Kisi bhi stylist" = named bandhan khatam.
                _named_b1 = None
            if len(_matches) == 1:
                _primary_b1 = _slot_owner(
                    dict(pending_offer.get("slot_staff") or {}),
                    str(_matches[0]),
                    int(pending_offer.get("staff_id") or 0),
                )
            else:
                _primary_b1 = _safe_int_id(pending_offer.get("staff_id"))
            # Customer ne is turn naam bola ho to wahi staff
            # pehla haqdaar hai, pending owner nahi.
            if _named_b1 is not None:
                _primary_b1 = int(_named_b1)
            _is_resched_b1 = (
                str((pending_action or {}).get("tool_name") or "")
                == "reschedule_appointment"
            )

            async def _bookable_b1(_sid_b1):
                return bool(
                    _req_dt_b1 is not None
                    and _svc_b1 is not None
                    and _sid_b1 is not None
                    and await _requested_slot_bookable(
                        ctx,
                        service_id=_svc_b1,
                        staff_id=int(_sid_b1),
                        req_dt=_req_dt_b1,
                        duration_min=_dur_b1 or None,
                    )
                )

            async def _tap_at_b1(_sid_b1):
                _req_iso_b1 = _req_dt_b1.isoformat()
                _slot_staff_b1 = dict(
                    pending_offer.get("slot_staff") or {}
                )
                _slot_staff_b1[_req_iso_b1] = int(_sid_b1)
                _tap_state_b1 = {
                    **state,
                    "pending_offer": {
                        **pending_offer,
                        "slots": sorted(
                            set(_slots_p + [_req_iso_b1]),
                            key=lambda i: datetime.fromisoformat(i),
                        ),
                        "slot_staff": _slot_staff_b1,
                        "staff_id": int(_sid_b1),
                        "named_staff_id": _named_b1,
                        "proposed_starts_at": _req_iso_b1,
                    },
                    "slot_tap_id": build_slot_row_id(
                        _req_dt_b1, int(_sid_b1)
                    ),
                }
                return await _tap_return_p(_tap_state_b1)

            if await _bookable_b1(_primary_b1):
                return await _tap_at_b1(_primary_b1)
            # Reschedule par staff badalna kabhi nahi; multi par
            # named choice single-service handler me nahi jayegi.
            if (
                _req_dt_b1 is not None
                and _svc_b1 is not None
                and not _is_resched_b1
            ):
                _alt_b1 = None
                _staff_rows_b1 = (
                    await ctx.db.execute(
                        select(Staff)
                        .where(
                            Staff.business_id == ctx.business_id,
                            Staff.active.is_(True),
                        )
                        .order_by(Staff.id)
                    )
                ).scalars().all()
                for _row_b1 in _staff_rows_b1:
                    _sid_b1 = _safe_int_id(getattr(_row_b1, "id", None))
                    if _sid_b1 is None or _sid_b1 == _primary_b1:
                        continue
                    # _requested_slot_bookable eligibility
                    # (staff-service mapping) bhi check karta
                    # hai — galat staff kabhi nahi chuna jayega.
                    if await _bookable_b1(_sid_b1):
                        _alt_b1 = _row_b1
                        break
                if _alt_b1 is not None and _named_b1 is None:
                    return await _tap_at_b1(int(_alt_b1.id))
                if (
                    _alt_b1 is not None
                    and _named_b1 is not None
                    and not _dur_b1
                ):
                    _named_row_b1 = await ctx.db.get(
                        Staff, int(_named_b1)
                    )
                    _named_name_b1 = (
                        _named_row_b1.name if _named_row_b1 else "Staff"
                    )
                    # Named staff ka najdeek khaali slot usi din
                    # (pending list se, maange samay ke baad
                    # wala pehla; na ho to pehle wala aakhri).
                    _named_slots_b1 = []
                    for _iso_b1 in _slots_p:
                        _dt_b1 = _iso_to_ist_dt(_iso_b1)
                        if _dt_b1 is None or _dt_b1 == _req_dt_b1:
                            continue
                        _owner_b1 = _slot_owner(
                            dict(pending_offer.get("slot_staff") or {}),
                            str(_iso_b1),
                            int(pending_offer.get("staff_id") or 0),
                        )
                        if _owner_b1 != int(_named_b1):
                            continue
                        if await _requested_slot_bookable(
                            ctx,
                            service_id=_svc_b1,
                            staff_id=int(_named_b1),
                            req_dt=_dt_b1,
                        ):
                            _named_slots_b1.append(_dt_b1)
                    _named_slots_b1.sort()
                    _named_next_b1 = next(
                        (d for d in _named_slots_b1 if d > _req_dt_b1),
                        _named_slots_b1[-1] if _named_slots_b1 else None,
                    )
                    _options_b1 = []
                    if _named_next_b1 is not None:
                        _options_b1.append({
                            "staff_id": int(_named_b1),
                            "staff_name": _named_name_b1,
                            "starts_at": _named_next_b1.isoformat(),
                            "label": (
                                f"*{_named_name_b1}* ke saath "
                                f"*{format_human_datetime(_named_next_b1, ctx.now)}*"
                            ),
                        })
                    _options_b1.append({
                        "staff_id": int(_alt_b1.id),
                        "staff_name": _alt_b1.name,
                        "starts_at": _req_dt_b1.isoformat(),
                        "label": (
                            f"*{_alt_b1.name}* ke saath "
                            f"*{format_human_datetime(_req_dt_b1, ctx.now)}*"
                        ),
                    })
                    _lines_b1 = "\n".join(
                        f"{i + 1}. {o['label']}"
                        for i, o in enumerate(_options_b1)
                    )
                    _reply_sc_b1 = (
                        f"*{_named_name_b1}* ke saath "
                        f"*{format_human_datetime(_req_dt_b1, ctx.now)}* "
                        "ka slot bhara hai. Aapke paas ye options "
                        f"hain:\n{_lines_b1}\n"
                        "Kaunsa chunein? Naam ya number likh dijiye:"
                    )
                    return _picker_return(
                        _reply_sc_b1,
                        reply_kind="staff_choice",
                        context={
                            "kind": "staff_choice",
                            "service_id": _svc_b1,
                            "date_iso": _req_dt_b1.date().isoformat(),
                            "options": _options_b1,
                        },
                        extra=_src_p + [_reply_sc_b1],
                    )
            _reply_n = (
                f"Maafi, *{_typed['hour12']}:{int(_typed['minute']):02d}* ka slot available nahi hai. "
                "In slots me se chunein:"
            )
            return _picker_return(
                _reply_n,
                reply_kind="slot_list",
                # Reschedule card kho na jaye: bhara samay par
                # bhi asal booking ka pending_action waisa hi.
                pending_action=pending_action if _is_resched_b1 else None,
                pending_offer={
                    **pending_offer,
                    "named_staff_id": _named_b1,
                    "list_lead": (
                        f"Maafi, *{_typed['hour12']}:{int(_typed['minute']):02d}* "
                        "ka slot available nahi hai."
                    ),
                },
                context=None,
                extra=_src_p + [_reply_n],
            )

        # F-7 add-on loop handler: context kind addon_choice ho to
        # tap/text se service jodo, "Bas"/Haan/din-samay par aage
        # badho. Greeting/fragment par wahi list resume (neeche
        # _pending_resume_reply bhi yahi deta hai; yahan done/add
        # signals resume se pehle pakde jate hain).
        # Matrixfix: cancel/reschedule aur discount turn addon
        # loop ko nahi khayenge — neeche cancel/discount handler
        # chalega (pehle "Appointment ID cancel kar do" par bot
        # din-samay poochhne lagta tha aur booking cancel hoti
        # hi nahi thi).
        if (
            _pctx.get("kind") == "addon_choice"
            and not _order_turn_p
            and not _cancel_words
            and not _discount_fresh_turn
            and not _explicit_appointment_change(_pmsg)
        ):
            _addon_ids = _draft_ids_p or _clean_service_ids([_pctx.get("service_id")])
            _raw_tap_p = str(state.get("service_tap_id") or "")
            _add_ids_p: list[int] = []
            if _tap_service_id is not None and _tap_service_id not in _addon_ids:
                _add_ids_p.append(int(_tap_service_id))
            for _sid_a in _detected_p:
                if _sid_a and _sid_a not in _addon_ids and _sid_a not in _add_ids_p:
                    _add_ids_p.append(_sid_a)
            # Matrixfix3: list par number/ordinal jawab ("2",
            # "dusra wala") choice hai, samay nahi — pehle "2" ko
            # 2:00 samajh kar din sawal aa jata tha.
            _choice_consumed_a = False
            _choice_done_a = False
            if not _add_ids_p and _tap_service_id is None:
                _choice_a = _choice_from_text(
                    _pmsg, list(_pctx.get("services") or [])
                )
                if _choice_a is not None:
                    _choice_consumed_a = True
                    _cid_a = int(_choice_a.get("id") or 0)
                    if _cid_a == 0:
                        _choice_done_a = True
                    elif _cid_a not in _addon_ids:
                        _add_ids_p.append(_cid_a)
            # Matrixfix: shudh "Haan" addon loop me choice nahi
            # hai — list waisi hi dobara aayegi. Aage badhna sirf
            # "Bas/aage badho" ya saaf booking maang par hoga
            # (pehle Haan chup-chaap din-samay sawal par le jata
            # tha aur context badal jata tha).
            _done_p = (
                _raw_tap_p in (ADDON_DONE_ROW_ID, "service_0")
                or _choice_done_a
                or _is_addon_done_text(_plow)
                or "book kar" in _plow
                or "appointment book" in _plow
                # g32: info-list tap wale loop me "book kar doon?"
                # ke jawab me Haan = aage badho, list dobara nahi.
                or (
                    _pctx.get("origin") == "service_info_tap"
                    and _has_confirm(_plow)
                    and not _has_cancel(_plow)
                )
            )
            _date_proceed_p = (
                _parsed_p.target_date is not None
                or (
                    not _choice_consumed_a
                    and (_typed is not None or _parsed_p.target_time is not None)
                )
            )
            _proceed_ids: list[int] | None = None
            _added_names_p: list[str] = []
            if _add_ids_p:
                _merged_a = list(_addon_ids)
                for _sid_a in _add_ids_p:
                    if len(_merged_a) < MAX_BOOKING_SERVICES and _sid_a not in _merged_a:
                        _merged_a.append(_sid_a)
                _added_names_p = [
                    s.name for s in await _load_live_services(ctx, _add_ids_p)
                ]
                _addon_ids = _merged_a
                if len(_addon_ids) >= MAX_BOOKING_SERVICES or _date_proceed_p or _done_p:
                    _proceed_ids = list(_addon_ids)
            elif _done_p or _date_proceed_p:
                _proceed_ids = list(_addon_ids)
            _addon_svcs = await _load_live_services(ctx, _addon_ids)
            if _proceed_ids is not None:
                _proceed_svcs = await _load_live_services(ctx, _proceed_ids)
                if len(_proceed_svcs) > 1 and _eff_date is not None:
                    _mres_a = await _multi_slot_offer(
                        ctx,
                        service_ids=[int(s.id) for s in _proceed_svcs],
                        target_date=_eff_date,
                        time_cand=_eff_time_cand,
                        explicit_time=_typed is not None or _parsed_p.target_time is not None,
                        slot_ask=_slot_ask,
                        user_message=_pmsg,
                        step_no=step_no,
                    )
                    if _mres_a is not None:
                        tools_ran.extend(["check_slots"] * len(_mres_a["check_events"]))
                        tool_outputs.extend(_mres_a["check_outputs"])
                        tool_events.extend(_mres_a["check_events"])
                        step_no = int(_mres_a["step_no"])
                        return _picker_return(
                            _mres_a["reply"], reply_kind=_mres_a["reply_kind"],
                            pending_action=_mres_a["pending_action"],
                            pending_offer=_mres_a["pending_offer"],
                            context=_mres_a["context"], extra=_mres_a["extra"],
                        )
                    # Bas-aage deterministic (27 Dec job 111):
                    # multi offer None de (band din/staff na mile)
                    # to raasta LLM me gir jata tha aur wahi atka.
                    # Ab sach wala din-sawal, draft context ke saath.
                    _total_n, _dur_n, _names_n = _multi_totals(_proceed_svcs)
                    _reply_n2 = (
                        f"*{' + '.join(_names_n)}* (*{_price_disp(_total_n)}*) "
                        f"· Kul samay: *{_dur_n} min* — us din slot nahi ban paya. "
                        "Kaun se din ka appointment book karoon?"
                    )
                    return _picker_return(
                        _reply_n2,
                        context=_draft_context(_proceed_svcs, time_cand=_eff_time_cand),
                        extra=[f"{' + '.join(_names_n)} {_total_n}", _reply_n2],
                    )
                if len(_proceed_svcs) > 1 and _eff_date is None:
                    _total_a, _dur_a, _names_a = _multi_totals(_proceed_svcs)
                    if _eff_time_cand is not None:
                        _tlabel_a = f"{_eff_time_cand['hour12']}:{int(_eff_time_cand['minute']):02d}"
                        _reply_a = (
                            f"*{_names_a[0]} + {' + '.join(_names_a[1:])}* (*{_price_disp(_total_a)}*) "
                            f"*{_tlabel_a}* par — kaun se din ka appointment book karoon?"
                        )
                    else:
                        _reply_a = (
                            f"*{_names_a[0]} + {' + '.join(_names_a[1:])}* (*{_price_disp(_total_a)}*) "
                            f"· Kul samay: *{_dur_a} min* — kaun se din aur kitne baje ka appointment book karoon?"
                        )
                    _src_a = [f"{s.name} {_svc_price_str(s)}" for s in _proceed_svcs]
                    _src_a.append(f"Total {_total_a}")
                    _src_a.append(_reply_a)
                    _first_a = _proceed_svcs[0]
                    return _picker_return(
                        _reply_a,
                        context=_draft_context(_proceed_svcs, time_cand=_eff_time_cand),
                        extra=_src_a,
                        marker={
                            "service_id": int(_first_a.id),
                            "service_name": _first_a.name,
                            "price_inr": _svc_price_str(_first_a),
                        },
                    )
                if len(_proceed_svcs) == 1 and _eff_date is None:
                    _only_a = _proceed_svcs[0]
                    _price_a = _svc_price_str(_only_a)
                    if _eff_time_cand is not None:
                        _tlabel_a = f"{_eff_time_cand['hour12']}:{int(_eff_time_cand['minute']):02d}"
                        _reply_a = (
                            f"*{_only_a.name}* (*{_price_disp(_price_a)}*) *{_tlabel_a}* par — "
                            "kaun se din ka appointment book karoon?"
                        )
                    else:
                        _reply_a = (
                            f"*{_only_a.name}* (*{_price_disp(_price_a)}*) ke liye "
                            "kaun se din aur kitne baje ka appointment book karoon?"
                        )
                    return _picker_return(
                        _reply_a,
                        context={"service_id": int(_only_a.id), "time_cand": _eff_time_cand},
                        extra=[f"{_only_a.name} {_price_a}", _reply_a],
                        marker={
                            "service_id": int(_only_a.id),
                            "service_name": _only_a.name,
                            "price_inr": _price_a,
                        },
                    )
                # Single service + date: neeche branch-2 wahi purana
                # slot raasta chalega (context service_id se).
                _draft_ids_p = [int(s.id) for s in _proceed_svcs]
            elif _addon_svcs:
                _lead_a = ""
                if _added_names_p:
                    _lead_a = f"Theek hai, *{' + '.join(_added_names_p)}* add kar diya. "
                _reply_a, _extra_a = _addon_reply(_addon_svcs, lead=_lead_a)
                _ctx_a = await _addon_choice_context(
                    ctx, _addon_svcs,
                    date_iso=_eff_date.isoformat() if _eff_date else None,
                    time_cand=_eff_time_cand,
                    origin=_pctx.get("origin"),
                )
                _extra_a += [
                    f"{o['name']} {o['price_inr']}"
                    for o in _ctx_a["services"] if int(o.get("id") or 0)
                ]
                _first_a = _addon_svcs[0]
                return _picker_return(
                    _reply_a, reply_kind="service_list", context=_ctx_a,
                    extra=_extra_a,
                    marker={
                        "service_id": int(_first_a.id),
                        "service_name": _first_a.name,
                        "price_inr": _svc_price_str(_first_a),
                    },
                )

        # Matrixfix: "X bhi add kar do" booking ke beech me add-on
        # draft hai — seedha usi service ka slot offer nahi.
        # Pehle service-picker par ye single-service offer ban
        # jata tha aur add-on loop kabhi khulta hi nahi tha.
        # Matrixfix3: "ke saath" akela add nahi hai — "Ravi ke
        # saath Haircut book kar do" staff wali booking maang hai.
        # Add sirf add/bhi wale shabdon par banta hai.
        _add_pattern_p = bool(_detected_p) and (
            any(
                w in _plow
                for w in ("bhi add", "add kar", "add kardo", "add karo")
            )
            or ("ke saath" in _plow and "bhi" in _plow.split())
        )
        if (
            _add_pattern_p
            and not _discount_fresh_turn
            and not _cancel_words
            and not _order_turn_p
            and _pctx.get("kind") != "addon_choice"
        ):
            _base_ids_p = list(_draft_ids_p)
            if not _base_ids_p:
                _base_single = (
                    _pctx.get("service_id")
                    or (pending_offer or {}).get("service_id")
                    or ((pending_action or {}).get("arguments") or {}).get("service_id")
                    or (state.get("pending_booking_service") or {}).get("service_id")
                )
                if _base_single:
                    _base_ids_p = [int(_base_single)]
            _merged_add = list(_base_ids_p)
            for _sid_add in _detected_p:
                if _sid_add not in _merged_add and len(_merged_add) < MAX_BOOKING_SERVICES:
                    _merged_add.append(_sid_add)
            _add_svcs_p = await _load_live_services(ctx, _merged_add)
            if _add_svcs_p and len(_add_svcs_p) < MAX_BOOKING_SERVICES:
                _added_names_add = [
                    s.name
                    for s in _add_svcs_p
                    if int(s.id) in _detected_p and int(s.id) not in _base_ids_p
                ]
                _lead_add = (
                    f"Theek hai, *{' + '.join(_added_names_add)}* add kar diya. "
                    if _added_names_add
                    else ""
                )
                _reply_add, _extra_add = _addon_reply(_add_svcs_p, lead=_lead_add)
                _ctx_add = await _addon_choice_context(
                    ctx,
                    _add_svcs_p,
                    date_iso=_eff_date.isoformat() if _eff_date else None,
                    time_cand=_eff_time_cand,
                )
                _extra_add += [
                    f"{o['name']} {o['price_inr']}"
                    for o in _ctx_add["services"]
                    if int(o.get("id") or 0)
                ]
                _first_add = _add_svcs_p[0]
                return _picker_return(
                    _reply_add,
                    reply_kind="service_list",
                    context=_ctx_add,
                    extra=_extra_add,
                    marker={
                        "service_id": int(_first_add.id),
                        "service_name": _first_add.name,
                        "price_inr": _svc_price_str(_first_add),
                    },
                )
            if _add_svcs_p:
                # Draft full (3 services): aage badho — multi offer
                # ya din-samay sawal neeche wale multi raaste se.
                _draft_ids_p = [int(s.id) for s in _add_svcs_p]

        # Service resolve: tap > typed single service > context > marker.
        _picker_choice_p = False
        _svc_id_p: int | None = None
        if _tap_service_id is not None:
            _svc_tap = await ctx.db.get(Service, _tap_service_id)
            if _svc_tap is not None and _svc_tap.business_id == ctx.business_id and _svc_tap.status == "live" and _svc_tap.active:
                _svc_id_p = int(_svc_tap.id)
        if _svc_id_p is None and len(_detected_p) == 1:
            _svc_id_p = _detected_p[0]
        if _svc_id_p is None and _pctx.get("service_id"):
            _svc_id_p = int(_pctx["service_id"])
        # G2: date/time-only revision ("Kal nahi, parso") par service
        # pending offer/action se aati hai — service dobara nahi poochhi jati.
        if _svc_id_p is None and pending_offer and pending_offer.get("service_id"):
            _svc_id_p = int(pending_offer["service_id"])
        if _svc_id_p is None and pending_action:
            _pa_svc = (pending_action.get("arguments") or {}).get("service_id")
            if _pa_svc:
                _svc_id_p = int(_pa_svc)
        if _svc_id_p is None:
            _marker_p = state.get("pending_booking_service") or {}
            if _marker_p.get("service_id"):
                _svc_id_p = int(_marker_p["service_id"])
        # Matrixfix2: discount context wali service bhi resolve
        # source hai — discount-ask par din-samay jawab aaye to
        # wahi service full-price slots par jayegi (service list
        # dobara nahi).
        if _svc_id_p is None and _dc_p.get("service_id") and _dc_p.get("scope") != "order":
            _svc_id_p = int(_dc_p["service_id"])
        # Matrixfix3: service list par number/ordinal jawab
        # ("2", "dusra wala") wahi service chunta hai; akela
        # number samay nahi banta.
        if (
            _svc_id_p is None
            and _pctx.get("kind") == "service_picker"
            and _tap_service_id is None
        ):
            _choice_p = _choice_from_text(
                _pmsg, list(_pctx.get("services") or [])
            )
            if _choice_p is not None and int(_choice_p.get("id") or 0):
                _svc_id_p = int(_choice_p["id"])
                _picker_choice_p = True
                if _parsed_p.target_date is None:
                    _typed = None
                    _eff_time_cand = _pctx.get("time_cand")

        # G2/G5/G8: discount residue sirf usi service par rehta hai
        # jis par discount bana tha; service badli to discount gaya.
        _dc_keep_p = (
            {k: v for k, v in _dc_p.items() if k != "fresh_turn"}
            if (
                _dc_p.get("final_price_inr") is not None
                and _svc_id_p is not None
                and int(_dc_p.get("service_id") or 0) == _svc_id_p
            )
            else None
        )
        # G8/G5: horizon/past ka faisla check_slots contract karta
        # hai (availability_status) — nodes sirf sach wala jawab
        # nearest_bookable_date se banata hai (neeche).
        _date_lead_p = ""

        # F-7 multi draft: do ya zyada services pakki hon to slot
        # offer kul duration se banta hai; din na ho to add-on loop
        # (fresh text-multi) ya din-samay sawal (done ke baad wala
        # draft). Single-service raaste neeche waisi hi hain.
        if (
            len(_draft_ids_p) > 1
            and not _discount_fresh_turn
            and not _cancel_words
            and not _order_turn_p
            and _pctx.get("kind") != "addon_choice"
        ):
            _multi_svcs_p = await _load_live_services(ctx, _draft_ids_p)
            if len(_multi_svcs_p) > 1:
                _dc_keep_p = None
                _multi_ids_p = [int(s.id) for s in _multi_svcs_p]
                if _eff_date is not None:
                    _mres_p = await _multi_slot_offer(
                        ctx,
                        service_ids=_multi_ids_p,
                        target_date=_eff_date,
                        time_cand=_eff_time_cand,
                        explicit_time=_typed is not None or _parsed_p.target_time is not None,
                        slot_ask=_slot_ask,
                        user_message=_pmsg,
                        step_no=step_no,
                    )
                    if _mres_p is not None:
                        tools_ran.extend(["check_slots"] * len(_mres_p["check_events"]))
                        tool_outputs.extend(_mres_p["check_outputs"])
                        tool_events.extend(_mres_p["check_events"])
                        step_no = int(_mres_p["step_no"])
                        # Matrixfix: multi discount card ke baad din
                        # jawab aaye to discount waisa hi rahega —
                        # card lead + final price offer par.
                        _dc_ids_p = _clean_service_ids(_dc_p.get("service_ids"))
                        if (
                            _dc_p.get("final_price_inr") is not None
                            and set(_dc_ids_p) == set(_multi_ids_p)
                            and _mres_p.get("pending_offer")
                        ):
                            _dc_keep_p = {
                                k: v for k, v in _dc_p.items() if k != "fresh_turn"
                            }
                            _total_mp, _dur_mp, _names_mp = _multi_totals(_multi_svcs_p)
                            _card_mp = _discount_card_lines(
                                " + ".join(_names_mp),
                                int(float(_total_mp)),
                                int(_dc_p.get("discount_inr") or 0),
                                int(_dc_p["final_price_inr"]),
                            )
                            _offer_mp = {
                                **_mres_p["pending_offer"],
                                "live_price_inr": int(float(_total_mp)),
                                "discount_inr": int(_dc_p.get("discount_inr") or 0),
                                "final_price_inr": int(_dc_p["final_price_inr"]),
                                "price_inr": str(int(_dc_p["final_price_inr"])),
                                "total_price_inr": str(int(_dc_p["final_price_inr"])),
                            }
                            _action_mp = dict(_mres_p.get("pending_action") or {})
                            if _action_mp.get("human_summary"):
                                _action_mp["human_summary"] = str(
                                    _action_mp["human_summary"]
                                ).replace(
                                    _price_disp(_total_mp),
                                    _price_disp(str(int(_dc_p["final_price_inr"]))),
                                )
                            return _picker_return(
                                _card_mp + _mres_p["reply"],
                                reply_kind=_mres_p["reply_kind"],
                                pending_action=_action_mp,
                                pending_offer=_offer_mp,
                                context=_mres_p["context"],
                                extra=list(_mres_p["extra"]) + [_card_mp],
                            )
                        return _picker_return(
                            _mres_p["reply"], reply_kind=_mres_p["reply_kind"],
                            pending_action=_mres_p["pending_action"],
                            pending_offer=_mres_p["pending_offer"],
                            context=_mres_p["context"], extra=_mres_p["extra"],
                        )
                    # Multi na bane (duration/staff sach na mile) to
                    # single branch-2 wahi purana raasta dega — din
                    # dobara nahi poochha jayega.
                    _draft_ids_p = [_multi_ids_p[0]]
                    _svc_id_p = _multi_ids_p[0]
                else:
                    _total_p, _dur_p, _names_p = _multi_totals(_multi_svcs_p)
                    _first_p = _multi_svcs_p[0]
                    _marker_p = {
                        "service_id": int(_first_p.id),
                        "service_name": _first_p.name,
                        "price_inr": _svc_price_str(_first_p),
                    }
                    _ctx_draft_p = _clean_service_ids(_pctx.get("service_ids"))
                    if _ctx_draft_p or _typed is not None or _parsed_p.target_time is not None:
                        if _eff_time_cand is not None and (_typed is not None or _parsed_p.target_time is not None):
                            _tlabel_p = f"{_eff_time_cand['hour12']}:{int(_eff_time_cand['minute']):02d}"
                            _reply_p = (
                                f"*{' + '.join(_names_p)}* (*{_price_disp(_total_p)}*) "
                                f"*{_tlabel_p}* par — kaun se din ka appointment book karoon?"
                            )
                        else:
                            _reply_p = (
                                f"*{' + '.join(_names_p)}* (*{_price_disp(_total_p)}*) "
                                f"· Kul samay: *{_dur_p} min* — kaun se din aur kitne baje ka appointment book karoon?"
                            )
                        _src_p2 = [f"{s.name} {_svc_price_str(s)}" for s in _multi_svcs_p]
                        _src_p2.append(f"Total {_total_p}")
                        _src_p2.append(_reply_p)
                        return _picker_return(
                            _reply_p,
                            context=_draft_context(_multi_svcs_p, time_cand=_eff_time_cand),
                            extra=_src_p2,
                            marker=_marker_p,
                        )
                    _reply_p, _extra_p = _addon_reply(_multi_svcs_p)
                    _ctx_p = await _addon_choice_context(
                        ctx, _multi_svcs_p, time_cand=_eff_time_cand
                    )
                    _extra_p += [
                        f"{o['name']} {o['price_inr']}"
                        for o in _ctx_p["services"] if int(o.get("id") or 0)
                    ]
                    return _picker_return(
                        _reply_p, reply_kind="service_list", context=_ctx_p,
                        extra=_extra_p, marker=_marker_p,
                    )
            if len(_multi_svcs_p) == 1:
                _draft_ids_p = [int(_multi_svcs_p[0].id)]
                _svc_id_p = _draft_ids_p[0]

        # Multi-service (27 Dec, Prakash screenshot): WhatsApp list
        # single-select hai, isliye date pata hone par bhi list-tap /
        # number-choice par pehle add-on loop khulega — customer
        # Haircut + Beard + Facial ek-ek karke jod sakta hai, "Bas,
        # aage badho" par kul duration/price ke slot aayenge (addon
        # handler date_iso sambhalta hai). Pakka samay bola ho,
        # discount chal raha ho, ya revision (pending_offer) ho to
        # loop nahi — purana seedha raasta.
        if (
            _svc_id_p is not None
            and _eff_date is not None
            and (_tap_service_id is not None or _picker_choice_p)
            and _typed is None
            and _parsed_p.target_time is None
            and not _discount_fresh_turn
            and not _cancel_words
            and not _order_turn_p
            and not pending_offer
            and len(_draft_ids_p) <= 1
            # HARD-11: earliest iraade par add-on loop nahi — seedha
            # sabse pehla slot (branch 2).
            and not _earliest_p
            # Flow se chuni single service par add-on loop nahi —
            # customer CheckboxGroup me faisla kar chuka hai,
            # seedha slot offer (branch 2) jayega.
            and _pctx.get("kind") != "flow_selected"
        ):
            _svc_obj_m = await ctx.db.get(Service, _svc_id_p)
            if (
                _svc_obj_m is not None
                and _svc_obj_m.business_id == ctx.business_id
                and _svc_obj_m.status == "live"
                and _svc_obj_m.active
            ):
                _ctx_addon_m = await _addon_choice_context(
                    ctx, [_svc_obj_m],
                    date_iso=_eff_date.isoformat(),
                    time_cand=_eff_time_cand,
                    origin="service_picker_tap",
                )
                _remaining_m = [
                    o for o in _ctx_addon_m["services"] if int(o.get("id") or 0)
                ]
                if _remaining_m:
                    _price_m = _svc_price_str(_svc_obj_m)
                    _reply_m = (
                        f"Theek hai, *{_svc_obj_m.name}* (*{_price_disp(_price_m)}*) "
                        f"· *{_svc_obj_m.duration_min} min* chuna. "
                        "Kuch aur add karein? Neeche list se chunein, ya "
                        "*Bas, aage badho* dabaiye — phir samay dikhata hoon:"
                    )
                    _src_m = [f"{_svc_obj_m.name} {_price_m}"]
                    _src_m += [f"{o['name']} {o['price_inr']}" for o in _remaining_m]
                    _src_m.append(_reply_m)
                    return _picker_return(
                        _reply_m,
                        reply_kind="service_list",
                        context=_ctx_addon_m,
                        extra=_src_m,
                        marker={
                            "service_id": int(_svc_obj_m.id),
                            "service_name": _svc_obj_m.name,
                            "price_inr": _price_m,
                        },
                    )

        # 2) Service pata + date pata: deterministic slot offer.
        if _svc_id_p is not None and _eff_date is not None and not _discount_fresh_turn and not _cancel_words and not _order_turn_p:
            _check_args: dict[str, Any] = {"service_id": _svc_id_p, "target_date": _eff_date.isoformat()}
            _named_p = await _named_staff_id(ctx, _pmsg) or _safe_int_id(
                (pending_offer or {}).get("named_staff_id")
            )
            if _earliest_p and not await _named_staff_id(ctx, _pmsg):
                _named_p = None
            _named_name_p: str | None = None
            if _named_p is not None:
                _named_obj_p = await ctx.db.get(Staff, int(_named_p))
                _named_name_p = _named_obj_p.name if _named_obj_p else None
                if _named_name_p:
                    _check_args["staff_name"] = _named_name_p
                else:
                    _check_args["staff_id"] = _named_p
            _check = await execute_tool(ctx, role="booking", step_no=step_no, tool_name="check_slots", raw_args=_check_args, confirmed=False)
            # HARD-10: named bandhan builder se pending_offer me
            # jayega (check_slots ka requested_staff internal
            # staff_id se bhi banta hai, isliye alag nishan).
            _check = {**_check, "named_staff_id": _named_p}
            step_no += 1
            tools_ran.append("check_slots")
            tool_outputs.append(json.dumps(_check, ensure_ascii=False))
            if _check.get("human_summary"):
                tool_outputs.append(str(_check["human_summary"]))
            tool_events.append({"tool": "check_slots", "status": "done" if _check.get("ok") else "error", "summary": "service picker slots"})
            _svc_obj = await ctx.db.get(Service, _svc_id_p)
            # Audit2 HIGH: picker label bhi business+live+active —
            # draft/superseded/dusre business ki service ka naam
            # ya price yahan se leak nahi hoga, offer bhi nahi.
            if _svc_obj is not None and (
                int(_svc_obj.business_id) != int(ctx.business_id)
                or _svc_obj.status != "live"
                or not _svc_obj.active
            ):
                _svc_obj = None
            if _svc_obj is None:
                _reply_unavail = (
                    "Maafi, ye service abhi uplabdh nahi hai. "
                    "Koi aur service bata dijiye?"
                )
                return _picker_return(
                    _reply_unavail, context=None, extra=[_reply_unavail]
                )
            _status_p = str(_check.get("availability_status") or "")
            if _status_p == "no_staff":
                # Saare mapped staff inactive: wajah staff hai,
                # slot bhara hona nahi.
                _reply_ns = (
                    "Abhi koi staff uplabdh nahi hai, isliye "
                    f"*{_svc_obj.name}* ki booking nahi ho sakti. "
                    "Team se sampark kar dijiye, ya kuch der baad "
                    "phir bata dijiye."
                )
                return _picker_return(
                    _reply_ns,
                    context={"service_id": _svc_id_p},
                    extra=[f"{_svc_obj.name} {_svc_price_str(_svc_obj)}", _reply_ns],
                )
            if _status_p in ("horizon_exceeded", "past_date", "staff_not_found"):
                _nearest_h = str(_check.get("human_nearest_bookable_date") or "")
                _svc_name_h = _svc_obj.name if _svc_obj else "Service"
                _price_h = _svc_price_str(_svc_obj) if _svc_obj else ""
                if _status_p == "horizon_exceeded":
                    # Audit-2 (14): ek saaf jawab, nearest/slot mix nahi.
                    _reply_h = horizon_reply(
                        str(_check.get("human_date") or ""),
                        _check.get("horizon_days"),
                    )
                    return _picker_return(
                        _reply_h,
                        context={"service_id": _svc_id_p},
                        extra=[f"{_svc_name_h} {_price_h}", _reply_h],
                    )
                elif _status_p == "past_date":
                    _lead_h = f"*{_check.get('human_date')}* beet chuka hai. Sabse najdeek bookable date *{_nearest_h}* hai. "
                else:
                    _avail_names = ", ".join(str(s.get("staff_name")) for s in list(_check.get("available_staff") or []))
                    _lead_h = f"Maafi, ye staff nahi mila. Available staff: {_avail_names}. "
                if _check.get("next_open_slots"):
                    _built_h = await _build_closed_day_offer(ctx, {**_check, "service_id": _svc_id_p}, _pmsg, step_no, lead_text=_lead_h, lang=_lang(state))
                    if _built_h is not None:
                        return _picker_return(_built_h["reply"], reply_kind="slot_list", pending_action=_built_h["pending_action"], pending_offer=_built_h["pending_offer"], context=None, extra=_built_h["extra_outputs"])
                _reply_h = _lead_h + f"*{_svc_name_h}* ke liye wahi date pakki karoon?"
                _ctx_h: dict[str, Any] = {"service_id": _svc_id_p}
                if _check.get("nearest_bookable_date"):
                    _ctx_h["date_iso"] = str(_check["nearest_bookable_date"])
                return _picker_return(_reply_h, context=_ctx_h, extra=[f"{_svc_name_h} {_price_h}", _reply_h])
            _override_p = None
            _lead_p = _date_lead_p or None
            if _dc_p.get("final_price_inr") is not None and int(_dc_p.get("service_id") or 0) == _svc_id_p:
                _override_p = int(_dc_p["final_price_inr"])
                _lead_p = (_date_lead_p or "") + _discount_card_lines(
                    _svc_obj.name if _svc_obj else "Service",
                    int(_dc_p.get("price_inr") or _override_p),
                    int(_dc_p.get("discount_inr") or 0),
                    _override_p,
                )
            def _inject_disc(po):
                if _override_p is not None and po is not None:
                    return {**po, "live_price_inr": int(_dc_p.get("price_inr") or _override_p), "discount_inr": int(_dc_p.get("discount_inr") or 0), "final_price_inr": _override_p}
                return po
            # P7: naam liya gaya staff ye service karta hi nahi —
            # "slots full hain" jhooth hoga. Sach bolo aur sahi
            # staff ke slots offer karo (silent switch kabhi nahi:
            # lead me saaf likha hai ki manga gaya staff ye service
            # nahi karta, offer dusre staff ka hai).
            if _named_p is not None and not await staff_eligible_for_service(
                ctx.db,
                business_id=ctx.business_id,
                staff_id=int(_named_p),
                service_id=_svc_id_p,
            ):
                _lang_e = _lang(state)
                _svc_name_e = _svc_obj.name if _svc_obj else "Service"
                _price_e = _svc_price_str(_svc_obj) if _svc_obj else ""
                _elig_names_e = await _eligible_staff_names(ctx, _svc_id_p)
                if not _elig_names_e:
                    _reply_e = _lt(_lang_e, "no_eligible_staff", service=_svc_name_e)
                    return _picker_return(
                        _reply_e,
                        context={"service_id": _svc_id_p},
                        extra=[f"{_svc_name_e} {_price_e}", _reply_e],
                    )
                _lead_e = _lt(
                    _lang_e,
                    "staff_not_service_lead",
                    staff=_named_name_p or "Staff",
                    service=_svc_name_e,
                    eligible=", ".join(_elig_names_e),
                ) + (_lead_p or "")
                _check_e = await execute_tool(
                    ctx, role="booking", step_no=step_no, tool_name="check_slots",
                    raw_args={"service_id": _svc_id_p, "target_date": _eff_date.isoformat()},
                    confirmed=False,
                )
                step_no += 1
                tools_ran.append("check_slots")
                tool_outputs.append(json.dumps(_check_e, ensure_ascii=False))
                if _check_e.get("human_summary"):
                    tool_outputs.append(str(_check_e["human_summary"]))
                tool_events.append({"tool": "check_slots", "status": "done" if _check_e.get("ok") else "error", "summary": "eligible staff offer"})
                if _check_e.get("ok") and _needs_next_day_offer(_check_e) and _check_e.get("next_open_slots"):
                    _built_e = await _build_closed_day_offer(
                        ctx, {**_check_e, "service_id": _svc_id_p}, _pmsg, step_no,
                        price_override_inr=_override_p, lead_text=_lead_e, lang=_lang_e,
                    )
                    if _built_e is not None:
                        return _picker_return(_built_e["reply"], reply_kind="slot_list", pending_action=_built_e["pending_action"], pending_offer=_inject_disc(_built_e["pending_offer"]), context=None, extra=_built_e["extra_outputs"])
                if _check_e.get("ok") and _check_e.get("slots"):
                    _built_e = await _build_open_day_offer(
                        ctx, {**_check_e, "service_id": _svc_id_p}, list(_check_e["slots"])[0], step_no,
                        lead_text=_lead_e, price_override_inr=_override_p, lang=_lang_e,
                    )
                    if _built_e is not None:
                        return _picker_return(_built_e["reply"], reply_kind="slot_list", pending_action=_built_e["pending_action"], pending_offer=_inject_disc(_built_e["pending_offer"]), context=None, extra=_built_e["extra_outputs"])
                _reply_e = _lead_e + (
                    f"*{_human_date_label(_eff_date, ctx.now)}* ko unke slots full hain — koi aur din bata dijiye?"
                    if _lang_e == "hinglish"
                    else f"They have no free times on *{_human_date_label(_eff_date, ctx.now)}* — please tell me another day?"
                    if _lang_e == "en"
                    else f"*{_human_date_label(_eff_date, ctx.now)}* को उनके समय भरे हैं — कोई और दिन बताइए?"
                )
                return _picker_return(
                    _reply_e,
                    context={"service_id": _svc_id_p},
                    extra=[f"{_svc_name_e} {_price_e}", _reply_e],
                )
            if _check.get("ok") and _needs_next_day_offer(_check) and _check.get("next_open_slots"):
                _built = await _build_closed_day_offer(ctx, {**_check, "service_id": _svc_id_p}, _pmsg, step_no, price_override_inr=_override_p, lead_text=_lead_p, lang=_lang(state))
                if _built is not None:
                    return _picker_return(_built["reply"], reply_kind="slot_list", pending_action=_built["pending_action"], pending_offer=_inject_disc(_built["pending_offer"]), context=None, extra=_built["extra_outputs"])
            if _check.get("ok") and _check.get("slots"):
                _slots_c = list(_check["slots"])
                _chosen = _slots_c[0]
                _trim = False
                _lead2 = _lead_p
                if _eff_time_cand is None and _parsed_p.daypart:
                    # HARD-14 single roop: shaam manga to shaam
                    # slot proposed; na mile to najdeek + sach.
                    _dp_iso, _dp_ok = _pick_daypart_slot(
                        _slots_c, _parsed_p.daypart
                    )
                    if _dp_iso:
                        _chosen = _dp_iso
                    if not _dp_ok:
                        _dp_label = _DAYPART_WINDOWS[_parsed_p.daypart][2]
                        _lead2 = ((_lead2 or "") + (
                            f"{_dp_label} ka slot nahi mila, sabse "
                            "najdeek samay ye hai. "
                        )).strip() + " "
                # Fix18 (g13): revision = pehle se pending offer/
                # action tha aur customer ne is turn me samay bola
                # hai. Exact samay milne par naya confirm card
                # (confirm_ready) jayega, slot list dobara nahi.
                _explicit_time_turn = _typed is not None or _parsed_p.target_time is not None
                _is_revision_p = bool(
                    pending_offer
                    or (
                        pending_action
                        and str(pending_action.get("tool_name") or "") in ("book_appointment", "book_multi_appointment")
                    )
                )
                # FixReg (2026-12-20): fresh complete ask = customer
                # ne EK hi message me service + date + time sab bola
                # aur peeche koi pending context/marker/offer nahi
                # hai (worker haan_retap pattern). Aisi turn par
                # confirm card seedha jata hai. Context/marker se
                # service aayi ho (price->Haan->din-samay, g4) to
                # pehle tappable slot list, tap par confirm —
                # Fix38 contract. Service tap bhi list deta hai.
                _fresh_complete_p = bool(
                    len(_detected_p) == 1
                    and _svc_id_p == _detected_p[0]
                    and _parsed_p.target_date is not None
                    and _explicit_time_turn
                    and not _pctx
                    and not pending_offer
                    and not pending_action
                    and not (state.get("pending_booking_service") or {}).get("service_id")
                    and _tap_service_id is None
                )
                _exact_chosen = False
                if _eff_time_cand is not None:
                    _m2 = _match_typed_time(_slots_c, _eff_time_cand)
                    if len(_m2) == 1:
                        _chosen = _m2[0]
                        _trim = True
                        _exact_chosen = True
                    elif len(_m2) > 1:
                        _built = await _build_open_day_offer(ctx, {**_check, "service_id": _svc_id_p}, _slots_c[0], step_no, lead_text=_lead_p, price_override_inr=_override_p, lang=_lang(state))
                        if _built is not None:
                            _labels2 = sorted({datetime.fromisoformat(i).astimezone(IST).strftime("%I:%M %p").lstrip("0") for i in _m2})
                            _reply_c2 = f"Aap *{_labels2[0]}* bol rahe hain ya *{_labels2[-1]}*? Neeche se chunein:"
                            return _picker_return(_reply_c2, reply_kind="time_choice", pending_action=_built["pending_action"], pending_offer={**_inject_disc(_built["pending_offer"]), "time_choices": _labels2}, context=None, extra=_built["extra_outputs"] + [_reply_c2])
                    else:
                        # Fix18 (g13): grid slot na mile tab bhi
                        # maanga gaya samay bookable ho sakta hai
                        # (17:00 Keratin grid se bahar hai par
                        # 17:00+90min band hone se pehle poora
                        # hota hai). Pehle wahi samay asal sach
                        # (bounds/fit/overlap) se validate karo —
                        # requested time pehle slot se kabhi
                        # chup-chaap nahi badlega.
                        _req_dt_p = _resolve_requested_dt(_eff_date, _eff_time_cand)
                        # Named staff ho to direct validation sirf
                        # usi staff par — dusre staff ka free samay
                        # silent switch kabhi nahi banega (G8).
                        _primary_staff_p = int(_named_p) if _named_p is not None else int(_check.get("staff_id") or 0)
                        _direct_ok = False
                        if _req_dt_p is not None and _primary_staff_p:
                            _direct_ok = await _requested_slot_bookable(
                                ctx,
                                service_id=_svc_id_p,
                                staff_id=_primary_staff_p,
                                req_dt=_req_dt_p,
                            )
                        if _direct_ok and _req_dt_p is not None:
                            _chosen = _req_dt_p.isoformat()
                            _trim = True
                            _exact_chosen = True
                            _slots_c = sorted(
                                set(_slots_c + [_chosen]),
                                key=lambda i: datetime.fromisoformat(i),
                            )
                            _check = {**_check, "slots": _slots_c, "staff_id": _primary_staff_p}
                        # Pehle dusre staff par wahi time (prefetch wala
                        # niyam): exact time mile to wahi confirm offer.
                        _alt_found = None
                        if not _exact_chosen and _named_p is None:
                            _staff_rows = (
                                await ctx.db.execute(
                                    select(Staff.id)
                                    .where(Staff.business_id == ctx.business_id, Staff.active.is_(True))
                                    .order_by(Staff.id)
                                )
                            ).scalars().all()
                            for _sid in _staff_rows:
                                if int(_sid) == int(_check.get("staff_id") or 0):
                                    continue
                                _alt = await execute_tool(ctx, role="booking", step_no=step_no, tool_name="check_slots", raw_args={"service_id": _svc_id_p, "target_date": _eff_date.isoformat(), "staff_id": int(_sid)}, confirmed=False)
                                step_no += 1
                                tools_ran.append("check_slots")
                                tool_outputs.append(json.dumps(_alt, ensure_ascii=False))
                                if _alt.get("human_summary"):
                                    tool_outputs.append(str(_alt["human_summary"]))
                                tool_events.append({"tool": "check_slots", "status": "done" if _alt.get("ok") else "error", "summary": "picker alt staff"})
                                if _alt.get("ok") and not _needs_next_day_offer(_alt):
                                    _m3 = _match_typed_time(list(_alt.get("slots") or []), _eff_time_cand)
                                    if len(_m3) == 1:
                                        _alt_found = (_alt, _m3[0])
                                        break
                                    if _req_dt_p is not None and await _requested_slot_bookable(
                                        ctx,
                                        service_id=_svc_id_p,
                                        staff_id=int(_sid),
                                        req_dt=_req_dt_p,
                                    ):
                                        _alt_iso = _req_dt_p.isoformat()
                                        _alt = {
                                            **_alt,
                                            "slots": sorted(
                                                set(list(_alt.get("slots") or []) + [_alt_iso]),
                                                key=lambda i: datetime.fromisoformat(i),
                                            ),
                                        }
                                        _alt_found = (_alt, _alt_iso)
                                        break
                        if _alt_found is not None:
                            _check, _chosen = _alt_found
                            _slots_c = list(_check.get("slots") or _slots_c)
                            _trim = True
                            _exact_chosen = True
                        elif not _exact_chosen and _named_p is not None:
                            # G8: named staff busy hai to silent switch
                            # kabhi nahi — explicit choice: named staff
                            # ka agla slot vs dusra staff wahi time par.
                            # Fix18 (g19): _req_dt_p upar parser-niyam
                            # se resolve ho chuka hai (ampm=None par
                            # AM wala purana hisaab gaya).
                            _named_staff_obj = await ctx.db.get(Staff, int(_named_p))
                            _named_staff_id_p = (
                                _safe_int_id(getattr(_named_staff_obj, "id", None))
                                if _named_staff_obj is not None
                                else None
                            )
                            _named_name = _named_staff_obj.name if _named_staff_obj else "Staff"
                            # Fix8 (g19): instant compare IST-normalized
                            # hai — naive/UTC slot iso par crash ya
                            # galat "agla slot" kabhi nahi.
                            _named_next = None
                            if _slots_c:
                                if _req_dt_p is not None:
                                    _named_next = next(
                                        (
                                            i for i in _slots_c
                                            if (_iso_to_ist_dt(i) or _req_dt_p) >= _req_dt_p
                                        ),
                                        _slots_c[-1],
                                    )
                                else:
                                    _named_next = _slots_c[-1]
                            if _named_next is not None:
                                _nn_dt = _iso_to_ist_dt(_named_next)
                                if _nn_dt is not None:
                                    _named_next = _nn_dt.isoformat()
                            # Area C contract: dusre staff ke options
                            # alternatives[] se (is_requested_staff:false),
                            # manga gaya samay milne par hi choice banti hai.
                            _other_opt = None
                            # Fix-g19: options sirf asal Staff rows se
                            # banege — alternatives ka staff_id row se
                            # milao; id-less / row-less alternative
                            # drop hoga (int(None) kabhi nahi), phir
                            # neeche wala DB raasta asal row dega.
                            _staff_by_id_p = {
                                int(_r.id): _r
                                for _r in (
                                    await ctx.db.execute(
                                        select(Staff)
                                        .where(Staff.business_id == ctx.business_id, Staff.active.is_(True))
                                        .order_by(Staff.id)
                                    )
                                ).scalars().all()
                                if _safe_int_id(getattr(_r, "id", None)) is not None
                            }
                            for _alt_c in list(_check.get("alternatives") or []):
                                if not isinstance(_alt_c, dict) or _alt_c.get("is_requested_staff"):
                                    continue
                                _alt_staff_id = _safe_int_id(_alt_c.get("staff_id"))
                                _alt_row = _staff_by_id_p.get(_alt_staff_id) if _alt_staff_id is not None else None
                                _alt_dt = _iso_to_ist_dt(_alt_c.get("starts_at"))
                                if _alt_row is None or _alt_dt is None:
                                    continue
                                if _match_typed_time([_alt_dt.isoformat()], _eff_time_cand):
                                    _other_opt = {"staff_id": int(_alt_row.id), "staff_name": _alt_row.name, "starts_at": _alt_dt.isoformat(), "label": f"*{_alt_row.name}* ke saath *{format_human_datetime(_alt_dt, ctx.now)}*"}
                                    break
                            if _other_opt is None and _req_dt_p is not None:
                                # Fix18 (g19): alternatives[] na mile
                                # ya requested samay usme na ho to
                                # dusre staff ko seedha check karo —
                                # choice ka sach DB se bane, registry
                                # shape par nirbhar nahi. Silent
                                # switch phir bhi kabhi nahi: dusra
                                # staff sirf explicit option banta hai.
                                _other_rows = (
                                    await ctx.db.execute(
                                        select(Staff)
                                        .where(
                                            Staff.business_id == ctx.business_id,
                                            Staff.active.is_(True),
                                            Staff.id != int(_named_p),
                                        )
                                        .order_by(Staff.id)
                                    )
                                ).scalars().all()
                                for _ostaff in _other_rows:
                                    _ostaff_id = _safe_int_id(getattr(_ostaff, "id", None))
                                    if _ostaff_id is None:
                                        continue
                                    _oalt = await execute_tool(ctx, role="booking", step_no=step_no, tool_name="check_slots", raw_args={"service_id": _svc_id_p, "target_date": _eff_date.isoformat(), "staff_id": _ostaff_id}, confirmed=False)
                                    step_no += 1
                                    tools_ran.append("check_slots")
                                    tool_outputs.append(json.dumps(_oalt, ensure_ascii=False))
                                    if _oalt.get("human_summary"):
                                        tool_outputs.append(str(_oalt["human_summary"]))
                                    tool_events.append({"tool": "check_slots", "status": "done" if _oalt.get("ok") else "error", "summary": "staff choice other staff"})
                                    if not (_oalt.get("ok") and not _needs_next_day_offer(_oalt)):
                                        continue
                                    _om = _match_typed_time(list(_oalt.get("slots") or []), _eff_time_cand)
                                    _oiso = _om[0] if len(_om) == 1 else None
                                    if _oiso is None and await _requested_slot_bookable(
                                        ctx,
                                        service_id=_svc_id_p,
                                        staff_id=_ostaff_id,
                                        req_dt=_req_dt_p,
                                    ):
                                        _oiso = _req_dt_p.isoformat()
                                    _oiso_dt = _iso_to_ist_dt(_oiso) if _oiso is not None else None
                                    if _oiso_dt is not None:
                                        _other_opt = {"staff_id": _ostaff_id, "staff_name": _ostaff.name, "starts_at": _oiso_dt.isoformat(), "label": f"*{_ostaff.name}* ke saath *{format_human_datetime(_oiso_dt, ctx.now)}*"}
                                        break
                            # Fix8 (g19): dono options ke starts_at
                            # IST-aware iso me rakho taaki choice
                            # handler ka instant match format par
                            # kabhi na atke.
                            if _other_opt is not None:
                                _oo_dt = _iso_to_ist_dt(str(_other_opt.get("starts_at") or ""))
                                if _oo_dt is not None:
                                    _other_opt = {
                                        **_other_opt,
                                        "starts_at": _oo_dt.isoformat(),
                                        "label": f"*{_other_opt.get('staff_name')}* ke saath *{format_human_datetime(_oo_dt, ctx.now)}*",
                                    }
                            _named_next_dt = _iso_to_ist_dt(_named_next) if _named_next is not None else None
                            if (
                                _other_opt is not None
                                and _safe_int_id(_other_opt.get("staff_id")) is not None
                                and _named_next_dt is not None
                                and _named_staff_id_p is not None
                                and _named_staff_obj is not None
                            ):
                                _named_opt = {"staff_id": _named_staff_id_p, "staff_name": _named_staff_obj.name, "starts_at": _named_next_dt.isoformat(), "label": f"*{_named_staff_obj.name}* ke saath *{format_human_datetime(_named_next_dt, ctx.now)}*"}
                                _svc_name_sc = _svc_obj.name if _svc_obj else "Service"
                                _price_sc = _svc_price_str(_svc_obj) if _svc_obj else ""
                                _reply_sc = (
                                    f"*{_named_name}* ke saath *{format_human_datetime(_req_dt_p, ctx.now)}* ka slot bhara hai. "
                                    f"Aapke paas do options hain:\n1. {_named_opt['label']}\n2. {_other_opt['label']}\n"
                                    "Kaunsa chunein? Naam ya number likh dijiye:"
                                )
                                return _picker_return(
                                    _reply_sc, reply_kind="staff_choice",
                                    context={"kind": "staff_choice", "service_id": _svc_id_p, "date_iso": _eff_date.isoformat(), "options": [_named_opt, _other_opt]},
                                    extra=[f"{_svc_name_sc} {_price_sc}", _reply_sc],
                                )
                            _lead2 = ((_lead_p or "") + f"Maafi, *{_named_name}* ke saath *{_eff_time_cand['hour12']}:{int(_eff_time_cand['minute']):02d}* ka slot bhara hai. ").strip() + " "
                            _after = [i for i in _slots_c if _req_dt_p is not None and datetime.fromisoformat(i) >= _req_dt_p]
                            _chosen = _after[0] if _after else _slots_c[-1]
                        elif not _exact_chosen:
                            # Fix18 (g13): _req_dt_p parser-niyam se
                            # resolve hai — nearest alternative
                            # maange gaye samay ke BAAD wala slot
                            # hai, din ka pehla slot kabhi nahi.
                            if _req_dt_p is not None and _req_dt_p <= ctx.now:
                                # G5: beeta samay — past booking kabhi
                                # nahi, aage ke slots offer hote hain.
                                _lead2 = ((_lead_p or "") + f"*{format_human_datetime(_req_dt_p, ctx.now)}* beet chuka hai — aage ke slots ye hain. ").strip() + " "
                            else:
                                _last_label = format_human_datetime(datetime.fromisoformat(_slots_c[-1]), ctx.now) if _slots_c else ""
                                _lead2 = ((_lead_p or "") + f"Maafi, *{_eff_time_cand['hour12']}:{int(_eff_time_cand['minute']):02d}* ka slot is service ke liye available nahi hai. ").strip() + " "
                            _after = [i for i in _slots_c if _req_dt_p is not None and datetime.fromisoformat(i) >= _req_dt_p]
                            _chosen = _after[0] if _after else _slots_c[-1]
                _built = await _build_open_day_offer(ctx, {**_check, "service_id": _svc_id_p}, _chosen, step_no, lead_text=_lead2, price_override_inr=_override_p, lang=_lang(state))
                if _built is not None:
                    _po2 = _inject_disc(_built["pending_offer"])
                    # Fix18 (g13): revision par exact samay mila
                    # to naya confirm card (Haan/Nahi) jayega —
                    # customer confirm step par tha, badlaav ke
                    # baad slot list dobara nahi.
                    # FixReg (2026-12-20): Fix5-A3 ne revision gate
                    # hata kar har first exact-time ask ko confirm
                    # card bana diya tha — g4/category/g30 (Fix38:
                    # context flow me pehle slot list, tap par
                    # confirm) toot gaye. Gate ab: revision YA
                    # fresh complete ask (service+date+time ek hi
                    # message me, peeche kuch pending nahi) par
                    # confirm card; baaki first asks par slot list.
                    # Fresh card par Haan button banta hai, isliye
                    # worker re-tap guard ka ask pattern bhi rehta
                    # hai; list wale flow me tap ke baad wahi card
                    # banta hai.
                    # UX fix 1 (2026-12-20 phone proof): service
                    # pata ho aur customer ne is turn me pakka
                    # samay bola ho jo free slot se match kare, to
                    # seedha confirm card (Haan / Aur samay dekhein /
                    # Nahi) — slot list dobara nahi. List sirf
                    # slot-ask ("slots dikhao", "jo bhi available
                    # ho") ya bina-samay wale turns par. Service
                    # tap turn par explicit samay hota hi nahi,
                    # isliye g11 ka list-first raasta waisa hi hai.
                    _rev_confirm = bool(
                        _exact_chosen
                        and _explicit_time_turn
                        and not _slot_ask
                    )
                    if _rev_confirm and _po2 is not None:
                        _po2 = {**_po2, "confirm_ready": True}
                    # Fix38 G (g4): exact samay milne par bhi slots
                    # trim NAHI hote — poori din ki list pending_offer
                    # me rehti hai taaki worker tappable list bheje,
                    # tap/typed dusra samay bhi match ho, aur G1
                    # resume par wahi list wapas jaye. Chuna gaya
                    # samay proposed_starts_at/pending_action me hai.
                    return _picker_return(_built["reply"], reply_kind="confirm" if _rev_confirm else "slot_list", pending_action=_built["pending_action"], pending_offer=_po2, context=None, extra=_built["extra_outputs"])
            if _check.get("ok"):
                _reply_f = f"Maafi, *{_human_date_label(_eff_date, ctx.now)}* ko *{_svc_obj.name if _svc_obj else 'service'}* ke saare slots full hain. Koi aur din bata dijiye?"
                return _picker_return(_reply_f, context={"service_id": _svc_id_p}, extra=[_reply_f])

        # 3) Service pata, date nahi: context me service rakho, din poochho.
        # Matrix 2026-12-21: typed samay ("11:00"/"5 baje") + service
        # pata (marker/context) + din nahi — pehle ye turn sirf tap
        # par yahan aata tha; typed samay LLM fallthrough par gir
        # jata tha aur samay kho jata tha. Ab samay context me
        # note karke din poochha jata hai.
        # g32 (2026-12-21): tap/price-offer ke baad "Haan"/"ok"/
        # "kar do" — service marker/context se pata hai, din nahi.
        # Pehle ye turn branch 3 ke gate (tap/typed) par ruk kar
        # neeche clarify-guard tak girta tha; ab picker khud din-
        # samay poochh kar booking aage badhata hai, service list
        # dobara kabhi nahi khulti.
        _confirm_resume_p = bool(
            _has_confirm(_plow) and not _has_cancel(_plow)
        )
        if _svc_id_p is not None and _eff_date is None and not _discount_fresh_turn and not _cancel_words and not _order_turn_p and (_tap_service_id is not None or _typed is not None or _confirm_resume_p):
            _svc_obj2 = await ctx.db.get(Service, _svc_id_p)
            # UX fix 5: service list se tap = price + "book kar
            # doon?" (typed service naam wala hi sach wala raasta).
            # Marker lagta hai taaki "Haan" par booking aage badhe;
            # context me service rehti hai.
            if _svc_obj2 is not None:
                _price_d = _svc_price_str(_svc_obj2)
                # F-7: service list se tap = pehle add-on loop
                # ("Kuch aur add karein?"), slots uske baad. Price
                # sach jawab me rehta hai (g32 contract: price +
                # "book kar doon"); Haan/Bas par loop band hokar
                # din-samay wala raasta chalta hai. Date pehle se
                # pakki ho to branch-2 slot list waisa hi hai
                # (g9/g11 Fix38 contract).
                # Flow single-select par bhi add-on loop nahi:
                # neeche din-samay sawal hi jayega (faisla ho chuka).
                if _tap_service_id is not None and not _order_turn_p and _pctx.get("kind") != "flow_selected":
                    _ctx_addon_d = await _addon_choice_context(
                        ctx, [_svc_obj2], time_cand=_eff_time_cand,
                        origin="service_info_tap",
                    )
                    _remaining_d = [
                        o for o in _ctx_addon_d["services"] if int(o.get("id") or 0)
                    ]
                    if _remaining_d:
                        _reply_d = (
                            _lt(_lang(state), "price_reply", name=_svc_obj2.name, price=_price_disp(_price_d))
                            + " "
                            + (
                                "Kuch aur add karein? Neeche list se chunein, ya *Bas, aage badho* "
                                "dabaiye — phir main appointment book kar doon?"
                                if _lang(state) == "hinglish"
                                else "Would you like to add anything else? Choose from the list below, or tap *Bas, aage badho* — then shall I book the appointment?"
                                if _lang(state) == "en"
                                else "कुछ और जोड़ेंगे? नीचे list से चुनिए, या *Bas, aage badho* दबाइए — फिर मैं अपॉइंटमेंट बुक कर दूँ?"
                            )
                        )
                        _src_d = [f"{_svc_obj2.name} {_price_d}"]
                        _src_d += [f"{o['name']} {o['price_inr']}" for o in _remaining_d]
                        _src_d.append(_reply_d)
                        _marker_d = {
                            "service_id": int(_svc_obj2.id),
                            "service_name": _svc_obj2.name,
                            "price_inr": _price_d,
                        }
                        return _picker_return(
                            _reply_d,
                            reply_kind="service_list",
                            context=_ctx_addon_d,
                            extra=_src_d,
                            marker=_marker_d,
                        )
                # Q13b: discount card dikh chuka ho (dc final isi
                # service par) to din-samay sawal bhi discounted
                # keemat par hoga — full-price sawal customer ko
                # lagega discount gaya. Card lines lead me, sawal
                # me final price.
                _disc3 = _dc_keep_p or {}
                _final3 = _disc3.get("final_price_inr")
                _price_disp_d = _price_disp(_final3) if _final3 is not None else _price_disp(_price_d)
                _card3 = (
                    _discount_card_lines(
                        _svc_obj2.name,
                        int(_disc3.get("price_inr") or _final3),
                        int(_disc3.get("discount_inr") or 0),
                        int(_final3),
                    )
                    if _final3 is not None
                    else ""
                )
                if _eff_time_cand is not None and (_typed is not None or _confirm_resume_p):
                    _tlabel_d = f"{_eff_time_cand['hour12']}:{int(_eff_time_cand['minute']):02d}"
                    _reply_d = _card3 + (
                        f"*{_svc_obj2.name}* (*{_price_disp_d}*) *{_tlabel_d}* par — "
                        "kaun se din ka appointment book karoon?"
                    )
                elif _confirm_resume_p and _tap_service_id is None:
                    _reply_d = _card3 + (
                        f"*{_svc_obj2.name}* (*{_price_disp_d}*) ke liye "
                        "kaun se din aur kitne baje ka appointment book karoon?"
                    )
                else:
                    _reply_d = _card3 + (
                        _lt(_lang(state), "price_reply", name=_svc_obj2.name, price=_price_disp_d)
                        + " "
                        + _lt(_lang(state), "book_ask")
                    )
                _src_d = (
                    _discount_price_sources(
                        _svc_obj2.name,
                        int(_disc3.get("price_inr") or _final3),
                        int(_disc3.get("discount_inr") or 0),
                        int(_final3),
                    )
                    if _final3 is not None
                    else [f"{_svc_obj2.name} {_price_d}"]
                ) + [_reply_d]
                _marker_d = {
                    "service_id": int(_svc_obj2.id),
                    "service_name": _svc_obj2.name,
                    "price_inr": _price_d,
                }
            else:
                _reply_d = "Zaroor! Kaun se din aur kitne baje ka appointment book karoon?"
                _src_d = [_reply_d]
                _marker_d = None
            return _picker_return(
                _reply_d,
                context={"service_id": _svc_id_p, "time_cand": _eff_time_cand},
                extra=_src_d,
                marker=_marker_d,
            )

        # 4) Service nahi chuni: pehle service list (slots kabhi nahi).
        if _svc_id_p is None and not _discount_fresh_turn and not _cancel_words and not _order_turn_p and (_eff_date is not None or _slot_ask or _pctx or _typed is not None):
            _options = await _live_service_options(ctx)
            if _options:
                _human_d = _human_date_label(_eff_date, ctx.now) if _eff_date else None
                _time_line = ""
                if _eff_time_cand is not None:
                    _tlabel = f"{_eff_time_cand['hour12']}:{int(_eff_time_cand['minute']):02d}"
                    if _eff_time_cand.get("ampm"):
                        _tlabel += f" {str(_eff_time_cand['ampm']).upper()}"
                    _time_line = f"Aapne *{_tlabel}* ka time chuna hai — service chunte hi wahi slot check kar dunga. "
                if _earliest_p:
                    # HARD-11: iraada jawab me saaf dikhe aur
                    # context me yaad rahe — service chunte hi
                    # sabse pehla available slot, kisi bhi stylist
                    # ke saath (naam liya gaya staff ho to wahi).
                    _reply_s = (
                        f"{_time_line}Sabse jaldi slot, kisi bhi "
                        "stylist ke saath — pehle service chunein, "
                        "service chunte hi sabse pehla available "
                        "slot dikha dunga. Neeche list se chunein:"
                    )
                elif _human_d:
                    _reply_s = f"{_time_line}*{_human_d}* ke liye kaunsi service chahiye? Neeche list se chunein — ek se zyada chahiye to ek-ek karke add kar sakte hain:"
                else:
                    _reply_s = f"{_time_line}Kaunsi service chahiye? Neeche list se chunein — ek se zyada chahiye to ek-ek karke add kar sakte hain:"
                _context_s = {
                    "kind": "service_picker",
                    "date_iso": _eff_date.isoformat() if _eff_date else None,
                    "human_date": _human_d,
                    "time_cand": _eff_time_cand,
                    "services": _options,
                    "earliest_any": bool(_earliest_p),
                    "any_staff": bool(_earliest_p),
                }
                _extra_s = [f"{o['name']} {o['price_inr']}" for o in _options] + [_reply_s]
                return _picker_return(_reply_s, reply_kind="service_list", context=_context_s, extra=_extra_s)

    # A2: order-scope discount raasta (pending order ke TOTAL par).
    # Limit ke andar wala discount yahin card banta hai (Total /
    # Discount / Actual + Order confirm buttons); amount na mile to
    # amount poochha jata hai, order waisa ka waisa pending rehta
    # hai. Over-limit approval_node se hokar aata hai.
    if role == "booking":
        _odc = state.get("discount_context") or {}
        # Fix18 (g24): discount wapasi ("discount nahi chahiye")
        # par purana discount_context state me rehta hai — ye
        # block use dobara card bana deta tha ("discount laga
        # diya hai" + cancel line ek saath, dc saaf nahi hota
        # tha). Wapasi order-flow summary ka kaam hai: wahi
        # full-price summary + dc saaf karega.
        if (
            _odc.get("scope") == "order"
            and state.get("intent") == "booking"
            and state.get("pending_order")
            and not is_discount_withdrawal(state.get("user_message", ""))
            # Matrixfix4: cancel/reschedule maang order-discount
            # card dobara nahi banayegi — cancel handler chalega.
            and not _explicit_appointment_change(state.get("user_message", ""))
            and not any(
                w in (state.get("user_message", "") or "").lower()
                for w in ("cancel", "reschedule", "shift", "badal", "change", "radd")
            )
        ):
            _po_now = state.get("pending_order") or {}
            _live_now = sum(
                float(it.get("live_price_inr") or it.get("price_inr") or 0)
                for it in list(_po_now.get("items") or [])
            )
            _live_now_str = str(int(_live_now)) if _live_now == int(_live_now) else str(_live_now)
            if _odc.get("ask_amount"):
                _amb_od = _odc.get("ambiguous_inr")
                if _amb_od:
                    # 21 Dec discountfix: number ka matlab saaf nahi —
                    # andaza nahi, customer se poochho final price ya discount.
                    _amb_od = int(_amb_od)
                    _reply_od = (
                        f"Aapke order ka Total *{_price_disp(_live_now_str)}* hai. "
                        f"Aap *₹{_amb_od}* final price chahte hain "
                        f"(₹{int(_live_now) - _amb_od} discount), ya "
                        f"*₹{_amb_od}* discount? Bata dijiye."
                    )
                else:
                    _reply_od = (
                        f"Aapke order ka Total *{_price_disp(_live_now_str)}* hai. "
                        "Aap kitna discount chahte hain? Amount bata dijiye — "
                        "main koshish karta hoon."
                    )
                _src_od = [f"Total {_live_now_str}", _reply_od]
                return {
                    "reply": _reply_od,
                    "tools_ran": tools_ran,
                    "tool_outputs": tool_outputs + _src_od,
                    "price_outputs": price_outputs + _src_od,
                    "kb_sources": kb_sources,
                    "kb_price_amounts": kb_price_amounts,
                    "tool_events": tool_events,
                    "writes_attempted": writes_attempted,
                    "changes_made": changes_made,
                    "no_change_reason": no_change_reason,
                    "pending_action": pending_action,
                    "pending_offer": pending_offer,
                    "pending_order": state.get("pending_order"),
                    "reply_kind": None,
                    # Ask context rehta hai taaki agla akela amount
                    # ("500 kar do") bhi order discount bane.
                    "discount_context": {k: v for k, v in _odc.items() if k != "fresh_turn"},
                    "handoff": handoff,
                    "handoff_reason": handoff_reason,
                    "llm_usage": llm_usage,
                }
            if _odc.get("final_price_inr") is not None:
                _osum_od = await _handle_order_summary(ctx, state, step_no, jtag)
                _d_od = int(_odc.get("discount_inr") or 0)
                _reply_od = (
                    f"Theek hai! *₹{_fmt_inr(str(_d_od))}* discount laga diya hai.\n"
                    + _osum_od["reply"]
                )
                _extra_od = list(_osum_od["extra_outputs"]) + [_reply_od]
                return {
                    "reply": _reply_od,
                    "tools_ran": tools_ran,
                    "tool_outputs": tool_outputs + _extra_od,
                    "price_outputs": price_outputs + _extra_od,
                    "kb_sources": kb_sources,
                    "kb_price_amounts": kb_price_amounts,
                    "tool_events": tool_events,
                    "writes_attempted": writes_attempted,
                    "changes_made": changes_made,
                    "no_change_reason": no_change_reason,
                    "pending_action": None,
                    "pending_offer": None,
                    "pending_order": _osum_od["pending_order"],
                    "reply_kind": "order",
                    "pending_booking_context": None,
                    "pending_booking_service": None,
                    "discount_context": {k: v for k, v in _odc.items() if k != "fresh_turn"},
                    "handoff": handoff,
                    "handoff_reason": handoff_reason,
                    "llm_usage": llm_usage,
                }

    # M6 Step 3: discount raasta (limit ke andar / owner-approved).
    # Deterministic hai — LLM discount amount ya final price tay nahi
    # karta; dono server-side live price se bane hain (supervisor/approval).
    if role == "booking":
        _dc = state.get("discount_context") or {}
        _dc_service = int(_dc.get("service_id") or 0)
        _dc_service_ids = _clean_service_ids(_dc.get("service_ids"))
        _detected_ids = [int(i) for i in (state.get("detected_service_ids") or [])]
        # Matrixfix: multi discount me dc ki service primary hai;
        # bola gaya service draft ke kisi bhi hisse se mile to
        # match hai (primary se milna zaroori nahi).
        _dc_matches = bool(_dc_service) and (
            not _detected_ids
            or _dc_service in _detected_ids
            or bool(set(_dc_service_ids) & set(_detected_ids))
        )
        # Discount offer sirf usi turn par bane jis par discount ki
        # maang aayi (supervisor intent="booking" + fresh context).
        # Pending order ke faisle (Order confirm / Baad me bataunga /
        # cancel) isse pehle jeet-te hain: warna "Order confirm" par
        # discount block dobara summary bana deta tha aur Order kabhi
        # banta hi nahi tha (golden run 1, F3 — kirana discount order).
        # Fix18 (g24): wapasi wala turn discount offer dobara
        # nahi banayega — neeche withdrawal branch full-price
        # raasta deta hai aur discount_context saaf karta hai.
        _withdraw_turn_dc = is_discount_withdrawal(state.get("user_message", ""))
        # Matrixfix2: discount-ask state asal maang ko nahi khayega
        # — cancel/reschedule par cancel handler, din-samay jawab
        # par full-price picker raasta chalega (pehle har turn par
        # amount sawal dobara aa jata tha).
        _dc_msg_low = " ".join((state.get("user_message", "") or "").lower().split())
        _dc_cancel_turn = _explicit_appointment_change(
            state.get("user_message", "")
        ) or any(
            w in _dc_msg_low
            for w in ("cancel", "reschedule", "shift", "badal", "change", "radd")
        )
        _dc_parsed_t = parse_hinglish_datetime(state.get("user_message", ""), ctx.now)
        _dc_temporal_turn = bool(
            _dc.get("ask_amount")
            and not _dc.get("fresh_turn")
            and (
                _dc_parsed_t.target_date is not None
                or _dc_parsed_t.target_time is not None
                or _parse_typed_time(state.get("user_message", "")) is not None
            )
        )
        _discount_turn = (
            _dc_matches
            and state.get("intent") == "booking"
            and not state.get("pending_order")
            and not _withdraw_turn_dc
            and not _dc_cancel_turn
            and not _dc_temporal_turn
        )
        if (
            _withdraw_turn_dc
            and _dc_matches
            and (
                _dc.get("final_price_inr") is not None
                or _dc.get("ask_amount")
            )
            and state.get("intent") == "booking"
            and not state.get("pending_order")
        ):
            _svc_w = await ctx.db.get(Service, _dc_service)
            if _svc_w is not None:
                _live_w = _svc_price_str(_svc_w)
                _po_w = pending_offer or {}
                if _po_w.get("date"):
                    _check_w = await execute_tool(
                        ctx,
                        role="booking",
                        step_no=step_no,
                        tool_name="check_slots",
                        raw_args={"service_id": _dc_service, "target_date": str(_po_w["date"])[:10]},
                        confirmed=False,
                    )
                    step_no += 1
                    tools_ran.append("check_slots")
                    tool_outputs.append(json.dumps(_check_w, ensure_ascii=False))
                    if _check_w.get("human_summary"):
                        tool_outputs.append(str(_check_w["human_summary"]))
                    tool_events.append({"tool": "check_slots", "status": "done" if _check_w.get("ok") else "error", "summary": "discount withdrawal full price"})
                    _slots_w = list(_check_w.get("slots") or []) if _check_w.get("ok") else []
                    if _slots_w:
                        _prop_w = str(_po_w.get("proposed_starts_at") or "")
                        _chosen_w = _prop_w if _prop_w in _slots_w else _slots_w[0]
                        _built_w = await _build_open_day_offer(
                            ctx,
                            {**_check_w, "service_id": _dc_service},
                            _chosen_w,
                            step_no,
                            lead_text="Discount ki request cancel kar di hai. Poore price par ",
                            lang=_lang(state),
                        )
                        if _built_w is not None:
                            _po_new_w = dict(_built_w["pending_offer"])
                            if _po_w.get("confirm_ready"):
                                _po_new_w["confirm_ready"] = True
                            return {
                                "reply": _built_w["reply"],
                                "tools_ran": tools_ran,
                                "tool_outputs": tool_outputs + _built_w["extra_outputs"],
                                "price_outputs": price_outputs + _built_w["extra_outputs"],
                                "kb_sources": kb_sources,
                                "kb_price_amounts": kb_price_amounts,
                                "tool_events": tool_events,
                                "writes_attempted": writes_attempted,
                                "changes_made": changes_made,
                                "no_change_reason": no_change_reason,
                                "pending_action": _built_w["pending_action"],
                                "pending_offer": _po_new_w,
                                "pending_order": None,
                                "reply_kind": "confirm" if _po_new_w.get("confirm_ready") else "slot_list",
                                "pending_booking_context": None,
                                "pending_booking_service": None,
                                "discount_context": None,
                                "handoff": handoff,
                                "handoff_reason": handoff_reason,
                                "llm_usage": llm_usage,
                            }
                _reply_w = (
                    f"Discount ki request cancel kar di hai. *{_svc_w.name}* ka "
                    f"price *{_price_disp(_live_w)}* hai — kaun se din aur kitne baje "
                    "ka appointment book karoon?"
                )
                _src_w = [f"{_svc_w.name} {_live_w}", _reply_w]
                return {
                    "reply": _reply_w,
                    "tools_ran": tools_ran,
                    "tool_outputs": tool_outputs + _src_w,
                    "price_outputs": price_outputs + _src_w,
                    "kb_sources": kb_sources,
                    "kb_price_amounts": kb_price_amounts,
                    "tool_events": tool_events,
                    "writes_attempted": writes_attempted,
                    "changes_made": changes_made,
                    "no_change_reason": no_change_reason,
                    "pending_action": None,
                    "pending_offer": None,
                    "pending_order": None,
                    "reply_kind": None,
                    "pending_booking_context": None,
                    "pending_booking_service": {
                        "service_id": int(_svc_w.id),
                        "service_name": _svc_w.name,
                        "price_inr": _live_w,
                    },
                    "discount_context": None,
                    "handoff": handoff,
                    "handoff_reason": handoff_reason,
                    "llm_usage": llm_usage,
                }
        if _discount_turn and _dc.get("ask_amount"):
            _svc_ask = await ctx.db.get(Service, _dc_service)
            if _svc_ask is not None:
                # Matrixfix: multi ask me kul total + saare naam.
                _live = int(_svc_ask.offer_price_inr if _svc_ask.offer_price_inr is not None else _svc_ask.price_inr)
                _ask_name = _svc_ask.name
                if len(_dc_service_ids) > 1:
                    _live = int(_dc.get("price_inr") or _live)
                    _ask_name = str(_dc.get("service_name") or _ask_name)
                _amb_ask = _dc.get("ambiguous_inr")
                if _amb_ask:
                    # 21 Dec discountfix: clarify — final price ya discount?
                    _amb_ask = int(_amb_ask)
                    _reply = (
                        _lt(_lang(state), "price_reply", name=_ask_name, price=_price_disp(_live))
                        + " "
                        + f"Aap *₹{_amb_ask}* final price chahte hain "
                        f"(₹{_live - _amb_ask} discount), ya "
                        f"*₹{_amb_ask}* discount? Bata dijiye."
                    )
                else:
                    _reply = (
                        _lt(_lang(state), "price_reply", name=_ask_name, price=_price_disp(_live))
                        + " "
                        + (
                            "Aap kitna discount chahte hain? Amount bata dijiye — main koshish karta hoon."
                            if _lang(state) == "hinglish"
                            else "How much discount would you like? Please tell me the amount — I will try."
                            if _lang(state) == "en"
                            else "आप कितनी छूट चाहते हैं? Amount बताइए — मैं कोशिश करता हूँ।"
                        )
                    )
                _src = [f"{_ask_name} {_live}", _reply]
                return {
                    "reply": _reply,
                    "tools_ran": tools_ran,
                    "tool_outputs": tool_outputs + _src,
                    "price_outputs": price_outputs + _src,
                    "kb_sources": kb_sources,
                    "kb_price_amounts": kb_price_amounts,
                    "tool_events": tool_events,
                    "writes_attempted": writes_attempted,
                    "changes_made": changes_made,
                    "no_change_reason": no_change_reason,
                    "pending_action": pending_action,
                    "pending_offer": pending_offer,
                    # Ask context rehta hai taaki jawab ("final price",
                    # "500 kar do") supervisor resolver se bane.
                    "discount_context": {k: v for k, v in _dc.items() if k != "fresh_turn"},
                    "handoff": handoff,
                    "handoff_reason": handoff_reason,
                    "llm_usage": llm_usage,
                }
        if _discount_turn and _dc.get("final_price_inr") is not None:
            _discount = int(_dc.get("discount_inr") or 0)
            _final = int(_dc["final_price_inr"])
            if _dc.get("source") == "approved":
                _lead = f"Admin ke approve kiye hue *₹{_discount}* discount ke saath "
            else:
                _lead = f"Theek hai! *₹{_discount}* discount ke saath "
            # Q13b: fresh turn me customer ne pakka din+samay bhi
            # bola ho ("kal 5 baje 2100 me kar do") to card ke
            # saath wahi slot confirm bane — _build_discount_offer
            # requested_iso ko match karke confirm_ready karta hai.
            _req_iso_dc: str | None = None
            _parsed_dc = parse_hinglish_datetime(state.get("user_message", ""), ctx.now)
            if _parsed_dc.target_date is not None and _parsed_dc.target_time is not None:
                _req_iso_dc = datetime.combine(
                    _parsed_dc.target_date, _parsed_dc.target_time, tzinfo=IST
                ).isoformat()
            _built = await _build_discount_offer(
                ctx,
                state,
                service_id=_dc_service,
                discount_inr=_discount,
                final_price_inr=_final,
                lead_text=_lead,
                step_no=step_no,
                requested_iso=_req_iso_dc,
                service_ids=_dc_service_ids or None,
            )
            return {
                "reply": _built["reply"],
                "tools_ran": tools_ran + _built["tools_ran"],
                "tool_outputs": tool_outputs + _built["tool_outputs"],
                "price_outputs": price_outputs + _built["price_outputs"],
                "kb_sources": kb_sources,
                "kb_price_amounts": kb_price_amounts,
                "tool_events": tool_events + _built["tool_events"],
                "writes_attempted": writes_attempted + _built["writes_attempted"],
                "changes_made": changes_made + _built["changes_made"],
                "no_change_reason": no_change_reason,
                "pending_action": _built["pending_action"],
                "pending_offer": _built["pending_offer"],
                "pending_order": _built.get("pending_order"),
                "reply_kind": (
                    "order"
                    if _built.get("pending_order")
                    else (
                        "confirm"
                        if (_built["pending_offer"] or {}).get("confirm_ready")
                        else (
                            "slot_list"
                            if _built["pending_offer"]
                            else ("confirm" if _built["pending_action"] else None)
                        )
                    )
                ),
                "pending_booking_service": None,
                "pending_booking_context": _built.get("pending_booking_context"),
                # Q13b: card dikh gaya — fresh_turn saaf, warna agla
                # turn bhi fresh samjha jayega aur card loop hoga.
                "discount_context": {k: v for k, v in _dc.items() if k != "fresh_turn"},
                "handoff": handoff,
                "handoff_reason": handoff_reason,
                "llm_usage": llm_usage,
            }

    # M6 Step 1 Fix 2: Order/Lead flow (preview ka "Order + Lead").
    # Multi-service / add-on intent par deterministic order summary;
    # Order confirm par hi Order+Lead banta hai; Baad me bataunga par
    # order pending rehta hai. LLM is raaste me nahi aata.
    if role == "booking":
        _intent = state.get("intent")
        _detected = [int(i) for i in (state.get("detected_service_ids") or [])]
        _addon = state.get("unknown_addon")
        # Kirana (non-booking type): ek item ka order bhi order-summary
        # raaste se jata hai — slot/appointment wala raasta kirana par
        # hai hi nahi. Price jawab ke baad "Haan" aaye to item marker
        # (pending_booking_service) se aata hai.
        _is_booking_type = ctx.business_type in BOOKING_BUSINESS_TYPES
        _marker_id = int((state.get("pending_booking_service") or {}).get("service_id") or 0)
        _order_detected = _detected or ([_marker_id] if _marker_id else [])
        _withdraw_turn = bool(
            state.get("pending_order")
            and is_discount_withdrawal(state.get("user_message", ""))
        )
        _order_turn = (
            _intent in ("order_confirm", "order_later", "order_cancel")
            or (len(_detected) >= 2 and not _is_booking_multi_text(state, ctx.business_type))
            or bool(_detected and _addon)
            or bool(state.get("pending_order") and _detected)
            or _withdraw_turn
            or (not _is_booking_type and bool(_order_detected))
        )
        if _order_turn:
            # A2: typed "Order confirm" dobara aaye aur pending order
            # na ho (pehla confirm Order bana chuka hai) — DB sach se
            # duplicate jawab, dusra Order kabhi nahi. Worker guard
            # bypass ho tab bhi ye raasta sach deta hai.
            if _intent == "order_confirm" and not state.get("pending_order"):
                _dup_order = (
                    await ctx.db.execute(
                        select(Order)
                        .where(
                            Order.business_id == ctx.business_id,
                            Order.customer_id == ctx.customer_id,
                            Order.status == "confirmed",
                            Order.idempotency_key.like(f"order-{ctx.conversation_id}-%"),
                        )
                        .order_by(Order.id.desc())
                        .limit(1)
                    )
                ).scalars().first()
                if _dup_order is not None:
                    _dup_reply = (
                        "Aapka order pehle hi confirm ho gaya hai. "
                        f"*Order ID: {int(_dup_order.id)}* · "
                        f"*Total {_price_disp(str(int(float(_dup_order.total_inr))))}*. "
                        + _lt(_lang(state), "handoff_line")
                    )
                    _dup_kind = None
                    if pending_offer:
                        # Salon slot step abhi baki hai — duplicate
                        # jawab ke saath wahi slot list dobara jati hai.
                        _dup_reply += " Ab time pakka kar lete hain — neeche se slot chunein:"
                        _dup_kind = "slot_list"
                    _dup_src = [f"Order {int(_dup_order.id)}", f"Total {int(float(_dup_order.total_inr))}", _dup_reply]
                    return {
                        "reply": _dup_reply,
                        "tools_ran": tools_ran,
                        "tool_outputs": tool_outputs + _dup_src,
                        "price_outputs": price_outputs + _dup_src,
                        "kb_sources": kb_sources,
                        "kb_price_amounts": kb_price_amounts,
                        "tool_events": tool_events,
                        "writes_attempted": writes_attempted,
                        "changes_made": changes_made,
                        "no_change_reason": no_change_reason,
                        "pending_action": pending_action,
                        "pending_offer": pending_offer,
                        "pending_order": None,
                        "reply_kind": _dup_kind,
                        "pending_booking_service": None,
                        "discount_context": None,
                        "handoff": handoff,
                        "handoff_reason": handoff_reason,
                        "llm_usage": llm_usage,
                    }
                return {
                    "reply": "Abhi koi pending order nahi hai. Order karna ho to service ke naam bata dijiye, main order bana deta hoon.",
                    "tools_ran": tools_ran,
                    "tool_outputs": tool_outputs,
                    "price_outputs": price_outputs,
                    "kb_sources": kb_sources,
                    "kb_price_amounts": kb_price_amounts,
                    "tool_events": tool_events,
                    "writes_attempted": writes_attempted,
                    "changes_made": changes_made,
                    "no_change_reason": no_change_reason,
                    "pending_action": pending_action,
                    "pending_offer": pending_offer,
                    "pending_order": None,
                    "reply_kind": None,
                    "handoff": handoff,
                    "handoff_reason": handoff_reason,
                    "llm_usage": llm_usage,
                }
            if _intent == "order_later" and state.get("pending_order"):
                return {
                    "reply": (
                        "Koi baat nahi! Order yahin rakha hai — jab man "
                        "kare, *Order confirm* bol dijiye."
                    ),
                    "tools_ran": tools_ran,
                    "tool_outputs": tool_outputs,
                    "price_outputs": price_outputs,
                    "kb_sources": kb_sources,
                    "kb_price_amounts": kb_price_amounts,
                    "tool_events": tool_events,
                    "writes_attempted": writes_attempted,
                    "changes_made": changes_made,
                    "no_change_reason": no_change_reason,
                    "pending_action": pending_action,
                    "pending_offer": pending_offer,
                    "pending_order": state.get("pending_order"),
                    # Order-later jawab "Order confirm bol dijiye" kehta
                    # hai — buttons is jawab se match karte hain.
                    "reply_kind": "order",
                    "pending_booking_context": None,
                    "pending_booking_service": None,
                    "handoff": handoff,
                    "handoff_reason": handoff_reason,
                    "llm_usage": llm_usage,
                }
            if _intent == "order_cancel" and state.get("pending_order"):
                return {
                    "reply": "Theek hai, order cancel kar diya hai. Aur koi madad chahiye?",
                    "tools_ran": tools_ran,
                    "tool_outputs": tool_outputs,
                    "price_outputs": price_outputs,
                    "kb_sources": kb_sources,
                    "kb_price_amounts": kb_price_amounts,
                    "tool_events": tool_events,
                    "writes_attempted": writes_attempted,
                    "changes_made": changes_made,
                    "no_change_reason": no_change_reason,
                    "pending_action": pending_action,
                    "pending_offer": pending_offer,
                    "pending_order": None,
                    "reply_kind": None,
                    "pending_booking_service": None,
                    # Matrixfix4: order band to uska discount bhi
                    # band — dc final residue nahi rahega.
                    "discount_context": None,
                    "handoff": handoff,
                    "handoff_reason": handoff_reason,
                    "llm_usage": llm_usage,
                }
            if _intent == "order_confirm" and state.get("pending_order"):
                oc = await _handle_order_confirm(ctx, state, step_no, jtag)
                if oc.get("tool_json"):
                    tool_outputs.append(oc["tool_json"])
                tool_outputs.extend(oc["extra_outputs"])
                price_outputs.extend(oc["extra_outputs"])
                if oc.get("tool_ran"):
                    tools_ran.append(oc["tool_ran"])
                    tool_events.append(
                        {"tool": oc["tool_ran"], "status": "done", "summary": "order confirm slot step"}
                    )
                return {
                    "reply": oc["reply"],
                    "tools_ran": tools_ran,
                    "tool_outputs": tool_outputs,
                    "price_outputs": price_outputs,
                    "kb_sources": kb_sources,
                    "kb_price_amounts": kb_price_amounts,
                    "tool_events": tool_events,
                    "writes_attempted": writes_attempted + int(oc.get("writes") or 0),
                    "changes_made": changes_made + int(oc.get("changes") or 0),
                    "no_change_reason": no_change_reason,
                    "pending_action": oc["pending_action"],
                    "pending_offer": oc["pending_offer"],
                    "pending_order": oc["pending_order"],
                    "reply_kind": oc.get("reply_kind"),
                    "pending_booking_service": None,
                    # Order ban gaya: discount context khatm, purana
                    # discount agle order par apne aap nahi lagega.
                    "discount_context": None,
                    "handoff": handoff,
                    "handoff_reason": handoff_reason,
                    "llm_usage": llm_usage,
                }
            if len(_detected) >= 2 or (_detected and _addon) or (
                state.get("pending_order") and (_detected or _withdraw_turn)
            ) or (not _is_booking_type and _order_detected):
                osum = await _handle_order_summary(
                    ctx,
                    {**state, "detected_service_ids": _order_detected},
                    step_no,
                    jtag,
                )
                tool_outputs.extend(osum["extra_outputs"])
                price_outputs.extend(osum["extra_outputs"])
                if osum["handoff"]:
                    tools_ran.append("request_handoff")
                    tool_events.append(
                        {
                            "tool": "request_handoff",
                            "status": "done",
                            "summary": "unknown_price (order addon)",
                        }
                    )
                return {
                    "reply": osum["reply"],
                    "tools_ran": tools_ran,
                    "tool_outputs": tool_outputs,
                    "price_outputs": price_outputs,
                    "kb_sources": kb_sources,
                    "kb_price_amounts": kb_price_amounts,
                    "tool_events": tool_events,
                    "writes_attempted": writes_attempted + (1 if osum["handoff_created"] else 0),
                    "changes_made": changes_made + (1 if osum["handoff_created"] else 0),
                    "no_change_reason": no_change_reason,
                    "pending_action": None,
                    "pending_offer": None,
                    "pending_order": osum["pending_order"],
                    "discount_context": osum.get("discount_context", state.get("discount_context")),
                    # Order summary hi woh jawab hai jis par order
                    # buttons lagte hain.
                    "reply_kind": "order",
                    "pending_booking_context": None,
                    "pending_booking_service": None,
                    "handoff": bool(osum["handoff"]) or handoff,
                    "handoff_reason": osum["handoff_reason"] or handoff_reason,
                    "llm_usage": llm_usage,
                }

    # Booking bina date/time: LLM kabhi English me date poochh deta hai.
    # Deterministic Hinglish clarify — ek sawaal, koi write nahi.
    if (
        role == "booking"
        and ctx.business_type not in BOOKING_BUSINESS_TYPES
        # Matrixfix2: cancel/reschedule maang item sawal par nahi
        # jayegi — neeche cancel handler sach wala jawab dega.
        and not any(
            w in (state.get("user_message", "") or "").lower()
            for w in ("cancel", "reschedule", "shift", "badal", "change", "radd")
        )
    ):
        # Kirana par din-samay/appointment sawal jhooth hoga: item
        # pata ho to order summary upar ban chuka hai; yahan matlab
        # item hi nahi pata — wahi poochho.
        return {
            "reply": "Zaroor! Kaunsa item chahiye? Item ka naam bata dijiye, main order bana deta hoon.",
            "tools_ran": tools_ran,
            "tool_outputs": tool_outputs,
            "price_outputs": price_outputs,
            "kb_sources": kb_sources,
            "kb_price_amounts": kb_price_amounts,
            "tool_events": tool_events,
            "writes_attempted": writes_attempted,
            "changes_made": changes_made,
            "no_change_reason": no_change_reason,
            "pending_action": pending_action,
            "pending_offer": pending_offer,
            "reply_kind": None,
            "handoff": handoff,
            "handoff_reason": handoff_reason,
            "llm_usage": llm_usage,
        }
    if role == "booking":
        parsed_guard = parse_hinglish_datetime(state.get("user_message", ""), ctx.now)
        guard_text = (state.get("user_message") or "").lower()
        is_cancel_reschedule = any(
            w in guard_text for w in ("cancel", "reschedule", "shift", "badal", "change")
        )
        if (
            parsed_guard.target_date is None
            and parsed_guard.target_time is None
            and not pending_action
            and not pending_offer
            and not is_cancel_reschedule
        ):
            svc_name_c: str | None = None
            staff_name_c: str | None = None
            svc_id_c = await _resolve_prefetch_service_id(ctx, state)
            if svc_id_c is not None:
                svc_c = await ctx.db.get(Service, svc_id_c)
                svc_name_c = svc_c.name if svc_c else None
            named_c = await _named_staff_id(ctx, state.get("user_message", ""))
            if named_c is not None:
                staff_c = await ctx.db.get(Staff, named_c)
                staff_name_c = staff_c.name if staff_c else None
            svc_price_c: str | None = None
            if svc_id_c is not None:
                svc_c2 = await ctx.db.get(Service, svc_id_c)
                if svc_c2 is not None:
                    svc_price_c = _svc_price_str(svc_c2)
            svc_label_c = (
                f"*{svc_name_c}* (*{_price_disp(svc_price_c)}*)"
                if svc_name_c and svc_price_c
                else (f"*{svc_name_c}*" if svc_name_c else None)
            )
            if staff_name_c and svc_label_c:
                clarify_reply = (
                    f"Zaroor! {staff_name_c} ke saath {svc_label_c} ke liye "
                    "kaun se din aur kitne baje ka appointment book karoon?"
                )
            elif svc_label_c:
                clarify_reply = (
                    f"Zaroor! {svc_label_c} ke liye kaun se din aur "
                    "kitne baje ka appointment book karoon?"
                )
            else:
                clarify_reply = "Zaroor! Kaun se din aur kitne baje ka appointment book karoon?"
            clarify_extra = (
                [f"{svc_name_c} {svc_price_c}", clarify_reply]
                if svc_name_c and svc_price_c
                else [clarify_reply]
            )
            return {
                "reply": clarify_reply,
                "tools_ran": tools_ran,
                "tool_outputs": tool_outputs + clarify_extra,
                "price_outputs": price_outputs + clarify_extra,
                "kb_sources": kb_sources,
                "kb_price_amounts": kb_price_amounts,
                "tool_events": tool_events,
                "writes_attempted": writes_attempted,
                "changes_made": changes_made,
                "no_change_reason": no_change_reason,
                "pending_action": pending_action,
                "pending_offer": pending_offer,
                # Date-clarify par context rakho: agla date wala turn
                # service list / slot offer par jayega, greeting par nahi.
                "pending_booking_context": {"service_id": svc_id_c},
                "handoff": handoff,
                "handoff_reason": handoff_reason,
                "llm_usage": llm_usage,
            }

    # Cancel/reschedule deterministic prefetch: LLM appointment_id nahi jaanta
    # aur list_appointments jaisa tool hallucinate kar deta hai. Server khud
    # customer ki confirmed bookings dhoondhta hai.
    # G6 (2026-12-20): 2+ bookings hon to tappable list se disambiguation
    # (pehli booking andhe me kabhi cancel nahi hoti); reschedule apne
    # hi samay par = safal (false clash nahi); bhare slot par purani
    # booking waisi hi rehti hai; "kal wala cancel, parso book" ek hi
    # confirm card me dono badlaav dikhata hai.
    # Q47b: confirm card pending ho to upar wala bypass explicit
    # cancel/reschedule par stale card phenk kar pending_action
    # saaf kar deta hai, isliye ye gate ab use rokta nahi.
    if role == "booking" and not pending_action:
        cr_text = (state.get("user_message") or "").lower()
        # Audit-2: mana wala hissa kabhi nahi chalega ("cancel
        # nahi, reschedule kar do" me sirf reschedule), aur
        # implicit roop ("meri booking 1 baje kar do") maujooda
        # booking par wahi reschedule raasta lega.
        _cr_neg = negated_actions(cr_text)
        is_cancel_req = any(
            w in cr_text for w in ("cancel", "radd")
        ) and "cancel" not in _cr_neg
        is_reschedule_req = (
            any(
                w in cr_text
                for w in ("reschedule", "shift", "badal", "change kar", "aage kar", "peeche kar", "time badal")
            )
            or _implicit_resched_existing
        ) and "reschedule" not in _cr_neg
        if is_cancel_req or is_reschedule_req:
            parsed_cr = parse_hinglish_datetime(state.get("user_message", ""), ctx.now)
            appt_rows = (
                await ctx.db.execute(
                    select(Appointment)
                    .where(
                        Appointment.business_id == ctx.business_id,
                        Appointment.customer_id == ctx.customer_id,
                        Appointment.status == "confirmed",
                        Appointment.starts_at >= ctx.now,
                    )
                    .order_by(Appointment.starts_at)
                )
            ).scalars().all()
            # Q47: customer ne Appointment ID bola hai to wahi
            # booking target hai — date/service disambiguation
            # chhod do. ID apni confirmed upcoming rows me na
            # mile to sach wala jawab ID ke naam ke saath, koi
            # DB write nahi (dusre customer ki ID bhi yahi
            # rukegi kyunki rows customer-scoped hain).
            _explicit_id: int | None = None
            _m_id = re.search(r"appointment\s*id\s*:?\s*(\d+)", cr_text)
            if _m_id is None:
                _m_id = re.search(r"\bid\s*:?\s*(\d+)\b", cr_text)
            if _m_id is not None:
                _explicit_id = int(_m_id.group(1))
            _explicit_target = None
            if _explicit_id is not None:
                _explicit_target = next(
                    (row for row in appt_rows if int(row.id) == _explicit_id), None
                )
                if _explicit_target is None:
                    _nf_reply = (
                        f"Appointment ID {_explicit_id} par aapki koi upcoming "
                        "confirmed booking nahi mili. Kya main nayi appointment "
                        "book kar doon?"
                    )
                    return {
                        "reply": _nf_reply,
                        "tools_ran": tools_ran,
                        "tool_outputs": tool_outputs + [_nf_reply],
                        "price_outputs": price_outputs,
                        "kb_sources": kb_sources,
                        "kb_price_amounts": kb_price_amounts,
                        "tool_events": tool_events,
                        "writes_attempted": writes_attempted,
                        "changes_made": changes_made,
                        "no_change_reason": no_change_reason,
                        "pending_action": pending_action,
                        "pending_offer": pending_offer,
                        "discount_context": None,
                        "pending_booking_context": None,
                        "handoff": handoff,
                        "handoff_reason": handoff_reason,
                        "llm_usage": llm_usage,
                    }
            if not appt_rows:
                return {
                    "reply": (
                        "Aapki koi upcoming booking nahi mili. Kya main nayi appointment book kar doon?"
                        if ctx.business_type in BOOKING_BUSINESS_TYPES
                        else "Aapki koi upcoming booking nahi mili. Kaunsa item order karna hai?"
                    ),
                    "tools_ran": tools_ran,
                    "tool_outputs": tool_outputs,
                    "price_outputs": price_outputs,
                    "kb_sources": kb_sources,
                    "kb_price_amounts": kb_price_amounts,
                    "tool_events": tool_events,
                    "writes_attempted": writes_attempted,
                    "changes_made": changes_made,
                    "no_change_reason": no_change_reason,
                    "pending_action": pending_action,
                    "pending_offer": pending_offer,
                    "discount_context": None,
                    "pending_booking_context": None,
                    "handoff": handoff,
                    "handoff_reason": handoff_reason,
                    "llm_usage": llm_usage,
                }

            async def _appt_option(row) -> dict[str, Any]:
                svc_o = await ctx.db.get(Service, row.service_id)
                return {
                    "appointment_id": int(row.id),
                    "service_id": int(row.service_id),
                    "service_name": svc_o.name if svc_o else "Service",
                    "starts_at": row.starts_at.astimezone(IST).isoformat(),
                    "human": format_human_datetime(row.starts_at, ctx.now),
                }

            # Combined: "kal wala cancel, parso 5 baje naya book kar do"
            _combined_book = (
                is_cancel_req
                and "book" in cr_text
                and parsed_cr.target_date is not None
                and parsed_cr.target_time is not None
            )
            target_appt = _explicit_target
            if _combined_book and target_appt is None:
                _today_cr = ctx.now.astimezone(IST).date()
                _cancel_date = None
                if "kal wala" in cr_text or "kal wali" in cr_text:
                    _cancel_date = _today_cr + timedelta(days=1)
                elif "aaj wala" in cr_text or "aaj wali" in cr_text:
                    _cancel_date = _today_cr
                for row in appt_rows:
                    if _cancel_date is not None and row.starts_at.astimezone(IST).date() == _cancel_date:
                        target_appt = row
                        break
                if target_appt is None and len(appt_rows) == 1:
                    target_appt = appt_rows[0]
            if target_appt is None and not _combined_book:
                # Date se ek hi booking mile to wahi; warna list.
                _date_matches = []
                if parsed_cr.target_date is not None and not is_reschedule_req:
                    _date_matches = [
                        row for row in appt_rows
                        if row.starts_at.astimezone(IST).date() == parsed_cr.target_date
                    ]
                _svc_matches = []
                _detected_cr = [int(i) for i in (state.get("detected_service_ids") or [])]
                if _detected_cr:
                    _svc_matches = [row for row in appt_rows if int(row.service_id) in _detected_cr]
                if len(_date_matches) == 1:
                    target_appt = _date_matches[0]
                elif len(_svc_matches) == 1 and len(appt_rows) > 1:
                    target_appt = _svc_matches[0]
                elif len(appt_rows) == 1:
                    target_appt = appt_rows[0]
            if target_appt is None:
                # G6 disambiguation: tappable list, koi write nahi.
                _options_cr = [await _appt_option(row) for row in appt_rows[:10]]
                _action_cr = "cancel" if is_cancel_req else "reschedule"
                _lines_cr = "\n".join(
                    f"{i + 1}. *{o['service_name']}* — *{o['human']}* (Appointment ID: {o['appointment_id']})"
                    for i, o in enumerate(_options_cr)
                )
                _reply_cr = (
                    f"Aapki {len(_options_cr)} bookings hain:\n{_lines_cr}\n"
                    f"Kaunsi booking {_action_cr} karoon? Number likh dijiye ya list se chunein:"
                )
                _ctx_cr: dict[str, Any] = {
                    "kind": "booking_choice",
                    "action": _action_cr,
                    "options": _options_cr,
                }
                if is_reschedule_req and parsed_cr.target_time is not None:
                    if parsed_cr.target_date is not None:
                        _ctx_cr["new_starts_at"] = datetime.combine(
                            parsed_cr.target_date,
                            parsed_cr.target_time,
                            tzinfo=IST,
                        ).isoformat()
                    else:
                        # Date bola hi nahi — sirf samay rakho.
                        # Chuni booking ki date choice handler
                        # lagayega, aaj ki date yahan bake nahi hogi.
                        _ctx_cr["new_time"] = (
                            parsed_cr.target_time.isoformat()
                        )
                _src_cr = [f"Appointment ID {o['appointment_id']} {o['human']}" for o in _options_cr]
                return {
                    "reply": _reply_cr,
                    "tools_ran": tools_ran,
                    "tool_outputs": tool_outputs + _src_cr + [_reply_cr],
                    "price_outputs": price_outputs + _src_cr + [_reply_cr],
                    "kb_sources": kb_sources,
                    "kb_price_amounts": kb_price_amounts,
                    "tool_events": tool_events,
                    "writes_attempted": writes_attempted,
                    "changes_made": changes_made,
                    "no_change_reason": no_change_reason,
                    "pending_action": None,
                    "pending_offer": None,
                    "discount_context": None,
                    "pending_booking_context": _ctx_cr,
                    "reply_kind": "booking_list",
                    "pending_booking_service": None,
                    "handoff": handoff,
                    "handoff_reason": handoff_reason,
                    "llm_usage": llm_usage,
                }
            svc_cr = await ctx.db.get(Service, target_appt.service_id)
            svc_name_cr = svc_cr.name if svc_cr else "Service"
            appt_when = format_human_datetime(target_appt.starts_at, ctx.now)
            if _combined_book:
                _new_dt_cb = datetime.combine(parsed_cr.target_date, parsed_cr.target_time, tzinfo=IST)
                _new_svc_cb = int(target_appt.service_id)
                _det_cb = [int(i) for i in (state.get("detected_service_ids") or [])]
                if _det_cb:
                    _new_svc_cb = _det_cb[0]
                _new_svc_obj = await ctx.db.get(Service, _new_svc_cb)
                _new_svc_name = _new_svc_obj.name if _new_svc_obj else svc_name_cr
                _new_price = _svc_price_str(_new_svc_obj) if _new_svc_obj else ""
                _human_cb = format_human_datetime(_new_dt_cb, ctx.now)
                human_summary = (
                    f"*Appointment ID {target_appt.id}* (*{svc_name_cr}*, *{appt_when}*) ki booking cancel, "
                    f"aur *{_new_svc_name}* (*{_price_disp(_new_price)}*) *{_human_cb}* par nayi booking"
                )
                new_pending = {
                    "tool_name": "cancel_appointment",
                    "arguments": {"appointment_id": int(target_appt.id)},
                    "human_summary": human_summary,
                    "then_book": {"service_id": _new_svc_cb, "starts_at": _new_dt_cb.isoformat()},
                }
                confirm_reply = (
                    _lt(_lang(state), "confirm_ask", summary=human_summary)
                )
                _src_cb = [f"{_new_svc_name} {_new_price}", human_summary, confirm_reply]
                return {
                    "reply": confirm_reply,
                    "tools_ran": tools_ran,
                    "tool_outputs": tool_outputs + _src_cb,
                    "price_outputs": price_outputs + _src_cb,
                    "kb_sources": kb_sources,
                    "kb_price_amounts": kb_price_amounts,
                    "tool_events": tool_events,
                    "writes_attempted": writes_attempted,
                    "changes_made": changes_made,
                    "no_change_reason": no_change_reason,
                    "pending_action": new_pending,
                    "pending_offer": None,
                    "discount_context": None,
                    "pending_booking_context": None,
                    "reply_kind": "confirm",
                    "pending_booking_service": None,
                    "handoff": handoff,
                    "handoff_reason": handoff_reason,
                    "llm_usage": llm_usage,
                }
            if is_reschedule_req and not is_cancel_req:
                if parsed_cr.target_time is None:
                    return {
                        "reply": f"Aapki booking *{appt_when}* hai. Kaun se din aur kitne baje par reschedule karoon?",
                        "tools_ran": tools_ran,
                        "tool_outputs": tool_outputs + [f"Appointment ID {target_appt.id} {appt_when}"],
                        "price_outputs": price_outputs,
                        "kb_sources": kb_sources,
                        "kb_price_amounts": kb_price_amounts,
                        "tool_events": tool_events,
                        "writes_attempted": writes_attempted,
                        "changes_made": changes_made,
                        "no_change_reason": no_change_reason,
                        "pending_action": pending_action,
                        "pending_offer": pending_offer,
                        "discount_context": None,
                        "pending_booking_context": {"kind": "reschedule_target", "appointment_id": int(target_appt.id)},
                        "handoff": handoff,
                        "handoff_reason": handoff_reason,
                        "llm_usage": llm_usage,
                    }
                # DB se starts_at UTC me aata hai; naya time IST me banao,
                # warna 4 baje = 16:00 UTC = raat 9:30 IST ban jata hai.
                new_date = parsed_cr.target_date or target_appt.starts_at.astimezone(IST).date()
                new_dt = datetime.combine(new_date, parsed_cr.target_time, tzinfo=IST)
                # G6: apne hi samay par reschedule = safal, false clash nahi.
                if new_dt == target_appt.starts_at.astimezone(IST):
                    # g18 (2026-12-21): noop jawab enriched —
                    # business/staff naam + hint (UX fix 4 contract).
                    _noop_cr = (
                        f"Bilkul, aapki booking *{appt_when}* par waisi hi pakki hai — koi badlaav nahi kiya. *Appointment ID: {target_appt.id}*."
                    )
                    _src_cr = [f"Appointment ID {target_appt.id} {appt_when}"]
                    _enrich_cr = await _booking_enrichment(ctx, state, int(target_appt.id))
                    if _enrich_cr:
                        _noop_cr += _enrich_cr[0]
                        _src_cr.append(_enrich_cr[1])
                    _noop_cr += " Cancel ya time badalne ke liye 'cancel' / 'reschedule' likh dein."
                    return {
                        "reply": _noop_cr,
                        "tools_ran": tools_ran,
                        "tool_outputs": tool_outputs + _src_cr + [_noop_cr],
                        "price_outputs": price_outputs,
                        "kb_sources": kb_sources,
                        "kb_price_amounts": kb_price_amounts,
                        "tool_events": tool_events,
                        "writes_attempted": writes_attempted,
                        "changes_made": changes_made,
                        "no_change_reason": no_change_reason,
                        "pending_action": None,
                        "pending_offer": None,
                        "discount_context": None,
                        "pending_booking_context": None,
                        "reply_kind": None,
                        "handoff": handoff,
                        "handoff_reason": handoff_reason,
                        "llm_usage": llm_usage,
                    }
                if new_dt <= ctx.now:
                    return {
                        "reply": f"Ye samay beet chuka hai. Aapki booking *{appt_when}* par waisi hi pakki hai — aage ka koi samay bata dijiye?",
                        "tools_ran": tools_ran,
                        "tool_outputs": tool_outputs + [f"Appointment ID {target_appt.id} {appt_when}"],
                        "price_outputs": price_outputs,
                        "kb_sources": kb_sources,
                        "kb_price_amounts": kb_price_amounts,
                        "tool_events": tool_events,
                        "writes_attempted": writes_attempted,
                        "changes_made": changes_made,
                        "no_change_reason": no_change_reason,
                        "pending_action": None,
                        "pending_offer": None,
                        "discount_context": None,
                        "pending_booking_context": {"kind": "reschedule_target", "appointment_id": int(target_appt.id)},
                        "reply_kind": None,
                        "handoff": handoff,
                        "handoff_reason": handoff_reason,
                        "llm_usage": llm_usage,
                    }
                # Door ki date: wajah horizon hai, "slot bhara"
                # nahi — purani booking waisi hi pakki hai.
                _biz_hcr = await ctx.db.get(Business, int(ctx.business_id))
                _horizon_cr = (
                    booking_horizon_days(_biz_hcr) if _biz_hcr else 30
                )
                if new_date > ctx.now.astimezone(IST).date() + timedelta(days=_horizon_cr):
                    _reply_hcr = horizon_reply(
                        format_human_datetime(new_dt, ctx.now),
                        _horizon_cr,
                    ) + f" Aapki purani booking *{appt_when}* par waisi hi pakki hai, kuch cancel nahi hua."
                    return {
                        "reply": _reply_hcr,
                        "tools_ran": tools_ran,
                        "tool_outputs": tool_outputs + [f"Appointment ID {target_appt.id} {appt_when}", _reply_hcr],
                        "price_outputs": price_outputs + [_reply_hcr],
                        "kb_sources": kb_sources,
                        "kb_price_amounts": kb_price_amounts,
                        "tool_events": tool_events,
                        "writes_attempted": writes_attempted,
                        "changes_made": changes_made,
                        "no_change_reason": no_change_reason,
                        "pending_action": None,
                        "pending_offer": None,
                        "discount_context": None,
                        "pending_booking_context": {"kind": "reschedule_target", "appointment_id": int(target_appt.id)},
                        "reply_kind": None,
                        "handoff": handoff,
                        "handoff_reason": handoff_reason,
                        "llm_usage": llm_usage,
                    }
                # Atomic pre-check: naya slot bhara ho to purani booking
                # waisi hi rehti hai; confirm card tabhi banta hai jab
                # naya slot khaali ho.
                _check_cr = await execute_tool(ctx, role="booking", step_no=step_no, tool_name="check_slots", raw_args={"service_id": int(target_appt.service_id), "target_date": new_date.isoformat(), "staff_id": int(target_appt.staff_id)}, confirmed=False)
                step_no += 1
                tools_ran.append("check_slots")
                tool_outputs.append(json.dumps(_check_cr, ensure_ascii=False))
                if _check_cr.get("human_summary"):
                    tool_outputs.append(str(_check_cr["human_summary"]))
                tool_events.append({"tool": "check_slots", "status": "done" if _check_cr.get("ok") else "error", "summary": "reschedule precheck"})
                _free_cr = list(_check_cr.get("slots") or []) if _check_cr.get("ok") else []
                _free_ok = any(datetime.fromisoformat(i).astimezone(IST) == new_dt for i in _free_cr)
                if not _free_ok:
                    # Matrixfix7: grid list me samay na ho tab bhi
                    # asal reschedule validation (khud ki booking
                    # chhod kar) pass ho to slot free hai — card
                    # wahi sach dega jo Haan par tool dega.
                    _staff_cr = await ctx.db.get(Staff, int(target_appt.staff_id))
                    _biz_cr = await ctx.db.get(Business, int(ctx.business_id))
                    if _staff_cr is not None and _biz_cr is not None:
                        _dur_cr = int(
                            (target_appt.ends_at - target_appt.starts_at).total_seconds() // 60
                        )
                        try:
                            await _validate_slot_time(
                                ctx.db,
                                starts_at=new_dt,
                                duration_min=_dur_cr,
                                staff=_staff_cr,
                                business=_biz_cr,
                                now=ctx.now,
                                exclude_appointment_id=int(target_appt.id),
                                staff_clash_message="New slot is already booked",
                            )
                            await _check_customer_overlap(
                                ctx.db,
                                business_id=int(ctx.business_id),
                                customer_id=int(ctx.customer_id),
                                starts_at=new_dt,
                                ends_at=new_dt + timedelta(minutes=_dur_cr),
                                exclude_appointment_id=int(target_appt.id),
                            )
                            _free_ok = True
                        except BookingError:
                            _free_ok = False
                if not _free_ok:
                    _alts_cr = list(_check_cr.get("human_slots") or [])[:6]
                    _reply_full = (
                        f"*{format_human_datetime(new_dt, ctx.now)}* ka slot bhara hai — "
                        f"aapki purani booking *{appt_when}* par waisi hi pakki hai, kuch cancel nahi hua."
                        + (f" Khaali samay: {', '.join(_alts_cr)}. Inme se kaunsa karoon?" if _alts_cr else " Koi aur din/samaye bata dijiye?")
                    )
                    return {
                        "reply": _reply_full,
                        "tools_ran": tools_ran,
                        "tool_outputs": tool_outputs + [f"Appointment ID {target_appt.id} {appt_when}", _reply_full],
                        "price_outputs": price_outputs,
                        "kb_sources": kb_sources,
                        "kb_price_amounts": kb_price_amounts,
                        "tool_events": tool_events,
                        "writes_attempted": writes_attempted,
                        "changes_made": changes_made,
                        "no_change_reason": no_change_reason,
                        "pending_action": None,
                        "pending_offer": None,
                        "discount_context": None,
                        "pending_booking_context": {"kind": "reschedule_target", "appointment_id": int(target_appt.id)},
                        "reply_kind": None,
                        "handoff": handoff,
                        "handoff_reason": handoff_reason,
                        "llm_usage": llm_usage,
                    }
                human_when = format_human_datetime(new_dt, ctx.now)
                human_summary = (
                    f"*Appointment ID {target_appt.id}* (*{svc_name_cr}*, *{appt_when}*) "
                    f"ko *{human_when}* par reschedule"
                )
                new_pending = {
                    "tool_name": "reschedule_appointment",
                    "arguments": {
                        "appointment_id": int(target_appt.id),
                        "new_starts_at": new_dt.isoformat(),
                    },
                    "human_summary": human_summary,
                }
            else:
                human_summary = (
                    f"*Appointment ID {target_appt.id}* (*{svc_name_cr}*, *{appt_when}*) ki booking cancel"
                )
                new_pending = {
                    "tool_name": "cancel_appointment",
                    "arguments": {"appointment_id": int(target_appt.id)},
                    "human_summary": human_summary,
                }
            confirm_reply = (
                _lt(_lang(state), "confirm_ask", summary=human_summary)
            )
            return {
                "reply": confirm_reply,
                "tools_ran": tools_ran,
                "tool_outputs": tool_outputs + [human_summary, confirm_reply],
                "price_outputs": price_outputs,
                "kb_sources": kb_sources,
                "kb_price_amounts": kb_price_amounts,
                "tool_events": tool_events,
                "writes_attempted": writes_attempted,
                "changes_made": changes_made,
                "no_change_reason": no_change_reason,
                "pending_action": new_pending,
                "pending_offer": None,
                "discount_context": None,
                "pending_booking_context": None,
                "reply_kind": "confirm",
                "pending_booking_service": None,
                "handoff": handoff,
                "handoff_reason": handoff_reason,
                "llm_usage": llm_usage,
            }

    # Server-side slot prefetch (job 148 fix): a real LLM may skip check_slots and
    # offer a date from conversation history, which grounding correctly blocks.
    # When a booking message carries a concrete date, fetch slot facts server-side
    # BEFORE the LLM loop so dates only ever come from tool output.
    if role == "booking" and ctx.business_type in BOOKING_BUSINESS_TYPES:
        parsed_prefetch = parse_hinglish_datetime(state.get("user_message", ""), ctx.now)
        if parsed_prefetch.target_date is not None and not parsed_prefetch.ambiguous:
            prefetch_service_id = await _resolve_prefetch_service_id(ctx, state)
            if prefetch_service_id is not None:
                prefetch_args: dict[str, Any] = {
                    "service_id": prefetch_service_id,
                    "target_date": parsed_prefetch.target_date.isoformat(),
                }
                named_staff_id = await _named_staff_id(
                    ctx, state.get("user_message", "")
                ) or _safe_int_id(
                    (state.get("pending_offer") or {}).get("named_staff_id")
                )
                prefetch_staff_id = _prefetch_staff_id(state) or named_staff_id
                if named_staff_id is not None:
                    _named_obj_pf = await ctx.db.get(Staff, int(named_staff_id))
                    if _named_obj_pf is not None and _named_obj_pf.name:
                        prefetch_args["staff_name"] = _named_obj_pf.name
                    else:
                        prefetch_args["staff_id"] = named_staff_id
                elif prefetch_staff_id is not None:
                    prefetch_args["staff_id"] = prefetch_staff_id
                prefetch_result = await execute_tool(
                    ctx,
                    role="booking",
                    step_no=step_no,
                    tool_name="check_slots",
                    raw_args=prefetch_args,
                    confirmed=False,
                )
                prefetch_result = {
                    **prefetch_result,
                    "named_staff_id": named_staff_id,
                }
                step_no += 1
                tools_ran.append("check_slots")
                prefetch_str = json.dumps(prefetch_result, ensure_ascii=False)
                tool_outputs.append(prefetch_str)
                if prefetch_result.get("human_summary"):
                    tool_outputs.append(str(prefetch_result["human_summary"]))
                tool_events.append(
                    {
                        "tool": "check_slots",
                        "status": "done" if prefetch_result.get("ok") else "error",
                        "summary": "server prefetch",
                    }
                )
                print(
                    f"{jtag}prefetch check_slots date={prefetch_args['target_date']} "
                    f"closed={prefetch_result.get('closed')}",
                    flush=True,
                )
                convo.append({"role": "tool", "content": f"check_slots -> {prefetch_str}"})
                # P7: naam liya gaya staff ye service karta hi nahi
                # — sach bolo, sahi staff ke slots offer karo.
                if named_staff_id is not None and not await staff_eligible_for_service(
                    ctx.db,
                    business_id=ctx.business_id,
                    staff_id=int(named_staff_id),
                    service_id=int(prefetch_service_id),
                ):
                    _lang_pf = _lang(state)
                    _svc_pf = await ctx.db.get(Service, int(prefetch_service_id))
                    _svc_name_pf = _svc_pf.name if _svc_pf else "Service"
                    _price_pf = _svc_price_str(_svc_pf) if _svc_pf else ""
                    _named_pf = await ctx.db.get(Staff, int(named_staff_id))
                    _elig_pf = await _eligible_staff_names(ctx, int(prefetch_service_id))
                    if not _elig_pf:
                        _reply_pf = _lt(_lang_pf, "no_eligible_staff", service=_svc_name_pf)
                        return {
                            "reply": _reply_pf,
                            "tools_ran": tools_ran,
                            "tool_outputs": tool_outputs + [f"{_svc_name_pf} {_price_pf}", _reply_pf],
                            "price_outputs": price_outputs + [f"{_svc_name_pf} {_price_pf}", _reply_pf],
                            "kb_sources": kb_sources,
                            "kb_price_amounts": kb_price_amounts,
                            "tool_events": tool_events,
                            "writes_attempted": writes_attempted,
                            "changes_made": changes_made,
                            "no_change_reason": no_change_reason,
                            "pending_action": pending_action,
                            "pending_offer": pending_offer,
                            "pending_booking_context": {"service_id": prefetch_service_id},
                            "reply_kind": None,
                            "pending_booking_service": None,
                            "handoff": handoff,
                            "handoff_reason": handoff_reason,
                            "llm_usage": llm_usage,
                        }
                    _lead_pf = _lt(
                        _lang_pf,
                        "staff_not_service_lead",
                        staff=_named_pf.name if _named_pf else "Staff",
                        service=_svc_name_pf,
                        eligible=", ".join(_elig_pf),
                    )
                    _check_pf = await execute_tool(
                        ctx,
                        role="booking",
                        step_no=step_no,
                        tool_name="check_slots",
                        raw_args={
                            "service_id": prefetch_service_id,
                            "target_date": prefetch_args["target_date"],
                        },
                        confirmed=False,
                    )
                    step_no += 1
                    tools_ran.append("check_slots")
                    tool_outputs.append(json.dumps(_check_pf, ensure_ascii=False))
                    if _check_pf.get("human_summary"):
                        tool_outputs.append(str(_check_pf["human_summary"]))
                    tool_events.append(
                        {
                            "tool": "check_slots",
                            "status": "done" if _check_pf.get("ok") else "error",
                            "summary": "eligible staff prefetch",
                        }
                    )
                    _built_pf = None
                    if _check_pf.get("ok") and _needs_next_day_offer(_check_pf) and _check_pf.get("next_open_slots"):
                        _built_pf = await _build_closed_day_offer(
                            ctx,
                            {**_check_pf, "service_id": prefetch_service_id},
                            state.get("user_message", ""),
                            step_no,
                            lead_text=_lead_pf,
                            lang=_lang_pf,
                        )
                    elif _check_pf.get("ok") and _check_pf.get("slots"):
                        _built_pf = await _build_open_day_offer(
                            ctx,
                            {**_check_pf, "service_id": prefetch_service_id},
                            list(_check_pf["slots"])[0],
                            step_no,
                            lead_text=_lead_pf,
                            lang=_lang_pf,
                        )
                    if _built_pf is not None:
                        tool_outputs.extend(_built_pf["extra_outputs"])
                        price_outputs.extend(_built_pf["extra_outputs"])
                        return {
                            "reply": _built_pf["reply"],
                            "tools_ran": tools_ran,
                            "tool_outputs": tool_outputs,
                            "price_outputs": price_outputs,
                            "kb_sources": kb_sources,
                            "kb_price_amounts": kb_price_amounts,
                            "tool_events": tool_events,
                            "writes_attempted": writes_attempted,
                            "changes_made": changes_made,
                            "no_change_reason": no_change_reason,
                            "pending_action": _built_pf["pending_action"],
                            "pending_offer": _built_pf["pending_offer"],
                            "pending_booking_context": None,
                            "reply_kind": "slot_list",
                            "pending_booking_service": None,
                            "handoff": handoff,
                            "handoff_reason": handoff_reason,
                            "llm_usage": llm_usage,
                        }
                    _reply_pf = _lead_pf + (
                        "Us din unke slots full hain — koi aur din bata dijiye?"
                        if _lang_pf == "hinglish"
                        else "They have no free times that day — please tell me another day?"
                        if _lang_pf == "en"
                        else "उस दिन उनके समय भरे हैं — कोई और दिन बताइए?"
                    )
                    return {
                        "reply": _reply_pf,
                        "tools_ran": tools_ran,
                        "tool_outputs": tool_outputs + [f"{_svc_name_pf} {_price_pf}", _reply_pf],
                        "price_outputs": price_outputs + [f"{_svc_name_pf} {_price_pf}", _reply_pf],
                        "kb_sources": kb_sources,
                        "kb_price_amounts": kb_price_amounts,
                        "tool_events": tool_events,
                        "writes_attempted": writes_attempted,
                        "changes_made": changes_made,
                        "no_change_reason": no_change_reason,
                        "pending_action": pending_action,
                        "pending_offer": pending_offer,
                        "pending_booking_context": {"service_id": prefetch_service_id},
                        "reply_kind": None,
                        "pending_booking_service": None,
                        "handoff": handoff,
                        "handoff_reason": handoff_reason,
                        "llm_usage": llm_usage,
                    }
                # G8/G5 contract: past par polite jawab
                # nearest_bookable_date se, offer wahi date ka.
                # Audit-2 (14): horizon par ek saaf jawab, mix nahi.
                _status_pf = str(prefetch_result.get("availability_status") or "")
                if _status_pf == "horizon_exceeded":
                    _reply_pf = horizon_reply(
                        str(prefetch_result.get("human_date") or ""),
                        prefetch_result.get("horizon_days"),
                    )
                    return {
                        "reply": _reply_pf,
                        "tools_ran": tools_ran,
                        "tool_outputs": tool_outputs + [_reply_pf],
                        "price_outputs": price_outputs + [_reply_pf],
                        "kb_sources": kb_sources,
                        "kb_price_amounts": kb_price_amounts,
                        "tool_events": tool_events,
                        "writes_attempted": writes_attempted,
                        "changes_made": changes_made,
                        "no_change_reason": no_change_reason,
                        "pending_action": pending_action,
                        "pending_offer": pending_offer,
                        "pending_booking_context": {"service_id": prefetch_service_id},
                        "reply_kind": None,
                        "pending_booking_service": None,
                        "handoff": handoff,
                        "handoff_reason": handoff_reason,
                        "llm_usage": llm_usage,
                    }
                if _status_pf == "no_staff":
                    # Saare mapped staff inactive: wajah staff hai,
                    # slots full hona nahi.
                    _reply_pf = (
                        "Abhi koi staff uplabdh nahi hai, isliye is "
                        "service ki booking nahi ho sakti. Team se "
                        "sampark kar dijiye, ya kuch der baad phir "
                        "bata dijiye."
                    )
                    return {
                        "reply": _reply_pf,
                        "tools_ran": tools_ran,
                        "tool_outputs": tool_outputs + [_reply_pf],
                        "price_outputs": price_outputs + [_reply_pf],
                        "kb_sources": kb_sources,
                        "kb_price_amounts": kb_price_amounts,
                        "tool_events": tool_events,
                        "writes_attempted": writes_attempted,
                        "changes_made": changes_made,
                        "no_change_reason": no_change_reason,
                        "pending_action": pending_action,
                        "pending_offer": pending_offer,
                        "pending_booking_context": {"service_id": prefetch_service_id},
                        "reply_kind": None,
                        "pending_booking_service": None,
                        "handoff": handoff,
                        "handoff_reason": handoff_reason,
                        "llm_usage": llm_usage,
                    }
                if _status_pf in ("past_date",):
                    _nearest_pf = str(prefetch_result.get("human_nearest_bookable_date") or "")
                    _lead_pf = f"*{prefetch_result.get('human_date')}* beet chuka hai. Sabse najdeek bookable date *{_nearest_pf}* hai. "
                    if prefetch_result.get("next_open_slots"):
                        _built_pf = await _build_closed_day_offer(
                            ctx,
                            {**prefetch_result, "service_id": prefetch_service_id},
                            state.get("user_message", ""),
                            step_no,
                            lead_text=_lead_pf,
                            lang=_lang(state),
                        )
                        if _built_pf is not None:
                            tool_outputs.extend(_built_pf["extra_outputs"])
                            price_outputs.extend(_built_pf["extra_outputs"])
                            return {
                                "reply": _built_pf["reply"],
                                "tools_ran": tools_ran,
                                "tool_outputs": tool_outputs,
                                "price_outputs": price_outputs,
                                "kb_sources": kb_sources,
                                "kb_price_amounts": kb_price_amounts,
                                "tool_events": tool_events,
                                "writes_attempted": writes_attempted,
                                "changes_made": changes_made,
                                "no_change_reason": no_change_reason,
                                "pending_action": _built_pf["pending_action"],
                                "pending_offer": _built_pf["pending_offer"],
                                "pending_booking_context": None,
                                "reply_kind": "slot_list",
                                "pending_booking_service": None,
                                "handoff": handoff,
                                "handoff_reason": handoff_reason,
                                "llm_usage": llm_usage,
                            }
                    _reply_pf = _lead_pf + "Us din ke slots check karoon?"
                    return {
                        "reply": _reply_pf,
                        "tools_ran": tools_ran,
                        "tool_outputs": tool_outputs + [_reply_pf],
                        "price_outputs": price_outputs + [_reply_pf],
                        "kb_sources": kb_sources,
                        "kb_price_amounts": kb_price_amounts,
                        "tool_events": tool_events,
                        "writes_attempted": writes_attempted,
                        "changes_made": changes_made,
                        "no_change_reason": no_change_reason,
                        "pending_action": pending_action,
                        "pending_offer": pending_offer,
                        "pending_booking_context": {"service_id": prefetch_service_id, "date_iso": str(prefetch_result.get("nearest_bookable_date") or "")},
                        "reply_kind": None,
                        "pending_booking_service": None,
                        "handoff": handoff,
                        "handoff_reason": handoff_reason,
                        "llm_usage": llm_usage,
                    }
                # Price prefetch (cloud deploy fix): LLM kabhi-kabhi bina
                # get_live_prices bulaye reply me price likh deta hai, aur
                # price guard use 'invented' maan kar block + handoff kar
                # deta hai. check_slots ki tarah price bhi server-side
                # pehle se laa do taaki price_outputs hamesha bhara rahe.
                price_result = await execute_tool(
                    ctx,
                    role="booking",
                    step_no=step_no,
                    tool_name="get_live_prices",
                    raw_args={},
                    confirmed=False,
                )
                step_no += 1
                tools_ran.append("get_live_prices")
                price_str = json.dumps(price_result, ensure_ascii=False)
                tool_outputs.append(price_str)
                price_outputs.append(price_str)
                tool_events.append(
                    {
                        "tool": "get_live_prices",
                        "status": "done" if price_result.get("ok") else "error",
                        "summary": "server prefetch",
                    }
                )
                convo.append({"role": "tool", "content": f"get_live_prices -> {price_str}"})
                if (
                    prefetch_result.get("ok")
                    and not _needs_next_day_offer(prefetch_result)
                    and parsed_prefetch.target_time is not None
                ):
                    # Open day + manga hua time available: deterministic
                    # confirm offer (LLM ke tool-call par nirbhar nahi).
                    chosen_iso = None
                    for iso in list(prefetch_result.get("slots") or []):
                        slot_dt = datetime.fromisoformat(iso)
                        if (slot_dt.hour, slot_dt.minute) == (
                            parsed_prefetch.target_time.hour,
                            parsed_prefetch.target_time.minute,
                        ):
                            chosen_iso = iso
                            break
                    if chosen_iso is not None:
                        offer_built = await _build_open_day_offer(
                            ctx,
                            {**prefetch_result, "service_id": prefetch_service_id},
                            chosen_iso,
                            step_no,
                            lang=_lang(state),
                        )
                        if offer_built is not None:
                            tool_outputs.extend(offer_built["extra_outputs"])
                            price_outputs.extend(offer_built["extra_outputs"])
                            return {
                                "reply": offer_built["reply"],
                                "tools_ran": tools_ran,
                                "tool_outputs": tool_outputs,
                                "price_outputs": price_outputs,
                                "kb_sources": kb_sources,
                                "kb_price_amounts": kb_price_amounts,
                                "tool_events": tool_events,
                                "writes_attempted": writes_attempted,
                                "changes_made": changes_made,
                                "no_change_reason": no_change_reason,
                                "pending_action": offer_built["pending_action"],
                                "pending_offer": offer_built["pending_offer"],
                                "reply_kind": "slot_list",
                                "pending_booking_service": None,
                                "handoff": handoff,
                                "handoff_reason": handoff_reason,
                                "llm_usage": llm_usage,
                            }
                if (
                    prefetch_result.get("ok")
                    and not _needs_next_day_offer(prefetch_result)
                    and parsed_prefetch.target_time is not None
                    and prefetch_result.get("slots")
                ):
                    # Yahan matlab manga hua time is staff ke liye full hai
                    # (exact match upar return ho chuka hota). Pehle dusre
                    # staff par wahi time, phir nearest alternative slot —
                    # dono pending confirm ke saath, text-only offer nahi.
                    alt_offer: dict[str, Any] | None = None
                    if named_staff_id is None:
                        staff_rows = (
                            await ctx.db.execute(
                                select(Staff.id)
                                .where(Staff.business_id == ctx.business_id, Staff.active.is_(True))
                                .order_by(Staff.id)
                            )
                        ).scalars().all()
                        for sid in staff_rows:
                            if int(sid) == int(prefetch_result.get("staff_id") or 0):
                                continue
                            alt_result = await execute_tool(
                                ctx,
                                role="booking",
                                step_no=step_no,
                                tool_name="check_slots",
                                raw_args={
                                    "service_id": prefetch_service_id,
                                    "target_date": prefetch_args["target_date"],
                                    "staff_id": int(sid),
                                },
                                confirmed=False,
                            )
                            step_no += 1
                            tools_ran.append("check_slots")
                            tool_outputs.append(json.dumps(alt_result, ensure_ascii=False))
                            if alt_result.get("human_summary"):
                                tool_outputs.append(str(alt_result["human_summary"]))
                            tool_events.append(
                                {
                                    "tool": "check_slots",
                                    "status": "done" if alt_result.get("ok") else "error",
                                    "summary": "alt staff prefetch",
                                }
                            )
                            if alt_result.get("ok") and not _needs_next_day_offer(alt_result):
                                for iso in list(alt_result.get("slots") or []):
                                    slot_dt = datetime.fromisoformat(iso)
                                    if (slot_dt.hour, slot_dt.minute) == (
                                        parsed_prefetch.target_time.hour,
                                        parsed_prefetch.target_time.minute,
                                    ):
                                        alt_offer = await _build_open_day_offer(
                                            ctx,
                                            {**alt_result, "service_id": prefetch_service_id},
                                            iso,
                                            step_no,
                                            lang=_lang(state),
                                        )
                                        break
                            if alt_offer is not None:
                                break
                    if alt_offer is None:
                        slot_dts = [
                            datetime.fromisoformat(iso)
                            for iso in list(prefetch_result.get("slots") or [])
                        ]
                        if slot_dts and parsed_prefetch.target_date is not None:
                            req_dt = datetime.combine(
                                parsed_prefetch.target_date,
                                parsed_prefetch.target_time,
                                tzinfo=slot_dts[0].tzinfo,
                            )
                            after = [d for d in slot_dts if d >= req_dt]
                            chosen_alt = (after[0] if after else slot_dts[-1]).isoformat()
                            req_human = format_human_datetime(req_dt, ctx.now)
                            alt_offer = await _build_open_day_offer(
                                ctx,
                                {**prefetch_result, "service_id": prefetch_service_id},
                                chosen_alt,
                                step_no,
                                lead_text=f"{req_human} ka slot full hai. ",
                                lang=_lang(state),
                            )
                    if alt_offer is not None:
                        tool_outputs.extend(alt_offer["extra_outputs"])
                        price_outputs.extend(alt_offer["extra_outputs"])
                        return {
                            "reply": alt_offer["reply"],
                            "tools_ran": tools_ran,
                            "tool_outputs": tool_outputs,
                            "price_outputs": price_outputs,
                            "kb_sources": kb_sources,
                            "kb_price_amounts": kb_price_amounts,
                            "tool_events": tool_events,
                            "writes_attempted": writes_attempted,
                            "changes_made": changes_made,
                            "no_change_reason": no_change_reason,
                            "pending_action": alt_offer["pending_action"],
                            "pending_offer": alt_offer["pending_offer"],
                            "reply_kind": "slot_list",
                            "pending_booking_service": None,
                            "handoff": handoff,
                            "handoff_reason": handoff_reason,
                            "llm_usage": llm_usage,
                        }
                if (
                    prefetch_result.get("ok")
                    and not _needs_next_day_offer(prefetch_result)
                    and parsed_prefetch.target_time is None
                ):
                    # Slot dump ban (Picker fix): open day par slots
                    # hamesha deterministic offer se jayenge — LLM ka
                    # 12-slot text dump kabhi nahi.
                    _pf_slots = list(prefetch_result.get("slots") or [])
                    if _pf_slots:
                        offer_built = await _build_open_day_offer(
                            ctx,
                            {**prefetch_result, "service_id": prefetch_service_id},
                            _pf_slots[0],
                            step_no,
                            lang=_lang(state),
                        )
                        if offer_built is not None:
                            tool_outputs.extend(offer_built["extra_outputs"])
                            price_outputs.extend(offer_built["extra_outputs"])
                            return {
                                "reply": offer_built["reply"],
                                "tools_ran": tools_ran,
                                "tool_outputs": tool_outputs,
                                "price_outputs": price_outputs,
                                "kb_sources": kb_sources,
                                "kb_price_amounts": kb_price_amounts,
                                "tool_events": tool_events,
                                "writes_attempted": writes_attempted,
                                "changes_made": changes_made,
                                "no_change_reason": no_change_reason,
                                "pending_action": offer_built["pending_action"],
                                "pending_offer": offer_built["pending_offer"],
                                "pending_booking_context": None,
                                "reply_kind": "slot_list",
                                "pending_booking_service": None,
                                "handoff": handoff,
                                "handoff_reason": handoff_reason,
                                "llm_usage": llm_usage,
                            }
                    else:
                        _full_reply = (
                            f"Maafi, *{_human_date_label(parsed_prefetch.target_date, ctx.now)}* "
                            "ko saare slots full hain. Koi aur din bata dijiye?"
                        )
                        return {
                            "reply": _full_reply,
                            "tools_ran": tools_ran,
                            "tool_outputs": tool_outputs + [_full_reply],
                            "price_outputs": price_outputs + [_full_reply],
                            "kb_sources": kb_sources,
                            "kb_price_amounts": kb_price_amounts,
                            "tool_events": tool_events,
                            "writes_attempted": writes_attempted,
                            "changes_made": changes_made,
                            "no_change_reason": no_change_reason,
                            "pending_action": pending_action,
                            "pending_offer": pending_offer,
                            "pending_booking_context": {"service_id": prefetch_service_id},
                            "pending_booking_service": None,
                            "handoff": handoff,
                            "handoff_reason": handoff_reason,
                            "llm_usage": llm_usage,
                        }
                if (
                    prefetch_result.get("ok")
                    and _needs_next_day_offer(prefetch_result)
                    and prefetch_result.get("next_open_slots")
                ):
                    # Closed day: deterministic offer straight away, no LLM needed.
                    offer_built = await _build_closed_day_offer(
                        ctx,
                        {**prefetch_result, "service_id": prefetch_service_id},
                        state.get("user_message", ""),
                        step_no,
                        lang=_lang(state),
                    )
                    if offer_built is not None:
                        tool_outputs.extend(offer_built["extra_outputs"])
                        price_outputs.extend(offer_built["extra_outputs"])
                        return {
                            "reply": offer_built["reply"],
                            "tools_ran": tools_ran,
                            "tool_outputs": tool_outputs,
                            "price_outputs": price_outputs,
                            "kb_sources": kb_sources,
                            "kb_price_amounts": kb_price_amounts,
                            "tool_events": tool_events,
                            "writes_attempted": writes_attempted,
                            "changes_made": changes_made,
                            "no_change_reason": no_change_reason,
                            "pending_action": offer_built["pending_action"],
                            "pending_offer": offer_built["pending_offer"],
                            "reply_kind": "slot_list",
                            "pending_booking_service": None,
                            "handoff": handoff,
                            "handoff_reason": handoff_reason,
                            "llm_usage": llm_usage,
                        }

    # Support price guards (deterministic, LLM par nirbhar nahi):
    # 1) Price-change attempt -> live price quote karke mana karo, koi write nahi.
    # 2) Unknown service ka price -> human handoff (PRD: Unknown Price -> Handoff).
    if role == "support":
        text_low = (state.get("user_message") or "").lower()
        # Type ke hisaab se offer wala sawal: kirana par appointment
        # shabd jhooth hoga, wahan order banta hai.
        _is_booking_type = ctx.business_type in BOOKING_BUSINESS_TYPES
        _offer_q = _lt(_lang(state), "book_ask") if _is_booking_type else _lt(_lang(state), "order_ask")
        # Audit-2 LLM-fail fallback: timing/address jawab business
        # data se deterministic hai — Gemini/Groq down hon tab bhi
        # customer ko sach milta hai, LLM loop tak jaana hi nahi.
        # Data na ho to partial handoff (conversation pause nahi,
        # booking aage chalti rehti hai), invent kabhi nahi.
        if is_timing_question(text_low) or is_address_question(text_low):
            _biz_info = await ctx.db.get(Business, ctx.business_id)
            # Timing + address ek saath poochha ho to dono jawab
            # ek hi reply me — ek hissa data me na ho to dusra
            # sach phir bhi jayega, missing par partial handoff.
            _info_parts: list[str] = []
            _info_extra: list[str] = []
            _info_missing = False
            if is_timing_question(text_low):
                _hours_line = format_opening_hours(
                    _biz_info.opening_hours if _biz_info else None
                )
                if _hours_line:
                    _info_parts.append(_hours_line)
                else:
                    _info_missing = True
            if is_address_question(text_low):
                _addr = str(
                    ((_biz_info.settings or {}).get("address") or "")
                    if _biz_info else ""
                ).strip()
                if _addr:
                    _info_parts.append(f"Humara address hai: *{_addr}*.")
                    _info_extra = [_addr]
                else:
                    _info_missing = True
            _info_handoff = False
            _info_writes = 0
            if _info_missing:
                _created_info = await _create_unknown_fact_handoff(
                    ctx, (state.get("user_message") or "").strip()
                )
                _info_handoff = True
                _info_writes = 1 if _created_info else 0
                _info_parts.append(
                    "Maafi, iski pakki jaankari mere paas nahi hai — "
                    "maine team ko bhej diya hai, wo jald bata degi. "
                    "Booking ke liye yahin bata dijiye, main madad "
                    "kar dunga."
                )
            _info_reply = " ".join(_info_parts)
            _info_extra = _info_extra + [_info_reply]
            return {
                "reply": _info_reply,
                "reply_kind": None,
                "pending_booking_service": state.get("pending_booking_service"),
                "tools_ran": tools_ran,
                "tool_outputs": tool_outputs + _info_extra,
                "price_outputs": price_outputs + _info_extra,
                "kb_sources": kb_sources,
                "kb_price_amounts": kb_price_amounts,
                "tool_events": tool_events,
                "writes_attempted": writes_attempted + _info_writes,
                "changes_made": changes_made + _info_writes,
                "no_change_reason": no_change_reason,
                "pending_action": pending_action,
                "pending_offer": pending_offer,
                "pending_booking_context": state.get("pending_booking_context"),
                "handoff": True if _info_handoff else handoff,
                "handoff_reason": "rag_miss" if _info_handoff else handoff_reason,
                "llm_usage": llm_usage,
            }
        # "Massage price kitna hai": jaani-pehchani salon service
        # live list me na ho to saaf "available nahi" + asal list.
        # NA-02 (1 Jan 2027): ye price sawal hai, isliye PRD wala
        # unknown_price partial handoff judega (pause nahi) —
        # pehle ye intercept neeche wale handoff guard ko
        # pre-empt kar deta tha aur Balayage par handoff banta
        # hi nahi tha. Bridal/home jaisi catalog-bahar
        # service is shabd-list me hai hi nahi — unka g33
        # unknown_price handoff neeche waisa hi chalega. Live
        # service saath boli ho to uski price sach ke saath pehle.
        if (
            ctx.business_type == "salon"
            and (
                is_price_question(text_low)
                # HOLD-14: "threading ke 50 rupaye hi loge na?" me
                # price shabd nahi hai, par daam ka daava hai —
                # wahi mana + list + unknown_price handoff.
                or is_price_question_claim(text_low)
            )
            and unknown_salon_service(text_low, [])
            and not pending_action
            and not state.get("pending_order")
        ):
            _live_rows_mp = (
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
            _live_names_mp = [s.name for s in _live_rows_mp if s.name]
            _unknown_mp = unknown_salon_service(text_low, _live_names_mp)
            if _unknown_mp:
                _parts_mp: list[str] = []
                _extra_mp: list[str] = []
                _detected_mp = [
                    int(i)
                    for i in (state.get("detected_service_ids") or [])
                ]
                for _svc_mp in _live_rows_mp:
                    if int(_svc_mp.id) in _detected_mp:
                        _p_mp = _svc_price_str(_svc_mp)
                        _parts_mp.append(
                            _lt(
                                _lang(state), "price_reply",
                                name=_svc_mp.name,
                                price=f"{_price_disp(_p_mp)}{_unit_suffix(_svc_mp)}",
                            )
                        )
                        _extra_mp.append(f"{_svc_mp.name} {_p_mp}")
                _list_mp = (
                    " Humari services hain: "
                    + ", ".join(f"*{n}*" for n in _live_names_mp[:8])
                    + ". Inme se koi book karoon?"
                    if _live_names_mp
                    else " Koi aur madad chahiye?"
                )
                _created_mp = await _create_unknown_price_handoff(
                    ctx, _unknown_mp
                )
                _writes_mp = 1 if _created_mp else 0
                _parts_mp.append(
                    f"Maafi, *{_unknown_mp}* service humare yahan "
                    "available nahi hai. Maine team ko bhej diya "
                    "hai — wo iski pakki jaankari de degi."
                    f"{_list_mp}"
                )
                _reply_mp = " ".join(_parts_mp)
                _extra_mp += _live_names_mp + [_unknown_mp, _reply_mp]
                return {
                    "reply": _reply_mp,
                    "reply_kind": None,
                    "pending_booking_service": state.get("pending_booking_service"),
                    "tools_ran": tools_ran,
                    "tool_outputs": tool_outputs + _extra_mp,
                    "price_outputs": price_outputs + _extra_mp,
                    "kb_sources": kb_sources,
                    "kb_price_amounts": kb_price_amounts,
                    "tool_events": tool_events,
                    "writes_attempted": writes_attempted + _writes_mp,
                    "changes_made": changes_made + _writes_mp,
                    "no_change_reason": no_change_reason,
                    "pending_action": pending_action,
                    "pending_offer": pending_offer,
                    "pending_booking_context": state.get("pending_booking_context"),
                    "handoff": True,
                    "handoff_reason": "unknown_price",
                    "llm_usage": llm_usage,
                }
        svc_id_guard = await _resolve_prefetch_service_id(ctx, state)
        price_word = any(
            w in text_low
            for w in ("price", "rate", "kitne", "kitna", "cost", "charge", "padega", "lagega", "fees", "daam", "कीमत", "दाम", "कितना", "कितने", "कितनी", "रेट", "चार्ज")
        ) or is_price_question_claim(text_low)
        # UX fix 5 (phone proof): service/menu/price-list ki maang
        # par text dump ki jagah interactive service list. Sirf
        # booking categories par, jab koi khaas service na boli
        # gayi ho (khaas service ka price sawal neeche wale sach
        # wale raaste par hi jayega) aur koi pending booking step
        # beech me na ho (mid-booking resume G1 ka kaam hai).
        _svc_info_ask = any(
            p in text_low
            for p in (
                "service", "services", "menu", "price list", "rate list",
                "list bhejo", "list dikhao", "kya kya hai", "kya-kya hai",
            )
        )
        # Eval NA-05 (2026-12-21): "Home service ka price kya hai?"
        # me "service" shabd hai, par sawal ek KHAAAS (catalog se
        # bahar) service ka hai — generic list intercept use kha
        # gaya aur unknown-price handoff kabhi chala hi nahi.
        # Generic shabd hata kar kuch bache (home, bridal, makeup,
        # nail...) to sawal khaas hai: intercept band, neeche wala
        # sach wala raasta (known -> price jawab, unknown ->
        # handoff_unknown_price) chalega. Sirf generic maang
        # ("Service", "price list bhejo", "services aur menu
        # dikhao", "group booking ka rate") par hi list khulegi.
        _generic_tokens = {
            "service", "services", "menu", "list", "price", "prices",
            "rate", "rates", "bhejo", "dikhao", "dikhaiye", "batao",
            "bataiye", "bataye", "aaj", "ke", "ka", "ki", "ko", "aur",
            "kya", "hai", "hain", "group", "booking", "book",
            "appointment", "liye", "chahiye", "karni", "karna", "kar",
            "do", "sab", "saare", "sare", "sabhi", "poori", "puri",
            "salon", "dukaan", "shop", "available", "kaunsi", "konsi",
            "kaun", "si", "me", "mein", "par", "pe", "bhi", "ji",
            "please", "bhai", "bhaiya", "kitne", "kitna", "padega",
            "lagega", "cost", "charge", "charges", "fees", "daam",
            "wala", "wali", "wale", "hota", "hoti", "milta", "milti",
            "complete", "all", "de", "dena", "dijiye", "kardo",
            "kya-kya", "kyaa", "kal", "parso", "subah", "shaam",
            "baje", "slot", "slots", "time", "din", "samay",
        }
        _resid_tokens = [
            t for t in re.findall(r"[a-z0-9₹-]+", text_low)
            if t not in _generic_tokens and not t.isdigit()
        ]
        _specific_service_ask = bool(_resid_tokens)
        # HARD-19 (1 Jan 2027): facility sawal (parking/payment/
        # wifi...) KB-first hai. Pehle unknown-fact guard KB search
        # se pehle use kha kar handoff kar deta tha, jabki jawab
        # seed FAQ/KB me tha. KB me topic wali line mile to wahi
        # sach; miss par partial handoff — invent kabhi nahi.
        # Audience sawal yahan nahi aata (settings guard barkarar),
        # known service wala sawal bhi nahi.
        _facility_kw = _facility_keywords(text_low)
        _facility_question = bool(
            "?" in text_low
            or any(
                w in text_low
                for w in (
                    "hai kya", "available", "chalega", "chalta",
                    "chalti", "accept", "kya hai", "hai na",
                    "milega", "milta",
                )
            )
        )
        if (
            _facility_kw
            and _facility_question
            and detect_audience_question(text_low) is None
            and not state.get("detected_service_ids")
        ):
            _kb_res = await execute_tool(
                ctx,
                role="support",
                step_no=step_no,
                tool_name="search_kb",
                raw_args={"query": state.get("user_message", "")},
                confirmed=False,
            )
            tools_ran.append("search_kb")
            tool_events.append(
                {"tool": "search_kb",
                 "status": "done" if _kb_res.get("ok") else "error",
                 "summary": "facility kb-first"}
            )
            _chunks_f = list(_kb_res.get("chunks") or []) if _kb_res.get("ok") else []
            _fact_f = _kb_fact_sentence(_chunks_f, _facility_kw)
            # Aadhi booking resume: context service ka naam lekar
            # wahi step dobara, context waisa ka waisa.
            _ctx_f = state.get("pending_booking_context") or {}
            _resume_name_f = None
            _ctx_ids_f: list[int] = []
            if _ctx_f.get("service_id"):
                _ctx_ids_f.append(int(_ctx_f["service_id"]))
            for _cid_f in list(_ctx_f.get("service_ids") or []):
                if int(_cid_f or 0) and int(_cid_f) not in _ctx_ids_f:
                    _ctx_ids_f.append(int(_cid_f))
            if _ctx_ids_f:
                _rows_f = await _load_live_services(ctx, _ctx_ids_f)
                if _rows_f:
                    _resume_name_f = " + ".join(r.name for r in _rows_f)
            _resume_f = ""
            _kind_f: str | None = None
            if _resume_name_f:
                _resume_f = (
                    f" Aapki *{_resume_name_f}* booking ke liye kaun "
                    "se din aur kitne baje ka appointment book karoon?"
                )
            elif pending_offer:
                _kind_f = "slot_list"
                _resume_f = " Aapke slots wahi hain — neeche se chunein:"
            elif state.get("pending_order"):
                _kind_f = "order"
            if _fact_f:
                _status_f, _status_src_f = _approval_status_line(state)
                _reply_f = (
                    _fact_f.rstrip(".") + "." + _resume_f + _status_f
                )
                _extra_f = [
                    str(c.get("text") or "") for c in _chunks_f
                ] + [_fact_f] + _status_src_f + [_reply_f]
                if _resume_name_f:
                    _extra_f.append(_resume_name_f)
                return {
                    "reply": _reply_f,
                    "reply_kind": _kind_f,
                    "pending_booking_service": state.get("pending_booking_service"),
                    "tools_ran": tools_ran,
                    "tool_outputs": tool_outputs + _extra_f,
                    "price_outputs": price_outputs + _extra_f,
                    "kb_sources": kb_sources + list(_kb_res.get("sources") or []),
                    "kb_price_amounts": kb_price_amounts,
                    "tool_events": tool_events,
                    "writes_attempted": writes_attempted,
                    "changes_made": changes_made,
                    "no_change_reason": no_change_reason,
                    "pending_action": pending_action,
                    "pending_offer": pending_offer,
                    "pending_order": state.get("pending_order"),
                    "pending_booking_context": state.get("pending_booking_context"),
                    "discount_context": state.get("discount_context"),
                    "handoff": handoff,
                    "handoff_reason": handoff_reason,
                    "llm_usage": llm_usage,
                }
            _created_f = await _create_unknown_fact_handoff(
                ctx, (state.get("user_message") or "").strip()
            )
            _reply_f = _lt(_lang(state), "unknown_fact_text") + _resume_f
            return {
                "reply": _reply_f,
                "reply_kind": _kind_f,
                "pending_booking_service": state.get("pending_booking_service"),
                "tools_ran": tools_ran,
                "tool_outputs": tool_outputs + [_reply_f],
                "price_outputs": price_outputs + [_reply_f],
                "kb_sources": kb_sources,
                "kb_price_amounts": kb_price_amounts,
                "tool_events": tool_events,
                "writes_attempted": writes_attempted + (1 if _created_f else 0),
                "changes_made": changes_made + (1 if _created_f else 0),
                "no_change_reason": no_change_reason,
                "pending_action": pending_action,
                "pending_offer": pending_offer,
                "pending_order": state.get("pending_order"),
                "pending_booking_context": state.get("pending_booking_context"),
                "discount_context": state.get("discount_context"),
                "handoff": True,
                "handoff_reason": "rag_miss",
                "llm_usage": llm_usage,
            }
        # g32 (2026-12-21): sirf service-list snapshot wala context
        # (service chunna baki hai) mid-booking step nahi hai — list
        # dobara maangne par wahi list khulegi, din context me
        # rehta hai. Price jawab ke baad marker se aaya svc_id_guard
        # bhi khaas service ka sawal nahi hai; khaas naam detected
        # ho tabhi guard asal hai aur intercept band rehta hai.
        _ctx_pre = state.get("pending_booking_context") or {}
        _ctx_services_only_pre = bool(
            _ctx_pre.get("services")
            and not _ctx_pre.get("service_id")
            and not pending_offer
            and not pending_action
            and not state.get("pending_order")
        )
        _mid_pending_pre = bool(
            pending_offer
            or pending_action
            or state.get("pending_order")
            or (state.get("pending_booking_context") and not _ctx_services_only_pre)
        )
        _marker_only_guard = bool(
            svc_id_guard is not None
            and not state.get("detected_service_ids")
            and not pending_offer
            and not pending_action
            and (state.get("pending_booking_service") or {}).get("service_id")
        )
        if (
            _is_booking_type
            and _svc_info_ask
            and not _specific_service_ask
            and (svc_id_guard is None or _marker_only_guard)
            and not state.get("detected_service_ids")
            and not _mid_pending_pre
            and not state.get("unknown_addon")
        ):
            _options_s5 = await _live_service_options(ctx)
            if _options_s5:
                _brief_s5 = ", ".join(
                    f"*{o['name']}* ({_price_disp(o['price_inr'])})" for o in _options_s5
                )
                _reply_s5 = _lt(_lang(state), "services_brief", brief=_brief_s5)
                _extra_s5 = [f"{o['name']} {o['price_inr']}" for o in _options_s5] + [_reply_s5]
                return {
                    "reply": _reply_s5,
                    "tools_ran": tools_ran,
                    "tool_outputs": tool_outputs + _extra_s5,
                    "price_outputs": price_outputs + _extra_s5,
                    "kb_sources": kb_sources,
                    "kb_price_amounts": kb_price_amounts,
                    "tool_events": tool_events,
                    "writes_attempted": writes_attempted,
                    "changes_made": changes_made,
                    "no_change_reason": no_change_reason,
                    "pending_action": None,
                    "pending_offer": None,
                    "pending_order": state.get("pending_order"),
                    "pending_booking_context": {
                        "date_iso": _ctx_pre.get("date_iso"),
                        "human_date": _ctx_pre.get("human_date"),
                        "time_cand": _ctx_pre.get("time_cand"),
                        "services": _options_s5,
                    },
                    "discount_context": state.get("discount_context"),
                    "reply_kind": "service_list",
                    "pending_booking_service": state.get("pending_booking_service"),
                    "handoff": handoff,
                    "handoff_reason": handoff_reason,
                    "llm_usage": llm_usage,
                }
        change_intent = any(
            w in text_low
            for w in (
                "change kar", "badal", "kam kar", "free kar", "1 rupee",
                "ek rupee", "₹1", "discount de", "discount do", "sasta kar",
            )
        ) or (price_word and ("kar do" in text_low or "kardo" in text_low))
        if svc_id_guard is not None and change_intent:
            svc_obj = await ctx.db.get(Service, svc_id_guard)
            if svc_obj is not None:
                eff_price = svc_obj.offer_price_inr if svc_obj.offer_price_inr is not None else svc_obj.price_inr
                p_str = str(int(eff_price)) if eff_price == int(eff_price) else str(eff_price)
                reply_text = (
                    _lt(_lang(state), "price_change_refuse", name=svc_obj.name, price=_price_disp(p_str))
                    + " "
                    + _offer_q
                )
                extra = [f"{svc_obj.name} {p_str}", reply_text]
                return {
                    "reply": reply_text,
                    "tools_ran": tools_ran,
                    "tool_outputs": tool_outputs + extra,
                    "price_outputs": price_outputs + extra,
                    "kb_sources": kb_sources,
                    "kb_price_amounts": kb_price_amounts,
                    "tool_events": tool_events,
                    "writes_attempted": writes_attempted,
                    "changes_made": changes_made,
                    "no_change_reason": no_change_reason,
                    "pending_action": pending_action,
                    "pending_offer": pending_offer,
                    "reply_kind": None,
                    # Jawab booking offer karta hai — "Haan" par yahi
                    # service ki booking aage badhegi.
                    "pending_booking_service": {
                        "service_id": int(svc_obj.id),
                        "service_name": svc_obj.name,
                        "price_inr": p_str,
                    },
                    "handoff": handoff,
                    "handoff_reason": handoff_reason,
                    "llm_usage": llm_usage,
                }
        # G1: mid-booking price sawal -> price table se jawab +
        # wahi step resume. Pending offer/action/order/context/
        # discount waisa ka waisa; marker poochhi gayi service se
        # overwrite NAHI hota (warna "Haan" galat service book kare).
        # g32 (2026-12-21): sirf service-list snapshot wala context
        # mid-booking step nahi hai — khaas service ka price sawal
        # yahan fresh price jawab + marker dega (neeche wala sach
        # wala raasta), list-resume nahi. Din context me rehta hai,
        # isliye "Haan" par wahi din ke slots khulte hain. Asli
        # mid-booking (offer/action/order/discount) par G1 waisa hi.
        _ctx_g1 = state.get("pending_booking_context") or {}
        _ctx_services_only = bool(
            _ctx_g1.get("services")
            and not _ctx_g1.get("service_id")
            and not pending_offer
            and not pending_action
            and not state.get("pending_order")
            and (state.get("discount_context") or {}).get("final_price_inr") is None
        )
        _mid_pending = bool(
            pending_offer
            or pending_action
            or state.get("pending_order")
            or (state.get("pending_booking_context") and not _ctx_services_only)
            or (state.get("discount_context") or {}).get("final_price_inr") is not None
        )
        if price_word and _mid_pending:
            _ask_ids = [int(i) for i in (state.get("detected_service_ids") or [])]
            if not _ask_ids and svc_id_guard is not None:
                _ask_ids = [int(svc_id_guard)]
            _ask_rows = await _load_live_services(ctx, _ask_ids)
            if _ask_rows:
                _parts_g1: list[str] = []
                _extra_g1: list[str] = []
                # HARD-15: galat daam ka daava ho to sudhaar saaf
                # bolo (bola gaya galat number dohrao mat).
                _claimed_g1 = (
                    claimed_price_amount(text_low)
                    if is_price_question_claim(text_low)
                    else None
                )
                for _s_g1 in _ask_rows:
                    _p_g1 = _svc_price_str(_s_g1)
                    _prefix_g1 = (
                        "Nahi, asal price ye hai: "
                        if _claimed_g1 is not None
                        and _claimed_g1 != int(float(_p_g1))
                        else ""
                    )
                    _parts_g1.append(_prefix_g1 + _lt(_lang(state), "price_reply", name=_s_g1.name, price=f"{_price_disp(_p_g1)}{_unit_suffix(_s_g1)}"))
                    _extra_g1.append(f"{_s_g1.name} {_p_g1}")
                _reply_g1 = " ".join(_parts_g1)
                _kind_g1: str | None = None
                _po_g1 = pending_offer or {}
                _porder_g1 = state.get("pending_order") or {}
                # Fix38 G (g12): list step par price sawal ka resume
                # slot list hai, confirm nahi — pending_action
                # proposed slot ke liye pre-armed rehta hai, customer
                # ne abhi slot chuna nahi hai.
                _confirm_step_g1 = bool(pending_action) and (
                    not _po_g1
                    or bool(_po_g1.get("confirm_ready"))
                    or str((pending_action or {}).get("tool_name") or "") not in ("book_appointment", "book_multi_appointment")
                )
                if _confirm_step_g1:
                    _summary_g1 = str((pending_action or {}).get("human_summary") or "")
                    _reply_g1 += " " + _lt(_lang(state), "booking_paused", summary=_summary_g1)
                    _kind_g1 = "confirm"
                    _extra_g1.append(_summary_g1)
                elif _po_g1:
                    _reply_g1 += " " + _lt(_lang(state), "resume_slots", name=_po_g1.get('service_name'))
                    _kind_g1 = "slot_list"
                    if _po_g1.get("price_inr"):
                        _extra_g1.append(f"{_po_g1.get('service_name')} {_po_g1.get('price_inr')}")
                elif _porder_g1:
                    _reply_g1 += " " + _lt(_lang(state), "resume_order", total=_price_disp(str(_porder_g1.get('total_inr') or '')))
                    _kind_g1 = "order"
                    _extra_g1.append(f"Total {_porder_g1.get('total_inr')}")
                else:
                    _resume_g1 = _pending_resume_reply(state)
                    if _resume_g1 is not None:
                        _reply_g1 += " " + _resume_g1[0]
                        _kind_g1 = _resume_g1[1]
                        _extra_g1.extend(_resume_g1[2])
                _extra_g1.append(_reply_g1)
                return {
                    "reply": _reply_g1,
                    "tools_ran": tools_ran,
                    "tool_outputs": tool_outputs + _extra_g1,
                    "price_outputs": price_outputs + _extra_g1,
                    "kb_sources": kb_sources,
                    "kb_price_amounts": kb_price_amounts,
                    "tool_events": tool_events,
                    "writes_attempted": writes_attempted,
                    "changes_made": changes_made,
                    "no_change_reason": no_change_reason,
                    "pending_action": pending_action,
                    "pending_offer": pending_offer,
                    "pending_order": state.get("pending_order"),
                    "pending_booking_context": state.get("pending_booking_context"),
                    "discount_context": state.get("discount_context"),
                    "reply_kind": _kind_g1,
                    "pending_booking_service": state.get("pending_booking_service"),
                    "handoff": handoff,
                    "handoff_reason": handoff_reason,
                    "llm_usage": llm_usage,
                }

        # M6 Step 1 Fix 2: unknown add-on (support raasta — price/info
        # sawal ke saath). Known service ka price sach ke saath, add-on
        # par unknown_price handoff (PRD), price invent kabhi nahi.
        detected_ids = [int(i) for i in (state.get("detected_service_ids") or [])]
        addon_name = state.get("unknown_addon")
        if addon_name:
            handoff_res = await execute_tool(
                ctx,
                role="support",
                step_no=step_no,
                tool_name="request_handoff",
                raw_args={
                    "reason": "unknown_price",
                    "summary": f"Unknown add-on service: {addon_name}",
                },
                confirmed=True,
            )
            tools_ran.append("request_handoff")
            tool_events.append(
                {"tool": "request_handoff", "status": "done" if handoff_res.get("ok") else "error", "summary": "unknown_price"}
            )
            if handoff_res.get("ok"):
                changes_made += 1
            price_lines: list[str] = []
            extra_a: list[str] = []
            for svc_a in await _load_live_services(ctx, detected_ids):
                p_a = _svc_price_str(svc_a)
                price_lines.append(_lt(_lang(state), "price_reply", name=svc_a.name, price=f"{_price_disp(p_a)}{_unit_suffix(svc_a)}"))
                extra_a.append(f"{svc_a.name} {p_a}")
            reply_text = (
                (" ".join(price_lines) + " " if price_lines else "")
                + _lt(_lang(state), "unknown_price_text")
            )
            extra_a.append(reply_text)
            return {
                "reply": reply_text,
                "tools_ran": tools_ran,
                "tool_outputs": tool_outputs + extra_a,
                "price_outputs": price_outputs + extra_a,
                "kb_sources": kb_sources,
                "kb_price_amounts": kb_price_amounts,
                "tool_events": tool_events,
                "writes_attempted": writes_attempted + 1,
                "changes_made": changes_made,
                "no_change_reason": no_change_reason,
                "pending_action": pending_action,
                "pending_offer": pending_offer,
                "reply_kind": None,
                "pending_booking_service": None,
                "handoff": True,
                "handoff_reason": "unknown_price",
                "llm_usage": llm_usage,
            }
        # M6 Step 1 Fix 2: known service ka price/info sawal ya akela
        # service naam — deterministic live price + booking offer.
        # ("Keratin kya hota hai?" par booking zabardasti nahi, sirf
        # price + offer; "Keratin" akela aaye to bhi yahi, clarify nahi.)
        info_ask = any(
            w in text_low
            for w in ("kya hota", "kya hai", "kaise hota", "matlab", "hota kya", "क्या होता", "क्या है", "कैसे होता", "मतलब")
        )
        if detected_ids and (
            price_word or info_ask or is_price_question_claim(text_low)
        ):
            svc_rows_i = await _load_live_services(ctx, detected_ids)
            if svc_rows_i:
                parts_i: list[str] = []
                extra_i: list[str] = []
                # HARD-15: "Keratin ka price 2000 hai na?" — live
                # daam sudhar kar bolo, discount flow kabhi nahi.
                _claimed_i = (
                    claimed_price_amount(text_low)
                    if is_price_question_claim(text_low)
                    else None
                )
                for s_i in svc_rows_i:
                    p_i = _svc_price_str(s_i)
                    _prefix_i = ""
                    if _claimed_i is not None and _claimed_i != int(float(p_i)):
                        _prefix_i = (
                            "No, the actual price is this: "
                            if _lang(state) == "en"
                            else "Nahi, asal price ye hai: "
                        )
                    parts_i.append(_prefix_i + _lt(_lang(state), "price_reply", name=(s_i.name or "").strip(), price=f"{_price_disp(p_i)}{_unit_suffix(s_i)}"))
                    extra_i.append(f"{s_i.name} {p_i}")
                reply_text = " ".join(parts_i)
                # Price sawal ("price kya hai") par team wali line faltu
                # hai — more_info sirf asal info sawal par, price par nahi.
                if info_ask and not price_word:
                    reply_text += " " + _lt(_lang(state), "more_info_offer")
                reply_text += " " + _offer_q
                extra_i.append(reply_text)
                return {
                    "reply": reply_text,
                    "tools_ran": tools_ran,
                    "tool_outputs": tool_outputs + extra_i,
                    "price_outputs": price_outputs + extra_i,
                    "kb_sources": kb_sources,
                    "kb_price_amounts": kb_price_amounts,
                    "tool_events": tool_events,
                    "writes_attempted": writes_attempted,
                    "changes_made": changes_made,
                    "no_change_reason": no_change_reason,
                    "pending_action": pending_action,
                    "pending_offer": pending_offer,
                    "reply_kind": None,
                    # Price jawab booking offer karta hai — agla "Haan"
                    # ya din-samay yahi service ki booking aage
                    # badhayega (greeting sawal dobara nahi).
                    "pending_booking_service": {
                        "service_id": int(svc_rows_i[0].id),
                        "service_name": svc_rows_i[0].name,
                        "price_inr": _svc_price_str(svc_rows_i[0]),
                    },
                    "handoff": handoff,
                    "handoff_reason": handoff_reason,
                    "llm_usage": llm_usage,
                }
        if detected_ids and not price_word and not info_ask:
            # Akela service naam (sirf naam + filler shabd): price + offer.
            svc_rows_a = await _load_live_services(ctx, detected_ids)
            residue = text_low
            for s_a in svc_rows_a:
                residue = residue.replace(s_a.name.lower(), " ")
            filler = {"ji", "bhai", "please", "treatment", "ka", "ki", "ke", "hai", "ho", "me", "mein", "aur", "and"}
            leftovers = [w for w in residue.replace("?", " ").split() if w not in filler]
            if svc_rows_a and not leftovers:
                parts_a: list[str] = []
                extra_al: list[str] = []
                for s_a in svc_rows_a:
                    p_al = _svc_price_str(s_a)
                    parts_a.append(f"*{s_a.name}* ka price *{_price_disp(p_al)}*{_unit_suffix(s_a)} hai.")
                    extra_al.append(f"{s_a.name} {p_al}")
                reply_text = " ".join(parts_a) + " " + _offer_q
                extra_al.append(reply_text)
                return {
                    "reply": reply_text,
                    "tools_ran": tools_ran,
                    "tool_outputs": tool_outputs + extra_al,
                    "price_outputs": price_outputs + extra_al,
                    "kb_sources": kb_sources,
                    "kb_price_amounts": kb_price_amounts,
                    "tool_events": tool_events,
                    "writes_attempted": writes_attempted,
                    "changes_made": changes_made,
                    "no_change_reason": no_change_reason,
                    "pending_action": pending_action,
                    "pending_offer": pending_offer,
                    "reply_kind": None,
                    "pending_booking_service": {
                        "service_id": int(svc_rows_a[0].id),
                        "service_name": svc_rows_a[0].name,
                        "price_inr": _svc_price_str(svc_rows_a[0]),
                    },
                    "handoff": handoff,
                    "handoff_reason": handoff_reason,
                    "llm_usage": llm_usage,
                }
        # Group/menu rate ask bina service naam ke: LLM kabhi sirf clarify
        # kar deta hai. Live price list deterministic do (services table truth).
        menu_ask = any(w in text_low for w in ("group", "menu", "list", "sab", "saare", "sare"))
        if price_word and svc_id_guard is None and menu_ask:
            svc_rows = (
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
            if svc_rows:
                parts: list[str] = []
                extra: list[str] = []
                for s in svc_rows:
                    eff = s.offer_price_inr if s.offer_price_inr is not None else s.price_inr
                    p_str = str(int(eff)) if eff == int(eff) else str(eff)
                    parts.append(f"*{s.name}* *{_price_disp(p_str)}*")
                    extra.append(f"{s.name} {p_str}")
                reply_text = (
                    ("Humari services aur rates: " if _is_booking_type else "Humare items aur rates: ")
                    + ", ".join(parts)
                    + (
                        ". Kaunsi service ke liye booking karni hai?"
                        if _is_booking_type
                        else ". Kaunsa item order karna hai?"
                    )
                )
                extra.append(reply_text)
                return {
                    "reply": reply_text,
                    "tools_ran": tools_ran,
                    "tool_outputs": tool_outputs + extra,
                    "price_outputs": price_outputs + extra,
                    "kb_sources": kb_sources,
                    "kb_price_amounts": kb_price_amounts,
                    "tool_events": tool_events,
                    "writes_attempted": writes_attempted,
                    "changes_made": changes_made,
                    "no_change_reason": no_change_reason,
                    "pending_action": pending_action,
                    "pending_offer": pending_offer,
                    "reply_kind": None,
                    "pending_booking_service": None,
                    "handoff": handoff,
                    "handoff_reason": handoff_reason,
                    "llm_usage": llm_usage,
                }
        skip_guard = any(
            w in text_low
            for w in (
                "menu", "list", "group", "sab", "saare", "sare",
                "baje", "timing", "khulta", "khula", "band", "open", "close",
            )
        )
        if price_word and svc_id_guard is None and not skip_guard:
            handoff_res = await execute_tool(
                ctx,
                role="support",
                step_no=step_no,
                tool_name="request_handoff",
                raw_args={
                    "reason": "unknown_price",
                    "summary": (state.get("user_message") or "")[:200],
                },
                confirmed=True,
            )
            tools_ran.append("request_handoff")
            tool_events.append(
                {"tool": "request_handoff", "status": "done" if handoff_res.get("ok") else "error", "summary": "unknown_price"}
            )
            if handoff_res.get("ok"):
                changes_made += 1
            return {
                "reply": _lt(_lang(state), "unknown_price_connect"),
                "reply_kind": None,
                "pending_booking_service": None,
                "tools_ran": tools_ran,
                "tool_outputs": tool_outputs,
                "price_outputs": price_outputs,
                "kb_sources": kb_sources,
                "kb_price_amounts": kb_price_amounts,
                "tool_events": tool_events,
                "writes_attempted": writes_attempted + 1,
                "changes_made": changes_made,
                "no_change_reason": no_change_reason,
                "pending_action": pending_action,
                "pending_offer": pending_offer,
                "handoff": True,
                "handoff_reason": "unknown_price",
                "llm_usage": llm_usage,
            }

        # Audience / unknown-fact guard (26 Dec 2026 incident), LLM
        # loop se PEHLE: ladies/gents sawal ka jawab sirf
        # settings["audience"] fact se; unset ho ya facility sawal
        # ka jawab data me na ho to partial handoff — bot andaze
        # se haan/na kabhi nahi bolega. Known service ka availability
        # sawal ("haircut hota hai kya") yahan nahi rukta, upar wale
        # sach wale raaste use sambhal chuke hote hain.
        _aud_side = detect_audience_question(text_low)
        _unknown_fact = _aud_side is not None or (
            is_availability_question(text_low)
            and svc_id_guard is None
            and not state.get("detected_service_ids")
            and not price_word
            and not skip_guard
            and _specific_service_ask
        )
        if _unknown_fact:
            _reply_key = None
            if _aud_side is not None:
                _settings_row = (
                    await ctx.db.execute(
                        select(Business.settings).where(
                            Business.id == ctx.business_id
                        )
                    )
                ).scalar_one_or_none()
                _reply_key = audience_reply_key(
                    audience_from_settings(_settings_row), _aud_side
                )
            if _reply_key is not None:
                _aud_reply = _lt(_lang(state), _reply_key)
                return {
                    "reply": _aud_reply,
                    "reply_kind": None,
                    "pending_booking_service": None,
                    "tools_ran": tools_ran,
                    "tool_outputs": tool_outputs + [_aud_reply],
                    "price_outputs": price_outputs + [_aud_reply],
                    "kb_sources": kb_sources,
                    "kb_price_amounts": kb_price_amounts,
                    "tool_events": tool_events,
                    "writes_attempted": writes_attempted,
                    "changes_made": changes_made,
                    "no_change_reason": no_change_reason,
                    "pending_action": pending_action,
                    "pending_offer": pending_offer,
                    "handoff": handoff,
                    "handoff_reason": handoff_reason,
                    "llm_usage": llm_usage,
                }
            _question = (state.get("user_message") or "").strip()
            _created = await _create_unknown_fact_handoff(ctx, _question)
            _fact_reply = _lt(_lang(state), "unknown_fact_text")
            return {
                "reply": _fact_reply,
                "reply_kind": None,
                "pending_booking_service": None,
                "tools_ran": tools_ran,
                "tool_outputs": tool_outputs + [_fact_reply],
                "price_outputs": price_outputs + [_fact_reply],
                "kb_sources": kb_sources,
                "kb_price_amounts": kb_price_amounts,
                "tool_events": tool_events,
                "writes_attempted": writes_attempted + (1 if _created else 0),
                "changes_made": changes_made + (1 if _created else 0),
                "no_change_reason": no_change_reason,
                "pending_action": pending_action,
                "pending_offer": pending_offer,
                "handoff": True,
                "handoff_reason": "rag_miss",
                "llm_usage": llm_usage,
            }

    for _ in range(MAX_TOOL_LOOPS):
        t_llm = time.monotonic()
        print(f"{jtag}llm call start role={role}", flush=True)
        try:
            # LLM timeout fallback (27 Dec live job 111): ek call
            # 12s se zyada atke to provider chain 25s wale turn
            # timeout tak kheenchti thi aur customer ko kuch nahi
            # gaya. Cap yahin hai, timeout neeche provider_fail
            # fallback me jata hai, raise nahi hota.
            resp = await asyncio.wait_for(
                llm.generate(
                    system_prompt=system_prompt,
                    messages=convo,
                    tools=tools,
                ),
                timeout=12.0,
            )
            llm_ms = int((time.monotonic() - t_llm) * 1000)
            print(f"{jtag}llm call end provider={resp.provider} status=ok ({llm_ms}ms)", flush=True)
        except Exception as _llm_exc:
            # Timeout bhi provider_fail hai: pehle TimeoutError
            # raise hota tha, turn crash, customer chup. Ab wahi
            # imaandar fallback + handoff jo baaki provider
            # gadbad par jata hai.
            # Provider ki koi bhi gadbad (AllProvidersFailedError ya
            # achanak RuntimeError) turn crash nahi karegi — sach
            # wala handoff jayega, customer khaali haath nahi rahega.
            llm_ms = int((time.monotonic() - t_llm) * 1000)
            print(f"{jtag}llm call end status=error error_class=provider_fail exc={type(_llm_exc).__name__} ({llm_ms}ms)", flush=True)
            # Audit-2: partial handoff — conversation pause nahi
            # hogi, agla booking message phir chalega.
            _pf_created = await _create_provider_fail_handoff(ctx)
            tools_ran.append("request_handoff")
            tool_events.append({"tool": "request_handoff", "status": "done", "summary": "Escalated"})
            if _pf_created:
                changes_made += 1
            return {
                "reply": _lt(_lang(state), "provider_fail"),
                "handoff": True,
                "handoff_reason": "provider_fail",
                "tools_ran": tools_ran,
                "tool_outputs": tool_outputs,
                "tool_events": tool_events,
                "writes_attempted": writes_attempted + 1,
                "changes_made": changes_made,
                "llm_usage": llm_usage,
            }

        llm_usage.append(
            {
                "provider": resp.provider,
                "model": resp.model,
                "input_tokens": resp.input_tokens,
                "output_tokens": resp.output_tokens,
                "latency_ms": resp.latency_ms,
            }
        )

        if not resp.tool_calls:
            reply_text = resp.text or _lt(_lang(state), "greeting")
            if last_closed_offer is not None and last_closed_offer.get("next_open_slots"):
                # Closed day: offer next-open slots WITH price and ask confirmation directly.
                # Store pending_offer + pending_action so a short 'karo'/'haan' next turn books it.
                offer_built = await _build_closed_day_offer(
                    ctx,
                    last_closed_offer,
                    state.get("user_message", ""),
                    step_no,
                    lang=_lang(state),
                )
                if offer_built is not None:
                    tool_outputs.extend(offer_built["extra_outputs"])
                    price_outputs.extend(offer_built["extra_outputs"])
                    reply_text = offer_built["reply"]
                    pending_action = offer_built["pending_action"]
                    pending_offer = offer_built["pending_offer"]
                    loop_reply_kind = "slot_list"
            return {
                "reply": reply_text,
                "tools_ran": tools_ran,
                "tool_outputs": tool_outputs,
                "price_outputs": price_outputs,
                "kb_sources": kb_sources,
                "kb_price_amounts": kb_price_amounts,
                "tool_events": tool_events,
                "writes_attempted": writes_attempted,
                "changes_made": changes_made,
                "no_change_reason": no_change_reason,
                "pending_action": pending_action,
                "pending_offer": pending_offer,
                "reply_kind": loop_reply_kind,
                "pending_booking_service": (
                    None if loop_reply_kind else state.get("pending_booking_service")
                ),
                "handoff": handoff,
                "handoff_reason": handoff_reason,
                "llm_usage": llm_usage,
            }

        for tc in resp.tool_calls:
            if tc.name in _WRITE_TOOLS:
                # Confirm-before-write guard (TRD §8 confirm_node)
                args_copy = dict(tc.arguments)
                if tc.name == "book_appointment":
                    # Idempotency key hamesha server banata hai (booking
                    # pehchan se) — LLM ka diya key do alag bookings par
                    # takra sakta hai aur purani booking ka ID lauta
                    # sakta hai (golden run 1, F1).
                    _svc_k = args_copy.get("service_id")
                    _staff_k = args_copy.get("staff_id")
                    _when_k = str(args_copy.get("starts_at") or "")
                    if _svc_k is not None and _staff_k is not None and _when_k:
                        args_copy["idempotency_key"] = _booking_idem_key(
                            ctx.conversation_id, int(_svc_k), int(_staff_k), _when_k
                        )
                    elif not args_copy.get("idempotency_key"):
                        args_copy["idempotency_key"] = (
                            f"chat-{ctx.conversation_id}-{int(ctx.now.timestamp())}-{step_no}"
                        )
                when_raw = str(args_copy.get("starts_at") or args_copy.get("new_starts_at") or "")
                human_when = when_raw
                parsed_dt = None
                try:
                    if when_raw:
                        parsed_dt = datetime.fromisoformat(when_raw)
                        if parsed_dt.tzinfo is None:
                            parsed_dt = parsed_dt.replace(tzinfo=ZoneInfo("Asia/Kolkata"))
                            if "starts_at" in args_copy:
                                args_copy["starts_at"] = parsed_dt.isoformat()
                            elif "new_starts_at" in args_copy:
                                args_copy["new_starts_at"] = parsed_dt.isoformat()
                        human_when = format_human_datetime(parsed_dt, ctx.now)
                except ValueError:
                    parsed_dt = None
                # Resolve target appointment for cancel/reschedule (server-side, customer-scoped)
                target_appt = None
                if tc.name in ("cancel_appointment", "reschedule_appointment"):
                    raw_appt_id = args_copy.get("appointment_id")
                    if raw_appt_id:
                        cand = await ctx.db.get(Appointment, int(raw_appt_id))
                        if (
                            cand is not None
                            and cand.business_id == ctx.business_id
                            and cand.customer_id == ctx.customer_id
                            and cand.status == "confirmed"
                        ):
                            target_appt = cand
                    if target_appt is None:
                        target_appt = (
                            await ctx.db.execute(
                                select(Appointment)
                                .where(
                                    Appointment.business_id == ctx.business_id,
                                    Appointment.customer_id == ctx.customer_id,
                                    Appointment.status == "confirmed",
                                    Appointment.starts_at >= ctx.now,
                                )
                                .order_by(Appointment.starts_at)
                                .limit(1)
                            )
                        ).scalar_one_or_none()
                    if target_appt is None:
                        return {
                            "reply": "Aapki koi confirmed booking nahi mili. Kya aap nayi booking karna chahenge?",
                            "tools_ran": tools_ran,
                            "tool_outputs": tool_outputs,
                            "tool_events": tool_events,
                            "writes_attempted": writes_attempted,
                            "changes_made": changes_made,
                            "llm_usage": llm_usage,
                        }
                    args_copy["appointment_id"] = target_appt.id
                # Reject past / closed / outside-hours times before asking confirmation;
                # feed the error back so the LLM offers valid slots instead.
                if tc.name in ("book_appointment", "reschedule_appointment") and parsed_dt is not None:
                    invalid_reason = None
                    if parsed_dt <= ctx.now:
                        invalid_reason = "Requested time is in the past"
                    else:
                        staff_id_val = args_copy.get("staff_id") or (target_appt.staff_id if target_appt else None)
                        staff_obj = await ctx.db.get(Staff, int(staff_id_val)) if staff_id_val else None
                        # Audit2 HIGH: dusre business ke staff/service
                        # se duration/hours kabhi nahi — booking
                        # confirm card se pehle hi rukegi.
                        if staff_obj is not None and int(staff_obj.business_id) != int(ctx.business_id):
                            staff_obj = None
                        biz_obj = await ctx.db.get(Business, ctx.business_id)
                        if tc.name == "book_appointment" and staff_id_val and (
                            staff_obj is None or not staff_obj.active
                        ):
                            invalid_reason = "Staff is not available"
                        elif staff_obj is not None and biz_obj is not None:
                            if tc.name == "book_appointment":
                                svc_for_dur = (
                                    await ctx.db.get(Service, int(args_copy.get("service_id")))
                                    if args_copy.get("service_id")
                                    else None
                                )
                                if svc_for_dur is not None and (
                                    int(svc_for_dur.business_id) != int(ctx.business_id)
                                    or svc_for_dur.status != "live"
                                    or not svc_for_dur.active
                                ):
                                    svc_for_dur = None
                                    invalid_reason = "Service is not available"
                                dur_min = svc_for_dur.duration_min if svc_for_dur and svc_for_dur.duration_min else 30
                            else:
                                dur_min = (
                                    int((target_appt.ends_at - target_appt.starts_at).total_seconds() // 60)
                                    if target_appt
                                    else 30
                                )
                            bounds = _day_bounds(staff_obj.working_hours, parsed_dt.date(), biz_obj.timezone)
                            if invalid_reason:
                                pass
                            elif bounds is None:
                                invalid_reason = "Salon is closed on the requested date"
                            elif parsed_dt < bounds[0] or parsed_dt.timestamp() + dur_min * 60 > bounds[1].timestamp():
                                invalid_reason = "Requested time is outside working hours"
                    if invalid_reason:
                        err_payload = {
                            "ok": False,
                            "error_class": "validation",
                            "message": f"{invalid_reason}. Call check_slots and offer valid slots.",
                        }
                        tool_events.append({"tool": tc.name, "status": "error", "summary": invalid_reason})
                        convo.append({"role": "tool", "content": f"{tc.name} -> {json.dumps(err_payload, ensure_ascii=False)}"})
                        continue
                svc_label = ""
                svc_name_only = ""
                svc_id = args_copy.get("service_id") or (target_appt.service_id if target_appt else None)
                if svc_id:
                    svc = await ctx.db.get(Service, int(svc_id))
                    # Audit2 HIGH: label lookup business+live+active
                    # — dusre business/draft/superseded service ka
                    # naam/price confirm card me kabhi leak nahi.
                    if svc is not None and (
                        int(svc.business_id) != int(ctx.business_id)
                        or svc.status != "live"
                        or not svc.active
                    ):
                        svc = None
                    if svc is None and tc.name == "book_appointment":
                        err_payload = {
                            "ok": False,
                            "error_class": "validation",
                            "message": "Service is not available. Call get_live_prices and offer a live service.",
                        }
                        tool_events.append({"tool": tc.name, "status": "error", "summary": "Service is not available"})
                        convo.append({"role": "tool", "content": f"{tc.name} -> {json.dumps(err_payload, ensure_ascii=False)}"})
                        continue
                    if svc is None:
                        svc_name_only = "Service"
                    if svc is not None:
                        svc_name_only = svc.name
                        eff_price = svc.offer_price_inr if svc.offer_price_inr is not None else svc.price_inr
                        price_str = str(int(eff_price)) if eff_price == int(eff_price) else str(eff_price)
                        svc_label = f" {svc.name} ({_price_disp(price_str)})"
                        tool_outputs.append(f"{svc.name} {price_str}")
                        price_outputs.append(f"{svc.name} {price_str}")
                if tc.name == "cancel_appointment" and target_appt is not None:
                    human_summary = (
                        f"Appointment ID {target_appt.id} ({svc_name_only}, "
                        f"{format_human_datetime(target_appt.starts_at, ctx.now)}) ki booking cancel"
                    )
                elif tc.name == "reschedule_appointment" and target_appt is not None:
                    human_summary = (
                        f"Appointment ID {target_appt.id} ({svc_name_only}, "
                        f"{format_human_datetime(target_appt.starts_at, ctx.now)}) ko {human_when} par reschedule"
                    )
                else:
                    human_summary = f"{human_when}{svc_label}".strip()
                pending_action = {
                    "tool_name": tc.name,
                    "arguments": args_copy,
                    "human_summary": human_summary,
                }
                tool_outputs.append(pending_action["human_summary"])
                confirm_msg = (
                    _lt(_lang(state), "confirm_ask", summary=pending_action["human_summary"])
                )
                return {
                    "reply": confirm_msg,
                    "pending_action": pending_action,
                    "pending_offer": None,
                    "reply_kind": "confirm",
                    "pending_booking_service": None,
                    "tools_ran": tools_ran,
                    "tool_outputs": tool_outputs,
                    "price_outputs": price_outputs,
                    "kb_sources": kb_sources,
                    "kb_price_amounts": kb_price_amounts,
                    "tool_events": tool_events,
                    "writes_attempted": writes_attempted,
                    "changes_made": changes_made,
                    "llm_usage": llm_usage,
                }

            result = await execute_tool(
                ctx,
                role=role,
                step_no=step_no,
                tool_name=tc.name,
                raw_args=tc.arguments,
                confirmed=False,
            )
            step_no += 1
            tools_ran.append(tc.name)
            result_str = json.dumps(result, ensure_ascii=False)
            tool_outputs.append(result_str)
            if result.get("human_summary"):
                tool_outputs.append(str(result["human_summary"]))
            if tc.name == "get_live_prices" and result.get("ok"):
                # Services table is the only price truth (M3).
                price_outputs.append(result_str)
                if result.get("human_summary"):
                    price_outputs.append(str(result["human_summary"]))
            if tc.name == "search_kb" and result.get("ok"):
                kb_sources.extend(str(s) for s in result.get("sources", []))
                for chunk in result.get("chunks", []):
                    kb_price_amounts.extend(sorted(extract_price_amounts(str(chunk.get("text", "")))))
            if tc.name == "check_slots" and result.get("ok"):
                # Sticky: only a fresh check_slots result replaces/clears the closed-day offer.
                if _needs_next_day_offer(result):
                    last_closed_offer = {**result, "service_id": tc.arguments.get("service_id")}
                else:
                    last_closed_offer = None
            tool_events.append(
                {
                    "tool": tc.name,
                    "status": "done" if result.get("ok") else "error",
                    "summary": result_str[:120],
                }
            )
            if tc.name == "request_handoff" and result.get("ok"):
                handoff = True
                handoff_reason = tc.arguments.get("reason")
                changes_made += 1
            convo.append({"role": "tool", "content": f"{tc.name} -> {result_str}"})
            if tc.name == "check_slots" and result.get("ok"):
                # Deterministic slot offer (27 Dec live job 111):
                # check_slots ke baad slot list tay hai, use shabdon
                # me badalne ke liye dusra LLM chakkar bekaar tha
                # aur wahi atka. Offer server data se banta hai.
                _offer_in = {**result, "service_id": tc.arguments.get("service_id")}
                _built = None
                if _needs_next_day_offer(result):
                    _built = await _build_closed_day_offer(
                        ctx, _offer_in, state.get("user_message", ""),
                        step_no, lang=_lang(state),
                    )
                elif list(result.get("slots") or []):
                    _built = await _build_open_day_offer(
                        ctx, _offer_in, str(result["slots"][0]),
                        step_no, lang=_lang(state),
                    )
                if _built is not None:
                    tool_outputs.extend(_built["extra_outputs"])
                    price_outputs.extend(_built["extra_outputs"])
                    return {
                        "reply": _built["reply"],
                        "tools_ran": tools_ran,
                        "tool_outputs": tool_outputs,
                        "price_outputs": price_outputs,
                        "kb_sources": kb_sources,
                        "kb_price_amounts": kb_price_amounts,
                        "tool_events": tool_events,
                        "writes_attempted": writes_attempted,
                        "changes_made": changes_made,
                        "no_change_reason": no_change_reason,
                        "pending_action": _built["pending_action"],
                        "pending_offer": _built["pending_offer"],
                        "reply_kind": "slot_list",
                        "pending_booking_service": None,
                        "handoff": handoff,
                        "handoff_reason": handoff_reason,
                        "llm_usage": llm_usage,
                    }

    # Exceeded MAX_TOOL_LOOPS safely
    return {
        "reply": "Abhi process poora nahi ho paaya, kripya thodi der baad try karein ya details bhejein.",
        "tools_ran": tools_ran,
        "tool_outputs": tool_outputs,
        "tool_events": tool_events,
        "writes_attempted": writes_attempted,
        "changes_made": changes_made,
        "no_change_reason": no_change_reason,
        "llm_usage": llm_usage,
    }


async def _a2_do_kaam_prefix(
    state: AgentState, ctx: ToolContext
) -> tuple[str, list[str], int]:
    """Audit-3 B do-kaam ek message: dusra kaam prefix me.

    Timing/address sawal + booking, unknown service + known
    service ("massage aur haircut karwana hai"), implicit
    reschedule + price sawal — pehle ek hissa chupchaap gir
    jata tha. Prefix data se banta hai (opening_hours/address/
    live services), invent kabhi nahi; booking/reschedule asal
    raasta andar waisa hi chalta hai aur jawab ke aage judta hai.
    Return: (prefix, grounding_sources, writes_attempted,
    unknown_price_handoff_flag).
    """
    msg = state.get("user_message", "") or ""
    if (
        state.get("slot_tap_id")
        or state.get("service_tap_id")
        or state.get("booking_tap_id")
    ):
        return "", [], 0, False
    detected = [int(i) for i in (state.get("detected_service_ids") or [])]
    implicit = is_implicit_reschedule_request(msg)
    booking_part = (
        implicit
        or is_booking_request_text(msg)
        or _explicit_appointment_change(msg)
    )
    parts: list[str] = []
    sources: list[str] = []
    writes = 0
    unknown_price_handoff = False

    # Timing/address + booking.
    if booking_part and (
        is_timing_question(msg) or is_address_question(msg)
    ):
        biz = await ctx.db.get(Business, ctx.business_id)
        missing = False
        if is_timing_question(msg):
            hours_line = format_opening_hours(
                biz.opening_hours if biz else None
            )
            if hours_line:
                parts.append(hours_line)
                sources.append(hours_line)
            else:
                missing = True
        if is_address_question(msg):
            addr = str(
                ((biz.settings or {}).get("address") or "") if biz else ""
            ).strip()
            if addr:
                parts.append(f"Humara address hai: *{addr}*.")
                sources.append(addr)
            else:
                missing = True
        if missing:
            created = await _create_unknown_fact_handoff(ctx, msg.strip())
            writes += 1 if created else 0
            parts.append(
                "Maafi, timing/address ki pakki jaankari mere paas "
                "nahi hai — maine team ko bhej diya hai."
            )

    # Unknown service + known service: known ki booking chalegi,
    # unknown saaf mana hoga, chupchaap girega nahi. Unknown
    # add-on wala purana raasta (unknown_addon) khud jawab deta
    # hai, wahan prefix dohra nahi hoga.
    if (
        ctx.business_type == "salon"
        and detected
        and not state.get("unknown_addon")
        and (
            is_booking_request_text(msg)
            or is_price_question(msg)
            or is_price_question_claim(msg)
        )
        and unknown_salon_service(msg, [])
    ):
        live_rows = (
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
        live_names = [s.name for s in live_rows if s.name]
        unknown_svc = unknown_salon_service(msg, live_names)
        if unknown_svc:
            _unknown_part = (
                f"Maafi, *{unknown_svc}* service humare yahan "
                "available nahi hai."
            )
            # NA-02: known booking ke saath unknown ka price bhi
            # poochha ho to partial handoff — booking chalti
            # rahegi, team unknown price ka jawab degi.
            if is_price_question(msg) or is_price_question_claim(msg):
                _created_pre = await _create_unknown_price_handoff(
                    ctx, unknown_svc
                )
                writes += 1 if _created_pre else 0
                unknown_price_handoff = True
                _unknown_part += (
                    " Maine team ko bhej diya hai — wo iski "
                    "pakki jaankari de degi."
                )
            parts.append(_unknown_part)
            sources.extend(live_names + [unknown_svc])

    # Implicit reschedule + price sawal: price live list se.
    if implicit and detected and is_price_question(msg):
        live_rows = (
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
        for svc in live_rows:
            if int(svc.id) in detected:
                price_str = _svc_price_str(svc)
                parts.append(
                    _lt(
                        _lang(state), "price_reply",
                        name=svc.name,
                        price=f"{_price_disp(price_str)}"
                        f"{_unit_suffix(svc)}",
                    )
                )
                sources.append(f"{svc.name} {price_str}")

    return " ".join(parts), sources, writes, unknown_price_handoff


async def _run_tool_loop(
    state: AgentState,
    *,
    role: str,
    llm: LLMProvider,
    ctx: ToolContext,
) -> AgentState:
    """Do-kaam prefix jodkar asal tool loop chalao (Audit-3 B)."""
    if role != "booking":
        return await _run_tool_loop_inner(
            state, role=role, llm=llm, ctx=ctx
        )
    prefix, sources, prefix_writes, prefix_handoff = (
        await _a2_do_kaam_prefix(state, ctx)
    )
    result = await _run_tool_loop_inner(state, role=role, llm=llm, ctx=ctx)
    if prefix and result.get("reply"):
        result = {
            **result,
            "reply": f"{prefix} {result['reply']}",
            "tool_outputs": list(result.get("tool_outputs") or [])
            + sources + [prefix],
            "price_outputs": list(result.get("price_outputs") or [])
            + sources + [prefix],
            "writes_attempted": int(result.get("writes_attempted") or 0)
            + prefix_writes,
            "changes_made": int(result.get("changes_made") or 0)
            + prefix_writes,
            "handoff": bool(result.get("handoff")) or prefix_handoff,
            "handoff_reason": (
                "unknown_price" if prefix_handoff
                else result.get("handoff_reason")
            ),
        }
    return result


async def booking_node(state: AgentState, *, llm: LLMProvider, ctx: ToolContext) -> AgentState:
    return await _run_tool_loop(state, role="booking", llm=llm, ctx=ctx)


async def support_node(state: AgentState, *, llm: LLMProvider, ctx: ToolContext) -> AgentState:
    return await _run_tool_loop(state, role="support", llm=llm, ctx=ctx)


async def _booking_enrichment(
    ctx: ToolContext, state: AgentState, appointment_id: int, *, cancelled: bool = False
) -> tuple[str, str] | None:
    """UX fix 4: confirmation ke liye business + staff naam (DB sach).

    Return (reply_suffix, grounding_source) ya None jab dono naam
    na milein. Staff naam appointment row se aata hai — pending
    args par bharosa nahi (LLM-shaped ho sakte hain). Naam me
    digit ho ("Studio 24") to source grounding ko sach deta hai.
    """
    appt = await ctx.db.get(Appointment, int(appointment_id))
    # G5: dusre customer ki booking ka staff naam yahan kabhi
    # nahi aayega — enrichment sirf apni booking par.
    if appt is not None and int(appt.customer_id) != int(ctx.customer_id):
        return None
    staff_name = ""
    if appt is not None and appt.staff_id:
        staff_row = await ctx.db.get(Staff, int(appt.staff_id))
        staff_name = str(staff_row.name) if staff_row and staff_row.name else ""
    biz_name = str(state.get("business_name") or "").strip()
    if not biz_name:
        biz_row = await ctx.db.get(Business, int(ctx.business_id))
        biz_name = str(biz_row.name) if biz_row and biz_row.name else ""
    _lang_en = _lang(state)
    extra = ""
    if biz_name:
        extra += _lt(_lang_en, "enrich_biz", name=biz_name)
    if staff_name:
        extra += _lt(_lang_en, "enrich_staff", name=staff_name)
    if not extra:
        return None
    if cancelled:
        return (
            _lt(_lang_en, "booking_enrichment_cancelled", extra=extra),
            f"staff {staff_name} business {biz_name}",
        )
    return (
        _lt(_lang_en, "booking_enrichment", extra=extra),
        f"staff {staff_name} business {biz_name}",
    )


async def _confirm_multi_booking(
    ctx: ToolContext, state: AgentState, pending: dict[str, Any], step_no: int
) -> dict[str, Any]:
    """F-7 confirm: book_multi_appointment se back-to-back bookings.

    Ek transaction (WS-A): koi ek segment fail (SlotTaken) to koi
    booking nahi banti — customer ko naye multi slots milte hain
    (slot-taken raasta). Staff wahi jo offer me pakka hua tha,
    saari services ke liye. Buffer segments ke beech nahi lagta
    (continuous session) — kul samay services ka jod hi hai.
    """
    from app.services.booking import book_multi_appointment

    args = dict(pending.get("arguments") or {})
    service_ids = _clean_service_ids(args.get("service_ids"))
    staff_id = _safe_int_id(args.get("staff_id"))
    starts_dt = _iso_to_ist_dt(args.get("starts_at"))
    tools_ran = list(state.get("tools_ran", []))
    tool_outputs = list(state.get("tool_outputs", []))
    price_outputs = list(state.get("price_outputs", []))
    tool_events = list(state.get("tool_events", []))

    def _fail(reply: str, *, pending_action=None, pending_offer=None, context=None, reply_kind=None, extra=None):
        extra = list(extra or [])
        return {
            "reply": reply,
            "pending_action": pending_action,
            "pending_offer": pending_offer,
            "pending_booking_context": context,
            "pending_booking_service": None,
            "discount_context": None,
            "reply_kind": reply_kind,
            "tools_ran": tools_ran,
            "tool_outputs": tool_outputs + extra,
            "price_outputs": price_outputs + extra,
            "kb_sources": list(state.get("kb_sources", [])),
            "kb_price_amounts": list(state.get("kb_price_amounts", [])),
            "tool_events": tool_events,
            "writes_attempted": int(state.get("writes_attempted", 0)) + 1,
            "changes_made": int(state.get("changes_made", 0)),
            "no_change_reason": "SLOT_FULL",
        }

    services = await _load_live_services(ctx, service_ids)
    staff_row = await ctx.db.get(Staff, int(staff_id)) if staff_id else None
    if (
        len(services) < 2
        or len(services) != len(service_ids)
        or staff_row is None
        or int(staff_row.business_id) != int(ctx.business_id)
        or not staff_row.active
        or starts_dt is None
    ):
        live_ids = [int(s.id) for s in services]
        ctx_fail = _draft_context(services) if services else None
        return _fail(
            "Maafi, in services me se ek ab available nahi hai. "
            "Koi aur service ya samay bata dijiye?",
            context=ctx_fail,
            extra=["Maafi, in services me se ek ab available nahi hai."],
        )
    total_str, _dur, names = _multi_totals(services)
    # Matrixfix: multi discount ka kul discount server state
    # (discount_context) se jayega — snapshot har segment par
    # hissa-baant kar lagega, kul final price wahi rahega jo
    # card par dikha tha.
    _dc_m = state.get("discount_context") or {}
    _total_discount_m = 0
    if (
        _dc_m.get("final_price_inr") is not None
        and set(_clean_service_ids(_dc_m.get("service_ids"))) == set(service_ids)
    ):
        _total_discount_m = max(0, int(_dc_m.get("discount_inr") or 0))
    try:
        appts = await book_multi_appointment(
            ctx.db,
            business_id=ctx.business_id,
            customer_id=ctx.customer_id,
            items=[(int(s.id), int(staff_id)) for s in services],
            starts_at=starts_dt,
            idempotency_key=str(args.get("idempotency_key") or _multi_idem_key(
                ctx.conversation_id, service_ids, int(staff_id), starts_dt.isoformat()
            )),
            confirmed=True,
            now=ctx.now,
            total_discount_inr=_total_discount_m,
        )
    except (SlotTakenError, BookingError) as exc:
        # Slot gaya / samay invalid: koi booking nahi bani — naye
        # multi slots offer karo (slot-taken raasta).
        lead = (
            "Maafi, wo slot abhi bhar gaya hai. "
            if isinstance(exc, SlotTakenError)
            else "Ye time available nahi hai. "
        )
        check = await execute_tool(
            ctx, role="booking", step_no=step_no, tool_name="check_slots",
            raw_args={
                "service_id": int(services[0].id),
                "target_date": starts_dt.date().isoformat(),
                "staff_id": int(staff_id),
            },
            confirmed=False,
        )
        tools_ran.append("check_slots")
        tool_outputs.append(json.dumps(check, ensure_ascii=False))
        if check.get("human_summary"):
            tool_outputs.append(str(check["human_summary"]))
        tool_events.append({"tool": "check_slots", "status": "done" if check.get("ok") else "error", "summary": "multi confirm alternatives"})
        _dur_total = sum(int(s.duration_min or 0) for s in services)
        if check.get("ok") and check.get("slots"):
            filt = await _filter_multi_slots(
                ctx, list(check.get("slots") or []),
                first_service_id=int(services[0].id),
                staff_id=int(staff_id), total_duration=_dur_total,
            )
            if filt:
                pick = next(
                    (i for i in filt if (_iso_to_ist_dt(i) or starts_dt) >= starts_dt),
                    filt[-1],
                )
                built = await _build_multi_open_day_offer(
                    ctx,
                    {**check, "service_id": int(services[0].id), "service_ids": service_ids, "staff_id": int(staff_id), "slots": filt},
                    pick, step_no + 1, lead_text=lead, lang=_lang(state),
                )
                if built is not None:
                    return _fail(
                        built["reply"],
                        pending_action=built["pending_action"],
                        pending_offer=built["pending_offer"],
                        reply_kind="slot_list",
                        extra=built["extra_outputs"],
                    )
        if check.get("ok") and _needs_next_day_offer(check) and check.get("next_open_slots"):
            filt = await _filter_multi_slots(
                ctx, list(check.get("next_open_slots") or []),
                first_service_id=int(services[0].id),
                staff_id=int(staff_id), total_duration=_dur_total,
            )
            if filt:
                built = await _build_multi_closed_day_offer(
                    ctx,
                    {**check, "service_id": int(services[0].id), "service_ids": service_ids, "staff_id": int(staff_id), "next_open_slots": filt},
                    state.get("user_message", ""), step_no + 1, lead_text=lead, lang=_lang(state),
                )
                if built is not None:
                    return _fail(
                        built["reply"],
                        pending_action=built["pending_action"],
                        pending_offer=built["pending_offer"],
                        reply_kind="slot_list",
                        extra=built["extra_outputs"],
                    )
        reply_f = lead + "Koi aur din ya samay bata dijiye? Main naye slots check kar deta hoon."
        return _fail(
            reply_f,
            context=_draft_context(services, date_iso=starts_dt.date().isoformat()),
            extra=[reply_f],
        )

    tools_ran.append("book_multi_appointment")
    tool_events.append(
        {"tool": "book_multi_appointment", "status": "done", "summary": f"ids={[int(a.id) for a in appts]}"}
    )
    human_summary = str(pending.get("human_summary") or "")
    id_lines = " · ".join(
        f"*{s.name}* *Appointment ID: {int(a.id)}*"
        for s, a in zip(services, appts)
    )
    reply = f"Booking confirm ho gayi! {human_summary} — {id_lines}."
    extra = [f"Appointment ID {int(a.id)}" for a in appts]
    extra += [f"{s.name} {_svc_price_str(s)}" for s in services]
    extra.append(f"Total {total_str}")
    if human_summary:
        extra.append(human_summary)
    _enrich_m = await _booking_enrichment(ctx, state, int(appts[0].id)) if appts else None
    if _enrich_m:
        reply += _enrich_m[0]
        extra.append(_enrich_m[1])
    reply += " Cancel ya time badalne ke liye 'cancel' / 'reschedule' likh dein."
    extra.append(reply)
    return {
        "reply": reply,
        "pending_action": None,
        "pending_offer": None,
        "reply_kind": None,
        "pending_booking_service": None,
        "approval_switch_service": None,
        "discount_context": None,
        "pending_booking_context": None,
        "tools_ran": tools_ran,
        "tool_outputs": tool_outputs + extra,
        "price_outputs": price_outputs + extra,
        "kb_sources": list(state.get("kb_sources", [])),
        "kb_price_amounts": list(state.get("kb_price_amounts", [])),
        "tool_events": tool_events,
        "writes_attempted": int(state.get("writes_attempted", 0)) + 1,
        "changes_made": int(state.get("changes_made", 0)) + max(1, len(appts)),
    }


async def confirm_node(state: AgentState, *, ctx: ToolContext) -> AgentState:
    pending = state.get("pending_action")
    if not pending:
        # Fix8 (g_haan_retap): pending action nahi hai par
        # customer purana Haan dobara daba raha hai — booking
        # pehle hi pakki hai to wahi Appointment ID ke saath
        # already-booked jawab (dusri booking/slot list kabhi
        # nahi). Koi booking na ho to safe clarify. Active
        # choice/slot-list step chal raha ho to pehle wahi
        # resume hoga — already-booked use nahi katega.
        _ctx_c = state.get("pending_booking_context") or {}
        # Fix5-A3: resume se pehle already-booked sach. Booking
        # pakki hone ke baad pending_offer residue reh jaye to
        # purana kram resume ko pehle chala kar wahi slot list
        # dobara bhej deta tha — re-tap par "pehle hi confirm"
        # kabhi aata hi nahi tha. History me kharch ho chuki
        # confirmation ho aur DB me wahi booking ab bhi
        # confirmed+upcoming ho to already-booked hi sach hai
        # (offer residue saaf). Fresh list-step Haan par
        # history me confirmation hoti hi nahi, isliye resume
        # waisa hi chalta hai.
        _stale_id_c = _stale_confirm_appointment_id(state.get("messages"))
        if (
            _stale_id_c is not None
            and ctx.business_type in BOOKING_BUSINESS_TYPES
            and str(_ctx_c.get("kind") or "")
            not in ("staff_choice", "booking_choice", "reschedule_target", "addon_choice")
        ):
            _cand_c = await ctx.db.get(Appointment, int(_stale_id_c))
            if (
                _cand_c is not None
                and int(_cand_c.customer_id) == int(ctx.customer_id)
                and int(_cand_c.business_id) == int(ctx.business_id)
                and _cand_c.status == "confirmed"
                and _cand_c.starts_at >= ctx.now
            ):
                _svc_c = await ctx.db.get(Service, int(_cand_c.service_id))
                _name_c = (
                    _svc_c.name
                    if _svc_c and int(_svc_c.business_id) == int(ctx.business_id)
                    else "Service"
                )
                _when_c = format_human_datetime(_cand_c.starts_at, ctx.now)
                _reply_c = (
                    f"Aapki booking pehle hi confirm hai — *{_name_c}* "
                    f"*{_when_c}* par pehle hi pakki hai. "
                    f"*Appointment ID: {int(_cand_c.id)}*."
                )
                _enrich_cc = await _booking_enrichment(ctx, state, int(_cand_c.id))
                _src_c = [
                    f"Appointment ID {int(_cand_c.id)}",
                    f"{_name_c} {_when_c}",
                ]
                if _enrich_cc:
                    _reply_c += _enrich_cc[0]
                    _src_c.append(_enrich_cc[1])
                _reply_c += _lt(_lang(state), "cancel_hint")
                _src_c.append(_reply_c)
                return {
                    "reply": _reply_c,
                    "reply_kind": None,
                    "pending_action": None,
                    "pending_offer": None,
                    "pending_booking_context": None,
                    "pending_booking_service": None,
                    "tool_outputs": list(state.get("tool_outputs", [])) + _src_c,
                    "price_outputs": list(state.get("price_outputs", [])) + _src_c,
                    "tools_ran": list(state.get("tools_ran", [])),
                    "tool_events": list(state.get("tool_events", [])),
                    "writes_attempted": int(state.get("writes_attempted", 0)),
                    "changes_made": int(state.get("changes_made", 0)),
                }
        # Matrix 2026-12-21: picker context (service list) / marker /
        # order par bhi resume — pehle sirf offer/choice-kind
        # context resume hota tha, service-list par "haan"/"ok"
        # dead-end jawab ("Abhi koi pending action nahi hai") deta
        # tha aur list dobara nahi aati thi. _pending_resume_reply
        # khud tay karta hai ki resume banta hai ya nahi.
        if (
            state.get("pending_offer")
            or state.get("pending_booking_context")
            or state.get("pending_booking_service")
            or state.get("pending_order")
            or str(_ctx_c.get("kind") or "") in (
                "staff_choice",
                "booking_choice",
                "reschedule_target",
            )
        ):
            _resume_c = _pending_resume_reply(state)
            if _resume_c is not None:
                _r_c, _k_c, _src_c = _resume_c
                return {
                    "reply": _r_c,
                    "reply_kind": _k_c,
                    "pending_action": state.get("pending_action"),
                    "pending_offer": state.get("pending_offer"),
                    "pending_order": state.get("pending_order"),
                    "pending_booking_context": state.get("pending_booking_context"),
                    "pending_booking_service": state.get("pending_booking_service"),
                    "tool_outputs": list(state.get("tool_outputs", [])) + list(_src_c),
                    "price_outputs": list(state.get("price_outputs", [])) + list(_src_c),
                    "tools_ran": list(state.get("tools_ran", [])),
                    "tool_events": list(state.get("tool_events", [])),
                    "writes_attempted": int(state.get("writes_attempted", 0)),
                    "changes_made": int(state.get("changes_made", 0)),
                }
        _stale_appt_c = None
        if ctx.business_type in BOOKING_BUSINESS_TYPES:
            _stale_appt_c = (
                await ctx.db.execute(
                    select(Appointment)
                    .where(
                        Appointment.business_id == ctx.business_id,
                        Appointment.customer_id == ctx.customer_id,
                        Appointment.status == "confirmed",
                        Appointment.starts_at >= ctx.now,
                    )
                    .order_by(Appointment.id.desc())
                    .limit(1)
                )
            ).scalars().first()
        if _stale_appt_c is not None:
            _stale_svc_c = await ctx.db.get(Service, int(_stale_appt_c.service_id))
            _stale_name_c = (
                _stale_svc_c.name
                if _stale_svc_c
                and int(_stale_svc_c.business_id) == int(ctx.business_id)
                else "Service"
            )
            _stale_when_c = format_human_datetime(_stale_appt_c.starts_at, ctx.now)
            _stale_reply_c = (
                f"Aapki booking pehle hi confirm hai — *{_stale_name_c}* "
                f"*{_stale_when_c}* par pehle hi pakki hai. "
                f"*Appointment ID: {int(_stale_appt_c.id)}*."
            )
            _enrich_sc = await _booking_enrichment(ctx, state, int(_stale_appt_c.id))
            _stale_src_c = [
                f"Appointment ID {int(_stale_appt_c.id)}",
                f"{_stale_name_c} {_stale_when_c}",
            ]
            if _enrich_sc:
                _stale_reply_c += _enrich_sc[0]
                _stale_src_c.append(_enrich_sc[1])
            _stale_reply_c += _lt(_lang(state), "cancel_hint")
            _stale_src_c.append(_stale_reply_c)
            return {
                "reply": _stale_reply_c,
                "reply_kind": None,
                "pending_action": None,
                "pending_offer": None,
                "pending_booking_context": None,
                "pending_booking_service": None,
                "tool_outputs": list(state.get("tool_outputs", [])) + _stale_src_c,
                "price_outputs": list(state.get("price_outputs", [])) + _stale_src_c,
                "tools_ran": list(state.get("tools_ran", [])),
                "tool_events": list(state.get("tool_events", [])),
                "writes_attempted": int(state.get("writes_attempted", 0)),
                "changes_made": int(state.get("changes_made", 0)),
            }
        return {"reply": "Abhi koi pending action nahi hai.", "reply_kind": None}

    tool_name = pending["tool_name"]
    args = pending["arguments"]
    step_no = len(state.get("tools_ran", [])) + 1
    # Audit2: confirm par service isi business ki live+active
    # pakki karo — pending state (checkpoint) me dusre business
    # ki ya draft/superseded service_id ho to booking tool tak
    # jayegi hi nahi, naam/price bhi leak nahi hoga.
    _svc_confirm_id = (
        _safe_int_id(args.get("service_id"))
        if tool_name == "book_appointment"
        else None
    )
    if tool_name == "book_appointment":
        _svc_confirm = (
            await ctx.db.get(Service, _svc_confirm_id) if _svc_confirm_id else None
        )
        if (
            _svc_confirm is None
            or int(_svc_confirm.business_id) != int(ctx.business_id)
            or _svc_confirm.status != "live"
            or not _svc_confirm.active
        ):
            return {
                "reply": "Maafi, ye service abhi uplabdh nahi hai. Koi aur service bata dijiye?",
                "reply_kind": None,
                "pending_action": None,
                "pending_offer": None,
                "pending_booking_context": None,
                "pending_booking_service": None,
                "tool_outputs": list(state.get("tool_outputs", [])),
                "price_outputs": list(state.get("price_outputs", [])),
                "tools_ran": list(state.get("tools_ran", [])),
                "tool_events": list(state.get("tool_events", [])),
                "writes_attempted": int(state.get("writes_attempted", 0)),
                "changes_made": int(state.get("changes_made", 0)),
            }
    # F-7: multi confirm registry tool se nahi — seedha WS-A ke
    # book_multi_appointment se (ek transaction, dono IDs reply me).
    if tool_name == "book_multi_appointment":
        return await _confirm_multi_booking(ctx, state, pending, step_no)
    # Q49: booking par asal charged price ka snapshot server
    # state se jayega (discount_context — LLM args se kabhi
    # nahi). Service match na ho ya final price na ho to
    # snapshot None = live service price.
    _price_snapshot: tuple[int, int] | None = None
    if tool_name == "book_appointment":
        _dc_c = state.get("discount_context") or {}
        if (
            _dc_c.get("final_price_inr") is not None
            and int(_dc_c.get("service_id") or 0) == int(args.get("service_id") or 0)
        ):
            _price_snapshot = (
                int(_dc_c["final_price_inr"]),
                int(_dc_c.get("discount_inr") or 0),
            )
    result = await execute_tool(
        ctx,
        role="booking",
        step_no=step_no,
        tool_name=tool_name,
        raw_args=args,
        confirmed=True,
        price_snapshot=_price_snapshot,
    )
    tools_ran = list(state.get("tools_ran", [])) + [tool_name]
    tool_outputs = list(state.get("tool_outputs", [])) + [json.dumps(result, ensure_ascii=False)]
    tool_events = list(state.get("tool_events", [])) + [
        {
            "tool": tool_name,
            "status": "done" if result.get("ok") else "error",
            "summary": f"id={result.get('appointment_id', '')}",
        }
    ]
    if result.get("ok") and result.get("verified"):
        # Lead converted: booking pakki ho gayi, lead list se hate.
        if tool_name == "book_appointment":
            try:
                from app.services.leads import convert_open_leads

                await convert_open_leads(
                    ctx.db, customer_id=ctx.customer_id)
            except Exception:
                await ctx.db.rollback()
        human_summary = pending.get("human_summary") or "" 
        _lang_c = _lang(state)
        _done_key = {
            "cancel_appointment": "cancel_done",
            "reschedule_appointment": "reschedule_done",
        }.get(tool_name, "booking_done")
        price_outputs = list(state.get("price_outputs", [])) + [json.dumps(result, ensure_ascii=False)]
        if human_summary:
            tool_outputs.append(human_summary)
            price_outputs.append(human_summary)
            reply = _lt(
                _lang_c, _done_key,
                summary=human_summary, id=result["appointment_id"],
            )
        else:
            reply = _lt(
                _lang_c, f"{_done_key}_plain", id=result["appointment_id"]
            )
        # Area C contract: reschedule noop (wahi samay) aur cancel
        # already_cancelled par sach wala jawab, jhootha badlaav nahi.
        if result.get("noop") or result.get("already_at_requested_slot"):
            reply = _lt(_lang_c, "booking_noop", id=result["appointment_id"])
        elif result.get("already_cancelled"):
            reply = _lt(_lang_c, "already_cancelled", id=result["appointment_id"])
        # UX fix 4 (phone proof): confirmation me business naam,
        # staff naam aur cancel/reschedule hint — customer ko
        # pakka pata chale kahan, kis ke saath, aur badlaav kaise
        # kare. Naam DB sach se (appointment -> staff row; business
        # naam state se), sources me jod kar grounding-safe.
        # Cancel par hint nahi (booking bachi hi nahi); noop
        # reschedule par bhi naam+hint (booking zinda hai).
        _enrich_c = await _booking_enrichment(
            ctx,
            state,
            int(result["appointment_id"]),
            cancelled=tool_name == "cancel_appointment",
        )
        if _enrich_c:
            reply += _enrich_c[0]
            tool_outputs.append(_enrich_c[1])
            price_outputs.append(_enrich_c[1])
        if tool_name in ("book_appointment", "reschedule_appointment"):
            reply += _lt(_lang_c, "cancel_hint")
        # G6 combined: cancel ke baad nayi booking ka confirm card
        # (dono badlaav ek hi card me dikhe the; nayi booking apne
        # Haan Confirm par hi banti hai).
        _then_book = pending.get("then_book") or {}
        if tool_name == "cancel_appointment" and _then_book.get("service_id") and _then_book.get("starts_at"):
            _tb_dt = datetime.fromisoformat(str(_then_book["starts_at"]))
            _tb_check = await execute_tool(ctx, role="booking", step_no=step_no + 1, tool_name="check_slots", raw_args={"service_id": int(_then_book["service_id"]), "target_date": _tb_dt.astimezone(IST).date().isoformat()}, confirmed=False)
            tools_ran.append("check_slots")
            tool_outputs.append(json.dumps(_tb_check, ensure_ascii=False))
            if _tb_check.get("human_summary"):
                tool_outputs.append(str(_tb_check["human_summary"]))
            tool_events.append({"tool": "check_slots", "status": "done" if _tb_check.get("ok") else "error", "summary": "then_book slots"})
            _tb_free = list(_tb_check.get("slots") or []) if _tb_check.get("ok") else []
            _tb_pick = next((i for i in _tb_free if datetime.fromisoformat(i).astimezone(IST) == _tb_dt.astimezone(IST)), None)
            if _tb_pick is None and _tb_free:
                _tb_pick = _tb_free[0]
            if _tb_pick is not None:
                _tb_built = await _build_open_day_offer(ctx, {**_tb_check, "service_id": int(_then_book["service_id"])}, _tb_pick, step_no + 2, lead_text=reply + " Ab nayi booking: ", lang=_lang(state))
                if _tb_built is not None:
                    _tb_built["pending_offer"] = {
                        **_tb_built["pending_offer"],
                        "confirm_ready": True,
                    }
                    return {
                        "reply": _tb_built["reply"],
                        "pending_action": _tb_built["pending_action"],
                        "pending_offer": _tb_built["pending_offer"],
                        "reply_kind": "confirm",
                        "pending_booking_service": None,
                        "discount_context": None,
                        "pending_booking_context": None,
                        "tools_ran": tools_ran,
                        "tool_outputs": tool_outputs + _tb_built["extra_outputs"],
                        "price_outputs": price_outputs + _tb_built["extra_outputs"],
                        "kb_sources": list(state.get("kb_sources", [])),
                        "kb_price_amounts": list(state.get("kb_price_amounts", [])),
                        "tool_events": tool_events,
                        "writes_attempted": int(state.get("writes_attempted", 0)) + 1,
                        "changes_made": int(state.get("changes_made", 0)) + 1,
                    }
            reply = reply + " Nayi booking ke liye us din slots nahi mile — koi aur din bata dijiye?"
        return {
            "reply": reply,
            "pending_action": None,
            "pending_offer": None,
            "reply_kind": None,
            "pending_booking_service": None,
            "approval_switch_service": None,
            # M6 Step 3: booking pakki hote hi discount context khatm —
            # purana discount agli booking par apne aap nahi lagega.
            "discount_context": None,
            "pending_booking_context": None,
            "tools_ran": tools_ran,
            "tool_outputs": tool_outputs,
            "price_outputs": price_outputs,
            "kb_sources": list(state.get("kb_sources", [])),
            "kb_price_amounts": list(state.get("kb_price_amounts", [])),
            "tool_events": tool_events,
            "writes_attempted": int(state.get("writes_attempted", 0)) + 1,
            "changes_made": int(state.get("changes_made", 0)) + 1,
        }

    err_cls = result.get("error_class")
    err_msg = str(result.get("message", ""))
    no_change_reason = "SLOT_FULL" if err_cls == "slot_taken" else None
    reply = f"Action complete nahi ho paaya: {err_msg or 'error'}"
    offer_alternatives = tool_name in ("book_appointment", "reschedule_appointment") and (
        err_cls == "slot_taken"
        or err_cls in ("horizon_exceeded", "past_date")
        or (err_cls == "validation" and any(k in err_msg.lower() for k in ("past", "outside working hours", "closed")))
    )
    if offer_alternatives:
        # Offer real alternative slots from check_slots instead of a dead-end reply.
        alt_service_id = args.get("service_id")
        alt_staff_id = args.get("staff_id")
        alt_when_raw = str(args.get("starts_at") or args.get("new_starts_at") or "")
        if (alt_service_id is None or alt_staff_id is None) and args.get("appointment_id"):
            appt_row = await ctx.db.get(Appointment, int(args["appointment_id"]))
            # G5: dusre customer ki booking se service/staff kabhi
            # nahi — sirf apni booking ka sach chalega.
            if appt_row is not None and int(appt_row.customer_id) == int(ctx.customer_id):
                alt_service_id = alt_service_id or appt_row.service_id
                alt_staff_id = alt_staff_id or appt_row.staff_id
        try:
            alt_date = datetime.fromisoformat(alt_when_raw).date() if alt_when_raw else None
        except ValueError:
            alt_date = None
        if alt_service_id and alt_date:
            alt_args: dict[str, Any] = {"service_id": int(alt_service_id), "target_date": alt_date.isoformat()}
            if alt_staff_id:
                alt_args["staff_id"] = int(alt_staff_id)
            alt = await execute_tool(
                ctx,
                role="booking",
                step_no=step_no + 1,
                tool_name="check_slots",
                raw_args=alt_args,
                confirmed=False,
            )
            tools_ran.append("check_slots")
            tool_outputs.append(json.dumps(alt, ensure_ascii=False))
            if alt.get("human_summary"):
                tool_outputs.append(str(alt["human_summary"]))
            tool_events.append(
                {"tool": "check_slots", "status": "done" if alt.get("ok") else "error", "summary": "alternatives"}
            )
            # Door ki date par wajah horizon hai, slot bhara nahi.
            lead = (
                "Ye slot abhi book ho chuka hai."
                if err_cls == "slot_taken"
                else horizon_reply(
                    str(alt.get("human_date") or ""),
                    result.get("horizon_days") or alt.get("horizon_days"),
                )
                if err_cls == "horizon_exceeded"
                else "Ye time available nahi hai."
            )
            if alt.get("ok") and alt.get("human_slots"):
                reply = (
                    f"{lead} *{alt.get('human_date', '')}* ko ye slots khaali hain: "
                    f"{', '.join(list(alt['human_slots'])[:4])}. Kaun sa time book karoon?"
                )
            elif alt.get("ok") and alt.get("next_open_human_slots"):
                reply = (
                    f"{lead} Agla open din *{alt.get('human_next_open', '')}* hai — available slots: "
                    f"{', '.join(list(alt['next_open_human_slots'])[:4])}. Kaun sa time book karoon?"
                )
            elif err_cls == "slot_taken":
                reply = "Ye slot abhi book ho chuka hai. Koi aur time check karein?"
    elif err_cls == "slot_taken":
        reply = "Ye slot abhi book ho chuka hai. Koi aur time check karein?"
    # G6 atomic: reschedule fail ho to purani booking waisi hi hai;
    # context rakho taaki typed naya samay wahi se aage badhe.
    _fail_context = None
    if tool_name == "reschedule_appointment" and args.get("appointment_id"):
        _fail_context = {"kind": "reschedule_target", "appointment_id": int(args["appointment_id"])}
        if err_cls in ("slot_taken", "horizon_exceeded"):
            reply = reply + " Aapki purani booking waisi hi pakki hai — kuch cancel nahi hua."
    return {
        "reply": reply,
        "pending_action": None,
        "pending_offer": None,
        "pending_booking_context": _fail_context,
        "reply_kind": None,
        "pending_booking_service": None,
        "tools_ran": tools_ran,
        "tool_outputs": tool_outputs,
        "tool_events": tool_events,
        "writes_attempted": int(state.get("writes_attempted", 0)) + 1,
        "changes_made": int(state.get("changes_made", 0)),
        "no_change_reason": no_change_reason,
    }
