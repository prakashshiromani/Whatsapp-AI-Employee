"""LangGraph StateGraph + Postgres checkpointer + grounding & run_summary (TRD §8)."""
import asyncio
import contextvars
import functools
import hashlib
import math
import uuid
from datetime import datetime, timezone
from typing import Any

from langgraph.checkpoint.memory import MemorySaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.graph import END, START, StateGraph
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.nodes import (
    _full_price_pending_order,
    _load_live_services,
    _order_discount_sources,
    _order_summary_text,
    _svc_price_str,
    approval_node,
    booking_node,
    confirm_node,
    support_node,
)
from app.agents.state import (
    PENDING_TTL_KEYS,
    MAX_HISTORY_TURNS,
    AgentState,
    pending_expired,
    stamp_pending,
)
from app.agents.supervisor import supervisor_node
from app.config import get_settings
from app.db.models import Approval, Business, Customer, SecurityEvent, Service, UsageLog
from app.providers.llm import LLMProvider, get_llm_client
from app.security.grounding import extract_numbers, grounding_check, price_guard_check
from app.services.handoff import (
    refresh_identity_map,
    request_handoff,
    rollback_and_refresh,
)
from app.services.lang import detect_language, t as _lt
from app.services.run_summary import RunSummary, build_run_summary
from app.services.slots import parse_hinglish_datetime
from app.tools import registry as _tool_registry
from app.tools.registry import BOOKING_BUSINESS_TYPES, ToolContext

# ------------------------------------------------------------------
# Audit-fix wiring (28 Dec): search_kb DB status filter.
# Asal tool call app/tools/registry.py me hai aur wahan db= pass
# nahi hota tha — superseded/deleted FAQ ke vectors Qdrant me reh
# jayein to purana jawab aa sakta tha. retrieve.search_kb db=
# session mile to sirf status="indexed" doc ke chunk deta hai.
# Graph ke paas asal session ctx.db hai; support/booking node
# chalte samay wo session contextvar me rakha jata hai aur
# registry ke rag_search_kb par laga ye patla wrapper use db=
# bana kar aage deta hai. Registry kabhi khud db=ctx.db dene
# lage to wrapper use override nahi karta (explicit db jeet-ta
# hai) aur tab ye wrapper hataya ja sakta hai. Graph ke bahar
# seedha execute_tool call ho to contextvar khaali rehta hai —
# purana vyavhaar, koi nakli session nahi banta.
# ------------------------------------------------------------------
_KB_DB: contextvars.ContextVar[Any] = contextvars.ContextVar(
    "audit_kb_db", default=None)


def _wrap_search_kb(original: Any) -> Any:
    @functools.wraps(original)
    async def _search_kb_with_db(**kwargs: Any) -> Any:
        if kwargs.get("db") is None:
            session = _KB_DB.get()
            if session is not None:
                kwargs["db"] = session
        return await original(**kwargs)

    _search_kb_with_db._audit_wiring_db = True  # type: ignore[attr-defined]
    return _search_kb_with_db


if not getattr(_tool_registry.rag_search_kb, "_audit_wiring_db", False):
    _tool_registry.rag_search_kb = _wrap_search_kb(
        _tool_registry.rag_search_kb)


async def _with_kb_db(ctx: ToolContext, coro_fn: Any) -> Any:
    """Node chalate samay ctx.db ko search_kb ke liye uplabdh rakho."""
    token = _KB_DB.set(ctx.db)
    try:
        return await coro_fn()
    finally:
        _KB_DB.reset(token)


_checkpointer_setup_done = False

# Latency pack (26 Dec 2026): AsyncPostgresSaver har turn naya
# banta tha — har baar Neon tak naya connection (TLS + auth)
# state load se pehle judta tha, logs me lock->state gap 9-10s
# ka ek hissa yahi tha. Ab saver process-level singleton hai,
# bilkul fallback MemorySaver ki tarah; pool andar ke connection
# dobara use hote hain. Fail ho to singleton reset — agla turn
# taaza connection banayega, atka pool kabhi chipka nahi rehta.
_pg_saver: Any = None
_pg_saver_cm: Any = None
_pg_saver_lock = asyncio.Lock()


async def _get_pg_saver() -> Any:
    global _pg_saver, _pg_saver_cm, _checkpointer_setup_done
    if _pg_saver is not None:
        return _pg_saver
    async with _pg_saver_lock:
        if _pg_saver is not None:
            return _pg_saver
        cm = AsyncPostgresSaver.from_conn_string(_pg_conn_string())
        saver = await cm.__aenter__()
        try:
            if not _checkpointer_setup_done:
                # Cloud DB (Neon) cold start + pehli baar table setup
                # 5s se zyada le sakta hai; chhota timeout har turn ko
                # MemorySaver fallback par gira deta tha (state loss).
                await asyncio.wait_for(saver.setup(), timeout=30.0)
                _checkpointer_setup_done = True
        except Exception:
            try:
                await cm.__aexit__(None, None, None)
            except Exception:
                pass
            raise
        _pg_saver_cm = cm
        _pg_saver = saver
        return saver


async def _reset_pg_saver() -> None:
    global _pg_saver, _pg_saver_cm
    cm = _pg_saver_cm
    _pg_saver = None
    _pg_saver_cm = None
    if cm is not None:
        try:
            await cm.__aexit__(None, None, None)
        except Exception:
            pass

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


# groupC (22 Dec full suite): PG checkpointer kabhi-kabhi turn ke
# beech fail hota hai (Windows ProactorEventLoop/psycopg) aur
# purana code poora turn MemorySaver par dobara chala deta tha.
# Memory state PG state se alag tha, isliye pending_action /
# discount_context / pending_order gayab dikhta tha — Haan/Hmm
# par greeting sawal, discount maang ask_service par (matrix
# booking_confirm__haan__coaching, negotiating__time_reply__clinic,
# negotiating_order__discount_noamt__coaching). Aur session
# poison ho to fallback invoke PendingRollbackError deta tha
# (addon_choice__stop__salon).
# Niyam ab: (1) har safal PG turn ke baad pending state
# MemorySaver me mirror — fallback turn ko wahi state milega.
# (2) PG fail turn SHURU hone se pehle (setup/load) ho tabhi
# Memory fallback; turn beech me fail ho to rollback + raise —
# aadha chala turn dobara chalana duplicate write/state-loss
# dono ka raasta hai, chup-chaap galat jawab se behtar hai
# worker retry / saaf error.
_MIRROR_KEYS = (
    "pending_offer", "pending_action", "pending_order",
    "pending_booking_context", "pending_booking_service",
    "discount_context", "pending_approval",
    "approval_switch_service", "clarification_count",
    "opt_out_cleared_at", "messages",
)


async def _mirror_state(checkpointer: Any, config: dict, state: dict, *, ctx: Any, llm: Any) -> None:
    """Pending state dusre checkpointer me likho (best-effort)."""
    try:
        graph = build_agent_graph(llm=llm, ctx=ctx, checkpointer=checkpointer)
        await graph.aupdate_state(
            config, {k: state.get(k) for k in _MIRROR_KEYS if k in state}
        )
    except Exception as exc:
        print(f"state mirror fail ({type(exc).__name__})", flush=True)

# ------------------------------------------------------------------
# Audit-fix (28 Dec, High 6 + Medium pending TTL): stale price aur
# purana pending turn ki shuruaat me hi pakdo.
# - price_outputs/kb_price_amounts har turn fresh (initial_input me
#   khaali) — pichhle turn ki verified price is turn guard pass
#   nahi karegi.
# - pending_* me rakhi price live services table se milao; price
#   badli ho / service band ho to wo pending saaf — resume purani
#   price se kabhi nahi hoga, customer ko taaza offer milega.
# - TTL se purana pending bhi saaf (state.pending_expired).
# ------------------------------------------------------------------

def _price_value(raw: Any) -> float | None:
    try:
        value = float(str(raw).replace(",", "").replace("₹", "").strip())
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value) or value < 0 or value > 1_000_000:
        return None
    return value


def _pending_price_pairs(value: Any) -> list[tuple[int, str, float]]:
    """Pending dict ke andar ke (service_id, service_name, price)
    jode nikalo — upar wala dict aur items/services/chosen list.

    Sirf pehchan ke liye hai (price hai ya nahi); stale ka faisla
    _pending_price_stale anchor-aware tareeke se karta hai, kyunki
    pending me price_inr har jagah live price nahi hota:
    discount offer/order item me wo FINAL (discount ke baad wali)
    rakam hai, multi/order me kul total hai, aur addon list ki
    "Bas, aage badho" pseudo row ka price 0 hai. Purana seedha
    live-se-milao wala check in sab ko stale bolkar negotiation/
    discount pending saaf kar deta tha (28 Dec regression)."""
    pairs: list[tuple[int, str, float]] = []
    if not isinstance(value, dict):
        return pairs
    price = _price_value(value.get("price_inr"))
    if price is not None and (value.get("service_id") or value.get("service_name") or value.get("name")):
        try:
            sid = int(value.get("service_id") or value.get("id") or 0)
        except (TypeError, ValueError):
            sid = 0
        pairs.append((sid, str(value.get("service_name") or value.get("name") or ""), price))
    for key in ("items", "services", "chosen"):
        for item in list(value.get(key) or []):
            pairs.extend(_pending_price_pairs(item))
    return pairs


def _pending_sid(value: dict) -> int:
    try:
        return int(value.get("service_id") or value.get("id") or 0)
    except (TypeError, ValueError):
        return 0


def _pending_is_pseudo_row(value: dict) -> bool:
    """Addon list ki "Bas, aage badho" jaisi pseudo row — asal
    service nahi, price 0 hai; live table me kabhi nahi milegi."""
    return bool(value.get("row_id")) and _pending_sid(value) == 0


def _pending_live_anchor(
    value: dict,
    live_by_id: dict[int, float],
    live_by_name: dict[str, float],
) -> tuple[float | None, bool]:
    """(live anchor rakam, service-gayab?) — pending dict ki wo
    rakam jo live services table se milni chahiye.

    - service_ids / items: chuni services ki live price ka kul.
    - ek service_id: usi ki live price (band/gayab ho to dusra
      True — purana offer resume nahi hoga).
    - sirf naam: naam live table me mile to uski price; composite
      naam ("Keratin + Hair Spa", order-scope) table me hota hi
      nahi — anchor None, faisla arithmetic/sibling se hoga.
    """
    ids: list[int] = []
    for raw in list(value.get("service_ids") or []):
        try:
            sid = int(raw or 0)
        except (TypeError, ValueError):
            sid = 0
        if sid and sid not in ids:
            ids.append(sid)
    if len(ids) > 1:
        if any(sid not in live_by_id for sid in ids):
            return None, True
        return sum(live_by_id[sid] for sid in ids), False
    items = [it for it in list(value.get("items") or []) if isinstance(it, dict)]
    item_ids = [_pending_sid(it) for it in items if _pending_sid(it)]
    if item_ids:
        if any(sid not in live_by_id for sid in item_ids):
            return None, True
        return sum(live_by_id[sid] for sid in item_ids), False
    sid = ids[0] if ids else _pending_sid(value)
    if sid:
        if sid not in live_by_id:
            return None, True
        return live_by_id[sid], False
    name = str(value.get("service_name") or value.get("name") or "").strip().lower()
    if name and name in live_by_name:
        return live_by_name[name], False
    return None, False


def _pending_price_stale(
    value: Any,
    live_by_id: dict[int, float],
    live_by_name: dict[str, float],
    *,
    anchor_hint: float | None = None,
) -> bool:
    """True = pending ki LIVE price sach me badal gayi / service
    band hai — resume purani price se nahi hoga.

    Anchor-aware jaanch (28 Dec regression fix): pending ke andar
    price_inr aksar final/discounted ya kul total hota hai, isliye
    use seedha live price se nahi milate. Live sach in se banta
    hai — live_price_inr/live_total_inr field, service_ids/items
    ki live kul rakam, ya ek service ki live price. Final rakam
    anchor se zyada ho, discount arithmetic (anchor - discount =
    final) toote, ya live anchor table se na mile — tab stale.
    Order-scope discount_context (service_id 0, composite naam,
    price = order kul) ka anchor sibling pending_order se
    anchor_hint me aata hai; hint na ho to sirf arithmetic jaanch
    hoti hai, naam na milne par pending saaf nahi hota.
    """
    if not isinstance(value, dict) or not value:
        return False
    if _pending_is_pseudo_row(value):
        return False
    # Andar ki lists (order items, context services/chosen) apni
    # jagah jaanchi jayengi — ek bhi asal stale ho to poora stale.
    for key in ("items", "services", "chosen"):
        for item in list(value.get(key) or []):
            if isinstance(item, dict) and _pending_price_stale(
                item, live_by_id, live_by_name
            ):
                return True
    anchor, service_gone = _pending_live_anchor(value, live_by_id, live_by_name)
    if service_gone:
        return True
    if anchor is None:
        anchor = anchor_hint
    live_field = _price_value(value.get("live_price_inr"))
    live_total_field = _price_value(value.get("live_total_inr"))
    if live_field is not None:
        if anchor is not None and abs(live_field - anchor) > 0.01:
            return True
        if anchor is None:
            anchor = live_field
    if live_total_field is not None:
        # Order ka live_total aam taur par items ki live kul rakam
        # hai; item-level discount override wale shape me wo
        # override ke baad ka kul hota hai (anchor se chhota) —
        # items apni jagah verify ho chuke hain, isliye chhota
        # live_total stale nahi, anchor se bada zaroor stale hai.
        if anchor is not None and live_total_field > anchor + 0.01:
            return True
        if live_field is None:
            live_field = live_total_field
    price = _price_value(value.get("price_inr"))
    discount = _price_value(value.get("discount_inr"))
    final = _price_value(value.get("final_price_inr"))
    total = _price_value(
        value.get("total_inr")
        if value.get("total_inr") is not None
        else value.get("total_price_inr")
    )
    # Discount arithmetic: final = anchor - discount. Anchor na
    # mile to price_inr hi kul hai (order-scope dc me wahi hota
    # hai); offer me price_inr final hota hai aur live_price_inr
    # anchor deta hai, isliye pehle anchor/live_field jeet-ta hai.
    base = anchor if anchor is not None else price
    if final is not None and discount is not None and base is not None:
        if abs((base - discount) - final) > 0.01:
            return True
    if final is not None and anchor is not None and final > anchor + 0.01:
        return True
    if price is not None and anchor is not None:
        has_discount_shape = (
            live_field is not None
            or final is not None
            or discount is not None
            or value.get("price_override_inr") is not None
        )
        if has_discount_shape:
            # price final/kul ho sakta hai — anchor se upar kabhi
            # nahi. (Discount card/offer/order item yahi shape hai.)
            if price > anchor + 0.01:
                return True
        elif abs(price - anchor) > 0.01:
            return True
    if total is not None and anchor is not None:
        if total > anchor + 0.01:
            return True
        if discount is not None and abs((anchor - discount) - total) > 0.01:
            # Order total discount ke baad wala hai; bina discount
            # ke total anchor ke barabar hona chahiye (upar wali
            # jaanch wahi pakadti hai jab discount na ho aur
            # total chhota ho — wo bhi purani price ka sanket hai).
            return True
        if discount is None and live_field is None and abs(total - anchor) > 0.01:
            return True
    return False


def _pending_verified_sources(
    value: Any,
    live_by_id: dict[int, float],
    live_by_name: dict[str, float],
    *,
    anchor_hint: float | None = None,
) -> list[str]:
    """Stale-na-hone wale pending ki rakamien price guard ke liye
    taaza source ke roop me — isi turn live table/arithmetic se
    verify hui hain, purana carry nahi. Final/discount/total bhi
    shamil hain taaki confirm jawab wahi rakam bole to guard sach
    par pass ho."""
    sources: list[str] = []
    if not isinstance(value, dict) or not value:
        return sources
    if _pending_is_pseudo_row(value):
        return sources
    name = str(value.get("service_name") or value.get("name") or "").strip()
    anchor, _gone = _pending_live_anchor(value, live_by_id, live_by_name)
    if anchor is None:
        anchor = anchor_hint
    amounts: list[float] = []
    for field in (
        "live_price_inr", "live_total_inr", "price_inr",
        "final_price_inr", "discount_inr", "total_inr",
        "total_price_inr",
    ):
        amount = _price_value(value.get(field))
        if amount is not None and amount not in amounts:
            amounts.append(amount)
    if anchor is not None and anchor not in amounts:
        amounts.append(anchor)
    for amount in amounts:
        label = name or "Total"
        sources.append(f"{label} {int(amount)}".strip())
    for key in ("items", "services", "chosen"):
        for item in list(value.get(key) or []):
            sources.extend(
                _pending_verified_sources(item, live_by_id, live_by_name)
            )
    return sources


def _stamped_pendings(state: dict, now: datetime) -> dict[str, Any]:
    """State ke pending_* stamp karke wapas do (checkpoint me
    likhne ke liye) — umar yahin se ginni jayegi."""
    out: dict[str, Any] = {}
    for key in PENDING_TTL_KEYS:
        if key in state:
            out[key] = stamp_pending(state.get(key), now)
    return out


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
    # Greeting/clarify par koi interactive buttons nahi (reply_kind None):
    # pending order state me reh sakta hai, lekin buttons sirf order
    # summary wale jawab par lagte hain (worker reply_kind se bandha hai).
    return {
        "reply": "Aapko appointment book karni hai ya service/price ke baare me jaankari chahiye?",
        "reply_kind": None,
    }


async def _offtopic_node(state: AgentState) -> AgentState:
    # Salon ke scope se bahar ka sawal: saaf scope reply. Business ka naam DB
    # wali Business row se aata hai (run_agent_turn state me bharta hai),
    # hardcode nahi. Reply me koi number nahi hai (grounding-safe).
    business_name = state.get("business_name") or "is business"
    return {
        "reply_kind": None,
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
        "approval_switch_service": None,
        # Cancel par discount/price-offer context bhi khatm — purana
        # discount agli booking par apne aap nahi lagega.
        "discount_context": None,
        "pending_booking_context": None,
        "pending_booking_service": None,
        "reply_kind": None,
        "no_change_reason": "USER_CANCELLED",
        # Q47: pending request band hona booking cancel nahi hai —
        # jawab me ye saaf rahega, warna customer booking cancel
        # samajh baithta hai (ID 8 wali galti).
        "reply": (
            "Theek hai, ye request band kar di hai. Aapki koi "
            "booking cancel nahi hui hai. Aur koi madad chahiye?"
        ),
    }


async def _emergency_node(state: AgentState, *, ctx: ToolContext) -> AgentState:
    # G15: medical emergency par fixed escalation reply + handoff.
    # LLM free-text diagnosis/ilaaj kabhi nahi; routine booking band.
    # Handoff reason ck_handoffs_reason ke andar ka hai
    # (customer_request) — 'emergency' reason ke liye migration
    # alag se lagega (coordinator note).
    handoff = await request_handoff(
        ctx.db,
        conversation_id=ctx.conversation_id,
        reason="customer_request",
        summary=("EMERGENCY: " + (state.get("user_message", "") or ""))[:300],
    )
    return {
        "handoff": True,
        "handoff_reason": "customer_request",
        "writes_attempted": int(state.get("writes_attempted", 0)) + 1,
        "changes_made": int(state.get("changes_made", 0)) + 1,
        "tools_ran": list(state.get("tools_ran", [])) + ["request_handoff"],
        "tool_events": list(state.get("tool_events", []))
        + [{"tool": "request_handoff", "status": "done", "summary": f"emergency handoff_id={handoff.id}"}],
        "pending_action": None,
        "pending_offer": None,
        "reply_kind": None,
        "reply": (
            "Ye emergency lagti hai — kripya turant najdeeki hospital "
            "jayein ya ambulance bulayein. Maine hamari team ko bhi "
            "turant suchit kar diya hai, wo aapse jald sampark karegi."
        ),
    }


async def _approval_wait_node(state: AgentState) -> AgentState:
    # G13/M28: owner approval pending hai to customer ka "Haan" owner
    # ka faisla nahi hai. Waiting-status sach ke saath, pending
    # state waisa ka waisa, koi write nahi.
    pa = state.get("pending_approval") or {}
    svc_name = str(pa.get("service_name") or "aapki service")
    discount = pa.get("discount_inr")
    price_outputs = list(state.get("price_outputs", []))
    _lang_w = detect_language(state.get("user_message", ""))
    if discount:
        reply = _lt(_lang_w, "approval_wait_discount", name=svc_name, discount=discount)
        price_outputs.append(f"{svc_name} discount {discount}")
        price_outputs.append(reply)
    else:
        reply = _lt(_lang_w, "approval_wait_plain")
    return {
        "reply": reply,
        "reply_kind": None,
        "price_outputs": price_outputs,
        "tool_outputs": list(state.get("tool_outputs", [])) + price_outputs,
    }


async def _handoff_wait_node(state: AgentState) -> AgentState:
    # F7: handoff khula hai — conversation human team ke paas hai.
    # Bot sirf sach wala intezaar-jawab dega: koi booking/order/
    # cancel/discount write ya daava nahi, pending state waisa hi.
    # Team Resolve kare to agla turn aam raaste par chalega.
    return {
        "reply": (
            "Aapki baat hamari team tak pahunch gayi hai — wo jald "
            "aapse sampark karegi. Team ke jawab tak main booking ya "
            "order nahi le sakta, kripya thoda intezaar kijiye."
        ),
        "reply_kind": None,
        "handoff": True,
    }


async def _approval_switch_node(state: AgentState) -> AgentState:
    # A2/M29: approval pending rehte dusri service maangi gayi.
    # Jawab: DB-sach wala approval status (turn-start refresh ke
    # baad amount taaza hai) + saaf choice — faisle ka intezaar ya
    # discount request withdraw karke nayi service. Koi write nahi,
    # approval waisa ka waisa pending rehta hai.
    pa = state.get("pending_approval") or {}
    sw = state.get("approval_switch_service") or {}
    svc_name = str(pa.get("service_name") or "aapki service")
    discount = pa.get("discount_inr")
    sw_name = str(sw.get("service_name") or "nayi service")
    sw_price = str(sw.get("price_inr") or "")
    price_outputs = list(state.get("price_outputs", []))
    _lang_sw = detect_language(state.get("user_message", ""))
    if discount:
        status_line = _lt(_lang_sw, "approval_wait_status_discount", name=svc_name, discount=discount)
        price_outputs.append(f"{svc_name} discount {discount}")
    else:
        status_line = _lt(_lang_sw, "approval_wait_status_plain")
    reply = status_line
    if sw_price:
        reply += " " + _lt(_lang_sw, "price_reply", name=sw_name, price=f"₹{sw_price}")
        price_outputs.append(f"{sw_name} {sw_price}")
    reply += " " + _lt(_lang_sw, "approval_switch_ask", name=sw_name)
    price_outputs.append(reply)
    return {
        "reply": reply,
        "reply_kind": None,
        "approval_switch_service": sw or None,
        "price_outputs": price_outputs,
        "tool_outputs": list(state.get("tool_outputs", [])) + price_outputs,
    }


async def _approval_switch_confirm_node(state: AgentState, *, ctx: ToolContext) -> AgentState:
    # A2/M29: customer ne switch chuna — pending approval DB me
    # withdraw karo (status expired + action.withdrawn, owner baad
    # me approve karke surprise card nahi bhej sakta) aur parked
    # interrupt ko resume-clear ke liye nishan do. Asal resume
    # run_agent_turn karta hai (approval_node withdrawn branch nayi
    # service ka marker set karta hai); resume na chale to yahan ka
    # fallback jawab + marker hi sach hai.
    from app.services.approval import cancel_pending_approval

    sw = state.get("approval_switch_service") or {}
    sw_name = str(sw.get("service_name") or "Service")
    sw_price = str(sw.get("price_inr") or "")
    cancelled = await cancel_pending_approval(
        ctx.db, conversation_id=ctx.conversation_id, reason="customer_withdrawn", now=ctx.now
    )
    booking_type = ctx.business_type in ("salon", "clinic", "coaching")
    _lang_sc = detect_language(state.get("user_message", ""))
    reply = _lt(_lang_sc, "switch_done")
    if sw_price:
        reply += " " + _lt(_lang_sc, "price_reply", name=sw_name, price=f"₹{sw_price}") + " — "
    reply += _lt(_lang_sc, "ask_day_time") if booking_type else _lt(_lang_sc, "order_ask_at_price")
    price_outputs = list(state.get("price_outputs", []))
    if sw_price:
        price_outputs.append(f"{sw_name} {sw_price}")
    price_outputs.append(reply)
    return {
        "reply": reply,
        "reply_kind": None,
        "pending_approval": None,
        "discount_context": None,
        "pending_order": None,
        "pending_offer": None,
        "pending_action": None,
        "pending_booking_context": None,
        "pending_booking_service": (
            {
                "service_id": int(sw["service_id"]),
                "service_name": sw_name,
                "price_inr": sw_price,
            }
            if sw.get("service_id")
            else None
        ),
        "approval_resume_clear_id": int(cancelled.id) if cancelled is not None else None,
        "writes_attempted": int(state.get("writes_attempted", 0)) + (1 if cancelled is not None else 0),
        "changes_made": int(state.get("changes_made", 0)) + (1 if cancelled is not None else 0),
        "tools_ran": list(state.get("tools_ran", [])) + (["cancel_pending_approval"] if cancelled is not None else []),
        "tool_events": list(state.get("tool_events", []))
        + (
            [{"tool": "cancel_pending_approval", "status": "done", "summary": f"approval_id={cancelled.id} switch"}]
            if cancelled is not None
            else []
        ),
        "price_outputs": price_outputs,
        "tool_outputs": list(state.get("tool_outputs", [])) + price_outputs,
    }


async def _opt_out_node(state: AgentState, *, ctx: ToolContext) -> AgentState:
    # A2: STOP/opt-out (belt-and-braces agent raasta; WhatsApp par
    # worker pehle hi sambhalta hai). DB record worker jaisa hi:
    # opted_out + opted_out_at, pending approval band, owner alert.
    # Poora pending set saaf — post-STOP "Hi" par purana order/
    # offer/approval kabhi resume nahi hoga. Parked approval
    # interrupt resume-clear se band hota hai.
    from app.services.approval import cancel_pending_approval, record_owner_alert

    cust = await ctx.db.get(Customer, ctx.customer_id)
    opted_at = ctx.now.isoformat()
    if cust is not None:
        prefs = dict(cust.preferences or {})
        prefs["opted_out_at"] = opted_at
        prefs["opt_out_scope"] = "marketing"
        cust.preferences = prefs
        cust.opted_out = True
        await ctx.db.commit()
    cancelled = await cancel_pending_approval(
        ctx.db, conversation_id=ctx.conversation_id, reason="opt_out", now=ctx.now
    )
    # Plain id pehle — savepoint rollback cancelled ko expire kar
    # dega aur neeche wala cancelled.id sync read MissingGreenlet
    # dega (addon_choice STOP fail).
    cancelled_id = int(cancelled.id) if cancelled is not None else None
    biz = await ctx.db.get(Business, ctx.business_id)
    if biz is not None:
        # Alert fail session poison na kare (agle turn par
        # PendingRollbackError) — savepoint me chalao. Biz taaza
        # karo: record_owner_alert settings/id sync padhta hai.
        await ctx.db.refresh(biz)
        try:
            async with ctx.db.begin_nested():
                await record_owner_alert(
                    ctx.db, business=biz, kind="handoff", details={"opt_out": True}, customer_id=ctx.customer_id
                )
        except Exception:
            # Savepoint rollback = saare object expired; caller ke
            # object taaza karo warna agla turn girega.
            await refresh_identity_map(ctx.db)
        await ctx.db.commit()
    reply = (
        "Theek hai, aapko marketing messages nahi bheje jayenge. "
        "Booking ya service ke liye kabhi bhi message kar sakte hain."
    )
    return {
        "reply": reply,
        "reply_kind": None,
        "pending_offer": None,
        "pending_action": None,
        "pending_order": None,
        "pending_booking_context": None,
        "pending_booking_service": None,
        "discount_context": None,
        "pending_approval": None,
        "approval_request": None,
        "approval_switch_service": None,
        "opt_out_cleared_at": opted_at,
        "approval_resume_clear_id": cancelled_id,
        "writes_attempted": int(state.get("writes_attempted", 0)) + 1,
        "changes_made": int(state.get("changes_made", 0)) + 1,
        "tools_ran": list(state.get("tools_ran", [])) + ["opt_out"],
        "tool_events": list(state.get("tool_events", []))
        + [{"tool": "opt_out", "status": "done", "summary": f"customer_id={ctx.customer_id}"}],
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
        "reply_kind": None,
    }


def _route_from_supervisor(state: AgentState) -> str:
    intent = state.get("intent", "unclear")
    # M6 Step 1 Fix 2: order confirm/later/cancel booking node me
    # deterministic handle hote hain (pending_order state se).
    if intent in ("order_confirm", "order_later", "order_cancel"):
        return "booking"
    # M6 Step 3: discount approval interrupt node par jayega.
    if intent == "approval":
        return "approval"
    if intent == "emergency":
        return "emergency"
    if intent == "approval_wait":
        return "approval_wait"
    if intent == "handoff_wait":
        return "handoff_wait"
    if intent == "approval_switch":
        return "approval_switch"
    if intent == "approval_switch_confirm":
        return "approval_switch_confirm"
    if intent == "opt_out":
        return "opt_out"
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
        return await _with_kb_db(
            ctx, lambda: booking_node(state, llm=llm, ctx=ctx))

    async def _support(state: AgentState) -> AgentState:
        # search_kb yahin chalta hai — ctx.db contextvar se
        # registry ke rag_search_kb tak db= ban kar jayega,
        # superseded FAQ ka purana jawab kabhi nahi aayega.
        return await _with_kb_db(
            ctx, lambda: support_node(state, llm=llm, ctx=ctx))

    async def _confirm(state: AgentState) -> AgentState:
        return await confirm_node(state, ctx=ctx)

    async def _handoff(state: AgentState) -> AgentState:
        return await _handoff_node(state, ctx=ctx)

    async def _approval(state: AgentState) -> AgentState:
        return await approval_node(state, ctx=ctx)

    async def _emergency(state: AgentState) -> AgentState:
        return await _emergency_node(state, ctx=ctx)

    async def _approval_switch_confirm(state: AgentState) -> AgentState:
        return await _approval_switch_confirm_node(state, ctx=ctx)

    async def _opt_out(state: AgentState) -> AgentState:
        return await _opt_out_node(state, ctx=ctx)

    async def _supervisor(state: AgentState) -> AgentState:
        # M6 Step 1 Fix 2: supervisor ko ctx milta hai taaki service
        # detection live services table se ho (naam hardcode nahi).
        return await supervisor_node(state, ctx=ctx)

    builder.add_node("supervisor", _supervisor)
    builder.add_node("booking", _booking)
    builder.add_node("support", _support)
    builder.add_node("confirm", _confirm)
    builder.add_node("cancel_pending", _cancel_pending_node)
    builder.add_node("approval", _approval)
    builder.add_node("handoff", _handoff)
    builder.add_node("clarify", _clarify_node)
    builder.add_node("offtopic", _offtopic_node)
    builder.add_node("emergency", _emergency)
    builder.add_node("approval_wait", _approval_wait_node)
    builder.add_node("handoff_wait", _handoff_wait_node)
    builder.add_node("approval_switch", _approval_switch_node)
    builder.add_node("approval_switch_confirm", _approval_switch_confirm)
    builder.add_node("opt_out", _opt_out)

    builder.add_edge(START, "supervisor")
    builder.add_conditional_edges(
        "supervisor",
        _route_from_supervisor,
        {
            "booking": "booking",
            "support": "support",
            "confirm": "confirm",
            "cancel_pending": "cancel_pending",
            "approval": "approval",
            "handoff": "handoff",
            "clarify": "clarify",
            "offtopic": "offtopic",
            "emergency": "emergency",
            "approval_wait": "approval_wait",
            "handoff_wait": "handoff_wait",
            "approval_switch": "approval_switch",
            "approval_switch_confirm": "approval_switch_confirm",
            "opt_out": "opt_out",
        },
    )
    for node_name in ("booking", "support", "confirm", "cancel_pending", "approval", "handoff", "clarify", "offtopic", "emergency", "approval_wait", "handoff_wait", "approval_switch", "approval_switch_confirm", "opt_out"):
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
    service_tap_id: str | None = None,
    booking_tap_id: str | None = None,
    customer_opted_out_at: str | None = None,
    flow_service_ids: list[int] | None = None,
    flow_date_iso: str | None = None,
    flow_time_cand: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Execute one conversation turn through LangGraph with grounding and Zero-Work Guard."""
    run_id = f"run_{uuid.uuid4().hex[:12]}"
    llm_client = llm or get_llm_client()
    turn_now = now or datetime.now(timezone.utc)
    # Fix38: business fields plain values me pakdo — turn ke andar
    # node commits/rollbacks ORM row ko expire kar sakte hain aur
    # baad ka business.* read MissingGreenlet de sakta hai.
    business_id = int(business.id)
    business_name = business.name
    business_type = business.type
    ctx = ToolContext(
        db=db,
        business_id=business_id,
        business_type=business_type,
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

    _phase = {"started": False}

    async def _invoke(checkpointer: Any) -> AgentState:
        graph = build_agent_graph(llm=llm_client, ctx=ctx, checkpointer=checkpointer)
        prev = await graph.aget_state(config)
        prev_values = prev.values if prev and prev.values else {}
        history = list(prev_values.get("messages", []))
        history.append({"role": "user", "content": user_message})
        history = history[-MAX_HISTORY_TURNS:]

        # A2 turn-start refresh (DB sach checkpoint se aage hai):
        # 1) pending_approval: worker supersede/withdrawal ke baad
        #    checkpoint wala purana amount kabhi na dikhe — pending
        #    approval DB se taaza bharo; decided/withdrawn ho to
        #    checkpoint pending saaf (resume raasta uska malik hai).
        # 2) opt-out watermark: worker STOP par agent turn nahi
        #    chalata, isliye naya opted_out_at milte hi poora
        #    pending set saaf — post-STOP "Hi" fresh greeting hai,
        #    purana order/offer resume kabhi nahi.
        _refresh: dict[str, Any] = {}
        _pa_prev = prev_values.get("pending_approval") or {}
        if _pa_prev.get("approval_id"):
            # Latency pack 4: get + refresh do chakkar the;
            # populate_existing ek hi query me taaza row deta hai.
            _appr_row = await db.get(
                Approval, int(_pa_prev["approval_id"]), populate_existing=True
            )
            if _appr_row is None:
                _refresh["pending_approval"] = None
            if _appr_row is not None:
                if _appr_row.status == "pending":
                    _act = dict(_appr_row.action or {})
                    _refresh["pending_approval"] = {
                        "approval_id": int(_appr_row.id),
                        "service_id": int(_act.get("service_id") or 0),
                        "service_name": str(_act.get("service_name") or ""),
                        "discount_inr": _act.get("discount_inr"),
                        "final_price_inr": _act.get("final_price_inr"),
                        "price_inr": _act.get("price_inr"),
                        "scope": "order" if _act.get("scope") == "order" else "service",
                        "status": "pending",
                        "items": list(_act.get("items") or []),
                    }
                else:
                    _refresh["pending_approval"] = None
        # Latency pack 4: caller customer row taaza laata hai,
        # opted_out_at wahi se plain value me aa jata hai — har
        # turn ek db.get chakkar bekaar tha. Param na mile
        # (eval/dusre caller) to purana raasta waisa hi hai.
        if customer_opted_out_at is not None:
            _opted_at = str(customer_opted_out_at or "")
        else:
            _cust_row = await db.get(Customer, customer_id)
            _opted_at = str(((_cust_row.preferences or {}).get("opted_out_at") or "")) if _cust_row is not None else ""
        # Flows multi-select (27 Dec): worker token verify +
        # live whitelist karke ids deta hai. Yahan wo maujooda
        # pending_booking_context me merge hoti hain (picker ka
        # din/samay bacha rehta hai; token wala din sirf tab
        # lagta hai jab context me din na ho) — nodes ka multi
        # draft raasta wahi purana hai, naya state key nahi.
        if flow_service_ids:
            _prev_ctx = dict(prev_values.get("pending_booking_context") or {})
            _flow_ctx = {
                **_prev_ctx,
                "kind": "flow_selected",
                "service_id": int(flow_service_ids[0]),
                "service_ids": [int(i) for i in flow_service_ids],
            }
            if not _flow_ctx.get("date_iso") and flow_date_iso:
                _flow_ctx["date_iso"] = str(flow_date_iso)[:10]
            if not _flow_ctx.get("time_cand") and flow_time_cand:
                _flow_ctx["time_cand"] = flow_time_cand
            _refresh["pending_booking_context"] = _flow_ctx
        if _opted_at and _opted_at != str(prev_values.get("opt_out_cleared_at") or ""):
            _refresh.update(
                {
                    "pending_offer": None,
                    "pending_action": None,
                    "pending_order": None,
                    "pending_booking_context": None,
                    "pending_booking_service": None,
                    "discount_context": None,
                    "pending_approval": None,
                    "approval_request": None,
                    "approval_switch_service": None,
                    "opt_out_cleared_at": _opted_at,
                }
            )
            print(f"{jtag}opt_out_clear opted_out_at={_opted_at}", flush=True)


        # Audit-fix: TTL + stale-price jaanch (turn shuru hone se
        # pehle). _refresh me pehle se aaya pending (flow/opt-out)
        # yahan dobara nahi chhuega.
        try:
            _ttl_hours = float(get_settings().pending_state_ttl_hours)
        except Exception:
            _ttl_hours = 24.0
        for _key in PENDING_TTL_KEYS:
            if _key in _refresh:
                continue
            _prev_pending = prev_values.get(_key)
            if _prev_pending and pending_expired(_prev_pending, turn_now, _ttl_hours):
                _refresh[_key] = None
                print(f"{jtag}pending_ttl_clear {_key}", flush=True)
                if _key == "pending_order":
                    _refresh["discount_context"] = None
        _fresh_price_sources: list[str] = []
        _price_keys = [
            _k for _k in PENDING_TTL_KEYS
            if _pending_price_pairs(_refresh.get(_k, prev_values.get(_k)))
        ]
        if _price_keys:
            try:
                _live_rows = (
                    await db.execute(
                        select(Service).where(
                            Service.business_id == business_id,
                            Service.status == "live",
                            Service.active.is_(True),
                        )
                    )
                ).scalars().all()
                _live_by_id: dict[int, float] = {}
                _live_by_name: dict[str, float] = {}
                for _svc in _live_rows:
                    _live_price = _price_value(_svc_price_str(_svc))
                    if _live_price is None:
                        continue
                    _live_by_id[int(_svc.id)] = _live_price
                    _live_by_name[str(_svc.name or "").strip().lower()] = _live_price
                # Order-scope discount_context ka anchor (order kul)
                # sibling pending_order ke items ki live kul rakam
                # hai; service-scope ka anchor pending_offer ki
                # live price. Bina hint ke composite naam table me
                # na milne par negotiation galat saaf ho jati thi.
                _dc_anchor_hint: float | None = None
                _sibling_order = _refresh.get(
                    "pending_order", prev_values.get("pending_order"))
                if isinstance(_sibling_order, dict):
                    _dc_anchor_hint, _gone_hint = _pending_live_anchor(
                        _sibling_order, _live_by_id, _live_by_name)
                    if _gone_hint:
                        _dc_anchor_hint = None
                if _dc_anchor_hint is None:
                    _sibling_offer = _refresh.get(
                        "pending_offer", prev_values.get("pending_offer"))
                    if isinstance(_sibling_offer, dict):
                        _dc_anchor_hint, _gone_hint = _pending_live_anchor(
                            _sibling_offer, _live_by_id, _live_by_name)
                        if _gone_hint:
                            _dc_anchor_hint = None
                for _key in _price_keys:
                    _pending_val = _refresh.get(_key, prev_values.get(_key))
                    _hint = _dc_anchor_hint if _key == "discount_context" else None
                    if not _pending_price_stale(
                        _pending_val, _live_by_id, _live_by_name,
                        anchor_hint=_hint,
                    ):
                        # Isi turn live table/arithmetic se verify
                        # hui rakamien — guard ke liye taaza source
                        # hai, purana carry nahi. Final/discount/
                        # total bhi hai taaki confirm jawab wahi
                        # rakam bole to guard sach par pass ho.
                        _fresh_price_sources.extend(
                            _pending_verified_sources(
                                _pending_val, _live_by_id, _live_by_name,
                                anchor_hint=_hint,
                            )
                        )
                        continue
                    if _key == "pending_booking_context" and isinstance(_pending_val, dict):
                        # Context ki price taaza karke rakho — din/
                        # samay ki pasand bach jayegi, rakam live
                        # table wali hi dikhegi. Band service list
                        # se hat jayegi.
                        _ctx_new = dict(_pending_val)
                        _ctx_services = []
                        for _item in list(_ctx_new.get("services") or []):
                            if not isinstance(_item, dict):
                                continue
                            if _pending_is_pseudo_row(_item):
                                # "Bas, aage badho" row asal service
                                # nahi hai — refresh me bhi waisi hi
                                # rahegi, warna addon context har
                                # turn badal jata tha.
                                _ctx_services.append(dict(_item))
                                continue
                            try:
                                _sid = int(_item.get("id") or _item.get("service_id") or 0)
                            except (TypeError, ValueError):
                                _sid = 0
                            if _sid in _live_by_id:
                                _item_new = dict(_item)
                                _item_new["price_inr"] = str(int(_live_by_id[_sid]))
                                _ctx_services.append(_item_new)
                        _ctx_new["services"] = _ctx_services
                        _ctx_chosen = []
                        for _item in list(_ctx_new.get("chosen") or []):
                            if not isinstance(_item, dict):
                                continue
                            try:
                                _sid = int(_item.get("id") or _item.get("service_id") or 0)
                            except (TypeError, ValueError):
                                _sid = 0
                            if _sid in _live_by_id:
                                _item_new = dict(_item)
                                _item_new["price_inr"] = str(int(_live_by_id[_sid]))
                                _ctx_chosen.append(_item_new)
                        if _ctx_new.get("chosen") is not None:
                            _ctx_new["chosen"] = _ctx_chosen
                            if _ctx_chosen and _ctx_new.get("total_inr") is not None:
                                _ctx_new["total_inr"] = str(int(sum(
                                    _live_by_id[int(_c.get("id") or _c.get("service_id") or 0)]
                                    for _c in _ctx_chosen
                                )))
                        if _ctx_new.get("price_inr") is not None:
                            try:
                                _ctx_sid = int(_ctx_new.get("service_id") or 0)
                            except (TypeError, ValueError):
                                _ctx_sid = 0
                            if _ctx_sid in _live_by_id:
                                _ctx_new["price_inr"] = str(int(_live_by_id[_ctx_sid]))
                        _refresh[_key] = _ctx_new
                    else:
                        _refresh[_key] = None
                        if _key in ("pending_order", "pending_offer"):
                            _refresh["discount_context"] = None
                    print(f"{jtag}pending_stale_price_clear {_key}", flush=True)
            except Exception as _exc:
                # Jaanch fail ho to turn mat roko — price guard aur
                # booking-time live clamp peeche khade hain.
                print(
                    f"{jtag}pending_price_check fail {type(_exc).__name__}",
                    flush=True,
                )
                try:
                    await db.rollback()
                except Exception:
                    pass

        initial_input: AgentState = {
            "business_id": business_id,
            "business_name": business_name,
            "business_type": business_type,
            "customer_id": customer_id,
            "conversation_id": conversation_id,
            "run_id": run_id,
            "user_message": user_message,
            # M6 Step 1: fresh every turn so a stale tap never persists.
            "slot_tap_id": slot_tap_id,
            "service_tap_id": service_tap_id,
            "booking_tap_id": booking_tap_id,
            # Greeting-button fix: reply_kind har turn fresh None se
            # shuru hota hai; sirf interactive jawab dene wala node ise
            # set karta hai. Purana turn ka kind agle jawab par buttons
            # nahi laga sakta.
            "reply_kind": None,
            # Fix3 (g25): approval_request bhi har customer turn
            # fresh None se shuru hota hai (supervisor use har turn
            # bharta hai). Resume-rebuild ka seeded request
            # checkpoint me reh jaye to agla customer turn (jaise
            # card ke baad "Order confirm") seeded override se
            # approval node par ghum jata tha aur naya pending
            # approval ban jata tha — order kabhi banta hi nahi
            # tha. Rebuild invoke apna seed khud deta hai, isliye
            # customer turn par purana seed kabhi nahi chalega.
            "approval_request": None,
            "messages": history,
            "tool_outputs": [],
            # Audit-fix (High 6): price_outputs / kb_price_amounts
            # har turn KHALI se shuru — pichhle turn ki verified
            # price is turn ke guard ko pass nahi karegi. Is turn
            # me price bolna hai to node ko live services table se
            # taaza source dena hoga. kb_sources bhi reset, sirf
            # server-side (user decision 2026-12-19).
            "price_outputs": list(_fresh_price_sources),
            "kb_price_amounts": [],
            "kb_sources": [],
            "tools_ran": [],
            "tool_events": [],
            "writes_attempted": 0,
            "changes_made": 0,
            "no_change_reason": None,
            "handoff": False,
            # HARD-12: purana handoff_reason agle turn me leak nahi
            # hoga — har turn fresh, supervisor is turn ka tay karega.
            "handoff_reason": None,
            "llm_usage": [],
        }
        if _refresh:
            initial_input.update(_refresh)  # type: ignore[typeddict-item]
        _phase["started"] = True
        result = await graph.ainvoke(initial_input, config=config)
        # M6 Step 3: approval interrupt par turn ruka hai — customer ko
        # pending wala sach jawab jayega, asal kaam resume par hoga.
        interrupts = result.get("__interrupt__") if isinstance(result, dict) else None
        if interrupts:
            payload = interrupts[0].value if hasattr(interrupts[0], "value") else {}
            payload = payload if isinstance(payload, dict) else {}
            result = {k: v for k, v in result.items() if k != "__interrupt__"}
            result["reply"] = str(payload.get("reply") or "")
            result["reply_kind"] = None
            result["approval_pending"] = True
            result["approval_id"] = payload.get("approval_id")
            result["pending_approval"] = {
                "approval_id": payload.get("approval_id"),
                "service_id": payload.get("service_id"),
                "service_name": payload.get("service_name"),
                "discount_inr": payload.get("discount_inr"),
                "final_price_inr": payload.get("final_price_inr"),
                "price_inr": payload.get("price_inr"),
                "scope": payload.get("scope") or "service",
                "status": "pending",
                "items": list(payload.get("items") or []),
            }
            result["price_outputs"] = list(result.get("price_outputs", [])) + list(
                payload.get("price_sources", [])
            )
            result["tool_outputs"] = list(result.get("tool_outputs", [])) + list(
                payload.get("price_sources", [])
            )
            # pending_approval checkpoint me bhi rakho taaki agle
            # customer turn par approval_wait resume kaam kare.
            _stamped = _stamped_pendings(result, turn_now)
            result.update(_stamped)
            await graph.aupdate_state(
                config,
                {"pending_approval": result["pending_approval"], **_stamped},
            )
            print(f"{jtag}approval_interrupt approval_id={payload.get('approval_id')}", flush=True)
            return result
        # A2: switch-confirm / opt-out node ne approval DB me band
        # kar diya hai — parked interrupt ko yahin resume-clear karo
        # taaki approval_node withdrawn branch se final sach (nayi
        # service marker / opt-out saafai) checkpoint me pakka ho.
        # Resume na chale (checkpoint gaya) to node ka fallback
        # jawab + marker hi rehta hai.
        _clear_id = result.get("approval_resume_clear_id")
        if _clear_id:
            try:
                from langgraph.types import Command as _ResumeCommand

                _snap = await graph.aget_state(config)
                if _snap is not None and _snap.next:
                    _resumed = await graph.ainvoke(
                        _ResumeCommand(resume={"decision": "expired", "approval_id": int(_clear_id)}),
                        config=config,
                    )
                    if isinstance(_resumed, dict) and not _resumed.get("__interrupt__"):
                        _keep_reply = str(_resumed.get("reply") or result.get("reply") or "")
                        result = {**_resumed, "reply": _keep_reply}
                        # Fix8-C: resumed_at ab caller safal resume
                        # ke baad lagata hai (approval_node nahi) —
                        # clear resume safal hua hai, nishan lagao
                        # taaki withdrawn record taaza maang par
                        # dobara reuse na ho.
                        _clear_row = await db.get(
                            Approval, int(_clear_id), populate_existing=True
                        )
                        if _clear_row is not None:
                            _clear_action = dict(_clear_row.action or {})
                            if not _clear_action.get("resumed_at"):
                                _clear_action["resumed_at"] = turn_now.isoformat()
                                _clear_row.action = _clear_action
                                await db.commit()
                        print(f"{jtag}approval_resume_clear approval_id={_clear_id}", flush=True)
            except Exception as _exc:
                print(
                    f"{jtag}approval_resume_clear fail approval_id={_clear_id} "
                    f"error_class={type(_exc).__name__}",
                    flush=True,
                )
        # Audit-fix: confirm safal (asal write hua) to kharch ho
        # chuka pending yahin saaf — purana pending agle "haan"
        # par dobara confirm nahi hoga. Write na hua ho
        # (clarify/approval) to pending waisa hi rahega.
        # Regression2 (matrix negotiating/pending-order +
        # golden g3/category): order confirm par Order+Lead
        # banta hai (changes>0) AUR node usi jawab me slot step
        # ka naya pending_action/pending_offer +
        # reply_kind="slot_list" deta hai. Purana blanket clear
        # wahi naya slot pending mita deta tha — jawab me slot
        # offer text, par pending_action None (invariant fail,
        # agla haan/tap invalid). Isliye interactive next-step
        # wala pending (slot/confirm/list jawab ke saath aaya
        # action/offer) bachega; sirf kharch hua pending saaf
        # hoga. Order card dobara aaya ho (reply_kind="order")
        # to pending_order bhi waisa hi rahega. Discount context
        # sirf tab bachega jab next-step offer usi service ka ho
        # (discount wahi booking par lagna hai); order-scope /
        # dusri service ka discount confirm ke saath khatm.
        if (
            result.get("intent") in ("confirm", "order_confirm")
            and int(result.get("changes_made") or 0) > 0
            and not result.get("pending_approval")
        ):
            _next_kind = str(result.get("reply_kind") or "")
            _next_step = _next_kind in (
                "slot_list", "confirm", "time_choice",
                "staff_choice", "service_list",
            ) and bool(
                result.get("pending_action") or result.get("pending_offer")
            )
            if not (
                _next_kind == "order" and result.get("pending_order")
            ):
                result["pending_order"] = None
            if not _next_step:
                result["pending_offer"] = None
                result["pending_action"] = None
            _dc_done = result.get("discount_context") or {}
            _offer_done = result.get("pending_offer") or {}
            _action_done = result.get("pending_action") or {}
            _next_sids = {
                int(_sid_done)
                for _sid_done in (
                    [_offer_done.get("service_id")]
                    + list(_offer_done.get("service_ids") or [])
                    + [
                        (_action_done.get("arguments") or {}).get(
                            "service_id"
                        )
                    ]
                )
                if str(_sid_done or "").isdigit() and int(_sid_done or 0)
            }
            _keep_dc = bool(
                _next_step
                and isinstance(_dc_done, dict)
                and _dc_done.get("final_price_inr") is not None
                and _dc_done.get("scope") != "order"
                and str(_dc_done.get("service_id") or "").isdigit()
                and int(_dc_done.get("service_id") or 0) in _next_sids
            )
            if not _keep_dc:
                result["discount_context"] = None
        _stamped = _stamped_pendings(result, turn_now)
        result.update(_stamped)
        updated_history = list(result.get("messages", history))
        updated_history.append({"role": "assistant", "content": result.get("reply", "")})
        await graph.aupdate_state(
            config,
            {"messages": updated_history[-MAX_HISTORY_TURNS:], **_stamped},
        )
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
                saver = await _get_pg_saver()
                print(f"{jtag}state load checkpointer=Postgres", flush=True)
                return await asyncio.wait_for(_invoke(saver), timeout=45.0)

            final_state = await _run_with_pg()
            # Safal PG state Memory me mirror — agla turn PG
            # load par fail ho to fallback ko wahi pending
            # state milega, khaali thread nahi.
            await _mirror_state(
                _get_fallback_memory_saver(), config, dict(final_state),
                ctx=ctx, llm=llm_client,
            )
        except Exception as exc:
            # Session poison ho tabhi rollback — healthy session
            # par rollback caller ke saare object expire kar deta
            # hai aur agla turn MissingGreenlet par girta hai
            # (fix61 Batch 1: g32, addon STOP, f7). Aadha chala
            # turn ho to uncommitted writes phenkne ke liye force
            # rollback, par refresh ke saath.
            await _reset_pg_saver()
            try:
                await rollback_and_refresh(db, force=_phase["started"])
            except Exception:
                pass
            if _phase["started"]:
                # Turn aadha chal chuka hai (writes commit ho
                # sakte hain) — dobara chalana duplicate write
                # karega. Saaf error worker retry ko jayega.
                print(f"{jtag}checkpointer PG fail turn ke beech ({type(exc).__name__}: {str(exc)[:200]}) — fallback nahi, raise", flush=True)
                raise
            print(f"{jtag}state load checkpointer=MemorySaver fallback ({type(exc).__name__}: {str(exc)[:200]})", flush=True)
            final_state = await _invoke(_get_fallback_memory_saver())
            # Fallback state PG me wapas likhne ki koshish —
            # agla PG turn purane state par na laute.
            try:
                _saver_m = await _get_pg_saver()
                await asyncio.wait_for(
                    _mirror_state(_saver_m, config, dict(final_state), ctx=ctx, llm=llm_client),
                    timeout=5.0,
                )
            except Exception:
                await _reset_pg_saver()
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
                    business_id=business_id,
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
            reply = _lt(detect_language(user_message), "grounding_handoff")
            handoff = True
            # Reply badal gaya hai (handoff text) — purane reply ke
            # buttons is par nahi lagne chahiye.
            final_state = {**final_state, "reply_kind": None}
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
                    business_id=business_id,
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
        "handoff_reason": final_state.get("handoff_reason"),
        "intent": final_state.get("intent"),
        "pending_action": final_state.get("pending_action"),
        "pending_offer": final_state.get("pending_offer"),
        "pending_order": final_state.get("pending_order"),
        "pending_booking_context": final_state.get("pending_booking_context"),
        "reply_kind": final_state.get("reply_kind"),
        "pending_booking_service": final_state.get("pending_booking_service"),
        "pending_approval": final_state.get("pending_approval"),
        "discount_context": final_state.get("discount_context"),
        "approval_switch_service": final_state.get("approval_switch_service"),
        # M6 Step 3: approval interrupt par ruka turn.
        "approval_pending": bool(final_state.get("approval_pending")),
        "approval_id": final_state.get("approval_id"),
        "tool_events": final_state.get("tool_events", []),
        "run_summary": summary,
    }


def _resume_result_problem(result: Any, action: dict[str, Any], status: str) -> str | None:
    """Resume result asal me faisle wala jawab hai ya nahi (Fix3 g25).

    Return None = result sahi hai; warna problem ka chhota naam.
    Decided approval ke baad waiting/pending text, Maafi fail text,
    khali reply, ya order-scope par card ke bina wala jawab safal
    resume NAHI hai — pehle aisa result bhi "safal" mankar
    resumed_at lag jata tha aur customer ko approve ke baad bhi
    wahi pending text milta tha, discount card kabhi banta hi
    nahi tha. Order-scope approved par card ki poori pehchan
    jaancho: reply_kind="order", pending_order, Actual price
    line, aur pending_order ka discount/total DB action se match.
    """
    if not isinstance(result, dict):
        return "result_missing"
    reply = str(result.get("reply") or "")
    if not reply.strip():
        return "reply_empty"
    if reply.startswith("Maafi, ye request abhi poori nahi ho paayi"):
        return "generic_fail_reply"
    _pa = result.get("pending_approval") or {}
    if str(_pa.get("status") or "") == "pending":
        return "stale_waiting"
    if "discount ki request admin" in reply and (
        "bhej di hai" in reply or "ke paas hai" in reply
    ):
        return "waiting_reply"
    if action.get("scope") == "order":
        pending = result.get("pending_order") or {}
        if result.get("reply_kind") != "order" or not pending:
            return "order_card_missing"
        if status == "approved" and not action.get("withdrawn"):
            if "Actual price" not in reply or "Total price" not in reply:
                return "order_card_missing"
            _disc = int(action.get("discount_inr") or 0)
            _final = int(action.get("final_price_inr") or 0)
            if int(pending.get("discount_inr") or 0) != _disc:
                return "order_card_discount_mismatch"
            if _final and int(float(pending.get("total_inr") or 0)) != _final:
                return "order_card_total_mismatch"
    return None


async def _build_db_order_resume_card(
    db: AsyncSession,
    *,
    ctx: ToolContext,
    business_name: str,
    approval_id: int,
    prev_order: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """Order-scope faisle ka card seedha DB sach se banao (Fix3 g25).

    Last-resort raasta: graph resume (Command/rebuild) card na de
    to bhi customer ko approve ke baad card milega — numbers live
    services table se (service gayab ho to DB action ke items
    snapshot se, approval_node wala hi fallback), discount/final
    DB action se. Customer/client ke bole number yahan kabhi
    nahi aate (hack pass: faisla + amount dono server-side DB
    record se hain; pending approval par ye kabhi nahi chalta).
    Return ainvoke-result jaisa dict (reply/reply_kind/
    pending_order/discount_context/sources) ya None jab record
    order-scope decided na ho ya items hi na hon.
    """
    from app.services.approval import approval_expired_reply

    appr = await db.get(Approval, int(approval_id), populate_existing=True)
    if appr is None or appr.status == "pending":
        return None
    action = dict(appr.action or {})
    if action.get("scope") != "order":
        return None
    _item_ids = [
        int(it.get("service_id") or 0)
        for it in list(action.get("items") or [])
        if int(it.get("service_id") or 0)
    ]
    if not _item_ids:
        return None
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
        live_price = int(action.get("price_inr") or 0)
        svc_name = str(action.get("service_name") or "Service")
    if live_price <= 0:
        return None
    discount = max(0, min(int(action.get("discount_inr") or 0), live_price))
    final_price = max(0, live_price - discount)
    prev = prev_order or {}
    sources = _order_discount_sources(order_items, live_price, discount, final_price)
    discount_context: dict[str, Any] | None = None
    if action.get("withdrawn"):
        pending_card = _full_price_pending_order(
            order_items, prev, live_total_str=str(live_price)
        )
        reply = (
            "Discount ki request withdraw kar di hai. Aapka order poore price par ye raha:\n"
            + _order_summary_text(
                business_name or "Salon",
                order_items,
                prev.get("unknown_addon"),
                str(live_price),
                None,
            )
        )
    elif appr.status == "approved":
        _prev_version = int(prev.get("summary_version") or 0)
        _same_summary = (
            int(prev.get("discount_inr") or 0) == discount
            and [int(it.get("service_id") or 0) for it in list(prev.get("items") or [])]
            == [int(it["service_id"]) for it in order_items]
        )
        pending_card = {
            "items": order_items,
            "unknown_addon": prev.get("unknown_addon"),
            "total_inr": str(final_price),
            "live_total_inr": str(live_price),
            "discount_inr": discount,
            "summary_version": _prev_version if _same_summary and _prev_version else _prev_version + 1,
            "requested_date": prev.get("requested_date"),
            "order_id": None,
            "out_of_stock_names": list(prev.get("out_of_stock_names") or []),
            "delivery_requested": bool(prev.get("delivery_requested")),
            "delivery_address": prev.get("delivery_address"),
            "awaiting_address": bool(prev.get("awaiting_address")),
            "delivery_context": prev.get("delivery_context"),
        }
        reply = (
            _lt(detect_language(str(action.get("customer_message") or "")), "discount_approved", discount=discount) + "\n"
            + _order_summary_text(
                business_name or "Salon",
                order_items,
                prev.get("unknown_addon"),
                str(final_price),
                None,
                discount_inr=discount,
                live_total_str=str(live_price),
            )
        )
        discount_context = {
            "scope": "order",
            "service_id": 0,
            "service_name": svc_name,
            "price_inr": live_price,
            "discount_inr": discount,
            "final_price_inr": final_price,
            "source": "approved",
            "approval_id": int(appr.id),
        }
    elif appr.status == "expired":
        pending_card = _full_price_pending_order(
            order_items, prev, live_total_str=str(live_price)
        )
        reply = approval_expired_reply(svc_name, live_price, booking_type=False)
    else:  # rejected
        pending_card = _full_price_pending_order(
            order_items, prev, live_total_str=str(live_price)
        )
        _lang_rj = detect_language(str(action.get("customer_message") or ""))
        reply = (
            _lt(_lang_rj, "discount_rejected")
            + " "
            + _lt(_lang_rj, "price_reply", name=svc_name, price=f"₹{live_price}")
            + " — "
            + _lt(_lang_rj, "order_ask_at_price")
        )
    return {
        "reply": reply,
        "reply_kind": "order",
        "pending_order": pending_card,
        "pending_approval": None,
        "pending_offer": None,
        "pending_action": None,
        "pending_booking_context": None,
        "pending_booking_service": None,
        "approval_switch_service": None,
        "discount_context": discount_context,
        "tool_outputs": sources + [reply],
        "price_outputs": sources + [reply],
        "tools_ran": [],
        "tool_events": [],
        "writes_attempted": 0,
        "changes_made": 0,
        "messages": [],
    }


async def write_db_resume_card_state(
    db: AsyncSession,
    *,
    business: Business,
    customer_id: int,
    conversation_id: int,
    approval_id: int,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """DB card banao + checkpoint pending_order wahi card rakho.

    Admin fallback ke liye (resume exception par bhi card +
    sahi confirm-state mile): card DB sach se banta hai aur
    checkpoint me pending_order=card likha jata hai, taaki
    customer ka Order confirm final total par hi bane (purana
    full-price pending_order confirm par galat total bana deta).
    Saver best-effort hai (PG -> MemorySaver fallback, resume
    wala hi kram); state likhna fail ho to bhi card lautta hai
    (send ho sakta hai, confirm-state purana rahega — aakhri
    raasta). Return resume-dict jaisa {reply, reply_kind,
    pending_order, discount_context, pending_approval} ya None.
    """
    turn_now = now or datetime.now(timezone.utc)
    ctx = ToolContext(
        db=db,
        business_id=int(business.id),
        business_type=business.type,
        customer_id=customer_id,
        conversation_id=conversation_id,
        run_id=f"run_{uuid.uuid4().hex[:12]}",
        now=turn_now,
    )
    card = await _build_db_order_resume_card(
        db,
        ctx=ctx,
        business_name=business.name,
        approval_id=int(approval_id),
        prev_order=None,
    )
    if card is None:
        return None
    config = {"configurable": {"thread_id": f"conv:{conversation_id}"}}
    state_write = {
        "reply": card["reply"],
        "reply_kind": "order",
        "pending_order": card["pending_order"],
        "pending_approval": None,
        "pending_offer": None,
        "pending_action": None,
        "pending_booking_context": None,
        "pending_booking_service": None,
        "approval_switch_service": None,
        "discount_context": card.get("discount_context"),
        "approval_request": None,
    }

    async def _write(cp: Any) -> None:
        graph = build_agent_graph(llm=None, ctx=ctx, checkpointer=cp)  # type: ignore[arg-type]
        snap = await graph.aget_state(config)
        history = list((snap.values or {}).get("messages", [])) if snap is not None else []
        history.append({"role": "assistant", "content": card["reply"]})
        await graph.aupdate_state(
            config, {**state_write, "messages": history[-MAX_HISTORY_TURNS:]}
        )

    try:
        saver = await _get_pg_saver()
        await asyncio.wait_for(_write(saver), timeout=30.0)
    except Exception as exc:
        await _reset_pg_saver()
        print(
            f"approval_resume card_state PG fail ({type(exc).__name__}) -> MemorySaver",
            flush=True,
        )
        try:
            await _write(_get_fallback_memory_saver())
        except Exception as exc2:
            print(
                f"approval_resume card_state write fail ({type(exc2).__name__})",
                flush=True,
            )
    return {
        "reply": card["reply"],
        "reply_kind": "order",
        "pending_order": card["pending_order"],
        "pending_approval": None,
        "pending_offer": None,
        "pending_action": None,
        "pending_booking_context": None,
        "discount_context": card.get("discount_context"),
    }


async def resume_approval_turn(
    db: AsyncSession,
    *,
    business: Business,
    customer_id: int,
    conversation_id: int,
    approval_id: int,
    decision: str,
    llm: LLMProvider | None = None,
    use_postgres_checkpointer: bool = True,
    checkpointer: Any = None,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """Interrupt par ruke turn ko owner ke faisle se resume karo (M6 Step 3).

    Return {reply, pending_action, pending_offer, ...} ya None jab is
    conversation par koi interrupt pending nahi hai (checkpoint gaya ho
    to caller DB action se fallback jawab bhejta hai — kaam phir bhi
    sach par rehta hai). Faisla DB se padha jata hai approval_node me;
    yahan sirf resume signal jata hai.
    """
    from langgraph.types import Command

    run_id = f"run_{uuid.uuid4().hex[:12]}"
    # Resume par sirf approval node poora hota hai (LLM nahi chalta);
    # client banana fail ho to bhi resume rukna nahi chahiye.
    llm_client = llm
    if llm_client is None:
        try:
            llm_client = get_llm_client()
        except Exception:
            llm_client = None
    turn_now = now or datetime.now(timezone.utc)
    # Fix38: plain values (rollback-safe) — upar run_agent_turn wala note.
    business_id = int(business.id)
    business_type = business.type
    business_name = business.name
    ctx = ToolContext(
        db=db,
        business_id=business_id,
        business_type=business_type,
        customer_id=customer_id,
        conversation_id=conversation_id,
        run_id=run_id,
        now=turn_now,
    )
    config = {"configurable": {"thread_id": f"conv:{conversation_id}"}}

    async def _expire_phantom_interrupt(interrupts: Any) -> None:
        # Fix8-C: resume invoke dobara interrupt de to matlab ek
        # NAYA pending approval ban gaya hai (decided record reuse
        # nahi hua). Wo phantom pending owner ke pending count ko
        # wapas badha deta hai aur customer ko dusri baar pending
        # jaal me phansa sakta hai — use yahin band karo
        # (expired + resumed_at + resume_failed: find_reusable aur
        # rebuild guard dono use dobara nahi uthayenge, expiry
        # notify bhi nahi jayegi kyunki row pehle se expired hai).
        try:
            payload = (
                interrupts[0].value
                if interrupts and hasattr(interrupts[0], "value")
                else {}
            )
            phantom_id = int((payload or {}).get("approval_id") or 0)
        except Exception:
            phantom_id = 0
        if not phantom_id or phantom_id == int(approval_id):
            return
        try:
            row = await db.get(Approval, phantom_id, populate_existing=True)
            if row is not None and row.status == "pending":
                act = dict(row.action or {})
                act["resume_failed"] = True
                act["resumed_at"] = turn_now.isoformat()
                row.action = act
                row.status = "expired"
                await db.commit()
                print(
                    f"approval_resume phantom_expired approval_id={phantom_id} "
                    f"decided_id={approval_id}",
                    flush=True,
                )
        except Exception as exc:
            await rollback_and_refresh(db, force=True)
            print(
                f"approval_resume phantom_cleanup fail approval_id={phantom_id} "
                f"error_class={type(exc).__name__}",
                flush=True,
            )

    _resume_phase = {"started": False}

    async def _invoke_resume(cp: Any) -> dict[str, Any] | None:
        graph = build_agent_graph(llm=llm_client, ctx=ctx, checkpointer=cp)
        snap = await graph.aget_state(config)

        async def _rebuild_from_db(snap: Any) -> dict[str, Any] | None:
            # Fix5-B (g25): DB-rebuild ab sirf "next khali" par
            # nahi bandha hai. Parked interrupt asal me approval
            # node par na ho (beech wala customer turn checkpoint
            # ka next badal chuka ho, ya Command resume stale
            # waiting state lauta de) to faisla DB se rebuild
            # hoga — checkpoint gaya/badla ho tab bhi card
            # banta hai, customer pending text par atka nahi
            # rehta. Guard wahi purane hain (decided record,
            # resumed_at nahi, asal resume data).
            # Fix18 (g25): parked interrupt checkpoint me nahi hai
            # (beech wala customer turn — approval_wait — poora
            # graph invoke chalakar checkpoint ka next badal deta
            # hai). Faisla DB me pakka hai, isliye resume fresh
            # invoke se rebuild hota hai: DB action se wahi
            # discount maang dobara chalti hai, supervisor use
            # approval intent banata hai, aur approval_node
            # decided record dekhkar interrupt skip karke seedha
            # card/resume handling deta hai. Checkpoint gaya ho
            # tab bhi customer ko fallback plain-text nahi, asal
            # card + buttons milte hain.
            appr_row = await db.get(Approval, int(approval_id))
            if appr_row is None or appr_row.status == "pending":
                return None
            action = dict(appr_row.action or {})
            if action.get("resumed_at"):
                return None
            _discount = int(action.get("discount_inr") or action.get("amount_inr") or 0)
            if not _discount:
                return None
            # Fix8-C: rebuild tabhi chalega jab DB action me asal
            # resume data ho (service scope: service_id; order
            # scope: items). Seeded/legacy action (sirf amount_inr,
            # service_id nahi) par rebuild approval_node ko
            # service_id=0 dekar "Maafi, ye request abhi poori
            # nahi ho paayi" customer tak leak karta tha, jabki
            # faisla approve ho chuka tha. Aise record par None
            # do — caller DB fallback se sach wala ₹amount jawab
            # bhejega aur faisla DB me waisa hi rahega.
            if action.get("scope") == "order":
                if not list(action.get("items") or []):
                    return None
            elif not int(action.get("service_id") or 0):
                return None
            if action.get("scope") == "order":
                _resume_msg = f"{_discount} discount do"
            else:
                _resume_msg = (
                    f"{str(action.get('service_name') or 'Service')} par "
                    f"{_discount} discount do"
                )
            _prev_values = dict(snap.values) if snap is not None and snap.values else {}
            _history = list(_prev_values.get("messages", []))
            _history.append({"role": "user", "content": _resume_msg})
            # Fix5-B: checkpoint gaya ho (restart / saver badla)
            # to pending_order checkpoint me nahi milega — DB
            # action ke items snapshot se wahi pending_order
            # dobara banao taaki rebuild poori tarah DB-sach par
            # chale (card ke items/Total approval_node DB action
            # se hi banata hai; ye carry sirf prev_order ki
            # pehchan — summary_version/unknown_addon — sach
            # rakhta hai).
            _pending_order_carry = _prev_values.get("pending_order")
            if not _pending_order_carry and action.get("scope") == "order":
                _carry_items = [
                    {
                        "service_id": int(it.get("service_id") or 0),
                        "name": str(it.get("name") or "Service"),
                        "price_inr": str(int(float(it.get("price_inr") or 0))),
                    }
                    for it in list(action.get("items") or [])
                    if int(it.get("service_id") or 0)
                ]
                if _carry_items:
                    _carry_total = str(int(action.get("price_inr") or 0))
                    _pending_order_carry = {
                        "items": _carry_items,
                        "unknown_addon": None,
                        "total_inr": _carry_total,
                        "live_total_inr": _carry_total,
                        "discount_inr": None,
                        "summary_version": 1,
                        "requested_date": None,
                        "order_id": None,
                        "out_of_stock_names": [],
                        "delivery_requested": False,
                        "delivery_address": None,
                        "awaiting_address": False,
                        "delivery_context": None,
                    }
            _rebuild_input: AgentState = {
                "business_id": business_id,
                "business_name": business_name,
                "business_type": business_type,
                "customer_id": customer_id,
                "conversation_id": conversation_id,
                "run_id": run_id,
                "user_message": _resume_msg,
                "slot_tap_id": None,
                "service_tap_id": None,
                "booking_tap_id": None,
                "reply_kind": None,
                # Fix8-C: faisla DB me ho chuka hai, isliye
                # checkpoint ka pending_approval ab stale hai —
                # use saaf karke bhejo taaki supervisor rebuild ko
                # approval_wait par na ghumaye (resume_rebuild
                # override ke saath belt-and-braces). pending_order
                # spasht roop se carry karo: saver badalne (PG ->
                # MemorySaver fallback) par checkpoint values
                # adhoore hon to bhi order card ka pending_order
                # resume tak pahunche.
                "pending_approval": None,
                "pending_order": _pending_order_carry,
                # Fix3 (g25): rebuild checkpoint residue par nirbhar
                # nahi rahega — baaki pending channels spasht roop
                # se saaf bhejo (purana offer/action/context/marker
                # rebuild ko booking/waiting raaste par nahi
                # ghumayega; supervisor ka seeded early-return
                # routing pakki karta hai, ye uski belt-and-braces
                # hai). approval_node card par apna pending set
                # khud likhta hai.
                "pending_offer": None,
                "pending_action": None,
                "pending_booking_context": None,
                "pending_booking_service": None,
                "approval_switch_service": None,
                "discount_context": None,
                "approval_resume_clear_id": None,
                "messages": _history[-MAX_HISTORY_TURNS:],
                "tool_outputs": [],
                # Audit-fix: rebuild turn me bhi purani verified
                # price carry nahi — approval_node DB/live se
                # taaza source dega.
                "price_outputs": [],
                "kb_price_amounts": [],
                "kb_sources": [],
                "tools_ran": [],
                "tool_events": [],
                "writes_attempted": 0,
                "changes_made": 0,
                "no_change_reason": None,
                "handoff": False,
                "llm_usage": [],
                "approval_request": {
                    "scope": "order" if action.get("scope") == "order" else "service",
                    "service_id": int(action.get("service_id") or 0),
                    "service_name": str(action.get("service_name") or ""),
                    "price_inr": int(action.get("price_inr") or 0),
                    "discount_inr": _discount,
                    "final_price_inr": int(action.get("final_price_inr") or 0),
                    "needs_approval": True,
                    "ask_amount": False,
                    "items": list(action.get("items") or []),
                    # Supervisor is nishan se rebuild invoke pehchanta
                    # hai (aam customer turn par ye kabhi nahi hota).
                    "resume_rebuild": True,
                },
            }
            print(
                f"approval_resume rebuild approval_id={approval_id} "
                f"status={appr_row.status}",
                flush=True,
            )
            _resume_phase["started"] = True
            result = await graph.ainvoke(_rebuild_input, config=config)
            interrupts = result.get("__interrupt__") if isinstance(result, dict) else None
            if interrupts:
                await _expire_phantom_interrupt(interrupts)
                result = None
            # Fix3 (g25): rebuild result bhi jaancho — pehle
            # rebuild jo bhi lauta de (waiting text / galat
            # routing ka jawab) wahi "safal resume" man liya jata
            # tha, resumed_at lag jata tha aur card hamesha ke
            # liye kho jata tha. Card na bane to ek baar taaza
            # snapshot se dobara rebuild karo; phir bhi na bane
            # to order-scope par DB sach se card banao aur
            # checkpoint pending_order wahi rakho (confirm final
            # total par hi bane). Service-scope par None —
            # caller DB fallback bhejega (g7 raasta waisa hi).
            _problem = _resume_result_problem(result, action, str(appr_row.status))
            if _problem is not None:
                print(
                    f"approval_resume rebuild_invalid approval_id={approval_id} "
                    f"problem={_problem} -> retry",
                    flush=True,
                )
                _snap2 = await graph.aget_state(config)
                # Retry yahin (recursion nahi): wahi input, taaza
                # snapshot ke pending_order carry ke saath.
                _prev2 = dict(_snap2.values) if _snap2 is not None and _snap2.values else {}
                _retry_input = dict(_rebuild_input)
                if _prev2.get("pending_order"):
                    _retry_input["pending_order"] = _prev2.get("pending_order")
                _retry_input["run_id"] = f"run_{uuid.uuid4().hex[:12]}"
                _resume_phase["started"] = True
                result = await graph.ainvoke(_retry_input, config=config)
                interrupts = result.get("__interrupt__") if isinstance(result, dict) else None
                if interrupts:
                    await _expire_phantom_interrupt(interrupts)
                    result = None
                _problem = _resume_result_problem(result, action, str(appr_row.status))
                if _problem is not None:
                    print(
                        f"approval_resume rebuild_invalid approval_id={approval_id} "
                        f"problem={_problem} -> db_card",
                        flush=True,
                    )
                    _card = await _build_db_order_resume_card(
                        db,
                        ctx=ctx,
                        business_name=business_name,
                        approval_id=int(approval_id),
                        prev_order=_pending_order_carry,
                    )
                    if _card is None:
                        return None
                    _hist = list(_prev2.get("messages", []))
                    _hist.append({"role": "assistant", "content": _card["reply"]})
                    await graph.aupdate_state(
                        config,
                        {
                            "reply": _card["reply"],
                            "reply_kind": "order",
                            "pending_order": stamp_pending(
                                _card["pending_order"], turn_now
                            ),
                            "pending_approval": None,
                            "pending_offer": None,
                            "pending_action": None,
                            "pending_booking_context": None,
                            "pending_booking_service": None,
                            "approval_switch_service": None,
                            "discount_context": stamp_pending(
                                _card.get("discount_context"), turn_now
                            ),
                            "approval_request": None,
                            "messages": _hist[-MAX_HISTORY_TURNS:],
                        },
                    )
                    _card["pending_order"] = stamp_pending(
                        _card.get("pending_order"), turn_now
                    )
                    _card["discount_context"] = stamp_pending(
                        _card.get("discount_context"), turn_now
                    )
                    _card["messages"] = _hist[-MAX_HISTORY_TURNS:]
                    return _card
            _stamped = _stamped_pendings(result, turn_now)
            result.update(_stamped)
            history = list(result.get("messages", []))
            history.append({"role": "assistant", "content": result.get("reply", "")})
            await graph.aupdate_state(
                config,
                {
                    "messages": history[-MAX_HISTORY_TURNS:],
                    "approval_request": None,
                    **_stamped,
                },
            )
            return result

        # Fix5-B (g25): Command resume sirf tab jab parked
        # interrupt asal me approval node par ho. Checkpoint ka
        # next kisi aur node par ho (beech wala approval_wait
        # turn next badal chuka ho) to Command resume bina koi
        # node chalaye stale waiting state lauta deta hai —
        # customer ko pending text dobara jata tha, discount
        # card kabhi banta hi nahi tha. Aise me DB rebuild hi
        # sach hai. Parked ho tab bhi resume result jaancho:
        # order-scope faisle par card (reply_kind="order" +
        # pending_order) na bane, ya pending_approval abhi bhi
        # pending dikhe, to wo resume asal me hua hi nahi —
        # rebuild karo. Resume invoke fail ho to bhi rebuild
        # (faisla DB me pakka hai; checkpoint ki galti card
        # nahi rokegi).
        _parked = bool(snap is not None and snap.next and "approval" in snap.next)
        if not _parked:
            return await _rebuild_from_db(snap)
        try:
            _resume_phase["started"] = True
            result = await graph.ainvoke(
                Command(resume={"decision": decision, "approval_id": approval_id}),
                config=config,
            )
        except Exception as exc:
            print(
                f"approval_resume command fail approval_id={approval_id} "
                f"error_class={type(exc).__name__} -> rebuild",
                flush=True,
            )
            return await _rebuild_from_db(snap)
        interrupts = result.get("__interrupt__") if isinstance(result, dict) else None
        if interrupts:
            # Dobara interrupt matlab naya approval bana — naya
            # pending phantom band karo (Fix8-C) taaki pending
            # count aur customer dono sach par rahen, phir
            # decided record se rebuild karo (caller ko None
            # dekar fallback plain-text par girna ab aakhri
            # raasta hai, pehla nahi).
            await _expire_phantom_interrupt(interrupts)
            return await _rebuild_from_db(snap)
        # Fix3 (g25): Command result ki jaanch wahi helper se jo
        # rebuild par lagta hai — stale waiting, Maafi fail text,
        # waiting reply, ya order-scope par card/discount/total
        # mismatch: kuch bhi mile to resume asal me hua hi nahi,
        # DB rebuild karo (faisla DB me pakka hai).
        _appr_check = await db.get(Approval, int(approval_id), populate_existing=True)
        _action_check = dict(_appr_check.action or {}) if _appr_check is not None else {}
        _status_check = str(_appr_check.status) if _appr_check is not None else ""
        _problem = _resume_result_problem(result, _action_check, _status_check)
        if _problem is not None:
            print(
                f"approval_resume stale_result approval_id={approval_id} "
                f"problem={_problem} -> rebuild",
                flush=True,
            )
            return await _rebuild_from_db(snap)
        _stamped = _stamped_pendings(result, turn_now)
        result.update(_stamped)
        history = list(result.get("messages", []))
        history.append({"role": "assistant", "content": result.get("reply", "")})
        await graph.aupdate_state(
                config,
                {
                    "messages": history[-MAX_HISTORY_TURNS:],
                    "approval_request": None,
                    **_stamped,
                },
            )
        return result

    global _checkpointer_setup_done
    if checkpointer is not None:
        final_state = await _invoke_resume(checkpointer)
    elif use_postgres_checkpointer:
        try:
            async def _run_with_pg() -> dict[str, Any] | None:
                saver = await _get_pg_saver()
                return await asyncio.wait_for(_invoke_resume(saver), timeout=45.0)

            final_state = await _run_with_pg()
            if final_state is not None:
                await _mirror_state(
                    _get_fallback_memory_saver(), config, dict(final_state),
                    ctx=ctx, llm=llm_client,
                )
        except Exception as exc:
            # Upar run_agent_turn wala hi niyam: poison par hi
            # rollback, aadha resume ho to force + refresh.
            await _reset_pg_saver()
            try:
                await rollback_and_refresh(db, force=_resume_phase["started"])
            except Exception:
                pass
            if _resume_phase["started"]:
                print(
                    f"approval_resume PG fail resume ke beech ({type(exc).__name__}) — fallback nahi, raise",
                    flush=True,
                )
                raise
            print(
                f"approval_resume checkpointer=MemorySaver fallback ({type(exc).__name__}: {str(exc)[:200]})",
                flush=True,
            )
            final_state = await _invoke_resume(_get_fallback_memory_saver())
    else:
        final_state = await _invoke_resume(_get_fallback_memory_saver())

    if final_state is None:
        return None

    reply = final_state.get("reply", "")
    if not str(reply or "").strip():
        # Fix8-C: resume node ne khali jawab diya (resume data
        # adhoora tha) — ye safal resume nahi hai. Caller DB
        # fallback bhejega; resumed_at yahan nahi lagega taaki
        # fallback wala nishan hi sach rahe.
        return None
    # Fix3 (g25): aakhri jaanch resumed_at se PEHLE — waiting/
    # Maafi/card-bina wala result safal resume nahi hai. Aisa
    # result resumed_at ke saath laut jaye to card hamesha ke
    # liye kho jata hai (find_reusable + rebuild guard dono
    # resumed_at dekhkar band ho jate hain). Problem mile to
    # None do: caller DB fallback (order-scope par DB card)
    # bhejega aur nishan wahi lagayega.
    _appr_guard = await db.get(Approval, int(approval_id), populate_existing=True)
    if _appr_guard is not None:
        _guard_problem = _resume_result_problem(
            final_state, dict(_appr_guard.action or {}), str(_appr_guard.status)
        )
        if _guard_problem is not None:
            print(
                f"approval_resume final_invalid approval_id={approval_id} "
                f"problem={_guard_problem} -> fallback",
                flush=True,
            )
            return None
    tool_outputs = list(final_state.get("tool_outputs", []))
    # Resume wala jawab deterministic hai (DB numbers), phir bhi grounding
    # + price guard chalega — niyam har customer jawab par ek jaisa.
    if tool_outputs or extract_numbers(reply):
        g_res = grounding_check(reply, tool_outputs)
        p_res = price_guard_check(
            reply,
            list(final_state.get("price_outputs", [])),
            set(final_state.get("kb_price_amounts", [])),
        )
        if not g_res.ok or not p_res.ok:
            invented_all = set(g_res.invented) | set(p_res.invented_prices)
            print(f"approval_resume grounding_check=block invented={sorted(invented_all)}", flush=True)
            db.add(
                SecurityEvent(
                    business_id=business_id,
                    customer_id=customer_id,
                    event_type="grounding_fail",
                    severity="high",
                    payload_hash=hashlib.sha256(reply.encode("utf-8")).hexdigest()[:16],
                    details={"invented": sorted(invented_all), "approval_id": approval_id},
                )
            )
            await request_handoff(
                db,
                conversation_id=conversation_id,
                reason="grounding_fail",
                summary=f"Approval resume unverified numbers: {sorted(invented_all)}",
            )
            reply = _lt(detect_language(_resume_msg), "grounding_handoff")
            final_state = {**final_state, "reply_kind": None}
    # Fix8-C: resumed_at nishan sirf safal resume ke BAAD lagta
    # hai (pehle approval_node card banne se pehle hi stamp +
    # commit kar deta tha; beech me checkpoint/send fail ho to
    # find_reusable aur rebuild guard dono resumed_at dekhkar
    # resume hamesha ke liye band kar dete the aur discount card
    # kabhi nahi aata tha). Ab invoke fail ho to nishan nahi
    # lagta — saver fallback (PG -> MemorySaver) par rebuild
    # dobara card bana sakta hai.
    _appr_done = await db.get(Approval, int(approval_id), populate_existing=True)
    if _appr_done is not None:
        _done_action = dict(_appr_done.action or {})
        if not _done_action.get("resumed_at"):
            _done_action["resumed_at"] = turn_now.isoformat()
            _appr_done.action = _done_action
    await db.commit()
    return {
        "conversation_id": conversation_id,
        "reply": reply,
        "pending_action": final_state.get("pending_action"),
        "pending_offer": final_state.get("pending_offer"),
        # Golden run 2 fix: kirana approved resume par pending_order
        # bhi lautana zaroori hai — worker Order buttons tabhi bhejta
        # hai jab reply_kind="order" ke saath pending_order mile.
        # Pehle ye field yahan gayab tha, isliye approved kirana
        # order summary plain text me gaya, buttons nahi aaye.
        "pending_order": final_state.get("pending_order"),
        "pending_booking_context": final_state.get("pending_booking_context"),
        "reply_kind": final_state.get("reply_kind"),
        # A2: resume ke baad ka poora pending sach caller ko mile —
        # worker isi se buttons/marker bhejta hai (withdrawn resume
        # par pending_booking_service, approved par discount_context).
        "pending_approval": final_state.get("pending_approval"),
        "discount_context": final_state.get("discount_context"),
        "pending_booking_service": final_state.get("pending_booking_service"),
        "approval_switch_service": final_state.get("approval_switch_service"),
        "approval_id": approval_id,
        "decision": decision,
    }
