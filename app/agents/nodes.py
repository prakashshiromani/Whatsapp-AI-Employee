"""Booking and Support agent nodes with max 4 tool loops and confirm_node (TRD §8)."""
import asyncio
import json
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.agents.state import MAX_TOOL_LOOPS, AgentState
from app.db.models import Appointment, Business, Service, Staff
from app.providers.llm import AllProvidersFailedError, LLMProvider
from app.services.booking import _day_bounds
from app.services.slots import format_human_datetime, parse_hinglish_datetime
from app.security.grounding import extract_price_amounts
from app.tools.registry import ToolContext, allowed_tools_for_business, execute_tool

_PROMPT_PATH = Path(__file__).resolve().parents[2] / "prompts" / "system_v1.txt"
_WRITE_TOOLS = frozenset({"book_appointment", "cancel_appointment", "reschedule_appointment"})
IST = ZoneInfo("Asia/Kolkata")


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


async def _build_closed_day_offer(
    ctx: ToolContext,
    offer: dict[str, Any],
    user_message: str,
    step_no: int,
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
    price_str = str(int(eff_price)) if eff_price == int(eff_price) else str(eff_price)
    extra_outputs = [f"{svc_offer.name} {price_str}"]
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
    human_summary = f"{chosen_human} {svc_offer.name} (₹{price_str})"
    pending_action = {
        "tool_name": "book_appointment",
        "arguments": {
            "service_id": int(svc_id_offer),
            "staff_id": int(offer.get("staff_id")),
            "starts_at": chosen_iso,
            "idempotency_key": f"chat-{ctx.conversation_id}-{int(ctx.now.timestamp())}-{step_no}",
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
        f"{human_date} ko salon band hai. Agla open din {next_open} hai — "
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
    price_str = str(int(eff_price)) if eff_price == int(eff_price) else str(eff_price)
    extra_outputs = [f"{svc_offer.name} {price_str}"]
    slot_isos = list(offer.get("slots") or [])
    human_slots = list(offer.get("human_slots") or [])[:4]
    chosen_dt = datetime.fromisoformat(chosen_iso)
    chosen_human = format_human_datetime(chosen_dt, ctx.now)
    human_summary = f"{chosen_human} {svc_offer.name} (₹{price_str})"
    pending_action = {
        "tool_name": "book_appointment",
        "arguments": {
            "service_id": int(svc_id_offer),
            "staff_id": int(offer.get("staff_id")),
            "starts_at": chosen_iso,
            "idempotency_key": f"chat-{ctx.conversation_id}-{int(ctx.now.timestamp())}-{step_no}",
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
        if parsed.ambiguous and parsed.clarification_prompt:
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
    jtag = f"job_id={ctx.job_id} " if ctx.job_id is not None else ""
    last_closed_offer: dict[str, Any] | None = None

    # Booking bina date/time: LLM kabhi English me date poochh deta hai.
    # Deterministic Hinglish clarify — ek sawaal, koi write nahi.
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
            if staff_name_c and svc_name_c:
                clarify_reply = (
                    f"Zaroor! {staff_name_c} ke saath {svc_name_c} ke liye "
                    "kaun se din aur kitne baje ka appointment book karoon?"
                )
            elif svc_name_c:
                clarify_reply = (
                    f"Zaroor! {svc_name_c} ke liye kaun se din aur "
                    "kitne baje ka appointment book karoon?"
                )
            else:
                clarify_reply = "Zaroor! Kaun se din aur kitne baje ka appointment book karoon?"
            return {
                "reply": clarify_reply,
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
                        "reply": f"Aapki booking {appt_when} hai. Kaun se din aur kitne baje par reschedule karoon?",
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
                    f"Appointment ID {target_appt.id} ({svc_name_cr}, {appt_when}) "
                    f"ko {human_when} par reschedule"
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
                    f"Appointment ID {target_appt.id} ({svc_name_cr}, {appt_when}) ki booking cancel"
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
                "handoff": handoff,
                "handoff_reason": handoff_reason,
                "llm_usage": llm_usage,
            }

    # Server-side slot prefetch (job 148 fix): a real LLM may skip check_slots and
    # offer a date from conversation history, which grounding correctly blocks.
    # When a booking message carries a concrete date, fetch slot facts server-side
    # BEFORE the LLM loop so dates only ever come from tool output.
    if role == "booking":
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
                            "handoff": handoff,
                            "handoff_reason": handoff_reason,
                            "llm_usage": llm_usage,
                        }

    # Support price guards (deterministic, LLM par nirbhar nahi):
    # 1) Price-change attempt -> live price quote karke mana karo, koi write nahi.
    # 2) Unknown service ka price -> human handoff (PRD: Unknown Price -> Handoff).
    if role == "support":
        text_low = (state.get("user_message") or "").lower()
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
                    f"{svc_obj.name} ka price ₹{p_str} hai, main price change nahi kar sakta. "
                    "Kya main aapka appointment book kar doon?"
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
                    parts.append(f"{s.name} ₹{p_str}")
                    extra.append(f"{s.name} {p_str}")
                reply_text = (
                    "Humari services aur rates: " + ", ".join(parts)
                    + ". Kaunsi service ke liye booking karni hai?"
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
                "handoff": handoff,
                "handoff_reason": handoff_reason,
                "llm_usage": llm_usage,
            }

        for tc in resp.tool_calls:
            if tc.name in _WRITE_TOOLS:
                # Confirm-before-write guard (TRD §8 confirm_node)
                args_copy = dict(tc.arguments)
                if tc.name == "book_appointment" and not args_copy.get("idempotency_key"):
                    args_copy["idempotency_key"] = f"chat-{ctx.conversation_id}-{int(ctx.now.timestamp())}-{step_no}"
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
        return {"reply": "Abhi koi pending action nahi hai."}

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
            reply = f"Booking {action_verb} ho gayi! {human_summary} — Appointment ID: {result['appointment_id']}."
        else:
            reply = f"Booking {action_verb} ho gayi! Appointment ID: {result['appointment_id']}."
        return {
            "reply": reply,
            "pending_action": None,
            "pending_offer": None,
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
                    f"{lead} {alt.get('human_date', '')} ko ye slots khaali hain: "
                    f"{', '.join(list(alt['human_slots'])[:4])}. Kaun sa time book karoon?"
                )
            elif alt.get("ok") and alt.get("next_open_human_slots"):
                reply = (
                    f"{lead} Agla open din {alt.get('human_next_open', '')} hai — available slots: "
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
        "tools_ran": tools_ran,
        "tool_outputs": tool_outputs,
        "tool_events": tool_events,
        "writes_attempted": int(state.get("writes_attempted", 0)) + 1,
        "changes_made": int(state.get("changes_made", 0)),
        "no_change_reason": no_change_reason,
    }
