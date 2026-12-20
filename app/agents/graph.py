"""LangGraph StateGraph + Postgres checkpointer + grounding & run_summary (TRD §8)."""
import asyncio
import hashlib
import uuid
from datetime import datetime, timezone
from typing import Any

from langgraph.checkpoint.memory import MemorySaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.graph import END, START, StateGraph
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.nodes import booking_node, confirm_node, support_node
from app.agents.state import MAX_HISTORY_TURNS, AgentState
from app.agents.supervisor import supervisor_node
from app.config import get_settings
from app.db.models import Business, SecurityEvent, UsageLog
from app.providers.llm import LLMProvider, get_llm_client
from app.security.grounding import extract_numbers, grounding_check, price_guard_check
from app.services.handoff import request_handoff
from app.services.run_summary import RunSummary, build_run_summary
from app.services.slots import parse_hinglish_datetime
from app.tools.registry import ToolContext


_checkpointer_setup_done = False

# M6 Step 1 fix (2026-12-20): fallback MemorySaver process-level singleton
# hai. Pehle har turn naya MemorySaver() banta tha, to Postgres checkpointer
# fail hote hi (Windows tests me ProactorEventLoop) pichhle turn ka state —
# pending_offer/pending_action — ud jata tha aur slot tap "invalid" ho
# jata tha. Singleton se fallback me bhi conversation state turn-to-turn
# rehta hai, bilkul Postgres checkpointer jaisa vyavhaar (sirf process
# restart par state jayega, jo fallback me kabul hai).
_fallback_memory_saver: MemorySaver | None = None


def _get_fallback_memory_saver() -> MemorySaver:
    global _fallback_memory_saver
    if _fallback_memory_saver is None:
        _fallback_memory_saver = MemorySaver()
    return _fallback_memory_saver


def _pg_conn_string() -> str:
    url = get_settings().database_url
    url = url.replace("postgresql+asyncpg://", "postgresql://")
    # Checkpointer psycopg use karta hai, jo libpq-style params samajhta
    # hai (sslmode), asyncpg wala ssl nahi. Cloud DATABASE_URL me
    # ?ssl=require hota hai — psycopg ke liye sslmode me badlo, aur
    # channel_binding hatao (psycopg use bhi nahi samajhta).
    url = url.replace("ssl=require", "sslmode=require")
    url = url.replace("&channel_binding=require", "")
    url = url.replace("channel_binding=require&", "")
    url = url.replace("?channel_binding=require", "")
    return url


async def _clarify_node(state: AgentState) -> AgentState:
    return {
        "reply": "Aapko appointment book karni hai ya service/price ke baare me jaankari chahiye?"
    }


async def _offtopic_node(state: AgentState) -> AgentState:
    # Salon ke scope se bahar ka sawal: saaf scope reply. Business ka naam DB
    # wali Business row se aata hai (run_agent_turn state me bharta hai),
    # hardcode nahi. Reply me koi number nahi hai (grounding-safe).
    business_name = state.get("business_name") or "is business"
    return {
        "reply": (
            f"Main {business_name} ka AI assistant hoon. Main appointment booking, "
            "service aur price ki jaankari me madad kar sakta hoon. Ye sawal mere "
            "kaam ke scope me nahi hai. Kya main aapki booking ya kisi service ki "
            "jaankari me madad karun?"
        )
    }


async def _cancel_pending_node(state: AgentState) -> AgentState:
    return {
        "pending_action": None,
        "pending_offer": None,
        "no_change_reason": "USER_CANCELLED",
        "reply": "Theek hai, maine ye request cancel kar di hai. Aur koi madad chahiye?",
    }


async def _handoff_node(state: AgentState, *, ctx: ToolContext) -> AgentState:
    reason = state.get("handoff_reason") or "customer_request"
    handoff = await request_handoff(
        ctx.db,
        conversation_id=ctx.conversation_id,
        reason=reason,
        summary=state.get("user_message", "")[:300],
    )
    return {
        "handoff": True,
        "handoff_reason": reason,
        "writes_attempted": int(state.get("writes_attempted", 0)) + 1,
        "changes_made": int(state.get("changes_made", 0)) + 1,
        "tools_ran": list(state.get("tools_ran", [])) + ["request_handoff"],
        "tool_events": list(state.get("tool_events", []))
        + [{"tool": "request_handoff", "status": "done", "summary": f"handoff_id={handoff.id}"}],
        "reply": "Main aapko hamare manager se connect kar raha hoon. Wo jald reply karenge.",
    }


def _route_from_supervisor(state: AgentState) -> str:
    intent = state.get("intent", "unclear")
    # M6 Step 1 Fix 2: order confirm/later/cancel booking node me
    # deterministic handle hote hain (pending_order state se).
    if intent in ("order_confirm", "order_later", "order_cancel"):
        return "booking"
    if intent in ("booking", "support", "confirm", "cancel_pending", "handoff", "offtopic"):
        return intent
    return "clarify" 


def build_agent_graph(
    *,
    llm: LLMProvider,
    ctx: ToolContext,
    checkpointer: Any,
):
    builder = StateGraph(AgentState)

    async def _booking(state: AgentState) -> AgentState:
        return await booking_node(state, llm=llm, ctx=ctx)

    async def _support(state: AgentState) -> AgentState:
        return await support_node(state, llm=llm, ctx=ctx)

    async def _confirm(state: AgentState) -> AgentState:
        return await confirm_node(state, ctx=ctx)

    async def _handoff(state: AgentState) -> AgentState:
        return await _handoff_node(state, ctx=ctx)

    async def _supervisor(state: AgentState) -> AgentState:
        # M6 Step 1 Fix 2: supervisor ko ctx milta hai taaki service
        # detection live services table se ho (naam hardcode nahi).
        return await supervisor_node(state, ctx=ctx)

    builder.add_node("supervisor", _supervisor)
    builder.add_node("booking", _booking)
    builder.add_node("support", _support)
    builder.add_node("confirm", _confirm)
    builder.add_node("cancel_pending", _cancel_pending_node)
    builder.add_node("handoff", _handoff)
    builder.add_node("clarify", _clarify_node)
    builder.add_node("offtopic", _offtopic_node)

    builder.add_edge(START, "supervisor")
    builder.add_conditional_edges(
        "supervisor",
        _route_from_supervisor,
        {
            "booking": "booking",
            "support": "support",
            "confirm": "confirm",
            "cancel_pending": "cancel_pending",
            "handoff": "handoff",
            "clarify": "clarify",
            "offtopic": "offtopic",
        },
    )
    for node_name in ("booking", "support", "confirm", "cancel_pending", "handoff", "clarify", "offtopic"):
        builder.add_edge(node_name, END)

    return builder.compile(checkpointer=checkpointer)


async def run_agent_turn(
    db: AsyncSession,
    *,
    business: Business,
    customer_id: int,
    conversation_id: int,
    user_message: str,
    llm: LLMProvider | None = None,
    use_postgres_checkpointer: bool = True,
    checkpointer: Any = None,
    now: datetime | None = None,
    job_id: int | None = None,
    qdrant: Any = None,
    embedder: Any = None,
    slot_tap_id: str | None = None,
) -> dict[str, Any]:
    """Execute one conversation turn through LangGraph with grounding and Zero-Work Guard."""
    run_id = f"run_{uuid.uuid4().hex[:12]}"
    llm_client = llm or get_llm_client()
    turn_now = now or datetime.now(timezone.utc)
    ctx = ToolContext(
        db=db,
        business_id=business.id,
        business_type=business.type,
        customer_id=customer_id,
        conversation_id=conversation_id,
        run_id=run_id,
        now=turn_now,
        job_id=job_id,
        qdrant=qdrant,
        embedder=embedder,
    )
    jtag = f"job_id={job_id} " if job_id is not None else ""

    config = {"configurable": {"thread_id": f"conv:{conversation_id}"}}

    async def _invoke(checkpointer: Any) -> AgentState:
        graph = build_agent_graph(llm=llm_client, ctx=ctx, checkpointer=checkpointer)
        prev = await graph.aget_state(config)
        prev_values = prev.values if prev and prev.values else {}
        history = list(prev_values.get("messages", []))
        history.append({"role": "user", "content": user_message})
        history = history[-MAX_HISTORY_TURNS:]

        initial_input: AgentState = {
            "business_id": business.id,
            "business_name": business.name,
            "business_type": business.type,
            "customer_id": customer_id,
            "conversation_id": conversation_id,
            "run_id": run_id,
            "user_message": user_message,
            # M6 Step 1: fresh every turn so a stale tap never persists.
            "slot_tap_id": slot_tap_id,
            "messages": history,
            "tool_outputs": [],
            # price_outputs / kb_price_amounts carry across turns via the
            # checkpointer (a price verified last turn stays verified);
            # kb_sources resets each turn and stays server-side only
            # (tool_calls audit + step log) — never in the customer reply
            # (user decision 2026-12-19).
            "kb_sources": [],
            "tools_ran": [],
            "tool_events": [],
            "writes_attempted": 0,
            "changes_made": 0,
            "no_change_reason": None,
            "handoff": False,
            "llm_usage": [],
        }
        result = await graph.ainvoke(initial_input, config=config)
        updated_history = list(result.get("messages", history))
        updated_history.append({"role": "assistant", "content": result.get("reply", "")})
        await graph.aupdate_state(config, {"messages": updated_history[-MAX_HISTORY_TURNS:]})
        return result

    global _checkpointer_setup_done
    if checkpointer is not None:
        # Caller-provided checkpointer (eval runner per-case MemorySaver):
        # state semantics are the same; PG persistence is proven on Render.
        print(f"{jtag}state load checkpointer=provided", flush=True)
        final_state = await _invoke(checkpointer)
    elif use_postgres_checkpointer:
        try:
            async def _run_with_pg() -> AgentState:
                global _checkpointer_setup_done
                async with AsyncPostgresSaver.from_conn_string(_pg_conn_string()) as saver:
                    if not _checkpointer_setup_done:
                        # Cloud DB (Neon) cold start + pehli baar table setup
                        # 5s se zyada le sakta hai; chhota timeout har turn ko
                        # MemorySaver fallback par gira deta tha (state loss).
                        await asyncio.wait_for(saver.setup(), timeout=30.0)
                        _checkpointer_setup_done = True
                    print(f"{jtag}state load checkpointer=Postgres", flush=True)
                    return await asyncio.wait_for(_invoke(saver), timeout=45.0)

            final_state = await _run_with_pg()
        except Exception as exc:
            print(f"{jtag}state load checkpointer=MemorySaver fallback ({type(exc).__name__}: {str(exc)[:200]})", flush=True)
            final_state = await _invoke(_get_fallback_memory_saver())
    else:
        print(f"{jtag}state load checkpointer=MemorySaver", flush=True)
        final_state = await _invoke(_get_fallback_memory_saver())

    reply = final_state.get("reply", "")
    tool_outputs = list(final_state.get("tool_outputs", []))
    handoff = bool(final_state.get("handoff", False))

    # Grounding check on numbers. Tool outputs hon ya na hon — reply me
    # number hai to check chalega: bina tool call ke LLM invented number
    # bol de to wo bhi block + SecurityEvent hona chahiye (audit poora).
    if tool_outputs or extract_numbers(reply):
        allowed_sources = list(tool_outputs)
        # Customer ke apne message ke numbers echo karna invention nahi
        # hai (price guard alag se currency ko services table se hi
        # verify karta hai, isliye price echo phir bhi block hoga).
        allowed_sources.append(user_message)
        # Allow parsed date/time numbers echoed from the customer's booking request (not prices)
        if final_state.get("intent") == "booking":
            parsed_dt = parse_hinglish_datetime(user_message, turn_now)
            if parsed_dt.target_date:
                allowed_sources.append(parsed_dt.target_date.strftime("%Y-%m-%d %d"))
            if parsed_dt.target_time:
                h12 = parsed_dt.target_time.hour % 12 or 12
                allowed_sources.append(f"{parsed_dt.target_time.hour} {h12} {parsed_dt.target_time.minute}")
        g_res = grounding_check(reply, allowed_sources)
        # M3 price-truth guard: currency amounts must come from the services
        # table (price_outputs), never from a KB chunk / old price list.
        p_res = price_guard_check(
            reply,
            list(final_state.get("price_outputs", [])),
            set(final_state.get("kb_price_amounts", [])),
        )
        invented_all = set(g_res.invented) | set(p_res.invented_prices)
        if not g_res.ok or not p_res.ok:
            print(f"{jtag}grounding_check=block invented={sorted(invented_all)}", flush=True)
            db.add(
                SecurityEvent(
                    business_id=business.id,
                    customer_id=customer_id,
                    event_type="grounding_fail",
                    severity="high",
                    payload_hash=hashlib.sha256(reply.encode("utf-8")).hexdigest()[:16],
                    details={"invented": sorted(invented_all)},
                )
            )
            await request_handoff(
                db,
                conversation_id=conversation_id,
                reason="grounding_fail",
                summary=f"Unverified numbers in reply: {sorted(invented_all)}",
            )
            reply = "Main aapko exact details ke liye hamari team se connect kar raha hoon."
            handoff = True
        else:
            print(f"{jtag}grounding_check=pass", flush=True)
            # KB sources stay server-side (user decision 2026-12-19): the
            # customer reply carries no "(Source: ...)" line. Sources are
            # recorded in the tool_calls audit (search_kb output_summary)
            # and in this step log.
            kb_sources = list(dict.fromkeys(final_state.get("kb_sources", [])))
            if kb_sources:
                print(f"{jtag}kb_sources={kb_sources}", flush=True)

    for u in final_state.get("llm_usage", []):
        if u.get("provider"):
            db.add(
                UsageLog(
                    business_id=business.id,
                    conversation_id=conversation_id,
                    provider=u["provider"],
                    operation="llm",
                    model=u.get("model"),
                    input_tokens=u.get("input_tokens", 0),
                    output_tokens=u.get("output_tokens", 0),
                    latency_ms=u.get("latency_ms", 0),
                )
            )
    await db.commit()

    intent_for_summary = (
        "booking"
        if final_state.get("intent") in ("confirm", "order_confirm", "order_later", "order_cancel")
        else ("faq" if final_state.get("intent") in ("support", "clarify", "offtopic") else final_state.get("intent", "faq"))
    )
    summary: RunSummary = build_run_summary(
        intent=intent_for_summary,
        tools_ran=final_state.get("tools_ran", []),
        changes_made=int(final_state.get("changes_made", 0)),
        no_change_reason=final_state.get("no_change_reason"),
        run_id=run_id,
        writes_attempted=int(final_state.get("writes_attempted", 0)),
        handoffs=1 if handoff else 0,
    )

    return {
        "conversation_id": conversation_id,
        "reply": reply,
        "handoff": handoff,
        "intent": final_state.get("intent"),
        "pending_action": final_state.get("pending_action"),
        "pending_offer": final_state.get("pending_offer"),
        "pending_order": final_state.get("pending_order"),
        "tool_events": final_state.get("tool_events", []),
        "run_summary": summary,
    }
