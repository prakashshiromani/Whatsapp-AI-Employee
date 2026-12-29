"""LangGraph shared agent state (TRD §8)."""
from datetime import datetime, timedelta, timezone
from typing import Any, TypedDict


MAX_HISTORY_TURNS = 12
MAX_TOOL_LOOPS = 4

# Audit-fix (28 Dec, Medium): pending_* par TTL. Pehle hafto purana
# offer/order "haan" par resume ho jata tha (purani price/slot).
# Har pending dict me "_created_at" (ISO, UTC) stamp lagta hai —
# graph turn ke ant me stamp karta hai, agle turn ki shuruaat me
# TTL se purana pending saaf ho jata hai. pending_approval is
# list me nahi hai: uski umar DB Approval row (status/expiry)
# se bandhi hai, checkpoint stamp se nahi.
PENDING_TTL_KEYS = (
    "pending_offer",
    "pending_action",
    "pending_order",
    "pending_booking_context",
    "pending_booking_service",
    "discount_context",
    "approval_switch_service",
)
PENDING_STAMP_KEY = "_created_at"
DEFAULT_PENDING_TTL_HOURS = 24.0


def _parse_stamp(value: Any) -> datetime | None:
    if not isinstance(value, dict):
        return None
    raw = value.get(PENDING_STAMP_KEY)
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def stamp_pending(value: Any, now: datetime) -> Any:
    """Pending dict par _created_at lagao (pehle se sahi stamp ho to
    wahi rakho — umar asal banne ke samay se ginni jayegi).
    Dict na ho / khaali ho to waisa hi wapas."""
    if not isinstance(value, dict) or not value:
        return value
    if _parse_stamp(value) is not None:
        return value
    stamped = dict(value)
    stamped[PENDING_STAMP_KEY] = now.astimezone(timezone.utc).isoformat()
    return stamped


def pending_expired(
    value: Any,
    now: datetime,
    ttl_hours: float = DEFAULT_PENDING_TTL_HOURS,
) -> bool:
    """True = pending TTL se purana hai, resume mat karo.

    Stamp na ho (purana checkpoint / dusre raaste se bana pending)
    to expired NAHI mano — graph use usi turn stamp kar dega aur
    umar wahan se chalegi; bina stamp ke turant saaf karne se
    approval-resume card jaisa taaza pending bhi ud jayega.
    Stamp ho aur TTL paar ho to pakka expired."""
    stamp = _parse_stamp(value)
    if stamp is None:
        return False
    try:
        ttl = float(ttl_hours)
    except (TypeError, ValueError):
        ttl = DEFAULT_PENDING_TTL_HOURS
    if ttl <= 0:
        ttl = DEFAULT_PENDING_TTL_HOURS
    return now.astimezone(timezone.utc) - stamp > timedelta(hours=ttl)


class AgentState(TypedDict, total=False):
    business_id: int
    business_name: str
    business_type: str
    customer_id: int
    conversation_id: int
    run_id: str
    user_message: str
    messages: list[dict[str, str]]
    intent: str
    slots_filled: dict[str, Any]
    pending_action: dict[str, Any] | None
    pending_offer: dict[str, Any] | None
    # M6 Step 1: tapped interactive-list row id for this turn (slot rows).
    # Set fresh every turn by run_agent_turn; None for typed/voice turns.
    slot_tap_id: str | None
    # Slot/Service Picker fix (2026-12-20): tapped service-list row id
    # (service_<id>) for this turn; fresh every turn like slot_tap_id.
    service_tap_id: str | None
    # Scenario G6 (2026-12-20): tapped booking-list row id
    # (booking_<appointment_id>) for multi-booking disambiguation;
    # fresh every turn. Worker booking list render karke ye id
    # bhejega (typed number/service-naam bhi chalta hai).
    booking_tap_id: str | None
    # Scenario G15 (2026-12-20): services table me maujood par
    # inactive (owner-marked unavailable) item naam jo message me
    # mile. Stock qty ka alag column nahi hai — active=False hi
    # availability signal hai; nodes sach bolkar alternative deta
    # hai, stock invent kabhi nahi hota. Fresh har turn.
    out_of_stock_names: list[str]
    # Booking context jab date/time pata ho par service na chuni ho
    # (ya service pata ho, date na ho): {date_iso, human_date,
    # time_hhmm, service_id, services:[{id,name,price_inr,
    # duration_min}]}. Set: service-picker/date-clarify turns par.
    # Clear: booking confirm, cancel, offtopic, handoff, order flow,
    # aur slot offer bante hi (pending_offer uski jagah leta hai).
    pending_booking_context: dict[str, Any] | None
    # M6 Step 1 Fix 2 (service detection + Order/Lead flow):
    # pending_order = multi-service order awaiting [Order confirm];
    # created ONLY on confirm (Order + Lead rows), never before.
    # detected_service_ids / unknown_addon are set fresh each turn by the
    # supervisor from the live services table (never hardcoded names).
    # Scenario A2 (2026-12-20): pending_order ke andar order-scope
    # discount ke field bhi rehte hain — discount_inr (order TOTAL par,
    # per-service kabhi nahi), live_total_inr, total_inr = final total,
    # summary_version (items/discount badle to +1; Order idempotency
    # key isi se bandha hai), delivery_context ({last_location_text,
    # last_location_at} jab delivery-type order ho aur Customer ke
    # preferences me last_location mile). Items ke price_inr hamesha
    # LIVE price rehte hain — discount alag field hai, item price
    # kabhi override nahi hota (service-scope kirana override alag hai).
    pending_order: dict[str, Any] | None
    # Greeting-button fix (2026-12-20): reply_kind is THIS turn's reply
    # type for the WhatsApp worker ("order" | "slot_list" | "confirm" |
    # None). Buttons/list attach ONLY by reply_kind, never by stale
    # pending_* state presence. Reset to None every turn in
    # run_agent_turn; nodes set it only on interactive replies.
    reply_kind: str | None
    # Price-offer continuity: support price reply ("Kya main appointment
    # book kar doon?") sets this so a following "Haan"/date continues
    # the booking for that service. Cleared when an offer is built,
    # booking completes/cancels, order flow starts, or topic changes.
    pending_booking_service: dict[str, Any] | None
    detected_service_ids: list[int]
    unknown_addon: str | None
    # M6 Step 3 (owner approval): approval_request supervisor har turn
    # fresh bharta hai jab customer discount maange (server-side parse,
    # live price se). pending_approval = interrupt par ruka hua approval
    # ({approval_id, ...}). discount_context = limit ke andar wala ya
    # owner-approved discount jo booking offer me lagna hai
    # ({service_id, discount_inr, final_price_inr, source}).
    approval_request: dict[str, Any] | None
    pending_approval: dict[str, Any] | None
    discount_context: dict[str, Any] | None
    # Scenario A2 (2026-12-20): discount_context ka order-scope roop
    # {scope:"order", discount_inr, price_inr=live total,
    # final_price_inr=final total, source, approval_id?} — supervisor
    # pending_order par detect_order_discount_request se bharta hai,
    # approval_node approved resume par. pending_approval graph
    # turn-start par DB se refresh hota hai ({approval_id, service_id,
    # service_name, discount_inr, final_price_inr, price_inr, scope,
    # status, items}) taaki supersede/withdrawal ke baad purana amount
    # kabhi na dikhe.
    # M29 switch choice: approval pending rehte dusri service maangi
    # gayi to choice offer ke baad switch-target yahan rehta hai
    # ({service_id, service_name, price_inr}). Confirm par approval
    # withdraw + nayi service flow; wait par field saaf.
    approval_switch_service: dict[str, Any] | None
    # STOP/opt-out watermark: graph turn-start par Customer ke
    # preferences.opted_out_at se tulna hoti hai. Worker STOP par
    # agent turn nahi chalata, isliye naya opted_out_at milte hi
    # poora pending set (offer/action/order/context/marker/discount/
    # approval/switch) saaf hota hai aur watermark yahan set hota hai.
    opt_out_cleared_at: str | None
    # A2 transient: switch-confirm/opt-out node approval band karke
    # ye id set karta hai; run_agent_turn parked interrupt ko
    # resume-clear karke final sach checkpoint me pakka karta hai.
    approval_resume_clear_id: int | None
    retrieved_chunks: list[str]
    tool_outputs: list[str]
    # M3 price-truth guard: outputs that may carry prices (services table only),
    # KB sources used this turn (for the source line), and price amounts found
    # inside KB chunks (old price lists must never leak into a reply).
    price_outputs: list[str]
    kb_sources: list[str]
    kb_price_amounts: list[str]
    tools_ran: list[str]
    tool_events: list[dict[str, Any]]
    writes_attempted: int
    changes_made: int
    no_change_reason: str | None
    handoff_reason: str | None
    handoff: bool
    clarification_count: int
    turn_cost: float
    llm_usage: list[dict[str, Any]]
    reply: str
