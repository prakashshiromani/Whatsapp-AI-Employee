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
    NotFoundError,
    SlotTakenError,
    book_appointment,
    cancel_appointment,
    check_slots,
    reschedule_appointment,
)
from app.providers.embeddings import EmbeddingProvider, get_embedding_client
from app.providers.vector_store import get_vector_store
from app.rag.retrieve import search_kb as rag_search_kb
from app.services.handoff import request_handoff
from app.services.slots import format_human_date, format_human_datetime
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
        "description": "Check available appointment slots for a service and date.",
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
            staff_id = args.staff_id
            if staff_id is None:
                staff_row = (
                    await ctx.db.execute(
                        select(Staff.id)
                        .where(Staff.business_id == ctx.business_id, Staff.active.is_(True))
                        .order_by(Staff.id)
                        .limit(1)
                    )
                ).first()
                if staff_row is None:
                    raise NotFoundError("No active staff available")
                staff_id = staff_row[0]
            slots = await check_slots(
                ctx.db,
                business_id=ctx.business_id,
                staff_id=staff_id,
                service_id=args.service_id,
                target_date=args.target_date,
                now=ctx.now,
            )
            staff_obj = await ctx.db.get(Staff, staff_id)
            svc_obj = await ctx.db.get(Service, args.service_id)
            staff_name = staff_obj.name if staff_obj else f"Staff {staff_id}"
            svc_name = svc_obj.name if svc_obj else f"Service {args.service_id}"
            svc_price = (
                str(int(svc_obj.offer_price_inr or svc_obj.price_inr))
                if svc_obj and (svc_obj.offer_price_inr or svc_obj.price_inr) == int(svc_obj.offer_price_inr or svc_obj.price_inr)
                else (str(svc_obj.offer_price_inr or svc_obj.price_inr) if svc_obj else "")
            )
            human_slots = [s.strftime("%I:%M %p").lstrip("0") for s in slots]
            human_date = format_human_date(args.target_date, ctx.now)

            next_open_date: str | None = None
            human_next_open: str | None = None
            next_open_slots: list[str] = []
            next_open_human_slots: list[str] = []
            if not slots:
                for offset in range(1, 8):
                    cand_date = args.target_date + timedelta(days=offset)
                    cand_slots = await check_slots(
                        ctx.db,
                        business_id=ctx.business_id,
                        staff_id=staff_id,
                        service_id=args.service_id,
                        target_date=cand_date,
                        now=ctx.now,
                    )
                    if cand_slots:
                        next_open_date = cand_date.isoformat()
                        human_next_open = format_human_date(cand_date, ctx.now)
                        next_open_slots = [s.isoformat() for s in cand_slots[:6]]
                        next_open_human_slots = [s.strftime("%I:%M %p").lstrip("0") for s in cand_slots[:6]]
                        break

            day_key = args.target_date.strftime("%a").lower()[:3]
            window = (staff_obj.working_hours or {}).get(day_key) if staff_obj else None
            if window and len(window) == 2:
                def _fmt_hm(v: str) -> str:
                    hh, mm = map(int, v.split(":"))
                    h12 = hh % 12 or 12
                    return f"{h12}:{mm:02d} {'PM' if hh >= 12 else 'AM'}"
                hours_text = f"Working hours: {_fmt_hm(window[0])} - {_fmt_hm(window[1])} ({window[0]} - {window[1]})."
            else:
                hours_text = f"Salon is closed on {human_date}."

            if slots:
                sample = ", ".join(human_slots[:6])
                human_summary = (
                    f"{svc_name} (₹{svc_price}) with {staff_name} on {human_date} ({args.target_date.isoformat()}): "
                    f"{len(slots)} slots open ({sample}). {hours_text}"
                )
            else:
                next_info = (
                    f" Next open: {human_next_open} ({next_open_date}) slots: {', '.join(next_open_human_slots)}."
                    if next_open_date
                    else ""
                )
                human_summary = (
                    f"No slots available for {svc_name} (₹{svc_price}) with {staff_name} on {human_date} ({args.target_date.isoformat()}). "
                    f"{hours_text}{next_info}"
                )

            result = {
                "ok": True,
                "staff_id": staff_id,
                "staff_name": staff_name,
                "target_date": args.target_date.isoformat(),
                "human_date": human_date,
                "closed": len(slots) == 0,
                "slots": [s.isoformat() for s in slots],
                "human_slots": human_slots,
                "next_open_date": next_open_date,
                "human_next_open": human_next_open,
                "next_open_slots": next_open_slots,
                "next_open_human_slots": next_open_human_slots,
                "human_summary": human_summary,
            }
            await _log_tool_call(
                ctx,
                step_no=step_no,
                tool_name=tool_name,
                input_data=raw_args,
                output_summary=f"{len(slots)} slots found",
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
                "human_summary": f"Appointment ID {appt.id} ({appt.status}) on {human_dt} ({appt.starts_at.isoformat()})",
            }

        if tool_name == "reschedule_appointment":
            args = RescheduleAppointmentInput.model_validate(raw_args)
            resolved_id = await _resolve_customer_appointment_id(ctx, args.appointment_id)
            appt = await reschedule_appointment(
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
                output_summary=f"rescheduled appointment_id={appt.id}",
                status="ok",
                error_class=None,
                expected_state={"starts_at": args.new_starts_at.isoformat()},
                actual_state={"starts_at": read_back.starts_at.isoformat() if read_back else None},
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
                "human_summary": f"Rescheduled Appointment ID {appt.id} ({appt.status}) to {human_dt} ({appt.starts_at.isoformat()})",
            }

        if tool_name == "cancel_appointment":
            args = CancelAppointmentInput.model_validate(raw_args)
            resolved_id = await _resolve_customer_appointment_id(ctx, args.appointment_id)
            appt = await cancel_appointment(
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
                output_summary=f"cancelled appointment_id={appt.id}",
                status="ok",
                error_class=None,
                expected_state={"status": "cancelled"},
                actual_state={"status": read_back.status if read_back else None},
                verified=verified,
                latency_ms=int((time.monotonic() - t0) * 1000),
            )
            return {
                "ok": True,
                "appointment_id": appt.id,
                "status": appt.status,
                "verified": verified,
                "human_summary": f"Cancelled Appointment ID {appt.id} ({appt.status})",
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
