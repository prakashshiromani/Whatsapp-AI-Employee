"""M6 Step 6 delivery queue — reminder, template, n8n, owner WhatsApp.

Ek hi durable queue (delivery_queue table) chaar kaam karti hai:
1. booking_reminder — booking se pehle customer ko WhatsApp.
2. template_message — 24h window band hone par gira hua reply
   (pehle jobs.py window_violation log karke message gira deta
   tha; ab asal queue me intezaar karta hai, List A sach hua).
3. n8n_webhook — nayi booking par owner ko n8n se khabar,
   retry ke saath. Webhook fail ho to booking kabhi nahi rukti.
4. owner_whatsapp — subah report aur naya lead alert owner ko
   WhatsApp par (IN-02, faisla 25 Dec 2026). Bhejna app ke apne
   sender se hai; Meta token n8n me kabhi nahi jata.

Faisle pure core me hain (delivery_core.py); ye file DB + send
hai. Sweep har minute chalta hai (main.py lifespan) aur booking
bante hi n8n ke liye kick bhi lagta hai. Har kadam idempotent
hai: dedupe_key unique, claim FOR UPDATE SKIP LOCKED.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable

from sqlalchemy import case, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.channels.whatsapp import MetaWhatsAppClient, extract_wa_message_id
from app.channels.window import is_window_open
from app.config import get_settings
from app.db.models import (
    Appointment,
    Business,
    Conversation,
    Customer,
    DeliveryQueue,
    Lead,
    Message,
    SecurityEvent,
    Service,
    Staff,
    notify_owners,
)
from app.services.google_connect import (
    process_google_syncs,
    queue_google_sync,
)
from app.services.delivery_core import (
    MAX_ATTEMPTS,
    MAX_LEAD_HOURS,
    MIN_GAP,
    backoff_seconds,
    decide_owner_whatsapp,
    decide_reminder,
    lead_alert_text,
    lead_hours_from_settings,
    n8n_booking_payload,
    n8n_dedupe_key,
    n8n_lead_dedupe_key,
    n8n_lead_payload,
    n8n_sync_dedupe_key,
    owner_lead_dedupe_key,
    owner_number_from,
    owner_report_dedupe_key,
    reminder_dedupe_key,
    report_due_day,
    reminder_enabled_from_settings,
    reminder_template_params,
    reminder_text,
    sanitize_template_param,
    template_dedupe_key,
    validate_webhook_url,
    webhook_url_for_route,
)

# Awaiting-template row itni der baad dobara jaanchi jati hai
# (template configure ho gaya ho, ya window khul gaya ho).
AWAITING_RECHECK = timedelta(minutes=30)
# Processing me atki row (crash) itni der baad pending wapas.
STUCK_PROCESSING = timedelta(minutes=10)
# Generic template reply itna purana ho jaye to bhejna bekaar hai.
TEMPLATE_MESSAGE_TTL = timedelta(hours=24)
# n8n backstop sirf taaza booking uthata hai — pehle deploy par
# purani bookings ka alert-bomb nahi jayega (bell pehle se hai).
N8N_BACKSTOP_WINDOW = timedelta(hours=24)

SenderFor = Callable[[Business], Any]
HttpPost = Callable[[str, dict[str, Any], str], Awaitable[int]]


def _now(now: datetime | None) -> datetime:
    return now or datetime.now(timezone.utc)


def _template_configured(settings: Any, name: str) -> bool:
    """Template tabhi 'configured' hai jab naam env me ho aur
    dry-run band ho — warna queue intezaar karegi, jhootha
    'bhej diya' kabhi nahi likhega."""
    return bool((name or "").strip()) and not bool(
        getattr(settings, "template_dry_run", True)
    )


class WhatsAppNotConnectedError(RuntimeError):
    """Business ka apna WhatsApp number juda hi nahi hai."""


def resolve_sender_phone_id(biz: Any, settings: Any) -> str:
    """Audit-2 (Low 6): .env platform number sirf demo business
    ke liye. Baaki business ka apna number na ho to platform
    number se message kabhi nahi jayega — saaf error milega,
    customer ko galat number se message nahi."""
    phone_id = biz if isinstance(biz, str) or biz is None \
        else biz.wa_phone_number_id
    if phone_id == "demo_salon_phone_id":
        if settings.wa_phone_number_id:
            return settings.wa_phone_number_id
        raise WhatsAppNotConnectedError(
            "Demo WhatsApp number setup nahi hai")
    if not phone_id:
        raise WhatsAppNotConnectedError(
            "Is business ka WhatsApp number juda nahi hai")
    return phone_id


def default_sender_for(settings: Any) -> SenderFor:
    def _make(biz: Business) -> MetaWhatsAppClient:
        return MetaWhatsAppClient(
            resolve_sender_phone_id(biz, settings),
            settings.wa_access_token,
        )

    return _make


async def default_http_post(url: str, payload: dict[str, Any], secret: str) -> int:
    """n8n webhook POST. Redirect band (SSRF chaal rok), timeout
    chhota — owner alert booking ko kabhi latkayega nahi."""
    import httpx

    headers = {"Content-Type": "application/json", "User-Agent": "wa-employee-os/1.1"}
    if secret:
        headers["X-Webhook-Secret"] = secret
    async with httpx.AsyncClient(timeout=10.0, follow_redirects=False) as client:
        resp = await client.post(url, json=payload, headers=headers)
        return int(resp.status_code)


async def enqueue(
    db: AsyncSession,
    *,
    business_id: int,
    kind: str,
    dedupe_key: str,
    appointment_id: int | None = None,
    customer_id: int | None = None,
    conversation_id: int | None = None,
    body: str | None = None,
    payload: dict[str, Any] | None = None,
    available_at: datetime | None = None,
) -> int | None:
    """Queue row banao; dedupe takraye to purani row hi sach hai.

    Nayi row bani to id, pehle se thi to None. Commit caller ka hai
    (booking ke saath ek hi transaction me ja sakta hai).
    """
    stmt = (
        pg_insert(DeliveryQueue)
        .values(
            business_id=int(business_id),
            kind=kind,
            dedupe_key=dedupe_key,
            status="pending",
            appointment_id=appointment_id,
            customer_id=customer_id,
            conversation_id=conversation_id,
            body=body,
            payload=payload or {},
            available_at=available_at or datetime.now(timezone.utc),
        )
        .on_conflict_do_nothing(index_elements=["dedupe_key"])
        .returning(DeliveryQueue.id)
    )
    row_id = (await db.execute(stmt)).scalar_one_or_none()
    return int(row_id) if row_id is not None else None


async def enqueue_template_message(
    db: AsyncSession,
    *,
    business_id: int,
    customer_id: int,
    conversation_id: int,
    body: str,
    now: datetime | None = None,
) -> int | None:
    """Window band hone par reply queue me rakho (jobs.py bulata hai).

    Nayi row bane to owner ko bell par khabar — customer ko jawab
    nahi gaya, ye chhupana nahi hai. Commit caller ka hai.
    """
    moment = _now(now)
    row_id = await enqueue(
        db,
        business_id=business_id,
        kind="template_message",
        dedupe_key=template_dedupe_key(conversation_id, body),
        customer_id=customer_id,
        conversation_id=conversation_id,
        body=body,
        payload={"expires_at": (moment + TEMPLATE_MESSAGE_TTL).isoformat()},
        available_at=moment,
    )
    if row_id is not None:
        try:
            async with db.begin_nested():
                await notify_owners(
                    db,
                    business_id=business_id,
                    type="delivery",
                    title="Ek jawab 24h window band hone se queue me hai",
                    body="Customer ka window khulte hi ya template lagte hi jayega",
                    link="/dashboard/chat",
                )
        except Exception as exc:  # bell best-effort hai
            print(f"delivery notify fail {type(exc).__name__}", flush=True)
    return row_id


async def enqueue_owner_whatsapp(
    db: AsyncSession,
    *,
    business_id: int,
    body: str,
    dedupe_key: str,
    payload: dict[str, Any],
    owner_number: str,
    bell_title: str,
    available_at: datetime | None = None,
) -> int | None:
    """Owner ko WhatsApp wala message queue karo (IN-02).

    Owner number na ho to bhi row banti hai — message gira nahi,
    queue me intezaar karega aur dashboard bell par khabar
    jayegi; number settings/env me aate hi sweep bhej dega.
    Bell sirf nayi row par (dedupe duplicate bell rokta hai).
    Commit caller ka hai.
    """
    row_id = await enqueue(
        db,
        business_id=int(business_id),
        kind="owner_whatsapp",
        dedupe_key=dedupe_key,
        body=body,
        payload=payload,
        available_at=available_at,
    )
    if row_id is not None and not owner_number:
        try:
            async with db.begin_nested():
                await notify_owners(
                    db,
                    business_id=int(business_id),
                    type="delivery",
                    title=bell_title,
                    body=("Owner ka WhatsApp number settings/env me "
                          "nahi hai — number dalte hi message jayega"),
                    link="/dashboard/settings",
                )
        except Exception as exc:  # bell best-effort hai
            print(f"owner wa notify fail {type(exc).__name__}",
                  flush=True)
    return row_id


async def _booking_payload(
    db: AsyncSession, appointment_id: int, *,
    event: str = "booking_created", route: str = "owner_alert",
    old_starts_at: datetime | None = None,
) -> tuple[Appointment, dict[str, Any]] | None:
    row = (
        await db.execute(
            select(Appointment, Customer, Service, Staff, Business)
            .join(Customer, Customer.id == Appointment.customer_id)
            .join(Service, Service.id == Appointment.service_id)
            .join(Staff, Staff.id == Appointment.staff_id)
            .join(Business, Business.id == Appointment.business_id)
            .where(Appointment.id == int(appointment_id))
        )
    ).first()
    if row is None:
        return None
    appt, cust, svc, staff, biz = row
    if str(cust.wa_id or "").startswith("test_admin_"):
        return None  # F-5: test chat par asal alert nahi
    payload = n8n_booking_payload(
        appointment_id=int(appt.id),
        business_id=int(biz.id),
        business_name=biz.name,
        customer_name=cust.name,
        customer_wa_id=cust.wa_id,
        service_name=svc.name,
        staff_name=staff.name,
        starts_at=appt.starts_at,
        tz_name=biz.timezone,
        price_inr=int(appt.price_inr) if appt.price_inr is not None else None,
        event=event,
        ends_at=appt.ends_at,
        status=appt.status,
        old_starts_at=old_starts_at,
        route=route,
    )
    return appt, payload


async def enqueue_n8n_booking_event(
    db: AsyncSession,
    appointment_id: int,
    *,
    event: str = "booking_created",
    old_starts_at: datetime | None = None,
    settings: Any = None,
    kick: bool = True,
    google_force: bool = True,
) -> list[int]:
    """Booking event queue karo: Google sync + n8n owner alert.

    M7 Step 7: Sheet/Calendar sync ab seedha Google se hota hai
    (google_connect), n8n sync workflow band — n8n par sirf
    owner alert bacha hai. Cancel/reschedule par Google mapping
    wahi row/event update karti hai. Kabhi raise nahi karta —
    booking/cancel ispar nahi rukega, retry peeche hoga,
    dedupe/mapping duplicate rokta hai.
    """
    made: list[int] = []
    try:
        cfg = settings or get_settings()
        google_queued = await queue_google_sync(
            db, appointment_id, event=event, force=google_force)
        routes = ["owner_alert"] if event == "booking_created" else []
        for route in routes:
            ok, _reason = validate_webhook_url(
                webhook_url_for_route(cfg, route))
            if not ok:
                continue
            found = await _booking_payload(
                db, appointment_id, event=event, route=route,
                old_starts_at=old_starts_at)
            if found is None:
                return made
            appt, payload = found
            dedupe = (
                n8n_dedupe_key(int(appt.id)) if route == "owner_alert"
                else n8n_sync_dedupe_key(event, int(appt.id),
                                         appt.starts_at)
            )
            row_id = await enqueue(
                db,
                business_id=int(appt.business_id),
                kind="n8n_webhook",
                dedupe_key=dedupe,
                appointment_id=int(appt.id),
                customer_id=int(appt.customer_id),
                payload=payload,
            )
            if row_id is not None:
                made.append(row_id)
        await db.commit()
        if kick and (made or google_queued):
            kick_delivery()
        return made
    except Exception as exc:
        try:
            await db.rollback()
        except Exception:
            pass
        print(f"n8n enqueue fail appt={appointment_id} event={event} "
              f"{type(exc).__name__}", flush=True)
        return made


async def enqueue_n8n_for_appointment(
    db: AsyncSession,
    appointment_id: int,
    *,
    settings: Any = None,
    kick: bool = True,
) -> int | None:
    """Part 1 wala naam — nayi booking ka owner alert (+ sync).
    Booking hook yahi bulata hai, naam badla nahi gaya."""
    made = await enqueue_n8n_booking_event(
        db, appointment_id, event="booking_created",
        settings=settings, kick=kick)
    return made[0] if made else None


async def enqueue_lead_alerts(
    db: AsyncSession,
    lead_id: int,
    *,
    settings: Any = None,
    kick: bool = True,
    now: datetime | None = None,
) -> list[int]:
    """IN-02 naya lead alert queue karo — owner ko WhatsApp par
    (faisla 25 Dec 2026), aur n8n lead webhook chalu ho to wahan
    bhi (optional, env band = sirf WhatsApp). Lead nodes.py me
    banta hai; hook ke bajaye sweep backstop scan se uthata hai
    (reminder wala scan usool). Kabhi raise nahi karta."""
    made: list[int] = []
    try:
        cfg = settings or get_settings()
        row = (
            await db.execute(
                select(Lead, Customer, Business)
                .join(Customer, Customer.id == Lead.customer_id)
                .join(Business, Business.id == Customer.business_id)
                .where(Lead.id == int(lead_id))
            )
        ).first()
        if row is None:
            return made
        lead, cust, biz = row
        if str(cust.wa_id or "").startswith("test_admin_"):
            return made  # F-5: test chat par asal alert nahi
        owner_number = owner_number_from(
            biz.owner_wa_id,
            getattr(cfg, "owner_whatsapp_number", ""))
        wa_id = await enqueue_owner_whatsapp(
            db,
            business_id=int(biz.id),
            body=lead_alert_text(
                business_name=biz.name,
                customer_name=cust.name,
                customer_wa_id=cust.wa_id,
                interest=lead.interest,
                score=lead.score,
                lead_id=int(lead.id),
            ),
            dedupe_key=owner_lead_dedupe_key(int(lead.id)),
            payload={"event": "lead_created", "lead_id": int(lead.id)},
            owner_number=owner_number,
            bell_title="Naya lead aaya hai, WhatsApp alert ruka hai",
            available_at=now,
        )
        if wa_id is not None:
            made.append(wa_id)
        ok, _reason = validate_webhook_url(
            webhook_url_for_route(cfg, "lead"))
        if ok:
            payload = n8n_lead_payload(
                lead_id=int(lead.id),
                business_id=int(biz.id),
                business_name=biz.name,
                customer_name=cust.name,
                customer_wa_id=cust.wa_id,
                interest=lead.interest,
                score=lead.score,
                stage=lead.stage,
            )
            row_id = await enqueue(
                db,
                business_id=int(biz.id),
                kind="n8n_webhook",
                dedupe_key=n8n_lead_dedupe_key(int(lead.id)),
                customer_id=int(cust.id),
                payload=payload,
                available_at=now,
            )
            if row_id is not None:
                made.append(row_id)
        await db.commit()
        if kick and made:
            kick_delivery()
        return made
    except Exception as exc:
        try:
            await db.rollback()
        except Exception:
            pass
        print(f"lead alert enqueue fail lead={lead_id} "
              f"{type(exc).__name__}", flush=True)
        return made


# Purana naam — bahar ka koi caller toote nahi.
enqueue_n8n_lead = enqueue_lead_alerts


async def sweep_lead_backstop(
    db: AsyncSession, *, now: datetime, settings: Any
) -> int:
    """Taaza leads (24h) ka alert queue karo — WhatsApp hamesha,
    n8n webhook chalu ho to wahan bhi. Dedupe duplicate rokta
    hai; pehle deploy par purane leads ka bomb nahi."""
    ids = (
        await db.execute(
            select(Lead.id)
            .where(Lead.created_at >= now - N8N_BACKSTOP_WINDOW)
            .order_by(Lead.id.asc())
            .limit(100)
        )
    ).scalars().all()
    made = 0
    for lead_id in ids:
        made += len(await enqueue_lead_alerts(
            db, int(lead_id), settings=settings, kick=False, now=now))
    return made


async def sweep_morning_reports(
    db: AsyncSession, *, now: datetime, settings: Any
) -> int:
    """Subah 9 baje (business timezone) owner report WhatsApp
    queue karo — har business, ek din ek report (dedupe).
    Report text app banata hai (build_report, endpoint wala hi
    sach); n8n Schedule + callback wala raasta nahi liya —
    wajah spec-step6-part2.md me hai. Ek business fail ho to
    baaki na rukein."""
    from app.api.report_api import build_report

    hour = getattr(settings, "owner_report_hour", 9)
    businesses = (await db.execute(select(Business))).scalars().all()
    made = 0
    for biz in businesses:
        day = report_due_day(now, biz.timezone or "Asia/Kolkata", hour)
        if day is None:
            continue
        try:
            report = await build_report(db, biz, day)
            owner_number = owner_number_from(
                biz.owner_wa_id,
                getattr(settings, "owner_whatsapp_number", ""))
            row_id = await enqueue_owner_whatsapp(
                db,
                business_id=int(biz.id),
                body=str(report["report_text"]),
                dedupe_key=owner_report_dedupe_key(int(biz.id), day),
                payload={"event": "morning_report",
                         "date": day.isoformat()},
                owner_number=owner_number,
                bell_title="Subah report taiyaar hai, WhatsApp ruka hai",
                available_at=now,
            )
            await db.commit()
            if row_id is not None:
                made += 1
        except Exception as exc:
            try:
                await db.rollback()
            except Exception:
                pass
            print(f"morning report fail biz={biz.id} "
                  f"{type(exc).__name__}", flush=True)
    return made


async def sweep_reminders(
    db: AsyncSession, *, now: datetime, settings: Any
) -> int:
    """Due bookings ke reminder queue karo (scan-based).

    Scan-based isliye: booking chahe engine se bani ho, dashboard
    se ya MCP se — reminder sabko milega, kisi ek raaste par hook
    bhoolne ka khatra nahi. Cancel/reschedule process samay par
    dobara jaancha jata hai.
    """
    rows = (
        await db.execute(
            select(Appointment, Customer, Business)
            .join(Customer, Customer.id == Appointment.customer_id)
            .join(Business, Business.id == Appointment.business_id)
            .where(
                Appointment.status == "confirmed",
                Appointment.starts_at > now + MIN_GAP,
                Appointment.starts_at <= now + timedelta(hours=MAX_LEAD_HOURS),
            )
            .order_by(Appointment.starts_at.asc())
            .limit(500)
        )
    ).all()
    made = 0
    for appt, cust, biz in rows:
        if str(cust.wa_id or "").startswith("test_admin_"):
            continue
        lead = lead_hours_from_settings(
            biz.settings, getattr(settings, "reminder_lead_hours", 3)
        )
        action = decide_reminder(
            now=now,
            starts_at=appt.starts_at,
            lead_hours=lead,
            status=appt.status,
            opted_out=bool(cust.opted_out),
            reminder_enabled=reminder_enabled_from_settings(biz.settings),
            window_open=True,  # asal window process samay par
            template_configured=True,
        )
        if action != "send_text":
            continue
        row_id = await enqueue(
            db,
            business_id=int(biz.id),
            kind="booking_reminder",
            dedupe_key=reminder_dedupe_key(int(appt.id), appt.starts_at),
            appointment_id=int(appt.id),
            customer_id=int(cust.id),
            payload={"lead_hours": lead},
            available_at=now,
        )
        if row_id is not None:
            made += 1
        else:
            # Purani row opt-out par skip ho chuki ho to use dobara
            # queue karo — reminder marketing nahi hai, STOP se
            # sirf marketing band hota hai.
            old = (
                await db.execute(
                    select(DeliveryQueue).where(
                        DeliveryQueue.dedupe_key
                        == reminder_dedupe_key(int(appt.id), appt.starts_at),
                        DeliveryQueue.status == "skipped",
                        DeliveryQueue.last_error == "skip_opt_out",
                    )
                )
            ).scalars().first()
            if old is not None:
                old.status = "pending"
                old.last_error = None
                old.available_at = now
                made += 1
    await db.commit()
    return made


async def sweep_n8n_backstop(
    db: AsyncSession, *, now: datetime, settings: Any
) -> int:
    """Booking hook chook gaya ho (doosra raasta/crash) to taaza
    bookings ka alert yahan se queue ho jata hai. Dedupe duplicate
    rokta hai."""
    # M7 Step 7: n8n band ho tab bhi scan chalega — Google sync
    # queue yahin se bhar jati hai (mapping duplicate rokta hai).
    made = 0
    ids = (
        await db.execute(
            select(Appointment.id)
            .where(
                Appointment.status == "confirmed",
                Appointment.created_at >= now - N8N_BACKSTOP_WINDOW,
            )
            .order_by(Appointment.id.asc())
            .limit(100)
        )
    ).scalars().all()
    for appt_id in ids:
        made += len(await enqueue_n8n_booking_event(
            db, int(appt_id), event="booking_created",
            settings=settings, kick=False, google_force=False))
    # Dashboard/engine cancel hook chook gaya ho to taaza cancel
    # ka sync event yahan se jayega (dedupe duplicate rokta hai).
    cancelled_ids = (
        await db.execute(
            select(Appointment.id)
            .where(
                Appointment.status == "cancelled",
                Appointment.updated_at >= now - N8N_BACKSTOP_WINDOW,
            )
            .order_by(Appointment.id.asc())
            .limit(100)
        )
    ).scalars().all()
    for appt_id in cancelled_ids:
        made += len(await enqueue_n8n_booking_event(
            db, int(appt_id), event="booking_cancelled",
            settings=settings, kick=False, google_force=False))
    return made


async def _latest_conversation(
    db: AsyncSession, customer_id: int
) -> Conversation | None:
    return (
        await db.execute(
            select(Conversation)
            .where(
                Conversation.customer_id == int(customer_id),
                Conversation.is_test.is_not(True),
            )
            .order_by(Conversation.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def _finish(
    db: AsyncSession,
    row: DeliveryQueue,
    *,
    status: str,
    now: datetime,
    error: str | None = None,
    wa_message_id: str | None = None,
    available_at: datetime | None = None,
) -> None:
    row.status = status
    row.last_error = error
    row.updated_at = now
    if wa_message_id:
        row.wa_message_id = wa_message_id
    if status == "sent":
        row.sent_at = now
    if available_at is not None:
        row.available_at = available_at
    await db.commit()


async def _retry_or_fail(
    db: AsyncSession, row: DeliveryQueue, *, now: datetime, error: str
) -> str:
    row.attempts = int(row.attempts or 0) + 1
    if row.attempts >= MAX_ATTEMPTS:
        await _finish(db, row, status="failed", now=now, error=error)
        try:
            async with db.begin_nested():
                await notify_owners(
                    db,
                    business_id=int(row.business_id),
                    type="delivery",
                    title="Ek message bhejna baar-baar fail ho gaya",
                    body=f"{row.kind} queue me fail hai — dashboard par dekho",
                    link="/dashboard/bookings",
                )
            await db.commit()
        except Exception:
            await db.rollback()
        return "failed"
    await _finish(
        db, row, status="pending", now=now, error=error,
        available_at=now + timedelta(seconds=backoff_seconds(row.attempts)),
    )
    return "retry"


async def _record_outbound(
    db: AsyncSession,
    *,
    conversation_id: int | None,
    body: str,
    msg_type: str,
    wa_message_id: str | None,
) -> None:
    if conversation_id is None:
        return
    db.add(
        Message(
            conversation_id=int(conversation_id),
            wa_message_id=wa_message_id,
            direction="out",
            type=msg_type,
            body=body,
            status="sent",
        )
    )


async def _process_reminder(
    db: AsyncSession, row: DeliveryQueue, *, now: datetime,
    settings: Any, sender_for: SenderFor,
) -> str:
    found = (
        await db.execute(
            select(Appointment, Customer, Service, Staff, Business)
            .join(Customer, Customer.id == Appointment.customer_id)
            .join(Service, Service.id == Appointment.service_id)
            .join(Staff, Staff.id == Appointment.staff_id)
            .join(Business, Business.id == Appointment.business_id)
            .where(Appointment.id == int(row.appointment_id or 0))
        )
    ).first()
    if found is None:
        await _finish(db, row, status="skipped", now=now, error="booking_nahi_mili")
        return "skipped"
    appt, cust, svc, staff, biz = found
    # Reschedule ho gaya ho to purani row stale hai — nayi row
    # sweep naye samay ke liye banayega.
    if row.dedupe_key != reminder_dedupe_key(int(appt.id), appt.starts_at):
        await _finish(db, row, status="skipped", now=now, error="stale_rescheduled")
        return "skipped"
    conv = await _latest_conversation(db, int(cust.id))
    lead = lead_hours_from_settings(
        biz.settings, getattr(settings, "reminder_lead_hours", 3)
    )
    template_name = getattr(settings, "wa_reminder_template_name", "")
    action = decide_reminder(
        now=now,
        starts_at=appt.starts_at,
        lead_hours=lead,
        status=appt.status,
        opted_out=bool(cust.opted_out),
        reminder_enabled=reminder_enabled_from_settings(biz.settings),
        window_open=is_window_open(conv.last_inbound_at if conv else None, now),
        template_configured=_template_configured(settings, template_name),
    )
    if action == "wait":
        await _finish(
            db, row, status="pending", now=now,
            available_at=appt.starts_at - timedelta(hours=lead),
        )
        return "wait"
    if action.startswith("skip_"):
        await _finish(db, row, status="skipped", now=now, error=action)
        return "skipped"
    if action == "awaiting_template":
        await _finish(
            db, row, status="awaiting_template", now=now,
            error="template_not_configured",
            available_at=now + AWAITING_RECHECK,
        )
        return "awaiting_template"

    sender = sender_for(biz)
    body = reminder_text(
        business_name=biz.name,
        customer_name=cust.name,
        service_name=svc.name,
        staff_name=staff.name,
        starts_at=appt.starts_at,
        tz_name=biz.timezone,
    )
    try:
        if action == "send_template":
            send_template = getattr(sender, "send_template", None)
            if send_template is None:
                await _finish(
                    db, row, status="awaiting_template", now=now,
                    error="sender_template_nahi",
                    available_at=now + AWAITING_RECHECK,
                )
                return "awaiting_template"
            result = await send_template(
                cust.wa_id,
                template_name.strip(),
                getattr(settings, "wa_reminder_template_lang", "hi"),
                reminder_template_params(
                    customer_name=cust.name,
                    service_name=svc.name,
                    starts_at=appt.starts_at,
                    tz_name=biz.timezone,
                    business_name=biz.name,
                ),
            )
            msg_type = "template"
        else:
            result = await sender.send_text(cust.wa_id, body)
            msg_type = "text"
    except Exception as exc:
        await db.rollback()
        fresh = await db.get(DeliveryQueue, int(row.id))
        return await _retry_or_fail(
            db, fresh, now=now, error=f"send_fail:{type(exc).__name__}"
        )
    if isinstance(result, dict) and result.get("dry_run"):
        # Credentials nahi hain — 'bhej diya' jhooth hoga.
        await _finish(db, row, status="failed", now=now,
                      error="dry_run_no_credentials")
        return "failed"
    if isinstance(result, dict) and result.get("ok") is False:
        return await _retry_or_fail(
            db, row, now=now, error=f"send_fail:{result.get('error')}"
        )
    wa_id = extract_wa_message_id(result)
    await _record_outbound(
        db,
        conversation_id=int(conv.id) if conv else None,
        body=body,
        msg_type=msg_type,
        wa_message_id=wa_id,
    )
    db.add(
        SecurityEvent(
            business_id=int(biz.id),
            customer_id=int(cust.id),
            event_type="reminder_sent",
            severity="low",
            details={"appointment_id": int(appt.id), "channel": msg_type},
        )
    )
    row.body = body
    await _finish(db, row, status="sent", now=now, wa_message_id=wa_id)
    return "sent"


async def _process_template_message(
    db: AsyncSession, row: DeliveryQueue, *, now: datetime,
    settings: Any, sender_for: SenderFor,
) -> str:
    expires_raw = (row.payload or {}).get("expires_at")
    try:
        expires = datetime.fromisoformat(str(expires_raw)) if expires_raw else None
    except ValueError:
        expires = None
    if expires is not None and now > expires:
        await _finish(db, row, status="skipped", now=now, error="expired")
        return "skipped"
    found = (
        await db.execute(
            select(Customer, Business)
            .join(Business, Business.id == Customer.business_id)
            .where(Customer.id == int(row.customer_id or 0))
        )
    ).first()
    if found is None:
        await _finish(db, row, status="skipped", now=now, error="customer_nahi_mila")
        return "skipped"
    cust, biz = found
    if cust.opted_out:
        await _finish(db, row, status="skipped", now=now, error="skip_opt_out")
        return "skipped"
    conv = None
    if row.conversation_id:
        conv = await db.get(Conversation, int(row.conversation_id))
    if conv is None:
        conv = await _latest_conversation(db, int(cust.id))
    body = row.body or ""
    template_name = getattr(settings, "wa_generic_template_name", "")
    sender = sender_for(biz)
    try:
        if is_window_open(conv.last_inbound_at if conv else None, now):
            result = await sender.send_text(cust.wa_id, body)
            msg_type = "text"
        elif _template_configured(settings, template_name) and getattr(
            sender, "send_template", None
        ) is not None:
            result = await sender.send_template(
                cust.wa_id,
                template_name.strip(),
                getattr(settings, "wa_reminder_template_lang", "hi"),
                [sanitize_template_param(body)],
            )
            msg_type = "template"
        else:
            await _finish(
                db, row, status="awaiting_template", now=now,
                error="template_not_configured",
                available_at=now + AWAITING_RECHECK,
            )
            return "awaiting_template"
    except Exception as exc:
        await db.rollback()
        fresh = await db.get(DeliveryQueue, int(row.id))
        return await _retry_or_fail(
            db, fresh, now=now, error=f"send_fail:{type(exc).__name__}"
        )
    if isinstance(result, dict) and result.get("dry_run"):
        await _finish(db, row, status="failed", now=now,
                      error="dry_run_no_credentials")
        return "failed"
    if isinstance(result, dict) and result.get("ok") is False:
        return await _retry_or_fail(
            db, row, now=now, error=f"send_fail:{result.get('error')}"
        )
    wa_id = extract_wa_message_id(result)
    await _record_outbound(
        db,
        conversation_id=int(conv.id) if conv else None,
        body=body,
        msg_type=msg_type,
        wa_message_id=wa_id,
    )
    await _finish(db, row, status="sent", now=now, wa_message_id=wa_id)
    return "sent"


async def _owner_conversation(
    db: AsyncSession, business_id: int, owner_number: str
) -> Conversation | None:
    """Owner ke number wali conversation — 24h window yahin se
    pata chalta hai (owner ne business number par kab message
    kiya tha). Na mile to window band maana jata hai."""
    if not owner_number:
        return None
    cust = (
        await db.execute(
            select(Customer).where(
                Customer.business_id == int(business_id),
                Customer.wa_id == owner_number,
            )
        )
    ).scalar_one_or_none()
    if cust is None:
        return None
    return await _latest_conversation(db, int(cust.id))


async def _process_owner_whatsapp(
    db: AsyncSession, row: DeliveryQueue, *, now: datetime,
    settings: Any, sender_for: SenderFor,
) -> str:
    """Owner ko WhatsApp (subah report / lead alert) — reminder
    wala usool: window khula to free-form bold text, band ho to
    approved template configured hone par template, warna
    awaiting_template intezaar + bell enqueue samay par baj
    chuki hai. Owner number na ho to pending intezaar, message
    girta nahi."""
    biz = await db.get(Business, int(row.business_id))
    if biz is None:
        await _finish(db, row, status="skipped", now=now,
                      error="business_nahi_mila")
        return "skipped"
    owner_number = owner_number_from(
        biz.owner_wa_id, getattr(settings, "owner_whatsapp_number", ""))
    conv = await _owner_conversation(db, int(biz.id), owner_number)
    template_name = getattr(settings, "wa_owner_template_name", "")
    action = decide_owner_whatsapp(
        owner_number=owner_number,
        window_open=is_window_open(
            conv.last_inbound_at if conv else None, now),
        template_configured=_template_configured(settings, template_name),
    )
    if action == "wait_owner_number":
        await _finish(
            db, row, status="pending", now=now,
            error="owner_number_nahi",
            available_at=now + timedelta(hours=1),
        )
        return "wait"
    if action == "awaiting_template":
        await _finish(
            db, row, status="awaiting_template", now=now,
            error="template_not_configured",
            available_at=now + AWAITING_RECHECK,
        )
        return "awaiting_template"
    body = row.body or ""
    sender = sender_for(biz)
    try:
        if action == "send_template":
            send_template = getattr(sender, "send_template", None)
            if send_template is None:
                await _finish(
                    db, row, status="awaiting_template", now=now,
                    error="sender_template_nahi",
                    available_at=now + AWAITING_RECHECK,
                )
                return "awaiting_template"
            result = await send_template(
                owner_number,
                template_name.strip(),
                getattr(settings, "wa_owner_template_lang", "hi"),
                [sanitize_template_param(body)],
            )
            msg_type = "template"
        else:
            result = await sender.send_text(owner_number, body)
            msg_type = "text"
    except Exception as exc:
        await db.rollback()
        fresh = await db.get(DeliveryQueue, int(row.id))
        return await _retry_or_fail(
            db, fresh, now=now, error=f"send_fail:{type(exc).__name__}"
        )
    if isinstance(result, dict) and result.get("dry_run"):
        await _finish(db, row, status="failed", now=now,
                      error="dry_run_no_credentials")
        return "failed"
    if isinstance(result, dict) and result.get("ok") is False:
        return await _retry_or_fail(
            db, row, now=now, error=f"send_fail:{result.get('error')}"
        )
    wa_id = extract_wa_message_id(result)
    await _record_outbound(
        db,
        conversation_id=int(conv.id) if conv else None,
        body=body,
        msg_type=msg_type,
        wa_message_id=wa_id,
    )
    db.add(
        SecurityEvent(
            business_id=int(biz.id),
            event_type="owner_alert",
            severity="low",
            details={
                "event": str((row.payload or {}).get("event") or ""),
                "channel": msg_type,
            },
        )
    )
    await _finish(db, row, status="sent", now=now, wa_message_id=wa_id)
    return "sent"


async def _process_n8n(
    db: AsyncSession, row: DeliveryQueue, *, now: datetime,
    settings: Any, http_post: HttpPost,
) -> str:
    # Part 2: route payload me bandha hai (owner_alert/sync/lead);
    # purani rows me route nahi — wo owner alert hi hain.
    route = str((row.payload or {}).get("route") or "owner_alert")
    url = webhook_url_for_route(settings, route)
    ok, reason = validate_webhook_url(url)
    if not ok:
        # Env se URL hat gaya — kuch der intezaar, phir skip.
        # Booking ka asal kaam bell/dashboard par pehle se hai.
        if row.created_at and now - row.created_at > timedelta(days=7):
            await _finish(db, row, status="skipped", now=now,
                          error=f"webhook_{reason}")
            return "skipped"
        await _finish(
            db, row, status="pending", now=now, error=f"webhook_{reason}",
            available_at=now + timedelta(hours=1),
        )
        return "wait"
    secret = getattr(settings, "n8n_webhook_secret", "") or ""
    try:
        status = await http_post(url.strip(), dict(row.payload or {}), secret)
    except Exception as exc:
        await db.rollback()
        fresh = await db.get(DeliveryQueue, int(row.id))
        return await _retry_or_fail(
            db, fresh, now=now, error=f"webhook_fail:{type(exc).__name__}"
        )
    if 200 <= int(status) < 300:
        db.add(
            SecurityEvent(
                business_id=int(row.business_id),
                customer_id=row.customer_id,
                event_type="n8n_alert",
                severity="low",
                details={"appointment_id": row.appointment_id, "http": int(status)},
            )
        )
        await _finish(db, row, status="sent", now=now)
        return "sent"
    return await _retry_or_fail(db, row, now=now, error=f"webhook_http_{status}")


async def process_queue(
    db: AsyncSession,
    *,
    now: datetime,
    settings: Any,
    sender_for: SenderFor,
    http_post: HttpPost,
    limit: int = 20,
) -> dict[str, int]:
    """Due rows claim karke chalao. Claim atomic hai (SKIP LOCKED)
    — do sweep ek saath chalein to bhi duplicate send nahi."""
    claimed = (
        await db.execute(
            select(DeliveryQueue)
            .where(
                DeliveryQueue.status.in_(["pending", "awaiting_template"]),
                DeliveryQueue.available_at <= now,
            )
            .order_by(
                # Customer wala kaam pehle: reminder/jawab samay
                # par na jaye to bekaar hai; owner report/alert
                # aur n8n ek chakkar ruk sakte hain. Warna subah
                # report + lead alert ki bheed reminder ko claim
                # limit (20) ke peeche dhakel deti hai.
                case(
                    (DeliveryQueue.kind.in_(
                        ["booking_reminder", "template_message"]), 0),
                    else_=1,
                ).asc(),
                DeliveryQueue.available_at.asc(),
                DeliveryQueue.id.asc(),
            )
            .limit(int(limit))
            .with_for_update(skip_locked=True)
        )
    ).scalars().all()
    ids = [int(r.id) for r in claimed]
    for r in claimed:
        r.status = "processing"
        r.updated_at = now
    await db.commit()

    counts: dict[str, int] = {}
    for row_id in ids:
        row = await db.get(DeliveryQueue, row_id)
        if row is None:
            continue
        try:
            if row.kind == "booking_reminder":
                outcome = await _process_reminder(
                    db, row, now=now, settings=settings, sender_for=sender_for
                )
            elif row.kind == "template_message":
                outcome = await _process_template_message(
                    db, row, now=now, settings=settings, sender_for=sender_for
                )
            elif row.kind == "n8n_webhook":
                outcome = await _process_n8n(
                    db, row, now=now, settings=settings, http_post=http_post
                )
            elif row.kind == "owner_whatsapp":
                outcome = await _process_owner_whatsapp(
                    db, row, now=now, settings=settings,
                    sender_for=sender_for
                )
            else:
                await _finish(db, row, status="skipped", now=now,
                              error="anjaan_kind")
                outcome = "skipped"
        except Exception as exc:  # ek row gire to baaki na rukein
            await db.rollback()
            print(f"delivery row={row_id} fail {type(exc).__name__}", flush=True)
            fresh = await db.get(DeliveryQueue, row_id)
            if fresh is not None and fresh.status == "processing":
                outcome = await _retry_or_fail(
                    db, fresh, now=now, error=f"crash:{type(exc).__name__}"
                )
            else:
                outcome = "failed"
        counts[outcome] = counts.get(outcome, 0) + 1
    return counts


async def run_sweep_once(
    session_factory: Any = None,
    *,
    now: datetime | None = None,
    settings: Any = None,
    sender_for: SenderFor | None = None,
    http_post: HttpPost | None = None,
) -> dict[str, Any]:
    """Ek poora chakkar: stuck saaf, reminder queue, n8n backstop,
    phir queue process. Main loop aur manual script dono yahi
    bulate hain. Kabhi raise nahi karta."""
    moment = _now(now)
    cfg = settings or get_settings()
    if session_factory is None:
        from app.db.connection import AsyncSessionLocal

        session_factory = AsyncSessionLocal
    sender_fn = sender_for or default_sender_for(cfg)
    post_fn = http_post or default_http_post
    summary: dict[str, Any] = {"reminders_queued": 0, "n8n_queued": 0,
                               "leads_queued": 0, "reports_queued": 0,
                               "processed": {}}
    try:
        async with session_factory() as db:
            try:
                await db.execute(
                    update(DeliveryQueue)
                    .where(
                        DeliveryQueue.status == "processing",
                        DeliveryQueue.updated_at
                        < moment - STUCK_PROCESSING,
                    )
                    .values(status="pending", available_at=moment)
                )
                await db.commit()
                summary["reminders_queued"] = await sweep_reminders(
                    db, now=moment, settings=cfg
                )
                summary["n8n_queued"] = await sweep_n8n_backstop(
                    db, now=moment, settings=cfg
                )
                summary["leads_queued"] = await sweep_lead_backstop(
                    db, now=moment, settings=cfg
                )
                summary["reports_queued"] = (
                    await sweep_morning_reports(
                        db, now=moment, settings=cfg
                    ))
                # Done/Nahi-aaya (28 Dec approved): samay khatam
                # par one-tap notification + raat 9 bachi list.
                from app.services.done_noshow import (
                    sweep_day_end_lists,
                    sweep_done_checks,
                )

                summary["done_checks"] = await sweep_done_checks(
                    db, now=moment)
                summary["day_end_lists"] = (
                    await sweep_day_end_lists(db, now=moment))
                total: dict[str, int] = {}
                for _round in range(3):
                    counts = await process_queue(
                        db, now=moment, settings=cfg,
                        sender_for=sender_fn, http_post=post_fn,
                    )
                    for key, value in counts.items():
                        total[key] = total.get(key, 0) + value
                    if sum(counts.values()) < 20:
                        break
                summary["processed"] = total
            except Exception as exc:
                # Pehle hisse ki galti Google sync ko na roke:
                # session saaf karke neeche Google hissa chalega.
                print(f"delivery sweep fail {type(exc).__name__}: "
                      f"{exc}", flush=True)
                summary["error"] = type(exc).__name__
                try:
                    await db.rollback()
                except Exception:
                    pass
            try:
                summary["google_processed"] = (
                    await process_google_syncs(
                        db, now=moment, settings=cfg
                    ))
            except Exception as exc:
                print(f"google sync sweep fail "
                      f"{type(exc).__name__}: {exc}", flush=True)
                summary["google_error"] = type(exc).__name__
                try:
                    await db.rollback()
                except Exception:
                    pass
    except Exception as exc:
        print(f"delivery sweep fail {type(exc).__name__}: {exc}",
              flush=True)
        summary["error"] = type(exc).__name__
    return summary


# jobs.py kick wala hi pattern: strong reference, warna task GC ho
# sakta hai aur alert pending me atak jayega.
_kick_tasks: set[asyncio.Task] = set()


def kick_delivery() -> asyncio.Task | None:
    """Booking ke turant baad ek sweep chalao (n8n alert der na kare)."""
    try:
        task = asyncio.create_task(run_sweep_once())
    except RuntimeError:
        return None
    _kick_tasks.add(task)
    task.add_done_callback(_kick_tasks.discard)
    return task
