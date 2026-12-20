"""LangGraph shared agent state (TRD §8)."""
from typing import Any, TypedDict


MAX_HISTORY_TURNS = 12
MAX_TOOL_LOOPS = 4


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
    # M6 Step 1 Fix 2 (service detection + Order/Lead flow):
    # pending_order = multi-service order awaiting [Order confirm];
    # created ONLY on confirm (Order + Lead rows), never before.
    # detected_service_ids / unknown_addon are set fresh each turn by the
    # supervisor from the live services table (never hardcoded names).
    pending_order: dict[str, Any] | None
    detected_service_ids: list[int]
    unknown_addon: str | None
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
