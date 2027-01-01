"""Tool allow-list, server-side ID injection, and tool_calls audit logging (TRD §7)."""
import time
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Appointment, Handoff, Service, Staff, ToolCall
from app.services.booking import (
    BookingError,
    HorizonExceededError,
    NotFoundError,
    PastDateError,
    SlotTakenError,
    book_appointment,
    cancel_appointment_detailed,
    check_slots_detailed,
    reschedule_appointment_detailed,
)
from app.providers.embeddings import EmbeddingProvider, get_embedding_client
from app.providers.vector_store import get_vector_store
from app.rag.retrieve import search_kb as rag_search_kb
from app.services.handoff import request_handoff
from app.services.slots import format_human_date, format_human_datetime, parse_day_window
from app.tools.schemas import (
    BookAppointmentInput,
    CancelAppointmentInput,
    CheckSlotsInput,
    GetLivePricesInput,
    RequestHandoffInput,
    RescheduleAppointmentInput,
    SearchKBInput,
)

BOOKING_BUSINESS_TYPES = frozenset({"salon", "clinic", "coaching"})

TOOL_DEFINITIONS: dict[str, dict[str, Any]] = {
    "check_slots": {
        "name": "check_slots",
        "description": (
            "Check available appointment slots for a service and date. "
            "Pass staff_name (or staff_id) when the customer asks for a specific "
            "staff member; the result then carries that staff's slots plus "
            "flagged other-staff alternatives. Bookings open only a limited "
            "number of days ahead (booking horizon)."
        ),
        "parameters": CheckSlotsInput.model_json_schema(),
    },
    "book_appointment": {
        "name": "book_appointment",
        "description": "Book an appointment after customer confirmation.",
        "parameters": BookAppointmentInput.model_json_schema(),
    },
    "reschedule_appointment": {
        "name": "reschedule_appointment",
        "description": "Reschedule an existing confirmed appointment.",
        "parameters": RescheduleAppointmentInput.model_json_schema(),
    },
    "cancel_appointment": {
        "name": "cancel_appointment",
        "description": "Cancel an existing appointment after customer confirmation.",
        "parameters": CancelAppointmentInput.model_json_schema(),
    },
    "get_live_prices": {
        "name": "get_live_prices",
        "description": "Fetch live service names, durations, and effective prices from DB.",
        "parameters": GetLivePricesInput.model_json_schema(),
    },
    "search_kb": {
        "name": "search_kb",
        "description": "Search business FAQ, policy, and timing documents (not for prices).",
        "parameters": SearchKBInput.model_json_schema(),
    },
    "request_handoff": {
        "name": "request_handoff",
        "description": "Escalate conversation to a human owner/admin.",
        "parameters": RequestHandoffInput.model_json_schema(),
    },
}


def allowed_tools_for_business(business_type: str, role: str) -> list[dict[str, Any]]:
    """Return tool schemas allowed for business_type and agent role (TRD §7 / §8)."""
    if role == "booking":
        if business_type not in BOOKING_BUSINESS_TYPES:
            return []
        names = [
            "check_slots",
            "book_appointment",
            "reschedule_appointment",
            "cancel_appointment",
            "get_live_prices",
        ]
    elif role == "support":
        names = ["get_live_prices", "search_kb", "request_handoff"]
    else:
        names = []
    return [TOOL_DEFINITIONS[n] for n in names]


@dataclass
class ToolContext:
    db: AsyncSession
    business_id: int
    business_type: str
    customer_id: int
    conversation_id: int
    run_id: str
    now: Any
    job_id: int | None = None
    qdrant: Any = None
    embedder: EmbeddingProvider | None = None


async def _resolve_customer_appointment_id(ctx: ToolContext, appointment_id: int | None) -> int:
    """Return the given appointment id, or the customer's next confirmed booking."""
    if appointment_id is not None:
        return appointment_id
    row = (
        await ctx.db.execute(
            select(Appointment.id)
            .where(
                Appointment.business_id == ctx.business_id,
                Appointment.customer_id == ctx.customer_id,
                Appointment.status == "confirmed",
                Appointment.starts_at >= ctx.now,
            )
            .order_by(Appointment.starts_at)
            .limit(1)
        )
    ).first()
    if row is None:
        raise NotFoundError("No confirmed booking found for this customer")
    return row[0]


async def execute_tool(
    ctx: ToolContext,
    *,
    role: str,
    step_no: int,
    tool_name: str,
    raw_args: dict[str, Any],
    confirmed: bool = False,
    price_snapshot: tuple[int, int] | None = None,
) -> dict[str, Any]:
    """Execute an allow-listed tool with server-injected IDs and audit logging."""
    allowed_names = {t["name"] for t in allowed_tools_for_business(ctx.business_type, role)}
    t0 = time.monotonic()

    if tool_name not in allowed_names:
        latency_ms = int((time.monotonic() - t0) * 1000)
        await _log_tool_call(
            ctx,
            step_no=step_no,
            tool_name=tool_name,
            input_data=raw_args,
            output_summary="Tool not in allow-list",
            status="blocked",
            error_class="validation",
            verified=None,
            latency_ms=latency_ms,
        )
        return {"ok": False, "error_class": "validation", "message": f"Tool '{tool_name}' is not allowed."}

    try:
        if tool_name == "check_slots":
            args = CheckSlotsInput.model_validate(raw_args)

            def _fmt_time(dt: Any) -> str:
                return dt.strftime("%I:%M %p").lstrip("0")

            detail = await check_slots_detailed(
                ctx.db,
                business_id=ctx.business_id,
                service_id=args.service_id,
                target_date=args.target_date,
                now=ctx.now,
                staff_id=args.staff_id,
                staff_name=args.staff_name,
            )
            # Audit2: saare staff band hon to error/handoff nahi,
            # saaf wajah human_summary me jayegi (neeche).

            # Audit2 HIGH: label lookup bhi business+live+active —
            # dusre business/draft/superseded service ka naam ya
            # price human_summary me kabhi leak nahi hoga.
            svc_obj = (
                await ctx.db.execute(
                    select(Service).where(
                        Service.id == int(args.service_id),
                        Service.business_id == ctx.business_id,
                        Service.status == "live",
                        Service.active.is_(True),
                    )
                )
            ).scalar_one_or_none()
            svc_name = svc_obj.name if svc_obj else "Service"
            svc_price = (
                str(int(svc_obj.offer_price_inr or svc_obj.price_inr))
                if svc_obj and (svc_obj.offer_price_inr or svc_obj.price_inr) == int(svc_obj.offer_price_inr or svc_obj.price_inr)
                else (str(svc_obj.offer_price_inr or svc_obj.price_inr) if svc_obj else "")
            )
            human_date = format_human_date(args.target_date, ctx.now)
            horizon_days = detail["horizon_days"]
            last_bookable = detail["last_bookable_date"]
            nearest_bookable = detail["nearest_bookable_date"]

            pictures = detail["slots_by_staff"]
            requested = detail["requested_staff"]
            # Legacy primary staff: requested staff when filtered, else the
            # staff with the earliest open slot (legacy `slots` stay bound to
            # this staff so existing slot-tap booking keeps working).
            primary_pic = None
            if requested is not None:
                primary_pic = next(
                    (p for p in pictures if p["staff_id"] == requested["staff_id"]), None
                )
            if primary_pic is None and pictures:
                with_slots = [p for p in pictures if p["slots"]]
                primary_pic = (
                    min(with_slots, key=lambda p: p["slots"][0]) if with_slots else pictures[0]
                )
            staff_id = primary_pic["staff_id"] if primary_pic else None
            staff_name = primary_pic["staff_name"] if primary_pic else ""
            slots = primary_pic["slots"] if primary_pic else []
            human_slots = [_fmt_time(s) for s in slots]
            last_valid = primary_pic["last_valid_start"] if primary_pic else None

            slots_by_staff_out = [
                {
                    "staff_id": p["staff_id"],
                    "staff_name": p["staff_name"],
                    "closed": p["closed"],
                    "slots": [s.isoformat() for s in p["slots"]],
                    "human_slots": [_fmt_time(s) for s in p["slots"]],
                    "last_valid_start": p["last_valid_start"].isoformat() if p["last_valid_start"] else None,
                    "human_last_valid_start": _fmt_time(p["last_valid_start"]) if p["last_valid_start"] else None,
                }
                for p in pictures
            ]
            slot_options_out = [
                {
                    "starts_at": o["starts_at"].isoformat(),
                    "human_time": _fmt_time(o["starts_at"]),
                    "ends_at": o["ends_at"].isoformat(),
                    "staff_ids": o["staff_ids"],
                    "staff_names": o["staff_names"],
                }
                for o in detail["slot_options"]
            ]
            alternatives_out = [
                {
                    "starts_at": a["starts_at"].isoformat(),
                    "human_time": _fmt_time(a["starts_at"]),
                    "staff_id": a["staff_id"],
                    "staff_name": a["staff_name"],
                    "is_requested_staff": a["is_requested_staff"],
                }
                for a in detail["alternatives"]
            ]

            # Next date (within horizon) that actually has bookable slots.
            next_open_date: str | None = None
            human_next_open: str | None = None
            next_open_slots: list[str] = []
            next_open_human_slots: list[str] = []
            next_open_slot_staff: dict[str, int] = {}

            async def _find_next_open(from_date: Any, upto_date: Any) -> None:
                nonlocal next_open_date, human_next_open, next_open_slots, next_open_human_slots, next_open_slot_staff
                cand_date = from_date
                while cand_date <= upto_date:
                    cand = await check_slots_detailed(
                        ctx.db,
                        business_id=ctx.business_id,
                        service_id=args.service_id,
                        target_date=cand_date,
                        now=ctx.now,
                        staff_id=args.staff_id,
                        staff_name=args.staff_name,
                    )
                    cand_slots = (
                        cand["requested_staff_slots"]
                        if cand["requested_staff"] is not None
                        else [o["starts_at"] for o in cand["slot_options"]]
                    )
                    if cand_slots:
                        next_open_date = cand_date.isoformat()
                        human_next_open = format_human_date(cand_date, ctx.now)
                        # MT-01 (1 Jan 2027): poori din ki list —
                        # sirf pehle 6 rakhne se shaam 5 manga
                        # hua slot list me tha hi nahi aur
                        # proposal subah 10 ban gaya. Display
                        # window builder chunta hai, sach poora
                        # yahin se jayega.
                        next_open_slots = [s.isoformat() for s in cand_slots]
                        next_open_human_slots = [_fmt_time(s) for s in cand_slots]
                        # Har next-open slot ka asal staff: named
                        # staff ho to wahi, warna slot_options ka
                        # pehla free staff us samay par.
                        if cand["requested_staff"] is not None:
                            _req_sid = int(cand["requested_staff"]["staff_id"])
                            next_open_slot_staff = {
                                s.isoformat(): _req_sid for s in cand_slots
                            }
                        else:
                            next_open_slot_staff = {
                                o["starts_at"].isoformat(): int(o["staff_ids"][0])
                                for o in cand["slot_options"]
                                if o.get("staff_ids")
                            }
                        return
                    cand_date = cand_date + timedelta(days=1)

            status = detail["status"]
            if status == "past_date":
                await _find_next_open(nearest_bookable, last_bookable)
            elif status == "horizon_exceeded":
                await _find_next_open(
                    last_bookable - timedelta(days=6), last_bookable
                )
            elif not slots and status not in ("staff_not_found", "no_staff"):
                await _find_next_open(
                    args.target_date + timedelta(days=1), last_bookable
                )

            staff_obj = (
                (
                    await ctx.db.execute(
                        select(Staff).where(
                            Staff.id == int(staff_id),
                            Staff.business_id == ctx.business_id,
                        )
                    )
                ).scalar_one_or_none()
                if staff_id
                else None
            )
            parsed_window = (
                parse_day_window(staff_obj.working_hours, args.target_date, "Asia/Kolkata")
                if staff_obj
                else None
            )
            if parsed_window is not None:
                hours_text = (
                    f"Working hours: {_fmt_time(parsed_window[0])} - {_fmt_time(parsed_window[1])} "
                    f"({parsed_window[0].strftime('%H:%M')} - {parsed_window[1].strftime('%H:%M')})."
                )
            elif status in ("past_date", "horizon_exceeded", "staff_not_found"):
                hours_text = ""
            else:
                hours_text = f"Salon is closed on {human_date}."

            fit_text = (
                f" Last {svc_name} start: {_fmt_time(last_valid)} "
                f"(service must finish by closing)."
                if last_valid
                else ""
            )
            next_info = (
                f" Next open: {human_next_open} ({next_open_date}) slots: {', '.join(next_open_human_slots[:6])}."
                if next_open_date
                else ""
            )
            if status == "past_date":
                human_summary = (
                    f"Requested date {human_date} ({args.target_date.isoformat()}) is in the past. "
                    f"Nearest bookable date: {format_human_date(nearest_bookable, ctx.now)} ({nearest_bookable.isoformat()}).{next_info}"
                )
            elif status == "horizon_exceeded":
                human_summary = (
                    f"Bookings open only {horizon_days} days ahead. Requested {human_date} "
                    f"({args.target_date.isoformat()}) is beyond the booking horizon. "
                    f"Latest bookable date: {format_human_date(last_bookable, ctx.now)} ({last_bookable.isoformat()}).{next_info}"
                )
            elif status == "no_staff":
                human_summary = (
                    f"Abhi koi staff uplabdh nahi hai, isliye "
                    f"{svc_name} ki booking nahi ho sakti. Customer ko "
                    "ye wajah saaf batao aur team se sampark ka bolo; "
                    "slot invent mat karo.")
            elif status == "staff_not_found":
                names = ", ".join(s["staff_name"] for s in detail["available_staff"])
                human_summary = (
                    f"Staff '{args.staff_name}' not found. Available staff: {names}. "
                    "Ask the customer to pick one of these; do not book with a different staff silently."
                )
            elif requested is not None:
                req_slots = detail["requested_staff_slots"]
                if req_slots:
                    sample = ", ".join(_fmt_time(s) for s in req_slots[:6])
                    human_summary = (
                        f"{svc_name} (₹{svc_price}) with {requested['staff_name']} on {human_date} "
                        f"({args.target_date.isoformat()}): {len(req_slots)} slots open ({sample}). "
                        f"{hours_text}{fit_text}"
                    )
                else:
                    alt_sample = ", ".join(
                        f"{a['staff_name']} {a['human_time']}" for a in alternatives_out[:4]
                    )
                    alt_text = (
                        f" Other staff options: {alt_sample}. Offer these as an explicit choice; "
                        f"do not silently switch from {requested['staff_name']}."
                        if alt_sample
                        else ""
                    )
                    human_summary = (
                        f"No slots available for {svc_name} (₹{svc_price}) with {requested['staff_name']} "
                        f"on {human_date} ({args.target_date.isoformat()}). {hours_text}{fit_text}{alt_text}{next_info}"
                    )
            elif slots:
                sample = ", ".join(human_slots[:6])
                by_staff_sample = "; ".join(
                    f"{p['staff_name']}: {', '.join(_fmt_time(s) for s in p['slots'][:4])}"
                    for p in pictures
                    if p["slots"]
                )
                human_summary = (
                    f"{svc_name} (₹{svc_price}) with {staff_name} on {human_date} ({args.target_date.isoformat()}): "
                    f"{len(slots)} slots open ({sample}). {hours_text}{fit_text} "
                    f"Slots by staff: {by_staff_sample}."
                )
            else:
                human_summary = (
                    f"No slots available for {svc_name} (₹{svc_price}) with {staff_name} on {human_date} ({args.target_date.isoformat()}). "
                    f"{hours_text}{fit_text}{next_info}"
                )

            result = {
                "ok": True,
                "availability_status": status,
                "staff_id": staff_id,
                "staff_name": staff_name,
                "target_date": args.target_date.isoformat(),
                "human_date": human_date,
                # Step6-bug1: band din sirf asal band din (weekly off /
                # holiday). Khaali slots (lead/close/full) band nahi hai —
                # wo slots_finished hai, bot sach bolega.
                "closed": status == "closed",
                "holiday": bool(detail.get("holiday")),
                "slots_finished": status == "no_slots",
                "slots": [s.isoformat() for s in slots],
                "human_slots": human_slots,
                "duration_min": detail["duration_min"],
                "horizon_days": horizon_days,
                "last_bookable_date": last_bookable.isoformat(),
                "human_last_bookable_date": format_human_date(last_bookable, ctx.now),
                "nearest_bookable_date": nearest_bookable.isoformat() if nearest_bookable else None,
                "human_nearest_bookable_date": (
                    format_human_date(nearest_bookable, ctx.now) if nearest_bookable else None
                ),
                "last_valid_start": last_valid.isoformat() if last_valid else None,
                "human_last_valid_start": _fmt_time(last_valid) if last_valid else None,
                "slots_by_staff": slots_by_staff_out,
                "slot_options": slot_options_out,
                "requested_staff_id": requested["staff_id"] if requested else None,
                "requested_staff_name": requested["staff_name"] if requested else None,
                "requested_staff_slots": [s.isoformat() for s in detail["requested_staff_slots"]],
                "requested_staff_human_slots": [_fmt_time(s) for s in detail["requested_staff_slots"]],
                "requested_staff_available": detail["requested_staff_available"],
                # P7: staff-service eligibility — nodes isse sach bolta hai
                # (galat staff maanga to sahi staff offer hota hai).
                "requested_staff_eligible": detail.get("requested_staff_eligible"),
                "eligible_staff_ids": detail.get("eligible_staff_ids") or [],
                "eligible_staff_names": detail.get("eligible_staff_names") or [],
                "alternatives": alternatives_out,
                "available_staff": detail["available_staff"],
                "next_open_date": next_open_date,
                "human_next_open": human_next_open,
                "next_open_slots": next_open_slots,
                "next_open_human_slots": next_open_human_slots,
                "next_open_slot_staff": next_open_slot_staff,
                "human_summary": human_summary,
            }
            await _log_tool_call(
                ctx,
                step_no=step_no,
                tool_name=tool_name,
                input_data=raw_args,
                output_summary=f"{len(slot_options_out)} slot options, status={status}",
                status="ok",
                error_class=None,
                verified=None,
                latency_ms=int((time.monotonic() - t0) * 1000),
            )
            return result

        if tool_name == "get_live_prices":
            GetLivePricesInput.model_validate(raw_args)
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
            items = [
                {
                    "service_id": s.id,
                    "name": s.name,
                    "duration_min": s.duration_min,
                    "effective_price_inr": str(
                        s.offer_price_inr if s.offer_price_inr is not None else s.price_inr
                    ),
                }
                for s in rows
            ]
            summary_parts = [
                f"{it['name']} (id={it['service_id']}, {it['duration_min']} min, ₹{it['effective_price_inr']})"
                for it in items
            ]
            human_summary = f"{len(items)} live services: " + "; ".join(summary_parts)
            await _log_tool_call(
                ctx,
                step_no=step_no,
                tool_name=tool_name,
                input_data={},
                output_summary=f"{len(items)} live services",
                status="ok",
                error_class=None,
                verified=None,
                latency_ms=int((time.monotonic() - t0) * 1000),
            )
            return {"ok": True, "services": items, "human_summary": human_summary}

        if tool_name == "search_kb":
            args = SearchKBInput.model_validate(raw_args)
            store = ctx.qdrant or get_vector_store()
            embedder = ctx.embedder or get_embedding_client()
            try:
                chunks = await rag_search_kb(
                    qdrant=store,
                    embedder=embedder,
                    business_id=ctx.business_id,
                    query=args.query,
                )
            except Exception as exc:
                await _log_tool_call(
                    ctx,
                    step_no=step_no,
                    tool_name=tool_name,
                    input_data=raw_args,
                    output_summary=f"vector_store_unavailable: {str(exc)[:160]}",
                    status="error",
                    error_class="provider_5xx",
                    verified=None,
                    latency_ms=int((time.monotonic() - t0) * 1000),
                )
                return {
                    "ok": False,
                    "error_class": "provider_5xx",
                    "message": "Knowledge base is temporarily unavailable. Use request_handoff if needed.",
                    "human_summary": "Knowledge base is temporarily unavailable.",
                }
            sources = sorted({f"{c.source} (p.{c.page})" for c in chunks})
            await _log_tool_call(
                ctx,
                step_no=step_no,
                tool_name=tool_name,
                input_data=raw_args,
                output_summary=f"{len(chunks)} chunks found from {', '.join(sources) or 'none'}",
                status="ok",
                error_class=None,
                verified=None,
                latency_ms=int((time.monotonic() - t0) * 1000),
            )
            return {
                "ok": True,
                "chunks": [
                    {"text": c.text, "score": c.score, "source": c.source, "page": c.page}
                    for c in chunks
                ],
                "sources": sources,
                "human_summary": f"{len(chunks)} KB chunks from {', '.join(sources) or 'none'}",
            }

        if tool_name == "book_appointment":
            args = BookAppointmentInput.model_validate(raw_args)
            # Q49: price_snapshot sirf server (confirm node) deta
            # hai — LLM args me keemat kabhi nahi aati (schema
            # extra=forbid hai, aur snapshot schema se bahar hai).
            appt = await book_appointment(
                ctx.db,
                business_id=ctx.business_id,
                customer_id=ctx.customer_id,
                service_id=args.service_id,
                staff_id=args.staff_id,
                starts_at=args.starts_at,
                idempotency_key=args.idempotency_key,
                confirmed=confirmed,
                now=ctx.now,
                price_inr=price_snapshot[0] if price_snapshot else None,
                discount_inr=price_snapshot[1] if price_snapshot else None,
            )
            read_back = await ctx.db.get(Appointment, appt.id)
            verified = bool(
                read_back is not None
                and read_back.business_id == ctx.business_id
                and read_back.customer_id == ctx.customer_id
                and read_back.status == "confirmed"
            )
            await _log_tool_call(
                ctx,
                step_no=step_no,
                tool_name=tool_name,
                input_data=raw_args,
                output_summary=f"appointment_id={appt.id} status={appt.status}",
                status="ok",
                error_class=None,
                expected_state={"status": "confirmed", "customer_id": ctx.customer_id},
                actual_state={"status": read_back.status if read_back else None},
                verified=verified,
                latency_ms=int((time.monotonic() - t0) * 1000),
            )
            human_dt = format_human_datetime(appt.starts_at, ctx.now)
            return {
                "ok": True,
                "appointment_id": appt.id,
                "status": appt.status,
                "starts_at": appt.starts_at.isoformat(),
                "verified": verified,
                "price_inr": appt.price_inr,
                "discount_inr": appt.discount_inr,
                "human_summary": f"Appointment ID {appt.id} ({appt.status}) on {human_dt} ({appt.starts_at.isoformat()})",
            }

        if tool_name == "reschedule_appointment":
            args = RescheduleAppointmentInput.model_validate(raw_args)
            resolved_id = await _resolve_customer_appointment_id(ctx, args.appointment_id)
            appt, meta = await reschedule_appointment_detailed(
                ctx.db,
                business_id=ctx.business_id,
                customer_id=ctx.customer_id,
                appointment_id=resolved_id,
                new_starts_at=args.new_starts_at,
                now=ctx.now,
            )
            read_back = await ctx.db.get(Appointment, appt.id)
            verified = bool(read_back is not None and read_back.starts_at == appt.starts_at)
            await _log_tool_call(
                ctx,
                step_no=step_no,
                tool_name=tool_name,
                input_data=raw_args,
                output_summary=f"rescheduled appointment_id={appt.id} noop={meta['noop']}",
                status="ok",
                error_class=None,
                expected_state={"starts_at": args.new_starts_at.isoformat()},
                actual_state={"starts_at": read_back.starts_at.isoformat() if read_back else None},
                verified=verified,
                latency_ms=int((time.monotonic() - t0) * 1000),
            )
            human_dt = format_human_datetime(appt.starts_at, ctx.now)
            if meta["noop"]:
                summary = (
                    f"Appointment ID {appt.id} ({appt.status}) is already at {human_dt} "
                    f"({appt.starts_at.isoformat()}); no change needed."
                )
            else:
                summary = f"Rescheduled Appointment ID {appt.id} ({appt.status}) to {human_dt} ({appt.starts_at.isoformat()})"
            return {
                "ok": True,
                "appointment_id": appt.id,
                "status": appt.status,
                "starts_at": appt.starts_at.isoformat(),
                "old_starts_at": meta["old_starts_at"].isoformat(),
                "noop": meta["noop"],
                "already_at_requested_slot": meta["noop"],
                "verified": verified,
                "human_summary": summary,
            }

        if tool_name == "cancel_appointment":
            args = CancelAppointmentInput.model_validate(raw_args)
            resolved_id = await _resolve_customer_appointment_id(ctx, args.appointment_id)
            appt, already_cancelled = await cancel_appointment_detailed(
                ctx.db,
                business_id=ctx.business_id,
                customer_id=ctx.customer_id,
                appointment_id=resolved_id,
            )
            read_back = await ctx.db.get(Appointment, appt.id)
            verified = bool(read_back is not None and read_back.status == "cancelled")
            await _log_tool_call(
                ctx,
                step_no=step_no,
                tool_name=tool_name,
                input_data=raw_args,
                output_summary=f"cancelled appointment_id={appt.id} already_cancelled={already_cancelled}",
                status="ok",
                error_class=None,
                expected_state={"status": "cancelled"},
                actual_state={"status": read_back.status if read_back else None},
                verified=verified,
                latency_ms=int((time.monotonic() - t0) * 1000),
            )
            summary = (
                f"Appointment ID {appt.id} was already cancelled; no change needed."
                if already_cancelled
                else f"Cancelled Appointment ID {appt.id} ({appt.status})"
            )
            return {
                "ok": True,
                "appointment_id": appt.id,
                "status": appt.status,
                "already_cancelled": already_cancelled,
                "verified": verified,
                "human_summary": summary,
            }

        if tool_name == "request_handoff":
            args = RequestHandoffInput.model_validate(raw_args)
            handoff = await request_handoff(
                ctx.db,
                conversation_id=ctx.conversation_id,
                reason=args.reason,
                summary=args.summary,
            )
            read_back = await ctx.db.get(Handoff, handoff.id)
            verified = bool(read_back is not None and read_back.status == "open")
            await _log_tool_call(
                ctx,
                step_no=step_no,
                tool_name=tool_name,
                input_data=raw_args,
                output_summary=f"handoff_id={handoff.id}",
                status="ok",
                error_class=None,
                expected_state={"status": "open"},
                actual_state={"status": read_back.status if read_back else None},
                verified=verified,
                latency_ms=int((time.monotonic() - t0) * 1000),
            )
            return {
                "ok": True,
                "handoff_id": handoff.id,
                "verified": verified,
                "human_summary": f"Handoff ID {handoff.id} created (reason: {args.reason})",
            }

        raise ValueError(f"Unhandled tool: {tool_name}")

    except (ValidationError, ValueError) as exc:
        await _log_tool_call(
            ctx,
            step_no=step_no,
            tool_name=tool_name,
            input_data=raw_args,
            output_summary=str(exc)[:200],
            status="error",
            error_class="validation",
            verified=None,
            latency_ms=int((time.monotonic() - t0) * 1000),
        )
        return {"ok": False, "error_class": "validation", "message": str(exc)}
    except HorizonExceededError as exc:
        await _log_tool_call(
            ctx,
            step_no=step_no,
            tool_name=tool_name,
            input_data=raw_args,
            output_summary=str(exc)[:200],
            status="error",
            error_class="horizon_exceeded",
            verified=False,
            latency_ms=int((time.monotonic() - t0) * 1000),
        )
        return {
            "ok": False,
            "error_class": "horizon_exceeded",
            "message": str(exc),
            "horizon_days": exc.horizon_days,
            "last_bookable_date": exc.last_bookable_date.isoformat(),
            "nearest_bookable_date": exc.nearest_bookable_date.isoformat(),
            "human_summary": (
                f"Bookings open only {exc.horizon_days} days ahead. "
                f"Latest bookable date: {format_human_date(exc.last_bookable_date, ctx.now)} "
                f"({exc.last_bookable_date.isoformat()})."
            ),
        }
    except PastDateError as exc:
        await _log_tool_call(
            ctx,
            step_no=step_no,
            tool_name=tool_name,
            input_data=raw_args,
            output_summary=str(exc)[:200],
            status="error",
            error_class="past_date",
            verified=False,
            latency_ms=int((time.monotonic() - t0) * 1000),
        )
        return {
            "ok": False,
            "error_class": "past_date",
            "message": str(exc),
            "nearest_bookable_date": (
                exc.nearest_bookable_date.isoformat() if exc.nearest_bookable_date else None
            ),
            "human_summary": (
                "Requested date/time is in the past. "
                + (
                    f"Nearest bookable date: {format_human_date(exc.nearest_bookable_date, ctx.now)} "
                    f"({exc.nearest_bookable_date.isoformat()})."
                    if exc.nearest_bookable_date
                    else ""
                )
            ),
        }
    except SlotTakenError as exc:
        await _log_tool_call(
            ctx,
            step_no=step_no,
            tool_name=tool_name,
            input_data=raw_args,
            output_summary=str(exc)[:200],
            status="error",
            error_class="slot_taken",
            verified=False,
            latency_ms=int((time.monotonic() - t0) * 1000),
        )
        return {"ok": False, "error_class": "slot_taken", "message": str(exc)}
    except (NotFoundError, BookingError) as exc:
        await _log_tool_call(
            ctx,
            step_no=step_no,
            tool_name=tool_name,
            input_data=raw_args,
            output_summary=str(exc)[:200],
            status="error",
            error_class="validation",
            verified=False,
            latency_ms=int((time.monotonic() - t0) * 1000),
        )
        return {"ok": False, "error_class": "validation", "message": str(exc)}
    except SQLAlchemyError as exc:
        # DB error ke baad session poisoned rehta hai; pehle rollback,
        # warna audit log bhi PendingRollbackError dega aur turn crash hoga.
        await ctx.db.rollback()
        await _log_tool_call(
            ctx,
            step_no=step_no,
            tool_name=tool_name,
            input_data=raw_args,
            output_summary=type(exc).__name__,
            status="error",
            error_class="db_error",
            verified=False,
            latency_ms=int((time.monotonic() - t0) * 1000),
        )
        return {"ok": False, "error_class": "db_error", "message": "Database error"}
    except Exception as exc:
        await _log_tool_call(
            ctx,
            step_no=step_no,
            tool_name=tool_name,
            input_data=raw_args,
            output_summary=type(exc).__name__,
            status="error",
            error_class="unknown",
            verified=False,
            latency_ms=int((time.monotonic() - t0) * 1000),
        )
        return {"ok": False, "error_class": "unknown", "message": "Internal tool error"}


# tool_calls.error_class par DB check constraint hai
# (ck_tool_calls_error_class) — sirf ye values ja sakti hain.
_LOG_ERROR_CLASSES = frozenset({
    "timeout", "provider_5xx", "validation", "slot_taken",
    "grounding_block", "rate_limited", "unknown",
})
# Return-value wale naam jo log me allowed nahi hain; nodes inhi
# naamo par branch karte hain, isliye return kabhi nahi badalta —
# sirf log row ka naam map hota hai.
_LOG_ERROR_CLASS_MAP = {
    "horizon_exceeded": "validation",
    "past_date": "validation",
}


def _log_error_class(error_class: str | None) -> str | None:
    """Log row ke liye constraint-safe error_class.

    Allowed naam waisa hi; horizon_exceeded/past_date -> validation;
    baaki sab (db_error samet) -> unknown. None (status ok) -> None.
    Ye sirf _log_tool_call ke andar lagta hai — tool ke return
    dict ka error_class kabhi nahi badalta.
    """
    if error_class is None or error_class in _LOG_ERROR_CLASSES:
        return error_class
    return _LOG_ERROR_CLASS_MAP.get(error_class, "unknown")


async def _log_tool_call(
    ctx: ToolContext,
    *,
    step_no: int,
    tool_name: str,
    input_data: dict[str, Any],
    output_summary: str,
    status: str,
    error_class: str | None,
    verified: bool | None,
    latency_ms: int,
    expected_state: dict[str, Any] | None = None,
    actual_state: dict[str, Any] | None = None,
) -> None:
    error_class = _log_error_class(error_class)
    row = ToolCall(
        conversation_id=ctx.conversation_id,
        run_id=ctx.run_id,
        step_no=step_no,
        tool_name=tool_name,
        input=input_data,
        output_summary=output_summary,
        status=status,
        error_class=error_class,
        expected_state=expected_state,
        actual_state=actual_state,
        verified=verified,
        latency_ms=latency_ms,
    )
    ctx.db.add(row)
    await ctx.db.commit()
    jtag = f"job_id={ctx.job_id} " if ctx.job_id is not None else ""
    print(f"{jtag}tool call {tool_name} status={status} error_class={error_class} ({latency_ms}ms)", flush=True)
