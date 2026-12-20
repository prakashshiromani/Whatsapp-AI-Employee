"""Booking and Support agent nodes with max 4 tool loops and confirm_node (TRD §8)."""
import asyncio
import json
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.agents.state import MAX_TOOL_LOOPS, AgentState
from app.channels.whatsapp import parse_slot_row_id
from app.db.models import Appointment, Business, Handoff, Lead, Order, OrderItem, Service, Staff
from app.providers.llm import AllProvidersFailedError, LLMProvider
from app.services.booking import _day_bounds
from app.services.slots import format_human_datetime, parse_hinglish_datetime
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


def load_system_prompt(business_name: str, business_type: str, now: datetime | None = None) -> str:
    template = _PROMPT_PATH.read_text(encoding="utf-8")
    base = template.format(business_name=business_name, business_type=business_type)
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
    matches = [s for s in rows if s.name and s.name.lower() in text]
    if matches:
        # Longest name wins if names overlap (e.g. 'Beard trim' vs a shorter name).
        return int(max(matches, key=lambda s: len(s.name)).id)
    # Price-offer continuity: price jawab ke baad "Haan"/din-samay aaya
    # ho to service wahi hai jo price jawab me offer hui thi.
    marker = state.get("pending_booking_service") or {}
    if marker.get("service_id"):
        return int(marker["service_id"])
    return None


def _prefetch_staff_id(state: AgentState) -> int | None:
    pending_offer = state.get("pending_offer") or {}
    if pending_offer.get("staff_id"):
        return int(pending_offer["staff_id"])
    pending_action = state.get("pending_action") or {}
    args = pending_action.get("arguments") or {}
    if args.get("staff_id"):
        return int(args["staff_id"])
    return None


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
    for s in rows:
        if s.name and s.name.lower() in low:
            return int(s.id)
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


def _order_summary_text(
    business_name: str,
    items: list[dict[str, Any]],
    addon: str | None,
    total_str: str,
    handoff_line: str | None,
) -> str:
    lines = [f"Main {business_name} ka AI assistant hu. Bilkul! Aapka order ye raha:"]
    for it in items:
        if it.get("price_override_inr") is not None:
            lines.append(
                f"• *{it['name']}* — *₹{_fmt_inr(it['price_override_inr'])}* "
                f"(₹{_fmt_inr(it['live_price_inr'])} par discount ke saath)"
            )
        else:
            lines.append(f"• *{it['name']}* — *₹{_fmt_inr(it['price_inr'])}*")
    if addon:
        lines.append(f"• {addon} — iski price ki pakki jaankari team confirm karegi")
    if addon:
        lines.append(f"*Total: ₹{_fmt_inr(total_str)}* (sirf upar wali services ka)")
    else:
        lines.append(f"*Total: ₹{_fmt_inr(total_str)}*")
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
        {"service_id": int(s.id), "name": s.name, "price_inr": _svc_price_str(s)}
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
        handoff_line = (
            "Iska pakka jawab mere paas nahi hai. Maine aapka sawal team "
            "ko bhej diya hai — wo jald jawab denge."
            if handoff_created
            else f"{addon} ke baare me team ko pehle hi bhej diya hai — wo jald jawab denge."
        )

    reply = _order_summary_text(
        state.get("business_name") or "Salon", items, addon, total_str, handoff_line
    )
    extra = [f"{it['name']} {it['price_inr']}" for it in items]
    for it in items:
        if it.get("live_price_inr"):
            extra.append(f"{it['name']} {it['live_price_inr']}")
            extra.append(
                f"discount {int(float(it['live_price_inr']) - float(it['price_inr']))}"
            )
    extra.append(f"Total {total_str}")
    extra.append(reply)
    print(
        f"{jtag}order_summary items={[it['name'] for it in items]} "
        f"addon={addon!r} total={total_str} handoff_created={handoff_created}",
        flush=True,
    )
    return {
        "reply": reply,
        "pending_order": {
            "items": items,
            "unknown_addon": addon,
            "total_inr": total_str,
            "requested_date": requested_date,
            "order_id": None,
        },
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
    import uuid as _uuid

    pending = state.get("pending_order") or {}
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
        reply = (
            "Ek service ab available nahi hai, order update kar diya hai:\n"
            + _order_summary_text(
                state.get("business_name") or "Salon", items, addon, total_str, None
            )
        )
        extra = [f"{it['name']} {it['price_inr']}" for it in items]
        extra.append(f"Total {total_str}")
        extra.append(reply)
        return {
            "reply": reply,
            "pending_order": {
                "items": items,
                "unknown_addon": addon,
                "total_inr": total_str,
                "requested_date": pending.get("requested_date"),
                "order_id": None,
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
    total_str = str(int(total)) if total == int(total) else str(total)
    order = Order(
        business_id=ctx.business_id,
        customer_id=ctx.customer_id,
        total_inr=total,
        status="confirmed",
        idempotency_key=f"order-{ctx.conversation_id}-{_uuid.uuid4().hex[:12]}",
    )
    ctx.db.add(order)
    await ctx.db.flush()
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
    ctx.db.add(
        Lead(
            customer_id=ctx.customer_id,
            interest="Order: " + " + ".join(interest_names),
            score="hot",
            stage="new",
        )
    )
    await ctx.db.flush()
    # M6 Step 3: naya garam lead -> owner alert (notifications toggle gate).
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
        f"*Total ₹{_fmt_inr(total_str)}*."
    )
    if addon:
        confirm_text += f" ({addon} ki price team confirm karegi.)"
    _is_booking_type = ctx.business_type in BOOKING_BUSINESS_TYPES
    confirm_text += (
        " Team jald sampark karke time pakka karegi."
        if _is_booking_type
        else " Team jald sampark karke delivery pakka karegi."
    )
    extra = [f"{s.name} {_svc_price_str(s)}" for s in services]
    extra.extend(f"{s.name} {_item_price(s)}" for s in services)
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
    if slots_res.get("ok") and slots_res.get("closed"):
        offer_built = await _build_closed_day_offer(
            ctx, {**slots_res, "service_id": int(first.id)}, "", step_no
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
) -> dict[str, Any] | None:
    """Deterministic closed-day offer: next-open slots WITH price + confirmation ask.

    Stores pending_offer + pending_action so a short 'karo'/'haan' next turn books
    it via confirm_node. All numbers come from the check_slots result and the
    Service row, so grounding stays strict. Returns None if the service is gone.
    """
    svc_id_offer = offer.get("service_id")
    svc_offer = await ctx.db.get(Service, int(svc_id_offer)) if svc_id_offer else None
    if svc_offer is None:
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
        for iso in slot_isos:
            slot_dt = datetime.fromisoformat(iso)
            if (slot_dt.hour, slot_dt.minute) == (parsed_req.target_time.hour, parsed_req.target_time.minute):
                chosen_iso = iso
                break
    chosen_dt = datetime.fromisoformat(chosen_iso)
    chosen_human = format_human_datetime(chosen_dt, ctx.now)
    human_date = offer.get("human_date") or offer.get("target_date", "")
    next_open = offer.get("human_next_open") or offer.get("next_open_date", "")
    human_slots = list(offer.get("next_open_human_slots") or [])[:4]
    # M6 Step 1: main words bold (WhatsApp *text*); grounding strips the
    # markers before checking numbers, so facts stay verified.
    human_summary = f"*{chosen_human}* *{svc_offer.name}* (*₹{price_str}*)"
    pending_action = {
        "tool_name": "book_appointment",
        "arguments": {
            "service_id": int(svc_id_offer),
            "staff_id": int(offer.get("staff_id")),
            "starts_at": chosen_iso,
            "idempotency_key": _booking_idem_key(ctx.conversation_id, int(svc_id_offer), int(offer.get("staff_id")), chosen_iso),
        },
        "human_summary": human_summary,
    }
    pending_offer = {
        "service_id": int(svc_id_offer),
        "service_name": svc_offer.name,
        "price_inr": price_str,
        "date": offer.get("next_open_date"),
        "human_date": next_open,
        "slots": slot_isos,
        "human_slots": human_slots,
        "proposed_starts_at": chosen_iso,
        "staff_id": int(offer.get("staff_id")),
    }
    extra_outputs.append(human_summary)
    reply_text = (
        f"{lead_text or ''}*{human_date}* ko salon band hai. Agla open din *{next_open}* hai — "
        f"available slots: {', '.join(human_slots)}. "
        f"Kya main {human_summary} confirm kar doon? "
        "(Reply 'haan' to confirm ya 'nahi' to cancel)"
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
    svc_id_offer = offer.get("service_id")
    svc_offer = await ctx.db.get(Service, int(svc_id_offer)) if svc_id_offer else None
    if svc_offer is None:
        return None
    eff_price = svc_offer.offer_price_inr if svc_offer.offer_price_inr is not None else svc_offer.price_inr
    live_price_str = str(int(eff_price)) if eff_price == int(eff_price) else str(eff_price)
    # M6 Step 3: discount final price (server-side) — dekho closed-day builder.
    price_str = str(int(price_override_inr)) if price_override_inr is not None else live_price_str
    extra_outputs = [f"{svc_offer.name} {live_price_str}", f"{svc_offer.name} {price_str}"]
    slot_isos = list(offer.get("slots") or [])
    human_slots = list(offer.get("human_slots") or [])[:4]
    chosen_dt = datetime.fromisoformat(chosen_iso)
    chosen_human = format_human_datetime(chosen_dt, ctx.now)
    human_summary = f"*{chosen_human}* *{svc_offer.name}* (*₹{price_str}*)"
    pending_action = {
        "tool_name": "book_appointment",
        "arguments": {
            "service_id": int(svc_id_offer),
            "staff_id": int(offer.get("staff_id")),
            "starts_at": chosen_iso,
            "idempotency_key": _booking_idem_key(ctx.conversation_id, int(svc_id_offer), int(offer.get("staff_id")), chosen_iso),
        },
        "human_summary": human_summary,
    }
    pending_offer = {
        "service_id": int(svc_id_offer),
        "service_name": svc_offer.name,
        "price_inr": price_str,
        "date": offer.get("target_date"),
        "human_date": offer.get("human_date"),
        "slots": slot_isos,
        "human_slots": human_slots,
        "proposed_starts_at": chosen_iso,
        "staff_id": int(offer.get("staff_id")),
    }
    extra_outputs.append(human_summary)
    if lead_text:
        reply_text = (
            f"{lead_text}{human_summary} ka slot available hai. "
            "Kya main aapka appointment confirm kar doon? "
            "(Reply 'haan' to confirm ya 'nahi' to cancel)"
        )
    else:
        reply_text = (
            f"Haan, {human_summary} ka slot available hai. "
            "Kya main aapka appointment confirm kar doon? "
            "(Reply 'haan' to confirm ya 'nahi' to cancel)"
        )
    extra_outputs.append(reply_text)
    return {
        "reply": reply_text,
        "pending_action": pending_action,
        "pending_offer": pending_offer,
        "extra_outputs": extra_outputs,
    }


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
    offer_match = (offer_staff is None or int(offer_staff) == staff_id) and any(
        _matches(iso) for iso in list(pending_offer.get("slots") or [])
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
        # M6 Step 3: discount offer ke tap par final price wahi rahe jo
        # offer me dikha tha (discount_context server-side hai).
        _dc = state.get("discount_context") or {}
        _override = (
            int(_dc["final_price_inr"])
            if _dc.get("final_price_inr") is not None
            and int(_dc.get("service_id") or 0) == int(service_id)
            else None
        )
        offer_built = await _build_open_day_offer(
            ctx, {**fresh, "service_id": int(service_id)}, chosen_iso, step_no,
            price_override_inr=_override,
        )
        if offer_built is not None:
            # Tap pakka: ab Haan/Nahi confirm jayega, slot list dobara
            # nahi (Step 8 repeat-list leak yahin band hota hai).
            return {
                "reply": offer_built["reply"],
                "pending_action": offer_built["pending_action"],
                "pending_offer": offer_built["pending_offer"],
                "reply_kind": "confirm",
                "extra_outputs": offer_built["extra_outputs"],
                **base,
            }

    # Stale / forged / filled slot: offer fresh slots, never book the tap.
    if fresh_isos:
        pick = fresh_isos[0]
        for iso in fresh_isos:
            dt = datetime.fromisoformat(iso).astimezone(IST)
            if (dt.hour, dt.minute) >= (target_time.hour, target_time.minute):
                pick = iso
                break
        offer_built = await _build_open_day_offer(
            ctx,
            {**fresh, "service_id": int(service_id)},
            pick,
            step_no,
            lead_text="Maafi, wo slot abhi bhar gaya hai. ",
        )
        if offer_built is not None:
            return {
                "reply": offer_built["reply"],
                "pending_action": offer_built["pending_action"],
                "pending_offer": offer_built["pending_offer"],
                "reply_kind": "slot_list",
                "extra_outputs": offer_built["extra_outputs"],
                **base,
            }
    if fresh.get("ok") and fresh.get("next_open_slots"):
        offer_built = await _build_closed_day_offer(
            ctx, {**fresh, "service_id": int(service_id)}, state.get("user_message", ""), step_no
        )
        if offer_built is not None:
            po = offer_built["pending_offer"]
            pa = offer_built["pending_action"]
            reply = (
                "Maafi, wo slot abhi bhar gaya hai. "
                f"Agla open din *{po.get('human_date', '')}* hai — "
                f"available slots: {', '.join(po.get('human_slots') or [])}. "
                f"Kya main {pa.get('human_summary', '')} confirm kar doon? "
                "(Reply 'haan' to confirm ya 'nahi' to cancel)"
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
    book_directly: bool = False,
    approval_id: int | None = None,
) -> dict[str, Any]:
    """Discount price par slot offer (ya seedha booking) banao.

    book_directly=True sirf owner-approved resume par hota hai jab
    customer ne pehle se wahi slot maanga tha — approval milte hi booking
    pakki hoti hai. Warna offer banta hai aur customer Haan bolta hai
    (purana confirm raasta, pending_action ke saath).
    """
    svc = await ctx.db.get(Service, int(service_id))
    tools_ran: list[str] = []
    tool_outputs: list[str] = []
    tool_events: list[dict[str, Any]] = []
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
            f"• *{svc.name}* — *₹{_fmt_inr(str(final_price_inr))}* "
            f"(₹{_fmt_inr(str(live_price))} par discount ke saath)\n"
            f"*Total: ₹{_fmt_inr(str(final_price_inr))}*\n"
            "Order pakka karne ke liye *Order confirm* dabaiye, "
            "ya baad me karna ho to *Baad me bataunga*."
        )
        return {
            "reply": reply,
            "tools_ran": tools_ran,
            "tool_outputs": tool_outputs + sources + [reply],
            "price_outputs": sources + [reply],
            "tool_events": tool_events,
            "pending_action": None,
            "pending_offer": None,
            "pending_order": {
                "items": [item],
                "unknown_addon": None,
                "total_inr": str(final_price_inr),
                "requested_date": None,
                "order_id": None,
            },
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
    for add in (1, 2, 3):
        d = now_ist.date() + timedelta(days=add)
        if d not in dates:
            dates.append(d)

    for target_date in dates:
        check = await execute_tool(
            ctx,
            role="booking",
            step_no=step_no,
            tool_name="check_slots",
            raw_args={"service_id": int(service_id), "target_date": target_date.isoformat()},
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
            chosen_iso = matched_iso or slots[0]
            if book_directly and matched_iso:
                booked = await execute_tool(
                    ctx,
                    role="booking",
                    step_no=step_no,
                    tool_name="book_appointment",
                    raw_args={
                        "service_id": int(service_id),
                        "staff_id": int(check.get("staff_id")),
                        "starts_at": matched_iso,
                        "idempotency_key": f"approval-{approval_id}" if approval_id else _booking_idem_key(ctx.conversation_id, int(service_id), int(check.get("staff_id")), matched_iso, prefix="discount"),
                    },
                    confirmed=True,
                )
                tools_ran.append("book_appointment")
                tool_outputs.append(json.dumps(booked, ensure_ascii=False))
                tool_events.append(
                    {"tool": "book_appointment", "status": "done" if booked.get("ok") else "error", "summary": f"id={booked.get('appointment_id', '')}"}
                )
                if booked.get("ok") and booked.get("verified"):
                    human_dt = format_human_datetime(datetime.fromisoformat(matched_iso), ctx.now)
                    reply = (
                        f"{lead_text}Booking confirm ho gayi! *{human_dt}* "
                        f"*{svc.name}* (*₹{final_price_inr}*) — "
                        f"*Appointment ID: {booked['appointment_id']}*."
                    )
                    return {
                        "reply": reply,
                        "tools_ran": tools_ran,
                        "tool_outputs": tool_outputs + sources + [reply],
                        "price_outputs": sources + [reply],
                        "tool_events": tool_events,
                        "pending_action": None,
                        "pending_offer": None,
                        "writes_attempted": 1,
                        "changes_made": 1,
                    }
            offer_built = await _build_open_day_offer(
                ctx,
                {**check, "service_id": int(service_id)},
                chosen_iso,
                step_no,
                lead_text=lead_text,
                price_override_inr=final_price_inr,
            )
            if offer_built is not None:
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
        if check.get("closed") and check.get("next_open_slots"):
            offer_built = await _build_closed_day_offer(
                ctx,
                {**check, "service_id": int(service_id)},
                state.get("user_message", ""),
                step_no,
                price_override_inr=final_price_inr,
                lead_text=lead_text,
            )
            if offer_built is not None:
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
        f"{lead_text}*{svc.name}* aapke liye *₹{final_price_inr}* me pakka hai. "
        "Kis din aur kis samay appointment book karoon?"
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
    """
    from langgraph.types import interrupt

    from app.db.models import Approval
    from app.services.approval import (
        APPROVAL_PENDING_REPLY,
        approval_expired_reply,
        create_discount_approval,
    )

    req = state.get("approval_request") or {}
    svc = await ctx.db.get(Service, int(req.get("service_id") or 0))
    biz = await ctx.db.get(Business, ctx.business_id)
    if svc is None or biz is None or not req.get("discount_inr"):
        return {
            "reply": "Maafi, ye request abhi poori nahi ho paayi. Kripya dobara koshish karein.",
            "reply_kind": None,
        }
    live_price = int(svc.offer_price_inr if svc.offer_price_inr is not None else svc.price_inr)
    discount = int(req["discount_inr"])
    final_price = max(0, live_price - discount)
    parsed = parse_hinglish_datetime(state.get("user_message", ""), ctx.now)
    starts_at_iso: str | None = None
    if parsed.target_date is not None and parsed.target_time is not None:
        starts_at_iso = datetime.combine(parsed.target_date, parsed.target_time, tzinfo=IST).isoformat()
    appr = await create_discount_approval(
        ctx.db,
        conversation_id=ctx.conversation_id,
        business=biz,
        request={**req, "price_inr": live_price, "final_price_inr": final_price},
        customer_message=state.get("user_message", ""),
        starts_at_iso=starts_at_iso,
        now=ctx.now,
    )
    pending_reply = (
        f"*{svc.name}* par *₹{discount}* discount ki request admin ko bhej di hai. "
        + APPROVAL_PENDING_REPLY
    )
    sources = _discount_price_sources(svc.name, live_price, discount, final_price)
    # Turn yahin rukta hai. Owner decide karega to graph yahi se resume
    # hoga; tab tak customer ko pending wala sach jawab milta hai.
    interrupt(
        {
            "approval_id": appr.id,
            "reply": pending_reply,
            "price_sources": sources,
        }
    )
    # --- Resume: faisla DB se padho (payload par bharosa nahi) ---
    appr = await ctx.db.get(Approval, appr.id)
    await ctx.db.refresh(appr)
    action = dict(appr.action or {})
    svc = await ctx.db.get(Service, int(action.get("service_id") or svc.id))
    live_price = int(svc.offer_price_inr if svc.offer_price_inr is not None else svc.price_inr) if svc else live_price
    discount = int(action.get("discount_inr") or discount)
    final_price = max(0, live_price - discount)
    sources = _discount_price_sources(svc.name if svc else "Service", live_price, discount, final_price)
    action["resumed_at"] = ctx.now.isoformat()
    appr.action = action
    await ctx.db.commit()
    step_no = len(state.get("tools_ran", [])) + 1
    if appr.status == "expired":
        # Sach: samay khatm hua, admin ne mana nahi kiya. Reject wale
        # shabd yahan kabhi nahi — wo jhooth hoga.
        expired_reply = approval_expired_reply(
            svc.name if svc else "Service",
            live_price,
            booking_type=ctx.business_type in BOOKING_BUSINESS_TYPES,
        )
        return {
            "reply": expired_reply,
            "pending_approval": None,
            "discount_context": None,
            "reply_kind": None,
            # Jawab booking offer karta hai — "Haan" par wahi service
            # ki booking aage badhegi (price-offer continuity).
            "pending_booking_service": {
                "service_id": int(svc.id) if svc else int(action.get("service_id") or 0),
                "service_name": svc.name if svc else "Service",
                "price_inr": str(live_price),
            },
            "tools_ran": list(state.get("tools_ran", [])),
            "tool_outputs": list(state.get("tool_outputs", [])) + sources + [expired_reply],
            "price_outputs": list(state.get("price_outputs", [])) + sources + [expired_reply],
            "tool_events": list(state.get("tool_events", [])),
            "writes_attempted": int(state.get("writes_attempted", 0)),
            "changes_made": int(state.get("changes_made", 0)),
        }
    if appr.status != "approved":
        reply = (
            f"Maafi, admin ne is discount ko approve nahi kiya. "
            f"*{svc.name if svc else 'Service'}* ka price *₹{live_price}* hai — "
            + (
                "kya main is price par appointment book kar doon?"
                if ctx.business_type in BOOKING_BUSINESS_TYPES
                else "kya main is price par order bana doon?"
            )
        )
        return {
            "reply": reply,
            "pending_approval": None,
            "discount_context": None,
            "reply_kind": None,
            "pending_booking_service": {
                "service_id": int(svc.id) if svc else int(action.get("service_id") or 0),
                "service_name": svc.name if svc else "Service",
                "price_inr": str(live_price),
            },
            "tools_ran": list(state.get("tools_ran", [])),
            "tool_outputs": list(state.get("tool_outputs", [])) + sources + [reply],
            "price_outputs": list(state.get("price_outputs", [])) + sources + [reply],
            "tool_events": list(state.get("tool_events", [])),
            "writes_attempted": int(state.get("writes_attempted", 0)),
            "changes_made": int(state.get("changes_made", 0)),
        }
    built = await _build_discount_offer(
        ctx,
        state,
        service_id=int(action.get("service_id") or svc.id),
        discount_inr=discount,
        final_price_inr=final_price,
        lead_text=f"Badhaai ho! Admin ne *₹{discount}* discount approve kar diya hai. ",
        step_no=step_no,
        requested_iso=action.get("starts_at"),
        book_directly=bool(action.get("starts_at")),
        approval_id=appr.id,
    )
    return {
        "reply": built["reply"],
        "pending_approval": None,
        "discount_context": {
            "service_id": int(action.get("service_id") or svc.id),
            "service_name": svc.name if svc else "",
            "price_inr": live_price,
            "discount_inr": discount,
            "final_price_inr": final_price,
            "source": "approved",
            "approval_id": appr.id,
        },
        "pending_action": built["pending_action"],
        "pending_offer": built["pending_offer"],
        "pending_order": built.get("pending_order"),
        "reply_kind": (
            "order"
            if built.get("pending_order")
            else (
                "slot_list"
                if built["pending_offer"]
                else ("confirm" if built["pending_action"] else None)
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


async def _run_tool_loop(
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
            "pending_booking_service": None,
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
        _detected_ids = [int(i) for i in (state.get("detected_service_ids") or [])]
        _dc_matches = bool(_dc_service) and (not _detected_ids or _dc_service in _detected_ids)
        # Discount offer sirf usi turn par bane jis par discount ki
        # maang aayi (supervisor intent="booking" + fresh context).
        # Pending order ke faisle (Order confirm / Baad me bataunga /
        # cancel) isse pehle jeet-te hain: warna "Order confirm" par
        # discount block dobara summary bana deta tha aur Order kabhi
        # banta hi nahi tha (golden run 1, F3 — kirana discount order).
        _discount_turn = (
            _dc_matches
            and state.get("intent") == "booking"
            and not state.get("pending_order")
        )
        if _discount_turn and _dc.get("ask_amount"):
            _svc_ask = await ctx.db.get(Service, _dc_service)
            if _svc_ask is not None:
                _live = int(_svc_ask.offer_price_inr if _svc_ask.offer_price_inr is not None else _svc_ask.price_inr)
                _reply = (
                    f"*{_svc_ask.name}* ka price *₹{_live}* hai. Aap kitna "
                    "discount chahte hain? Amount bata dijiye — main koshish "
                    "karta hoon."
                )
                _src = [f"{_svc_ask.name} {_live}", _reply]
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
                    "discount_context": None,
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
            _built = await _build_discount_offer(
                ctx,
                state,
                service_id=_dc_service,
                discount_inr=_discount,
                final_price_inr=_final,
                lead_text=_lead,
                step_no=step_no,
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
                        "slot_list"
                        if _built["pending_offer"]
                        else ("confirm" if _built["pending_action"] else None)
                    )
                ),
                "pending_booking_service": None,
                "discount_context": _dc,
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
        _order_turn = (
            _intent in ("order_confirm", "order_later", "order_cancel")
            or len(_detected) >= 2
            or bool(_detected and _addon)
            or bool(state.get("pending_order") and _detected)
            or (not _is_booking_type and bool(_order_detected))
        )
        if _order_turn:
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
                state.get("pending_order") and _detected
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
                    # Order summary hi woh jawab hai jis par order
                    # buttons lagte hain.
                    "reply_kind": "order",
                    "pending_booking_service": None,
                    "handoff": bool(osum["handoff"]) or handoff,
                    "handoff_reason": osum["handoff_reason"] or handoff_reason,
                    "llm_usage": llm_usage,
                }

    # Booking bina date/time: LLM kabhi English me date poochh deta hai.
    # Deterministic Hinglish clarify — ek sawaal, koi write nahi.
    if role == "booking" and ctx.business_type not in BOOKING_BUSINESS_TYPES:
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
                f"*{svc_name_c}* (*₹{svc_price_c}*)"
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
                "handoff": handoff,
                "handoff_reason": handoff_reason,
                "llm_usage": llm_usage,
            }

    # Cancel/reschedule deterministic prefetch: LLM appointment_id nahi jaanta
    # aur list_appointments jaisa tool hallucinate kar deta hai. Server khud
    # customer ki agli confirmed booking dhoondh kar pending confirm banata hai.
    if role == "booking" and not pending_action:
        cr_text = (state.get("user_message") or "").lower()
        is_cancel_req = any(w in cr_text for w in ("cancel", "radd"))
        is_reschedule_req = any(
            w in cr_text
            for w in ("reschedule", "shift", "badal", "change kar", "aage kar", "peeche kar", "time badal")
        )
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
            target_appt = None
            if parsed_cr.target_date is not None:
                for row in appt_rows:
                    if row.starts_at.astimezone(IST).date() == parsed_cr.target_date:
                        target_appt = row
                        break
            if target_appt is None and appt_rows:
                target_appt = appt_rows[0]
            if target_appt is None:
                return {
                    "reply": "Aapki koi upcoming booking nahi mili. Kya main nayi appointment book kar doon?",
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
                    "handoff": handoff,
                    "handoff_reason": handoff_reason,
                    "llm_usage": llm_usage,
                }
            svc_cr = await ctx.db.get(Service, target_appt.service_id)
            svc_name_cr = svc_cr.name if svc_cr else "Service"
            appt_when = format_human_datetime(target_appt.starts_at, ctx.now)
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
                        "handoff": handoff,
                        "handoff_reason": handoff_reason,
                        "llm_usage": llm_usage,
                    }
                # DB se starts_at UTC me aata hai; naya time IST me banao,
                # warna 4 baje = 16:00 UTC = raat 9:30 IST ban jata hai.
                new_date = parsed_cr.target_date or target_appt.starts_at.astimezone(IST).date()
                new_dt = datetime.combine(new_date, parsed_cr.target_time, tzinfo=IST)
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
                f"Kya main {human_summary} confirm kar doon? "
                "(Reply 'haan' to confirm ya 'nahi' to cancel)"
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
                named_staff_id = await _named_staff_id(ctx, state.get("user_message", ""))
                prefetch_staff_id = _prefetch_staff_id(state) or named_staff_id
                if prefetch_staff_id is not None:
                    prefetch_args["staff_id"] = prefetch_staff_id
                prefetch_result = await execute_tool(
                    ctx,
                    role="booking",
                    step_no=step_no,
                    tool_name="check_slots",
                    raw_args=prefetch_args,
                    confirmed=False,
                )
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
                    and not prefetch_result.get("closed")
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
                    and not prefetch_result.get("closed")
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
                            if alt_result.get("ok") and not alt_result.get("closed"):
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
                    and prefetch_result.get("closed")
                    and prefetch_result.get("next_open_slots")
                ):
                    # Closed day: deterministic offer straight away, no LLM needed.
                    offer_built = await _build_closed_day_offer(
                        ctx,
                        {**prefetch_result, "service_id": prefetch_service_id},
                        state.get("user_message", ""),
                        step_no,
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
        _offer_q = (
            "Kya main aapke liye appointment book kar doon?"
            if _is_booking_type
            else "Kya main ye order kar doon?"
        )
        svc_id_guard = await _resolve_prefetch_service_id(ctx, state)
        price_word = any(
            w in text_low
            for w in ("price", "rate", "kitne", "kitna", "cost", "charge", "padega", "lagega", "fees", "daam")
        )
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
                    f"*{svc_obj.name}* ka price *₹{p_str}* hai, main price change nahi kar sakta. "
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
                price_lines.append(f"*{svc_a.name}* ka price *₹{p_a}* hai.")
                extra_a.append(f"{svc_a.name} {p_a}")
            reply_text = (
                (" ".join(price_lines) + " " if price_lines else "")
                + "Iska pakka jawab mere paas nahi hai. Maine aapka sawal "
                "team ko bhej diya hai — wo jald jawab denge."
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
            for w in ("kya hota", "kya hai", "kaise hota", "matlab", "hota kya")
        )
        if detected_ids and (price_word or info_ask):
            svc_rows_i = await _load_live_services(ctx, detected_ids)
            if svc_rows_i:
                parts_i: list[str] = []
                extra_i: list[str] = []
                for s_i in svc_rows_i:
                    p_i = _svc_price_str(s_i)
                    parts_i.append(f"*{s_i.name}* ka price *₹{p_i}* hai.")
                    extra_i.append(f"{s_i.name} {p_i}")
                reply_text = " ".join(parts_i)
                if info_ask:
                    reply_text += (
                        " Iske baare me aur jaankari chahiye to bataiye — "
                        "main team se poochh kar bata deta hoon."
                    )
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
                    parts_a.append(f"*{s_a.name}* ka price *₹{p_al}* hai.")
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
                    parts.append(f"*{s.name}* *₹{p_str}*")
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
                "reply": "Is service ki price ki sahi jaankari ke liye main aapko hamari team se connect kar raha hoon. Wo jald reply karenge.",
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

    for _ in range(MAX_TOOL_LOOPS):
        t_llm = time.monotonic()
        print(f"{jtag}llm call start role={role}", flush=True)
        try:
            resp = await llm.generate(
                system_prompt=system_prompt,
                messages=convo,
                tools=tools,
            )
            llm_ms = int((time.monotonic() - t_llm) * 1000)
            print(f"{jtag}llm call end provider={resp.provider} status=ok ({llm_ms}ms)", flush=True)
        except asyncio.TimeoutError:
            llm_ms = int((time.monotonic() - t_llm) * 1000)
            print(f"{jtag}llm timeout after {llm_ms}ms error_class=timeout", flush=True)
            raise
        except AllProvidersFailedError:
            llm_ms = int((time.monotonic() - t_llm) * 1000)
            print(f"{jtag}llm call end status=error error_class=provider_fail ({llm_ms}ms)", flush=True)
            handoff_res = await execute_tool(
                ctx,
                role="support",
                step_no=step_no,
                tool_name="request_handoff",
                raw_args={"reason": "provider_fail", "summary": "All LLM providers failed"},
                confirmed=True,
            )
            tools_ran.append("request_handoff")
            tool_events.append({"tool": "request_handoff", "status": "done", "summary": "Escalated"})
            if handoff_res.get("ok"):
                changes_made += 1
            return {
                "reply": "Thoda rukiye, abhi hamari team aapse connect kar rahi hai.",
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
            reply_text = resp.text or "Kaise madad kar sakta hoon?"
            if last_closed_offer is not None and last_closed_offer.get("next_open_slots"):
                # Closed day: offer next-open slots WITH price and ask confirmation directly.
                # Store pending_offer + pending_action so a short 'karo'/'haan' next turn books it.
                offer_built = await _build_closed_day_offer(
                    ctx,
                    last_closed_offer,
                    state.get("user_message", ""),
                    step_no,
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
                        biz_obj = await ctx.db.get(Business, ctx.business_id)
                        if staff_obj is not None and biz_obj is not None:
                            if tc.name == "book_appointment":
                                svc_for_dur = (
                                    await ctx.db.get(Service, int(args_copy.get("service_id")))
                                    if args_copy.get("service_id")
                                    else None
                                )
                                dur_min = svc_for_dur.duration_min if svc_for_dur and svc_for_dur.duration_min else 30
                            else:
                                dur_min = (
                                    int((target_appt.ends_at - target_appt.starts_at).total_seconds() // 60)
                                    if target_appt
                                    else 30
                                )
                            bounds = _day_bounds(staff_obj.working_hours, parsed_dt.date(), biz_obj.timezone)
                            if bounds is None:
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
                    if svc is not None:
                        svc_name_only = svc.name
                        eff_price = svc.offer_price_inr if svc.offer_price_inr is not None else svc.price_inr
                        price_str = str(int(eff_price)) if eff_price == int(eff_price) else str(eff_price)
                        svc_label = f" {svc.name} (₹{price_str})"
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
                    f"Kya main {pending_action['human_summary']} confirm kar doon? "
                    "(Reply 'haan' to confirm ya 'nahi' to cancel)"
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
                if result.get("closed"):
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


async def booking_node(state: AgentState, *, llm: LLMProvider, ctx: ToolContext) -> AgentState:
    return await _run_tool_loop(state, role="booking", llm=llm, ctx=ctx)


async def support_node(state: AgentState, *, llm: LLMProvider, ctx: ToolContext) -> AgentState:
    return await _run_tool_loop(state, role="support", llm=llm, ctx=ctx)


async def confirm_node(state: AgentState, *, ctx: ToolContext) -> AgentState:
    pending = state.get("pending_action")
    if not pending:
        return {"reply": "Abhi koi pending action nahi hai.", "reply_kind": None}

    tool_name = pending["tool_name"]
    args = pending["arguments"]
    step_no = len(state.get("tools_ran", [])) + 1
    result = await execute_tool(
        ctx,
        role="booking",
        step_no=step_no,
        tool_name=tool_name,
        raw_args=args,
        confirmed=True,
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
        human_summary = pending.get("human_summary") or ""
        action_verb = {"cancel_appointment": "cancel", "reschedule_appointment": "reschedule"}.get(tool_name, "confirm")
        price_outputs = list(state.get("price_outputs", [])) + [json.dumps(result, ensure_ascii=False)]
        if human_summary:
            tool_outputs.append(human_summary)
            price_outputs.append(human_summary)
            reply = f"Booking {action_verb} ho gayi! {human_summary} — *Appointment ID: {result['appointment_id']}*."
        else:
            reply = f"Booking {action_verb} ho gayi! *Appointment ID: {result['appointment_id']}*."
        return {
            "reply": reply,
            "pending_action": None,
            "pending_offer": None,
            "reply_kind": None,
            "pending_booking_service": None,
            # M6 Step 3: booking pakki hote hi discount context khatm —
            # purana discount agli booking par apne aap nahi lagega.
            "discount_context": None,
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
        or (err_cls == "validation" and any(k in err_msg.lower() for k in ("past", "outside working hours", "closed")))
    )
    if offer_alternatives:
        # Offer real alternative slots from check_slots instead of a dead-end reply.
        alt_service_id = args.get("service_id")
        alt_staff_id = args.get("staff_id")
        alt_when_raw = str(args.get("starts_at") or args.get("new_starts_at") or "")
        if (alt_service_id is None or alt_staff_id is None) and args.get("appointment_id"):
            appt_row = await ctx.db.get(Appointment, int(args["appointment_id"]))
            if appt_row is not None:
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
            lead = "Ye slot abhi book ho chuka hai." if err_cls == "slot_taken" else "Ye time available nahi hai."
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
    return {
        "reply": reply,
        "pending_action": None,
        "pending_offer": None,
        "reply_kind": None,
        "pending_booking_service": None,
        "tools_ran": tools_ran,
        "tool_outputs": tool_outputs,
        "tool_events": tool_events,
        "writes_attempted": int(state.get("writes_attempted", 0)) + 1,
        "changes_made": int(state.get("changes_made", 0)),
        "no_change_reason": no_change_reason,
    }
