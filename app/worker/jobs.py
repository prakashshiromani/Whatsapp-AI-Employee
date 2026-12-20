"""Durable inbox worker: FOR UPDATE SKIP LOCKED + per-customer advisory lock (TRD §6, WA-05)."""
import asyncio
import hashlib
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.graph import run_agent_turn
from app.channels.whatsapp import MetaWhatsAppClient, WhatsAppSender, build_slot_row_id
from app.channels.window import is_window_open
from app.config import get_settings
from app.db.models import Business, Conversation, Customer, Handoff, Job, Message, SecurityEvent, UsageLog
from app.providers.llm import LLMProvider
from app.providers.tracing import flush_tracing, trace_voice_event
from app.providers.voice import (
    VoiceProvider,
    get_voice_client,
    make_voice_text,
    stt_cost_inr,
    tts_cost_inr,
)

DAILY_CUSTOMER_CAP = 50
STUCK_JOB_TIMEOUT = timedelta(minutes=5)

# WA-11: polite reply for unsupported message types. Grounding-safe
# (no numbers, no facts) — safe to send without the agent.
UNSUPPORTED_TYPE_REPLY = (
    "Main abhi text aur voice note samajh sakta hoon. "
    "Kripya apna message text me likh dijiye ya voice note bhej dijiye."
)
STT_LOW_CONFIDENCE_REPLY = (
    "Aapka voice note saaf sunai nahi diya, kripya dobara bolein ya text me likhein."
)
STT_TOO_LONG_REPLY = (
    "Voice note thoda lamba hai. Kripya chhota sa voice note bhejein ya text me likh dijiye."
)
STT_ASK_TEXT_REPLY = (
    "Abhi awaaz samajh nahi pa raha hoon. Kripya apna message text me likh dijiye."
)


async def sweep_stuck_jobs(db: AsyncSession) -> int:
    """Reset stale 'processing' jobs back to 'pending' on startup or webhook (no polling)."""
    cutoff = datetime.now(timezone.utc) - STUCK_JOB_TIMEOUT
    res = await db.execute(
        text(
            """
            UPDATE jobs
            SET status = 'pending', locked_at = NULL, updated_at = now()
            WHERE status = 'processing' AND locked_at < :cutoff
            """
        ),
        {"cutoff": cutoff},
    )
    await db.commit()
    return res.rowcount or 0


async def _check_customer_daily_cap(
    db: AsyncSession, *, customer_id: int, now: datetime
) -> bool:
    day_key = f"cust_daily:{customer_id}:{now.date().isoformat()}"
    count = (
        await db.execute(
            text(
                """
                INSERT INTO rate_limit_counters (key, window_start, count, updated_at)
                VALUES (:key, :now, 1, :now)
                ON CONFLICT (key) DO UPDATE SET
                    count = rate_limit_counters.count + 1,
                    updated_at = :now
                RETURNING count
                """
            ),
            {"key": day_key, "now": now},
        )
    ).scalar_one()
    return count <= DAILY_CUSTOMER_CAP


async def _send_voice_note(
    db: AsyncSession,
    *,
    sender: WhatsAppSender,
    business_id: int,
    conversation: Conversation,
    wa_id: str,
    reply_text: str,
    voice_client: VoiceProvider,
    job_id: int | None = None,
) -> bool:
    """Send the reply as a voice note too. Failure only logs — text already sent."""
    settings = get_settings()
    try:
        tts_res = await voice_client.synthesize(
            make_voice_text(reply_text, settings.voice_reply_max_chars)
        )
    except Exception as exc:
        print(f"job_id={job_id} tts fail error_class={type(exc).__name__} (text only)", flush=True)
        return False

    trace_voice_event(
        "tts",
        latency_ms=tts_res.latency_ms,
        provider=tts_res.provider,
        cache_hit=tts_res.cache_hit,
        chars=tts_res.chars,
        job_id=job_id,
    )
    db.add(
        UsageLog(
            business_id=business_id,
            conversation_id=conversation.id,
            provider=tts_res.provider,
            operation="tts",
            model=settings.sarvam_tts_model if tts_res.provider == "sarvam" else settings.edge_tts_voice,
            est_cost_inr=Decimal(str(tts_cost_inr(tts_res.chars, cache_hit=tts_res.cache_hit, provider=tts_res.provider))),
            latency_ms=tts_res.latency_ms,
        )
    )

    t0 = time.monotonic()
    try:
        if tts_res.is_voice_note:
            send_voice = getattr(sender, "send_voice", None)
            if send_voice is not None:
                await send_voice(wa_id, tts_res.audio_bytes)
            else:
                await sender.send_audio(wa_id, tts_res.audio_bytes)
        else:
            await sender.send_audio(wa_id, tts_res.audio_bytes)
    except Exception as exc:
        print(f"job_id={job_id} wa_send_voice fail error_class={type(exc).__name__} (text already sent)", flush=True)
        return False

    send_ms = int((time.monotonic() - t0) * 1000)
    trace_voice_event("wa_send_voice", latency_ms=send_ms, voice_note=tts_res.is_voice_note, job_id=job_id)
    print(
        f"job_id={job_id} tts provider={tts_res.provider} cache={'hit' if tts_res.cache_hit else 'miss'} "
        f"ms={tts_res.latency_ms} -> wa_send_voice ok ({send_ms}ms)",
        flush=True,
    )
    db.add(
        Message(
            conversation_id=conversation.id,
            direction="out",
            type="audio",
            body=reply_text,
            status="sent",
        )
    )
    return True


def _slot_list_payload(
    pending_offer: dict[str, Any] | None,
) -> tuple[str, list[dict[str, Any]]] | None:
    """M6 Step 1: build the interactive-list body+sections for an offer.

    Returns None when the offer should keep the existing presentation
    (fewer than 2 slots -> Haan/Nahi buttons). Every number shown comes
    from pending_offer, which the offer builders filled from check_slots
    + the Service row — never from the LLM — so the list stays
    grounding/price-safe by construction.
    """
    if not pending_offer:
        return None
    slots = list(pending_offer.get("slots") or [])
    staff_id = pending_offer.get("staff_id")
    if len(slots) < 2 or staff_id is None:
        return None
    human_date = str(pending_offer.get("human_date") or "")
    service_name = str(pending_offer.get("service_name") or "")
    price = str(pending_offer.get("price_inr") or "")
    rows: list[dict[str, Any]] = []
    for iso in slots[:10]:
        try:
            dt = datetime.fromisoformat(iso)
        except ValueError:
            continue
        rows.append(
            {
                "id": build_slot_row_id(dt, int(staff_id)),
                "title": dt.strftime("%I:%M %p").lstrip("0"),
                "description": f"{human_date} · {service_name} · ₹{price}",
            }
        )
    if len(rows) < 2:
        return None
    # Bold lives in the body only: Meta renders list row/section titles
    # as plain text (asterisks would show literally there).
    body = (
        f"*{human_date}* ke available slots — *{service_name}* (*₹{price}*). "
        "Apna slot choose karein:"
    )
    sections = [{"title": human_date[:24], "rows": rows}]
    return body, sections


async def _send_whatsapp_reply(
    db: AsyncSession,
    *,
    sender: WhatsAppSender,
    business_id: int,
    customer: Customer,
    conversation: Conversation,
    reply_text: str,
    pending_action: dict[str, Any] | None,
    now: datetime,
    voice_client: VoiceProvider | None = None,
    reply_with_voice: bool = False,
    job_id: int | None = None,
    pending_offer: dict[str, Any] | None = None,
    pending_order: dict[str, Any] | None = None,
    reply_kind: str | None = None,
) -> None:
    if not is_window_open(conversation.last_inbound_at, now):
        db.add(
            SecurityEvent(
                business_id=business_id,
                customer_id=customer.id,
                event_type="window_violation",
                severity="medium",
                payload_hash=hashlib.sha256(reply_text.encode("utf-8")).hexdigest()[:16],
                details={"conversation_id": conversation.id},
            )
        )
        await db.commit()
        return

    # Text (or confirm buttons) ALWAYS goes out — booking details such as
    # date/time/price must exist in text (PRD §6.3). Voice is an extra
    # copy when the customer sent a voice note (V-06).
    #
    # M6 Step 1: an offer with 2+ slots goes out as a tappable list
    # instead of a long text block. The grounded reply_text is still what
    # gets logged (and voiced); if the list send fails we fall back to
    # the buttons/text path below, so the customer always gets the offer.
    # Greeting-button fix (2026-12-20): interactive payload SIRF is
    # turn ke reply_kind se bandha hai, pending_* state ki maujoodgi
    # se nahi. Pehle pending_order rehne par har jawab (greeting
    # sawal tak) par Order buttons lag jate the, aur pending_offer
    # rehne par confirm-ask ki jagah slot list dobara chali jati thi.
    # reply_kind values: "order" (order summary/later), "slot_list"
    # (taaza slot offer), "confirm" (Haan/Nahi pakka sawal), None
    # (plain text — greeting, support, booking-done, sab).
    sent_interactive = False
    if reply_kind == "slot_list":
        list_payload = _slot_list_payload(pending_offer)
        send_list = getattr(sender, "send_list_message", None)
        if list_payload is not None and send_list is not None:
            list_body, list_sections = list_payload
            try:
                list_res = await send_list(customer.wa_id, list_body, "Slots dekhein", list_sections)
            except Exception as exc:
                list_res = {"ok": False, "error": type(exc).__name__}
            if isinstance(list_res, dict) and list_res.get("ok"):
                sent_interactive = True
                print(f"job_id={job_id} send list ok rows={len(list_sections[0]['rows'])}", flush=True)
            else:
                print(f"job_id={job_id} send list fail -> fallback buttons/text", flush=True)

    if not sent_interactive:
        if reply_kind == "order" and pending_order is not None:
            # Order summary ke buttons (preview ka Order + Lead flow).
            # Button fail ho to text fallback — reply_text me "Order
            # confirm" bolne ki line pehle se hai, aur pending_order
            # state me rehta hai.
            try:
                await sender.send_interactive_buttons(
                    customer.wa_id,
                    reply_text,
                    [("order_confirm", "Order confirm"), ("order_later", "Baad me bataunga")],
                )
                sent_interactive = True
            except Exception as exc:
                print(f"job_id={job_id} send order buttons fail -> text fallback {type(exc).__name__}", flush=True)
                await sender.send_text(customer.wa_id, reply_text)
        elif reply_kind in ("confirm", "slot_list") and pending_action is not None:
            # "confirm": slot tap ke baad ka pakka sawal. "slot_list"
            # yahan tab aata hai jab list nahi gayi (ek hi slot ya
            # list send fail) — tab Haan/Nahi hi sahi raasta hai.
            try:
                await sender.send_interactive_buttons(
                    customer.wa_id,
                    reply_text,
                    [("confirm_yes", "Haan, Confirm"), ("confirm_no", "Nahi, Cancel")],
                )
                sent_interactive = True
            except Exception as exc:
                print(f"send fail interactive {type(exc).__name__}", flush=True)
                raise
        else:
            try:
                await sender.send_text(customer.wa_id, reply_text)
            except Exception as exc:
                print(f"send fail text {type(exc).__name__}", flush=True)
                raise

    db.add(
        Message(
            conversation_id=conversation.id,
            direction="out",
            type="interactive" if sent_interactive else "text",
            body=reply_text,
            status="sent",
        )
    )

    if reply_with_voice and voice_client is not None:
        await _send_voice_note(
            db,
            sender=sender,
            business_id=business_id,
            conversation=conversation,
            wa_id=customer.wa_id,
            reply_text=reply_text,
            voice_client=voice_client,
            job_id=job_id,
        )

    await db.commit()


async def process_job(
    db: AsyncSession,
    *,
    job_id: int,
    llm: LLMProvider | None = None,
    sender: WhatsAppSender | None = None,
    voice: VoiceProvider | None = None,
    use_postgres_checkpointer: bool = True,
) -> bool:
    """Claim a single job atomically and process it under a per-customer advisory lock."""
    # Atomic claim with FOR UPDATE SKIP LOCKED
    claimed = (
        await db.execute(
            text(
                """
                UPDATE jobs
                SET status = 'processing', locked_at = now(), attempts = attempts + 1, updated_at = now()
                WHERE id = (
                    SELECT id FROM jobs
                    WHERE id = :job_id AND status = 'pending'
                    FOR UPDATE SKIP LOCKED
                )
                RETURNING id, message_id
                """
            ),
            {"job_id": job_id},
        )
    ).first()
    if claimed is None:
        return False

    msg = await db.get(Message, claimed[1])
    if msg is None:
        await db.execute(
            text("UPDATE jobs SET status = 'failed', last_error = 'message missing' WHERE id = :id"),
            {"id": job_id},
        )
        await db.commit()
        return False

    conv = await db.get(Conversation, msg.conversation_id)
    cust = await db.get(Customer, conv.customer_id) if conv else None
    biz = await db.get(Business, cust.business_id) if cust else None
    if not conv or not cust or not biz:
        return False

    # Per-customer ordering via transaction-level advisory lock (WA-05)
    print(f"job_id={job_id} lock wait", flush=True)
    await db.execute(text("SELECT pg_advisory_xact_lock(:cid)"), {"cid": cust.id})
    await db.execute(text("UPDATE jobs SET updated_at = now() WHERE id = :id"), {"id": job_id})
    print(f"job_id={job_id} lock acquired -> job start", flush=True)

    now = datetime.now(timezone.utc)
    settings = get_settings()
    wa_sender = sender or MetaWhatsAppClient(
        (settings.wa_phone_number_id if biz.wa_phone_number_id == "demo_salon_phone_id" and settings.wa_phone_number_id else biz.wa_phone_number_id)
        or settings.wa_phone_number_id,
        settings.wa_access_token,
    )

    try:
        if conv.status == "human":
            print(f"job_id={job_id} skipped (conversation paused in human handoff)", flush=True)
            await db.execute(
                text("UPDATE jobs SET status = 'done', updated_at = now() WHERE id = :id"),
                {"id": job_id},
            )
            await db.commit()
            return True

        # M6 Step 3: 24h expiry sweep — expire hue approvals ke customers
        # ko khabar jati hai (koi bhi job is business ka sweep chala deta
        # hai; decide/list raaste bhi sweep karte hain).
        try:
            from app.api.admin import notify_expired_approvals

            await notify_expired_approvals(db, business_id=biz.id, sender=wa_sender, now=now)
        except Exception as exc:
            print(f"job_id={job_id} approval expiry sweep fail {type(exc).__name__}", flush=True)
            await db.rollback()

        # M6 Step 3: AI master toggle (S-11). AI band ho to bot jawab
        # nahi deta; message pehle hi save hai (webhook), aur handoff
        # queue me owner ko dikhta hai — chupchaap gayab nahi hota.
        from app.services.approval import ai_enabled

        if not ai_enabled(biz):
            print(f"job_id={job_id} skipped (AI band hai — owner handoff)", flush=True)
            existing_handoff = (
                await db.execute(
                    select(Handoff).where(
                        Handoff.conversation_id == conv.id,
                        Handoff.status == "open",
                        Handoff.reason == "ai_disabled",
                    )
                )
            ).scalars().first()
            if existing_handoff is None:
                from app.services.handoff import request_handoff as _req_handoff

                await _req_handoff(
                    db,
                    conversation_id=conv.id,
                    reason="ai_disabled",
                    summary="AI band hai (Settings) — owner jawab de",
                )
            await db.execute(
                text("UPDATE jobs SET status = 'done', updated_at = now() WHERE id = :id"),
                {"id": job_id},
            )
            await db.commit()
            return True

        if not await _check_customer_daily_cap(db, customer_id=cust.id, now=now):
            db.add(
                SecurityEvent(
                    business_id=biz.id,
                    customer_id=cust.id,
                    event_type="rate_limit",
                    severity="medium",
                    details={"limit": DAILY_CUSTOMER_CAP},
                )
            )
            await _send_whatsapp_reply(
                db,
                sender=wa_sender,
                business_id=biz.id,
                customer=cust,
                conversation=conv,
                reply_text="Aaj ki daily message limit poori ho gayi hai. Kal phir baat karein ya call karein.",
                pending_action=None,
                now=now,
                job_id=job_id,
            )
            await db.execute(
                text("UPDATE jobs SET status = 'done', updated_at = now() WHERE id = :id"),
                {"id": job_id},
            )
            await db.commit()
            return True

        # WA-11: unsupported types get a polite reply. An image WITH a
        # caption is treated as a text turn using the caption.
        is_caption_text = msg.type == "image" and bool((msg.body or "").strip())
        if msg.type not in ("text", "interactive", "audio") and not is_caption_text:
            print(f"job_id={job_id} unsupported type={msg.type} -> WA-11 polite reply", flush=True)
            await _send_whatsapp_reply(
                db,
                sender=wa_sender,
                business_id=biz.id,
                customer=cust,
                conversation=conv,
                reply_text=UNSUPPORTED_TYPE_REPLY,
                pending_action=None,
                now=now,
                job_id=job_id,
            )
        else:
            is_voice = msg.type == "audio"
            voice_client = voice or get_voice_client()
            user_text = msg.body or ""

            if is_voice and not user_text:
                # Download immediately — media URLs expire in minutes.
                try:
                    audio_bytes = await wa_sender.download_media(msg.media_id or "")
                except Exception as exc:
                    print(f"job_id={job_id} media download fail error_class={type(exc).__name__}", flush=True)
                    audio_bytes = b""

                if not audio_bytes:
                    await _send_whatsapp_reply(
                        db,
                        sender=wa_sender,
                        business_id=biz.id,
                        customer=cust,
                        conversation=conv,
                        reply_text=STT_ASK_TEXT_REPLY,
                        pending_action=None,
                        now=now,
                        job_id=job_id,
                    )
                    await db.execute(
                        text("UPDATE jobs SET status = 'done', updated_at = now() WHERE id = :id"),
                        {"id": job_id},
                    )
                    await db.commit()
                    return True

                stt_res = await voice_client.transcribe(audio_bytes)
                print(
                    f"job_id={job_id} stt provider={stt_res.provider} status={stt_res.status} "
                    f"conf={stt_res.confidence:.2f} ms={stt_res.latency_ms}",
                    flush=True,
                )
                trace_voice_event(
                    "stt",
                    latency_ms=stt_res.latency_ms,
                    provider=stt_res.provider,
                    status=stt_res.status,
                    audio_seconds=stt_res.audio_seconds,
                    mode=settings.sarvam_stt_mode,
                    job_id=job_id,
                )
                db.add(
                    UsageLog(
                        business_id=biz.id,
                        conversation_id=conv.id,
                        provider=stt_res.provider,
                        operation="stt",
                        model=settings.sarvam_stt_model if stt_res.provider == "sarvam" else settings.whisper_model,
                        audio_seconds=Decimal(str(round(stt_res.audio_seconds, 2))),
                        est_cost_inr=Decimal(str(stt_cost_inr(stt_res.audio_seconds))) if stt_res.provider == "sarvam" else Decimal("0"),
                        latency_ms=stt_res.latency_ms,
                    )
                )

                if (
                    stt_res.status != "ok"
                    or not stt_res.text
                    or stt_res.confidence < settings.stt_confidence_min
                ):
                    reply = {
                        "too_long": STT_TOO_LONG_REPLY,
                        "ask_text": STT_ASK_TEXT_REPLY,
                    }.get(stt_res.status, STT_LOW_CONFIDENCE_REPLY)
                    await _send_whatsapp_reply(
                        db,
                        sender=wa_sender,
                        business_id=biz.id,
                        customer=cust,
                        conversation=conv,
                        reply_text=reply,
                        pending_action=None,
                        now=now,
                        job_id=job_id,
                    )
                    await db.execute(
                        text("UPDATE jobs SET status = 'done', updated_at = now() WHERE id = :id"),
                        {"id": job_id},
                    )
                    await db.commit()
                    return True

                user_text = stt_res.text
                # Keep the transcript on the inbound row (proof: DB me transcript).
                msg.body = stt_res.text
                await db.flush()

            # M6 Step 1: a tapped slot row carries its id on the message
            # row; hand it to the agent turn for server-side revalidation.
            slot_tap_id = (
                msg.reply_id
                if (
                    msg.type == "interactive"
                    and msg.reply_id
                    and msg.reply_id.startswith("slot_")
                )
                else None
            )
            try:
                result = await asyncio.wait_for(
                    run_agent_turn(
                        db,
                        business=biz,
                        customer_id=cust.id,
                        conversation_id=conv.id,
                        user_message=user_text,
                        llm=llm,
                        use_postgres_checkpointer=use_postgres_checkpointer,
                        now=now,
                        job_id=job_id,
                        slot_tap_id=slot_tap_id,
                    ),
                    timeout=25.0,
                )
            except asyncio.TimeoutError:
                print(f"job_id={job_id} llm timeout after 25s error_class=timeout", flush=True)
                raise
            print(f"job_id={job_id} llm reply ready", flush=True)
            await db.execute(text("UPDATE jobs SET updated_at = now() WHERE id = :id"), {"id": job_id})
            await _send_whatsapp_reply(
                db,
                sender=wa_sender,
                business_id=biz.id,
                customer=cust,
                conversation=conv,
                reply_text=result["reply"],
                pending_action=result.get("pending_action"),
                now=now,
                voice_client=voice_client,
                reply_with_voice=is_voice,
                job_id=job_id,
                pending_offer=result.get("pending_offer"),
                pending_order=result.get("pending_order"),
                reply_kind=result.get("reply_kind"),
            )
            print(f"job_id={job_id} reply send ok", flush=True)
            flush_tracing()

        await db.execute(
            text("UPDATE jobs SET status = 'done', updated_at = now() WHERE id = :id"),
            {"id": job_id},
        )
        await db.commit()
        return True
    except Exception as exc:
        await db.rollback()
        await db.execute(
            text(
                "UPDATE jobs SET status = 'failed', last_error = :err, updated_at = now() WHERE id = :id"
            ),
            {"id": job_id, "err": type(exc).__name__},
        )
        await db.commit()
        return False
