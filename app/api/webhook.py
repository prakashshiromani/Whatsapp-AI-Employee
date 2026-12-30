"""WhatsApp Cloud API webhook endpoints: GET /webhook & POST /webhook (TRD §6, api.md §5.1)."""
import asyncio
import hashlib
import hmac
import json
import logging
import time
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response
from fastapi.responses import PlainTextResponse
from pydantic import ValidationError
from sqlalchemy import or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import _client_ip
from app.channels.whatsapp import WebhookPayload, parse_webhook_events
from app.config import get_settings
from app.db.connection import AsyncSessionLocal, get_db
from app.db.models import Business, Conversation, Customer, SecurityEvent
from app.security.hmac_verify import verify_signature
from app.worker.jobs import process_job, signal_burst_arrival, sweep_stuck_jobs

router = APIRouter(tags=["webhook"])
logger = logging.getLogger("whatsapp_ai.webhook")

# ------------------------------------------------------------------
# Audit-fix (28 Dec, Medium): webhook body-size + HMAC-fail flood.
# - Body cap: Content-Length pehle, phir stream gin kar — badi body
#   poori memory me kabhi nahi aayegi, 413 milega.
# - HMAC fail: har nakli request par security_events insert hota
#   tha — flood se table bhar jati. Ab ek hi payload 5 min me ek
#   baar, kul 20 insert/min cap, aur ek IP se limit se zyada fail
#   par 429 (valid Meta traffic isse nahi rukta: cap sirf HMAC
#   fail par hai, sahi signature wala raasta alag hai).
# ------------------------------------------------------------------
_HMAC_FAIL_WINDOW_SECONDS = 60.0
_HMAC_FAIL_LOG_DEDUPE_SECONDS = 300.0
_HMAC_FAIL_LOG_MAX_PER_MINUTE = 20
_hmac_fail_by_ip: dict[str, list[float]] = {}
_hmac_fail_log_seen: dict[str, float] = {}
_hmac_fail_log_times: list[float] = []


def _body_too_large(content_length: str | None, limit: int) -> bool:
    try:
        return int(content_length or 0) > int(limit)
    except (TypeError, ValueError):
        return False


def _hmac_fail_rate_limited(client_ip: str, now: float, limit: int) -> bool:
    """Ek IP ke HMAC fail ginno; limit paar ho to True (429 do).
    Purani entry window se bahar gir jati hai — dict badhta nahi."""
    hits = [
        ts for ts in _hmac_fail_by_ip.get(client_ip, [])
        if now - ts < _HMAC_FAIL_WINDOW_SECONDS
    ]
    hits.append(now)
    if len(_hmac_fail_by_ip) > 10000:
        _hmac_fail_by_ip.clear()
    _hmac_fail_by_ip[client_ip] = hits
    return len(hits) > max(1, int(limit))


def _should_log_auth_failure(payload_hash: str, now: float) -> bool:
    """security_events me ye fail likhna hai ya nahi — dedupe +
    kul cap. Flood me bhi table seema me rahegi, asal pehla
    fail hamesha likha jayega."""
    global _hmac_fail_log_times
    last = _hmac_fail_log_seen.get(payload_hash)
    if last is not None and now - last < _HMAC_FAIL_LOG_DEDUPE_SECONDS:
        return False
    _hmac_fail_log_times = [
        ts for ts in _hmac_fail_log_times
        if now - ts < _HMAC_FAIL_WINDOW_SECONDS
    ]
    if len(_hmac_fail_log_times) >= _HMAC_FAIL_LOG_MAX_PER_MINUTE:
        return False
    if len(_hmac_fail_log_seen) > 10000:
        _hmac_fail_log_seen.clear()
    _hmac_fail_log_seen[payload_hash] = now
    _hmac_fail_log_times.append(now)
    return True


def get_webhook_llm():
    return None


def get_webhook_sender():
    return None


@router.get("/webhook")
async def verify_webhook(
    hub_mode: str = Query(..., alias="hub.mode"),
    hub_challenge: str = Query(..., alias="hub.challenge"),
    hub_verify_token: str = Query(..., alias="hub.verify_token"),
) -> PlainTextResponse:
    """Meta webhook verification — does not touch the database."""
    expected = get_settings().wa_verify_token
    if (
        hub_mode == "subscribe"
        and expected
        and hmac.compare_digest(hub_verify_token, expected)
    ):
        return PlainTextResponse(hub_challenge)
    raise HTTPException(status_code=403, detail="Invalid verify token")


async def _log_auth_failure_bg(payload_hash: str) -> None:
    if not _should_log_auth_failure(payload_hash, time.monotonic()):
        return
    try:
        async with AsyncSessionLocal() as session:
            session.add(
                SecurityEvent(
                    event_type="auth_failure",
                    severity="high",
                    payload_hash=payload_hash,
                    details={"endpoint": "/webhook"},
                )
            )
            await asyncio.wait_for(session.commit(), timeout=2.0)
    except Exception as exc:
        logger.warning("auth_failure bg log skipped: %s", type(exc).__name__)


async def _run_job_background(job_id: int, llm: Any, sender: Any) -> None:
    async with AsyncSessionLocal() as session:
        await sweep_stuck_jobs(session)
        await process_job(session, job_id=job_id, llm=llm, sender=sender)


@router.post("/webhook")
async def receive_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    llm=Depends(get_webhook_llm),
    sender=Depends(get_webhook_sender),
) -> Response:
    t0 = time.monotonic()
    settings = get_settings()
    _max_body = int(getattr(settings, "webhook_max_body_bytes", 262144) or 262144)
    if _body_too_large(request.headers.get("content-length"), _max_body):
        return Response(status_code=413)
    _chunks: list[bytes] = []
    _total = 0
    async for _chunk in request.stream():
        _total += len(_chunk)
        if _total > _max_body:
            return Response(status_code=413)
        _chunks.append(_chunk)
    raw_body = b"".join(_chunks)
    signature = request.headers.get("X-Hub-Signature-256")
    print(f"webhook received ({(time.monotonic() - t0)*1000:.1f}ms)", flush=True)

    if not verify_signature(raw_body, signature, settings.wa_app_secret):
        dt_ms = (time.monotonic() - t0) * 1000
        print(f"hmac fail ({dt_ms:.1f}ms)", flush=True)
        payload_hash = hashlib.sha256(raw_body).hexdigest()[:16]
        _fail_limit = int(
            getattr(settings, "webhook_hmac_fail_limit_per_minute", 60) or 60
        )
        if _hmac_fail_rate_limited(_client_ip(request), time.monotonic(), _fail_limit):
            return Response(status_code=429)
        background_tasks.add_task(_log_auth_failure_bg, payload_hash)
        print(f"response sent 401 ({(time.monotonic() - t0)*1000:.1f}ms)", flush=True)
        return Response(status_code=401)

    print(f"hmac ok ({(time.monotonic() - t0)*1000:.1f}ms)", flush=True)

    try:
        payload = WebhookPayload.model_validate(json.loads(raw_body))
    except (json.JSONDecodeError, ValidationError) as exc:
        raise HTTPException(status_code=422, detail="Invalid webhook payload") from exc

    inbound_msgs, status_updates = parse_webhook_events(payload)

    for st in status_updates:
        if st.status == "failed":
            print(f"wa delivery failed mid={st.wa_message_id}", flush=True)
        # Monotonic status: Meta callbacks can arrive out of order or
        # repeat, so the stored status only ever moves forward
        # (sent < delivered < read). "failed" is terminal — it lands
        # from sent/delivered but never overwrites read, and nothing
        # overwrites failed. RETURNING tells us whether this callback
        # actually transitioned the row, which keeps the failure
        # SecurityEvent below idempotent under Meta retries.
        updated = (
            await db.execute(
                text(
                    """
                    UPDATE messages SET status = :st
                    WHERE wa_message_id = :mid
                      AND (
                        (:st = 'failed' AND (status IS NULL OR status IN ('sent', 'delivered')))
                        OR (
                          :st <> 'failed'
                          AND status IS DISTINCT FROM 'failed'
                          AND CASE status
                                WHEN 'sent' THEN 1
                                WHEN 'delivered' THEN 2
                                WHEN 'read' THEN 3
                                ELSE 0
                              END
                              < CASE :st
                                  WHEN 'sent' THEN 1
                                  WHEN 'delivered' THEN 2
                                  WHEN 'read' THEN 3
                                  ELSE 0
                                END
                        )
                      )
                    RETURNING id, conversation_id
                    """
                ),
                {"st": st.status, "mid": st.wa_message_id},
            )
        ).first()
        if st.status == "failed" and updated is not None:
            # Owner-visible record of the delivery failure (the print
            # above only reaches server logs). "provider_fail" is an
            # existing ck_security_events_type value — no migration.
            # Committed with the rest of this webhook transaction below.
            business_id = (
                await db.execute(
                    text(
                        """
                        SELECT c.business_id
                        FROM conversations cv
                        JOIN customers c ON c.id = cv.customer_id
                        WHERE cv.id = :cid
                        """
                    ),
                    {"cid": updated.conversation_id},
                )
            ).scalar_one_or_none()
            db.add(
                SecurityEvent(
                    business_id=business_id,
                    event_type="provider_fail",
                    severity="medium",
                    payload_hash=hashlib.sha256(
                        st.wa_message_id.encode("utf-8")
                    ).hexdigest()[:16],
                    details={
                        "endpoint": "/webhook",
                        "kind": "wa_delivery_failed",
                        "wa_message_id": st.wa_message_id,
                    },
                )
            )

    created_job_ids: list[int] = []
    created_conv_ids: list[int] = []
    now = datetime.now(timezone.utc)

    for msg in inbound_msgs:
        biz = (
            await db.execute(
                select(Business).where(Business.wa_phone_number_id == msg.phone_number_id)
            )
        ).scalar_one_or_none()
        if biz is None:
            # Audit-2 ownership proof PEHLE: pending claim wale
            # number par sahi code aaya to approve. Ye check
            # platform-number fallback se pehle hai, warna
            # platform number ka claim kabhi approve hi nahi
            # hota (fallback pehla business utha leta tha).
            # Pending claim hai to message demo/fallback ko bhi
            # nahi jayega — galat guess sirf attempt ginega
            # (proof_matches settings me count badhata hai,
            # neeche wala commit use DB me bachayega).
            from app.services.wa_claim import approve_claim, proof_matches

            pending_biz = (
                await db.execute(
                    select(Business).where(
                        Business.wa_pending_phone_number_id
                        == msg.phone_number_id,
                        Business.wa_claim_status
                        == "pending_approval",
                    )
                )
            ).scalar_one_or_none()
            if pending_biz is not None:
                if proof_matches(pending_biz, msg.body):
                    approve_claim(pending_biz)
                    db.add(SecurityEvent(
                        business_id=pending_biz.id,
                        event_type="owner_alert",
                        severity="low",
                        details={"action": "wa_number_claim_approved",
                                 "endpoint": "/webhook"}))
                    await db.commit()
                    print("wa claim approved by proof code", flush=True)
                continue
        if biz is None and settings.wa_phone_number_id and msg.phone_number_id == settings.wa_phone_number_id:
            # Platform (.env) number ka message sirf demo
            # business ko — pehle business ko nahi. Demo marker:
            # seed wala settings {"demo": true} ya demo Number
            # ID. Demo na mile to message kisi ko nahi jayega,
            # galat business ke customer nahi banenge.
            biz = (
                await db.execute(
                    select(Business)
                    .where(or_(
                        Business.wa_phone_number_id
                        == "demo_salon_phone_id",
                        Business.settings["demo"]
                        .as_boolean().is_(True),
                    ))
                    .order_by(Business.id)
                    .limit(1)
                )
            ).scalar_one_or_none()
        if biz is None:
            continue

        # Latency pack 3: customer upsert + khuli conversation
        # dhoondhna + last_inbound_at update ek hi statement me —
        # pehle teen alag Neon chakkar the (upsert, conv select,
        # commit se pehle update flush). Sach wahi: sabse nayi
        # non-test, non-closed conversation; na mile to neeche
        # nayi banti hai.
        _cc = (
            await db.execute(
                text(
                    """
                    WITH c AS (
                      INSERT INTO customers (business_id, wa_id, name)
                      VALUES (:bid, :wa_id, :name)
                      ON CONFLICT (business_id, wa_id) DO UPDATE SET
                          name = COALESCE(NULLIF(customers.name, ''), NULLIF(EXCLUDED.name, ''))
                      RETURNING id
                    ), cv AS (
                      -- Audit-2: get-or-create ek hi atomic
                      -- statement me. Partial unique index par
                      -- ON CONFLICT — parallel message aaye to
                      -- doosra wahi conversation uthayega,
                      -- duplicate kabhi nahi banega.
                      INSERT INTO conversations
                        (customer_id, status, is_test, last_inbound_at)
                      SELECT id, 'bot', false, :now FROM c
                      ON CONFLICT (customer_id)
                        WHERE is_test = false AND status <> 'closed'
                      DO UPDATE SET last_inbound_at = :now
                      RETURNING id
                    )
                    SELECT (SELECT id FROM c) AS cust_id,
                           (SELECT id FROM cv) AS conv_id
                    """
                ),
                {"bid": biz.id, "wa_id": msg.wa_id, "name": msg.profile_name, "now": now},
            )
        ).first()
        cust_id = int(_cc[0])
        conv_id = int(_cc[1])

        # Atomic idempotent message insert (WA-04 replay defense).
        # Latency pack 2: message + job ek hi CTE statement me —
        # pehle do alag Neon chakkar the. Duplicate par CTE khaali,
        # job banta hi nahi (purana sach waisa hi).
        _ins = (
            await db.execute(
                text(
                    """
                    WITH m AS (
                      INSERT INTO messages (conversation_id, wa_message_id, direction, type, body, media_id, reply_id)
                      VALUES (:cid, :mid, 'in', :mtype, :body, :media_id, :reply_id)
                      ON CONFLICT (wa_message_id) DO NOTHING
                      RETURNING id
                    ), j AS (
                      INSERT INTO jobs (message_id, status)
                      SELECT id, 'pending' FROM m
                      RETURNING id
                    )
                    SELECT (SELECT id FROM m) AS msg_id, (SELECT id FROM j) AS job_id
                    """
                ),
                {
                    "cid": conv_id,
                    "mid": msg.wa_message_id,
                    "mtype": msg.msg_type,
                    "body": msg.body,
                    "media_id": msg.media_id,
                    "reply_id": msg.reply_id,
                },
            )
        ).first()
        inserted_msg_id = _ins[0] if _ins else None
        if inserted_msg_id is not None:
            print(f"inbox saved msg_id={inserted_msg_id} ({(time.monotonic() - t0)*1000:.1f}ms)", flush=True)
            created_job_ids.append(int(_ins[1]))
            created_conv_ids.append(int(conv_id))
        else:
            print(f"inbox duplicate ({(time.monotonic() - t0)*1000:.1f}ms)", flush=True)

    await asyncio.wait_for(db.commit(), timeout=3.0)

    # Latency pack 4: burst collect ko khabar do ki is
    # conversation me naya message pakka save ho gaya hai —
    # wahi signal uski dusri sibling-select query bachata hai
    # jab koi sibling aaya hi na ho. Commit ke BAAD hi signal,
    # warna collect aadha-save message dhoondhega.
    for _cid in created_conv_ids:
        signal_burst_arrival(_cid)

    for jid in created_job_ids:
        background_tasks.add_task(_run_job_background, jid, llm, sender)

    print(f"response sent 200 ({(time.monotonic() - t0)*1000:.1f}ms)", flush=True)
    return Response(
        content=json.dumps({"status": "received"}),
        media_type="application/json",
        status_code=200,
    )
