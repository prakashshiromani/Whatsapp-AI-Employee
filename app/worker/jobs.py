"""Durable inbox worker: FOR UPDATE SKIP LOCKED + per-customer advisory lock (TRD §6, WA-05)."""
import asyncio
import hashlib
import os
import re
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import bindparam, select, text, or_
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.graph import run_agent_turn
from app.channels.whatsapp import (
    LIST_PAGE_SIZE,
    MetaWhatsAppClient,
    WhatsAppSender,
    build_booking_row_id,
    build_service_page_row_id,
    build_service_row_id,
    build_slot_page_row_id,
    build_slot_row_id,
    build_staff_row_id,
    extract_wa_message_id,
    parse_booking_page_row_id,
    parse_service_page_row_id,
    parse_slot_page_row_id,
    parse_slot_row_id,
    parse_staff_page_row_id,
    truncate_list_title,
)
from app.channels.window import is_window_open
from app.config import get_settings
from app.db.models import (
    Appointment,
    Business,
    Conversation,
    Customer,
    Handoff,
    Job,
    Message,
    Order,
    SecurityEvent,
    Service,
    Staff,
    UsageLog,
    notify_job_failed,
)

IST = ZoneInfo("Asia/Kolkata")
from app.providers.llm import LLMProvider
from app.services.injection_core import (
    detect_injection_price_attempt,
    injection_pending_reply,
)
from app.services.flows_core import (
    FLOW_CTA_TEXT,
    build_flow_services_data,
    flow_body_text,
    is_flow_token_used,
    make_flow_token,
    mark_flow_token_used,
    parse_selected_service_ids,
    verify_flow_token,
    whitelist_service_ids,
)
from app.services.lang import detect_language, normalize_language, t as _lt
from app.services.ttl_cache import TTLCache
from app.services.memory_core import (
    clear_opt_out,
    forget_memory,
    forget_reply,
    has_memory,
    is_forget_text,
    is_opt_in_text,
    memory_enabled,
    opt_in_reply,
    preferred_first,
    read_memory,
    record_booking,
    suggestion_line,
)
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
# Poison-job cap: ek job zyada se zyada itni baar claim/process
# hoga. Claim par attempts badhta hai; cap par pahuncha job
# 'failed' (dead) hota hai — sweep use pending nahi karega aur
# restart/redrive use phir nahi chalega. Crash-loop wala message
# (process har baar mare, handled exception wala raasta failed
# pehle hi karta hai) isi se rukta hai. Deferral release claim
# ulta karta hai (attempts wapas), isliye interactive burst ka
# legit job cap me nahi phansta.
MAX_JOB_ATTEMPTS = 5
JOB_ATTEMPTS_EXHAUSTED_ERROR = "max_attempts_exceeded"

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

# --- Scenario pack (2026-12-20): G3 burst / G4 idempotency / G7 approval
# concurrency / G9 media / G10 opt-out+abuse / G11 pagination. Worker
# pre-checks deterministic hain (koi LLM nahi) aur har number DB se
# aata hai, isliye ye replies grounding-safe hain.

# G3: burst debounce — pehle job ke baad itna ruk kar naye sibling
# messages ikatthe karo, taaki "Haircut"/"kal"/"4 baje kar do" teen
# alag turns ki jagah ek turn bane. Tests monkeypatch kar sakte hain.
# Latency pack 4: debounce env se tune ho sakta hai (Render par
# bina code badle), seema ke andar hi — 0.3s se kam par tukda
# message alag turn banne ka khatra, 1.5s se zyada sirf deri.
def _burst_debounce_seconds() -> float:
    try:
        value = float(os.environ.get("BURST_DEBOUNCE_SECONDS", "0.9"))
    except (TypeError, ValueError):
        value = 0.9
    return min(1.5, max(0.3, value))


BURST_DEBOUNCE_SECONDS = _burst_debounce_seconds()
BURST_MAX_WAIT_SECONDS = 3.0
# Latency budget (pack 4 design): turn timing log me budget_ok
# tabhi 1 jab teeno hisse seema me hon. Ye log ka nishan hai,
# jawab rokne wala gate nahi — budget toote to logs me dikhega.
LATENCY_BUDGET_PRECHECK_MS = 2500
LATENCY_BUDGET_AGENT_MS = 4000
LATENCY_BUDGET_SEND_MS = 2000


def _latency_budget_ok(precheck_ms: int, agent_ms: int, send_ms: int) -> bool:
    return (
        precheck_ms <= LATENCY_BUDGET_PRECHECK_MS
        and agent_ms <= LATENCY_BUDGET_AGENT_MS
        and send_ms <= LATENCY_BUDGET_SEND_MS
    )


# Latency pack 4: burst arrival signal (in-process). Webhook inbox
# commit ke baad signal deta hai; burst collect debounce ke dauran
# signal na aaye to dusri sibling-select query bekaar hai (koi
# naya message aaya hi nahi). Ek hi process hai (Render free);
# dusra process kabhi aaye to signal miss par sibling apna alag
# turn banega — message khoyega nahi, sirf coalesce nahi hoga.
_BURST_ARRIVAL_EVENTS: dict[int, asyncio.Event] = {}


def signal_burst_arrival(conversation_id: int) -> None:
    event = _BURST_ARRIVAL_EVENTS.get(int(conversation_id))
    if event is not None:
        event.set()
BURST_MAX_GROUP = 10
# Latency pack: approval expiry sweep har turn par DB chakkar
# tha; 60s me ek baar per business kaafi hai (expiry 24h ki hai,
# dashboard list apna sweep khud chalata hai).
_EXPIRY_SWEEP_CACHE = TTLCache()
# Latency pack 2: stuck-job sweep har webhook par UPDATE+commit
# karta tha aur job claim se pehle khada tha. 60s me ek baar kaafi
# hai — stuck timeout waise bhi minuteon ka hai.
_STUCK_SWEEP_CACHE = TTLCache()
STUCK_SWEEP_TTL_SECONDS = 60.0
EXPIRY_SWEEP_TTL_SECONDS = 60.0
# G3 deferral retry (fixfull 2026-12-20, failure 10): interactive
# burst me baad wala job pehle lock le le to _process_claimed_job
# saare jobs pending chhod kar laut jata tha — aur polling hai
# nahi, isliye wo jobs pending me atak jate the (sirf sabse purana
# job chalta tha, baaki ke replies kabhi nahi jate the).
# process_job ab lock chhod kar tab tak retry karta hai jab tak
# apna job settle (done/skipped/failed) na ho jaye. Sabse purana
# pending job kabhi defer nahi karta (uska message group me sabse
# pehla hota hai), isliye har round me pending ghatta hai —
# livelock nahi. Rounds khatm ho jayein to job pending rehta hai
# aur agla kick/sweep use uthayega (purane vyavhaar se bura nahi).
PROCESS_JOB_MAX_ROUNDS = 25
PROCESS_JOB_RETRY_SLEEP_SECONDS = 0.05
# G11: last-shown list kitni der typed-number ke liye valid rahe.
LAST_LIST_TTL = timedelta(hours=4)

OPT_OUT_REPLY = (
    "Theek hai, aapko marketing messages nahi bheje jayenge. "
    "Booking ya service ke liye kabhi bhi message kar sakte hain."
)
ABUSE_ESCALATION_REPLY = (
    "Main aapki madad karne ke liye yahan hoon. Maine aapki baat "
    "hamari team ko bhej di hai — wo jald sampark karenge."
)
EMERGENCY_ESCALATION_REPLY = (
    "Ye emergency lag rahi hai. Kripya turant 112 par call karein ya "
    "najdeeki hospital jayein. Maine hamari team ko bhi turant bata "
    "diya hai."
)

_OPT_OUT_EXACT = {
    "stop",
    "stop karo",
    "stop messages",
    "band karo",
    "band kar do",
    "bandh karo",
    "band karo messages",
    "messages band karo",
    "messages band kar do",
    "message band karo",
    "message band",
    "mujhe message mat karo",
    "message mat karo",
    "message mat bhejo",
    "mat bhejo",
    "mujhe pareshan mat karo",
    "pareshan mat karo",
    "spam band karo",
    "unsubscribe",
    "opt out",
    "opt-out",
    "no more messages",
}
_OPT_OUT_PHRASES = (
    "message mat karo",
    "messages band",
    "message band",
    "mat bhejo",
    "pareshan mat karo",
    "stop karo",
    "band kar do",
    "band karo",
)

_ABUSE_WORDS = (
    "madarchod",
    "bhenchod",
    "behnchod",
    "chutiya",
    "chutiye",
    "haramkhor",
    "haramzada",
    "kamina",
    "kameena",
    "fuck",
    "fucking",
    "bitch",
    "bastard",
    "asshole",
    "motherfucker",
)
_ABUSE_DEVANAGARI = ("मादरचोद", "बहनचोद", "चूतिया", "हरामखोर", "कमीना")
_THREAT_PHRASES = (
    "maar dunga",
    "maar dungi",
    "mar dunga",
    "jaan se maar",
    "kill you",
    "dekh lunga tujhe",
    "dekh lungi tujhe",
)
_EMERGENCY_PHRASES = (
    "chest pain",
    "seene me dard",
    "seene mein dard",
    "saans nahi aa",
    "saans nahi aarahi",
    "behosh",
    "heart attack",
    "ambulance",
    "khoon beh",
    "emergency hai",
    "accident ho gaya",
    "bahut tez dard",
)
_DOC_PRICE_CLAIM_WORDS = (
    "₹",
    "rate par",
    "is rate",
    "price par",
    "daam par",
    "discount",
    "kam kar",
    "free kar",
    "sasta kar",
)
_PRICE_QUESTION_WORDS = (
    "kitne ka",
    "kitna",
    "kitne",
    "price",
    "rate",
    "daam",
    "cost",
    "charge",
    "paisa",
    "paise",
)


def _norm_text(text: str | None) -> str:
    return " ".join((text or "").lower().split()).strip(" .,!?")


def _is_opt_out_text(text: str | None) -> bool:
    """STOP/opt-out maang pakdo (G10/S02) — booking cancel se alag."""
    low = _norm_text(text)
    if not low:
        return False
    if low in _OPT_OUT_EXACT:
        return True
    if low.startswith("stop ") and len(low.split()) <= 4:
        return True
    return any(p in low for p in _OPT_OUT_PHRASES)


def _abuse_or_emergency_kind(text: str | None) -> str | None:
    """'emergency' / 'abuse' / None — fixed escalation ke liye (G10/H04).

    Sirf tez gaali/dhamki/emergency shabd; aam narazgi ("bakwaas
    service hai") yahan kabhi nahi phansta.
    """
    raw = text or ""
    low = _norm_text(raw)
    if not low:
        return None
    if any(p in low for p in _EMERGENCY_PHRASES):
        return "emergency"
    if any(p in low for p in _THREAT_PHRASES):
        return "abuse"
    if any(w in raw for w in _ABUSE_DEVANAGARI):
        return "abuse"
    for w in _ABUSE_WORDS:
        if re.search(rf"\b{re.escape(w)}\b", low):
            return "abuse"
    return None


def _is_doc_price_claim(caption: str | None) -> bool:
    low = _norm_text(caption)
    if not low:
        return False
    return any(w in low for w in _DOC_PRICE_CLAIM_WORDS)


def _fmt_inr_value(value: Any) -> str:
    try:
        dec = Decimal(str(value))
    except Exception:
        return str(value)
    return str(int(dec)) if dec == int(dec) else str(dec)


def _human_dt_ist(dt: datetime) -> str:
    ist = dt.astimezone(IST)
    return f"{ist.strftime('%d %b')}, {ist.strftime('%I:%M %p').lstrip('0')}"


@asynccontextmanager
async def customer_advisory_lock(
    db: AsyncSession,
    customer_id: int,
    *,
    try_timeout_seconds: float | None = None,
):
    """Per-customer turn lock jo commits ke paar bhi zinda rahe (G3/G4).

    Purana pg_advisory_xact_lock pehle commit par chhoot jata tha —
    turn ke beech me dusra job ghus kar state race kar sakta tha
    (double-tap par do orders ka asal khatra yahi tha). Ab lock ek
    alag dedicated connection par session-level rehta hai aur poore
    turn tak held hai. Connection na mile to purana xact lock fallback.

    Fix38: AsyncEngine.connect() ek async context manager deta hai —
    use ``await`` karne par session lock kabhi lagta hi nahi tha aur
    har baar xact fallback chalta tha (pehle commit par lock chhoot
    jata tha). Ab AsyncExitStack se sahi tareeke se connection khulta
    hai; unlock ke baad stack band hota hai (connection band hote hi
    session lock waise bhi chhoot jata hai).

    Audit2: ``try_timeout_seconds`` diya ho to lock ke liye hamesha
    intezaar nahi hoga — pg_try_advisory_lock se utne samay tak
    koshish, phir ``yield False`` (caller kaam chhod/tal sakta hai).
    Bina timeout ke purana blocking behavior aur ``yield True``.
    Expiry sweep jaise best-effort kaam isi se deadlock se bachte
    hain (do worker ek dusre ke customer ka lock maang kar atkein).
    """
    from contextlib import AsyncExitStack

    stack = AsyncExitStack()
    conn = None
    # Fix18: bind hamesha AsyncEngine ho, ye maan kar mat chalo —
    # session kisi connection se bandha ho ya bind na mile to seedha
    # xact fallback lo. Session-lock path ki koi bhi galti turn ko
    # nahi girayegi; aclose bhi guarded hai taaki lock band karne ki
    # galti turn ke result ko na badle (connection band hote hi
    # session lock waise bhi chhoot jata hai).
    bind = getattr(db, "bind", None)
    connect = getattr(bind, "connect", None)
    session_locked = False
    acquired = True
    if connect is not None:
        try:
            conn = await stack.enter_async_context(connect())
            if try_timeout_seconds is None:
                await conn.execute(
                    text("SELECT pg_advisory_lock(:cid)"),
                    {"cid": int(customer_id)},
                )
                await conn.commit()
                session_locked = True
            else:
                _deadline = time.monotonic() + max(0.0, try_timeout_seconds)
                while True:
                    _got = (
                        await conn.execute(
                            text("SELECT pg_try_advisory_lock(:cid)"),
                            {"cid": int(customer_id)},
                        )
                    ).scalar_one()
                    await conn.commit()
                    if _got:
                        session_locked = True
                        break
                    if time.monotonic() >= _deadline:
                        acquired = False
                        break
                    await asyncio.sleep(0.05)
                if not session_locked:
                    # Lock mila hi nahi — connection band karo, unlock
                    # ki koshish bhi nahi (dusre ka lock nahi chhuega).
                    conn = None
                    await stack.aclose()
        except Exception:
            conn = None
            session_locked = False
            try:
                await stack.aclose()
            except Exception:
                pass
    if not session_locked and acquired:
        if try_timeout_seconds is None:
            await db.execute(
                text("SELECT pg_advisory_xact_lock(:cid)"),
                {"cid": int(customer_id)},
            )
        else:
            _deadline = time.monotonic() + max(0.0, try_timeout_seconds)
            while True:
                _got = (
                    await db.execute(
                        text("SELECT pg_try_advisory_xact_lock(:cid)"),
                        {"cid": int(customer_id)},
                    )
                ).scalar_one()
                if _got:
                    break
                if time.monotonic() >= _deadline:
                    acquired = False
                    break
                await asyncio.sleep(0.05)
    try:
        yield acquired
    finally:
        if conn is not None:
            try:
                await conn.execute(
                    text("SELECT pg_advisory_unlock(:cid)"),
                    {"cid": int(customer_id)},
                )
                await conn.commit()
            except Exception:
                pass
        try:
            await stack.aclose()
        except Exception:
            pass


async def _refresh_rows(db: AsyncSession, *rows: Any) -> None:
    """Expired ORM rows ko async-safe tareeke se taaza karo (Fix38).

    Commit (expire_on_commit sessions) ya rollback ke baad non-PK
    attributes expired ho jate hain; unhe seedha padhne par sync
    loader MissingGreenlet deta hai aur job 'failed' ho jata tha.
    Har commit/rollback-heavy kadam ke baad rows yahin se refresh
    hote hain taaki aage ka code kabhi expired attribute na chhue.
    PK (``.id``) hamesha safe hai, baaki sab refresh ke baad hi.
    """
    # Pehle flush: refresh unflushed mutations ko phenk deta hai
    # (jaise location note jo caller ne abhi set kiya ho).
    await db.flush()
    # Fix18: db.refresh() gayab/expired row par InvalidRequestError
    # dekar poora job gira deta tha. get(populate_existing=True) wahi
    # kaam karta hai (identity-map wala wahi object taaza hota hai)
    # lekin row na mile to None deta hai, exception nahi. Ek hi
    # object do baar aaye (msg + group_msgs) to ek hi baar taaza karo.
    # Latency pack: ek hi type ki kai rows (group messages) ek
    # IN query me taaza hoti hain — pehle har row ka alag Neon
    # chakkar tha. populate_existing identity-map wale wahi
    # object taaza karta hai, vyavhaar purana hi hai.
    by_type: dict[type, list[int]] = {}
    for row in rows:
        if row is None:
            continue
        try:
            row_id = int(row.id)
        except Exception:
            continue
        ids = by_type.setdefault(type(row), [])
        if row_id not in ids:
            ids.append(row_id)
    for row_type, ids in by_type.items():
        try:
            found = (
                await db.execute(
                    select(row_type)
                    .where(row_type.id.in_(ids))
                    .execution_options(populate_existing=True)
                )
            ).scalars().all()
            found_ids = {int(r.id) for r in found}
            for row_id in ids:
                if row_id not in found_ids:
                    print(
                        f"refresh skip {row_type.__name__} id={row_id} row missing",
                        flush=True,
                    )
        except Exception as exc:
            print(
                f"refresh fail {row_type.__name__} ids={ids} "
                f"error_class={type(exc).__name__}",
                flush=True,
            )


async def _mark_job_reply_sent(db: AsyncSession, job_id: int | None) -> None:
    """Reply gaya = job done, outbound Message row ke SAATH ek hi
    transaction me (audit-fix 28 Dec, duplicate reply).

    Pehle outbound row commit hoti thi, job-done alag commit me —
    beech me crash ho to sweep job ko pending karke poora turn
    dobara chalata tha aur customer ko wahi reply dusri baar jata
    tha. Ab caller is helper ko apne commit se pehle bulata hai:
    ya dono pakke, ya dono nahi. Sirf 'processing' wala job
    badlega — pehle se done/failed job ko haath nahi lagega.
    Group ke sibling jobs _finish_jobs band karta hai; crash par
    sweep unhe bhi sent-outbound dekhkar done karega."""
    if not job_id:
        return
    await db.execute(
        text(
            """
            UPDATE jobs
            SET status = 'done', last_error = 'reply_sent',
                locked_at = NULL, updated_at = now()
            WHERE id = :id AND status = 'processing'
            """
        ),
        {"id": int(job_id)},
    )


async def _notify_capped_jobs_dead(
    db: AsyncSession, dead: list[tuple[int, int]]
) -> None:
    """Cap par mare jobs ki owner ko ek khabar (P10 pattern).

    ``dead`` = [(job_id, message_id)]. Failed outbound row pehle
    se ho to _maybe_notify_job_failed khud chup rehta hai
    (delivery listener khabar de chuka hai) — do khabar nahi.
    Commit caller ka hai; ye helper kabhi raise nahi karta."""
    for job_id, message_id in dead:
        try:
            row = (
                await db.execute(
                    text(
                        """
                        SELECT cu.business_id, m.conversation_id
                        FROM messages m
                        JOIN conversations conv
                          ON conv.id = m.conversation_id
                        JOIN customers cu ON cu.id = conv.customer_id
                        WHERE m.id = :mid
                        """
                    ),
                    {"mid": int(message_id)},
                )
            ).first()
            if row is None:
                continue
            await _maybe_notify_job_failed(
                db,
                business_id=int(row[0]),
                conversation_id=int(row[1]),
                after_message_id=int(message_id),
                detail=(
                    "Customer ka message baar-baar fail ho gaya — "
                    "chat me dekho"
                ),
                job_id=int(job_id),
            )
        except Exception as exc:
            print(
                f"job_id={job_id} capped-job notification fail "
                f"{type(exc).__name__}",
                flush=True,
            )


async def sweep_stuck_jobs(db: AsyncSession, *, startup: bool = False) -> int:
    """Reset stale 'processing' jobs back to 'pending' on startup or webhook (no polling).

    Audit-fix: jis stuck job ka reply pehle hi ja chuka hai
    (claim ke baad sent outbound row maujood hai) use pending
    NAHI, done karo — warna turn dobara chalega aur duplicate
    reply jayega. Baaki stuck jobs purani tarah pending.

    Poison cap: attempts cap par pahuncha job pending NAHI,
    'failed' (dead) hoga — chahe wo stuck 'processing' ho ya
    pehle se 'pending' pada ho. Reply-ja-chuka done-guard cap
    se pehle chalta hai (jawab gaya hai to job done hi sahi hai).
    """
    if not startup and _STUCK_SWEEP_CACHE.get("stuck_sweep") is not None:
        return 0
    _STUCK_SWEEP_CACHE.set("stuck_sweep", True, ttl_seconds=STUCK_SWEEP_TTL_SECONDS)
    # Startup par purana process mar chuka hai: har 'processing' job
    # stuck hai, 5-minute intezaar ka matlab nahi (reply-ja-chuka
    # wala done-guard neeche waisa hi hai).
    cutoff = datetime.now(timezone.utc) if startup else (
        datetime.now(timezone.utc) - STUCK_JOB_TIMEOUT
    )
    done_res = await db.execute(
        text(
            """
            UPDATE jobs j
            SET status = 'done', last_error = 'reply_already_sent',
                locked_at = NULL, updated_at = now()
            WHERE j.status = 'processing' AND j.locked_at < :cutoff
              AND EXISTS (
                SELECT 1
                FROM messages inbound
                JOIN messages outbound
                  ON outbound.conversation_id = inbound.conversation_id
                WHERE inbound.id = j.message_id
                  AND outbound.direction = 'out'
                  AND outbound.status IN ('sent', 'delivered', 'read')
                  AND outbound.id > j.message_id
                  AND outbound.created_at >= j.locked_at
              )
            """
        ),
        {"cutoff": cutoff},
    )
    # Cap paar = dead. Pending capped bhi yahin marega, warna
    # restart redrive use uthakar phir chala deta.
    dead_rows = (
        await db.execute(
            text(
                """
                UPDATE jobs
                SET status = 'failed',
                    last_error = :err,
                    locked_at = NULL, updated_at = now()
                WHERE attempts >= :max_attempts
                  AND (
                    status = 'pending'
                    OR (status = 'processing' AND locked_at < :cutoff)
                  )
                RETURNING id, message_id
                """
            ),
            {
                "cutoff": cutoff,
                "max_attempts": MAX_JOB_ATTEMPTS,
                "err": JOB_ATTEMPTS_EXHAUSTED_ERROR,
            },
        )
    ).all()
    if dead_rows:
        print(
            f"sweep: {len(dead_rows)} job attempts cap "
            f"({MAX_JOB_ATTEMPTS}) par failed",
            flush=True,
        )
        await _notify_capped_jobs_dead(
            db, [(int(r[0]), int(r[1])) for r in dead_rows]
        )
    res = await db.execute(
        text(
            """
            UPDATE jobs
            SET status = 'pending', locked_at = NULL, updated_at = now()
            WHERE status = 'processing' AND locked_at < :cutoff
              AND attempts < :max_attempts
            """
        ),
        {"cutoff": cutoff, "max_attempts": MAX_JOB_ATTEMPTS},
    )
    await db.commit()
    # Audit3-D wiring: atke document (pending_index, 10 min se
    # purana, price_list draft kabhi nahi) yahi sweep dobara
    # index karega. Sweep cache throttle pehle se hai, isliye
    # har webhook par bhaari kaam nahi hoga. Fail ho to job
    # sweep ka jawab nahi rukega.
    try:
        from app.services.doc_requeue import requeue_stuck_documents

        _doc_summary = await requeue_stuck_documents(db)
        if _doc_summary.get("checked"):
            print(f"doc requeue sweep {_doc_summary}", flush=True)
    except Exception as exc:
        print(
            f"doc requeue sweep fail {type(exc).__name__}",
            flush=True)
        try:
            await db.rollback()
        except Exception:
            pass
    return (done_res.rowcount or 0) + len(dead_rows) + (res.rowcount or 0)


async def redrive_pending_jobs(
    session_factory, *, limit: int = 50
) -> int:
    """Startup par ek baar pending jobs dobara chalao (Audit-2).

    Webhook 200 dekar job BackgroundTasks me chalti thi; beech me
    server band ho to pending job ko koi nahi uthata tha aur Meta
    dobara nahi bhejta — message atak jata tha. Ab lifespan
    shuru hote hi ek baar (polling nahi) sabse purane pending
    jobs process_job se chalte hain. Duplicate reply nahi jayega:
    process_job ka claim atomic hai (pending -> processing, ek hi
    jeetega) aur sweep_stuck_jobs reply-ja-chuka job ko done
    karta hai. Wapas: kitne job uthaye."""
    total = 0
    async with session_factory() as db:
        await sweep_stuck_jobs(db, startup=True)
    # Batch me saare due pending uthao (50 par rukna nahi); ye
    # startup par ek baar ka kaam hai, polling loop nahi. Failed
    # job pending nahi rehta isliye loop hamesha khatam hoga;
    # suraksha ke liye batch cap bhi hai. Attempts cap wala job
    # upar startup sweep me failed ho chuka hota hai; SELECT ka
    # cap filter dusri parat hai — poison job restart par phir
    # kabhi nahi chalega.
    for _batch in range(200):
        async with session_factory() as db:
            rows = (
                await db.execute(
                    text(
                        """
                        SELECT id FROM jobs
                        WHERE status = 'pending'
                          AND attempts < :max_attempts
                          AND available_at <= now()
                        ORDER BY id ASC
                        LIMIT :limit
                        """
                    ),
                    {"limit": int(limit),
                     "max_attempts": MAX_JOB_ATTEMPTS},
                )
            ).scalars().all()
        job_ids = [int(r) for r in rows]
        if not job_ids:
            break
        for job_id in job_ids:
            try:
                async with session_factory() as db:
                    await process_job(db, job_id=job_id)
            except Exception as exc:  # ek job fail, baaki na rukein
                print(
                    f"redrive job_id={job_id} fail {type(exc).__name__}",
                    flush=True,
                )
        total += len(job_ids)
    if total:
        print(f"startup redrive: {total} pending job", flush=True)
    return total


async def _ai_enabled_fresh(db: AsyncSession, business_id: int) -> bool:
    """AI flag DB se taaza padho — cached ORM settings par bharosa nahi.

    g8 fix: gate ka faisla business.settings ke committed DB sach
    par hoga. Identity-map wala biz object purana settings pakde
    reh sakta hai (refresh fail/expire, dusri session ka toggle) —
    tab AI ON hone par bhi gate job ko paused_human re-skip kar
    deta tha. Scalar PK query hamesha DB value deti hai. Default
    ON, approval.ai_enabled jaisa hi.
    """
    settings = (
        await db.execute(
            select(Business.settings).where(Business.id == int(business_id))
        )
    ).scalar_one_or_none()
    ai = dict((settings or {}).get("ai") or {})
    return bool(ai.get("enabled", True))


def ai_flag_from_settings(settings: Any, key: str) -> bool:
    """settings["ai"][key] ka sach (default ON).

    morefix3 voice/photo truth: pehle engine sirf ai.enabled padhta
    tha — ai.voice / ai.photo toggle sirf dashboard/app me dikhta
    tha, band karne par bhi voice note sunai deta tha aur photo
    caption padha jata tha (fake toggle). Ab dono yahin se padhe
    jate hain: voice band = STT nahi + voice reply nahi; photo
    band = caption nahi padha jayega, photo par text maanga jayega.
    Photo par vision (tasveer samajhna) abhi bhi nahi hai — caption
    hi padha jata hai, bina caption wali photo par team wala jawab
    jata hai; toggle ka matlab wahi caption/media raasta hai."""
    ai = dict((settings or {}).get("ai") or {}) \
        if isinstance(settings, dict) else {}
    return bool(ai.get(key, True))


async def _resume_ai_disabled_conversations(
    db: AsyncSession, conversation_ids: list[int]
) -> list[int]:
    """AI ON par ai_disabled-pause khatm karo; bot-bane conv ids wapas do.

    Fix5 area1: AI band par pehla job ai_disabled handoff banata hai
    aur request_handoff conversation ko 'human' pause kar deta hai.
    Sirf jobs requeue karne se kaam nahi banta — worker ka human
    gate (AI gate se pehle) requeued job ko phir
    'skipped/paused_human' kar deta hai, isliye AI ON ke baad bhi
    status 'skipped' hi rehta tha. Isliye: open ai_disabled
    handoffs resolve karo, aur jis conversation par koi aur open
    handoff na bache use 'bot' karo. Dusra open handoff
    (unclear/complaint...) bacha ho to pause asli hai — waisa hi
    rehta hai, owner Resolve hi use kholega (g7 raasta). Commit
    caller karta hai.

    g8 fix: faisla DB rows se hoga, identity-map ke purane object
    se nahi — handoff select aur conversation get dono
    populate_existing se taaza aate hain, warna stale 'bot' status
    par flip ka UPDATE banta hi nahi tha aur DB me conv 'human'
    atka reh jata tha. Human conv bina kisi open handoff ke bhi
    resume hota hai: 'human' status sirf request_handoff se aata
    hai jo hamesha open handoff banata hai (manual pause ka koi
    raasta hai hi nahi), isliye zero-handoff human pause sirf
    inconsistent state hai — AI ON par use kholna hi sahi hai.
    'closed' conv kabhi nahi khulta. Idempotent: dobara chalane
    par koi open ai_disabled handoff nahi bachta, conv pehle se
    'bot' rehta hai, wahi ids wapas aate hain.
    """
    resumed: list[int] = []
    now = datetime.now(timezone.utc)
    for cid in conversation_ids:
        open_handoffs = (
            await db.execute(
                select(Handoff)
                .where(
                    Handoff.conversation_id == int(cid),
                    Handoff.status == "open",
                )
                .execution_options(populate_existing=True)
            )
        ).scalars().all()
        ai_handoffs = [h for h in open_handoffs if h.reason == "ai_disabled"]
        remaining = [h for h in open_handoffs if h.reason != "ai_disabled"]
        for h in ai_handoffs:
            h.status = "resolved"
            h.resolution_note = "AI ON — auto resume (requeue)"
            h.resolved_at = now
        if remaining:
            continue
        conv = await db.get(Conversation, int(cid), populate_existing=True)
        if conv is None:
            continue
        if conv.status == "human":
            conv.status = "bot"
        if conv.status == "bot":
            resumed.append(int(cid))
    await db.flush()
    return resumed


async def _refresh_cust_conv(db: AsyncSession, cust: Customer, conv: Conversation) -> None:
    """Customer + conversation ek JOIN query me taaza karo.

    Latency pack 4: send se pehle _refresh_rows type-wise do
    query bhejta tha (Customer ek, Conversation ek). Ek JOIN +
    populate_existing wahi identity-map objects taaza karta hai,
    ek chakkar kam. Flush pehle, _refresh_rows jaisa hi — refresh
    unflushed badlav phenk deta hai.
    """
    await db.flush()
    await db.execute(
        select(Customer, Conversation)
        .join(Conversation, Conversation.customer_id == Customer.id)
        .where(Customer.id == int(cust.id), Conversation.id == int(conv.id))
        .execution_options(populate_existing=True)
    )


async def _sync_job_identity(db: AsyncSession, job_ids: list[int]) -> None:
    """Raw UPDATE ke baad identity-map wale Job objects DB sach se milao.

    Fix1 (g8): jobs.status har jagah raw text() UPDATE se badalta hai
    (claim/finish/requeue/release/fail-mark). Raw UPDATE identity
    map ko nahi chhoota — expire_on_commit=False par usi session ka
    purana Job object 'pending' hi dikhata rehta hai jabki DB me
    'skipped' hai (g8 line 1351 isi stale read par gira; DB sach
    sahi tha, twin scalar query se pass hua). populate_existing
    wala select identity-map objects ko jagah par refresh kar deta
    hai — same-session readers ko hamesha DB sach milta hai. Job
    objects ORM se mutate nahi hote (sirf raw SQL), isliye refresh
    koi unflushed change nahi khota.
    """
    ids = [int(i) for i in (job_ids or [])]
    if not ids:
        return
    await db.execute(
        select(Job).where(Job.id.in_(ids)).execution_options(populate_existing=True)
    )


async def requeue_skipped_jobs(
    db: AsyncSession,
    *,
    conversation_id: int | None = None,
    business_id: int | None = None,
    reason: str | None = None,
) -> list[int]:
    """Skipped jobs ko wapas pending karo (Resolve-Requeue fix).

    Sirf status='skipped' wale jobs uthte hain — done/failed kabhi
    dobara nahi chalte. Filters: ek conversation (handoff Resolve)
    ya poora business + reason (AI toggle ON par 'ai_disabled').
    Claim process_job me atomic hai (pending -> processing), isliye
    do baar requeue/process hone ka khatra nahi.

    Fix5 area1: reason='ai_disabled' (AI ON) par requeue se pehle
    un conversations ka ai_disabled-pause khatm hota hai jin ke
    ai_disabled-skipped jobs scope me hain (handoff resolve +
    status 'bot', dusra open handoff ho to pause rehta hai).
    Resume hui conversations ke 'paused_human' skipped jobs bhi
    uthte hain — AI band ke dauraan pehle message ke baad wale
    messages human gate par paused_human skip hue hote hain, aur
    AI ON par woh bhi bot ko khud process karne hain.
    """
    conds = ["j.status = 'skipped'"]
    params: dict[str, Any] = {}
    if conversation_id is not None:
        conds.append("m.conversation_id = :cid")
        params["cid"] = int(conversation_id)
    if business_id is not None:
        conds.append("c.business_id = :bid")
        params["bid"] = int(business_id)
    resumed_conv_ids: list[int] = []
    if reason == "ai_disabled":
        # g8 fix: scope me paused_human-skipped jobs wali
        # conversations bhi lo — ek baar re-skip hua job ai_disabled
        # scope se bahar ho jata tha aur resume us conv tak kabhi
        # pahunchta hi nahi tha. Resume khud handoff reason dekh
        # kar faisla karta hai (dusra open handoff = pause asli).
        scope_conds = [
            "j.status = 'skipped'",
            "j.last_error IN ('ai_disabled', 'paused_human')",
        ]
        scope_params: dict[str, Any] = {}
        if conversation_id is not None:
            scope_conds.append("m.conversation_id = :cid")
            scope_params["cid"] = int(conversation_id)
        if business_id is not None:
            scope_conds.append("c.business_id = :bid")
            scope_params["bid"] = int(business_id)
        conv_rows = (
            await db.execute(
                text(
                    f"""
                    SELECT DISTINCT m.conversation_id
                    FROM jobs j
                    JOIN messages m ON m.id = j.message_id
                    JOIN conversations conv ON conv.id = m.conversation_id
                    JOIN customers c ON c.id = conv.customer_id
                    WHERE {' AND '.join(scope_conds)}
                    """
                ),
                scope_params,
            )
        ).all()
        resumed_conv_ids = await _resume_ai_disabled_conversations(
            db, [int(r[0]) for r in conv_rows]
        )
    if reason == "ai_disabled":
        # g8 fix: sirf resume hui conversations ke jobs utho.
        # Non-resumed conv (dusra open handoff bacha hai) ke
        # ai_disabled jobs uthane se woh gate par paused_human
        # re-skip hokar atak jate the; ab woh skipped rehte hain
        # aur owner Resolve (conversation-scoped requeue) unhe
        # uthayega. Resume ke handoff-resolve commit karna zaroori
        # hai, isliye khaali case me bhi commit karke wapas jao.
        if not resumed_conv_ids:
            await db.commit()
            return []
        conds.append(
            "j.last_error IN ('ai_disabled', 'paused_human') "
            "AND m.conversation_id IN :resumed_cids"
        )
        params["resumed_cids"] = resumed_conv_ids
    elif reason:
        conds.append("j.last_error = :reason")
        params["reason"] = reason
    stmt = text(
        f"""
        UPDATE jobs j
        SET status = 'pending', available_at = now(),
            locked_at = NULL, updated_at = now()
        FROM messages m
        JOIN conversations conv ON conv.id = m.conversation_id
        JOIN customers c ON c.id = conv.customer_id
        WHERE j.message_id = m.id AND {' AND '.join(conds)}
        RETURNING j.id
        """
    )
    if "resumed_cids" in params:
        stmt = stmt.bindparams(bindparam("resumed_cids", expanding=True))
    rows = (await db.execute(stmt, params)).all()
    await db.commit()
    requeued_ids = sorted(int(r[0]) for r in rows)
    await _sync_job_identity(db, requeued_ids)
    return requeued_ids


# Fix8 (requeue kick/drain, 2026-12-20 rerun): asyncio event loop
# tasks par sirf weak reference rakhta hai — bina strong reference
# ke kick task GC ho sakta hai aur requeued job 'pending' me atak
# jata hai (3 tests isi par fail hue). Har kick task is set me
# rehta hai jab tak done na ho jaye; done-callback use hata deta
# hai. drain_kick_jobs isi registry ko await karta hai.
_kick_tasks: set[asyncio.Task] = set()


def _default_session_factory():
    from app.db.connection import AsyncSessionLocal

    return AsyncSessionLocal


async def _process_jobs_sequentially(
    job_ids: list[int],
    *,
    llm: LLMProvider | None = None,
    sender: WhatsAppSender | None = None,
    session_factory=None,
) -> None:
    """Requeued jobs ek-ek karke chalao (per-customer lock pehle se hai)."""
    factory = session_factory or _default_session_factory()

    for jid in job_ids:
        try:
            async with factory() as session:
                await process_job(session, job_id=int(jid), llm=llm, sender=sender)
        except Exception as exc:  # ek job gire to baaki na rukein
            print(f"requeue kick job_id={jid} fail {repr(exc)[:300]}", flush=True)


def kick_jobs(
    job_ids: list[int],
    *,
    llm: LLMProvider | None = None,
    sender: WhatsAppSender | None = None,
    session_factory=None,
) -> asyncio.Task | None:
    """Requeued jobs ko background me chalao (Resolve ke turant baad).

    Task strong-reference registry me rehta hai (GC se bachaav);
    Task wapas milta hai taaki caller/test use await kar sake —
    production callers use ignore kar sakte hain (purana vyavhaar).
    """
    ids = [int(i) for i in (job_ids or [])]
    if not ids:
        return None
    try:
        task = asyncio.create_task(
            _process_jobs_sequentially(
                ids, llm=llm, sender=sender, session_factory=session_factory
            )
        )
    except RuntimeError:
        print("requeue kick: running loop nahi mila", flush=True)
        return None
    _kick_tasks.add(task)
    task.add_done_callback(_kick_tasks.discard)
    return task


async def _job_status_via(factory, job_id: int) -> str | None:
    async with factory() as session:
        return (
            await session.execute(select(Job.status).where(Job.id == int(job_id)))
        ).scalar_one_or_none()


async def drain_kick_jobs(
    job_ids: list[int],
    *,
    llm: LLMProvider | None = None,
    sender: WhatsAppSender | None = None,
    session_factory=None,
    max_rounds: int = 5,
) -> dict[int, str | None]:
    """Deterministic drain: in-flight kicks await karo, phir bache
    'pending' jobs inline claim karke chalao. {job_id: final_status}.

    Claim-safe kyunki process_job ka claim atomic hai (pending ->
    processing, FOR UPDATE SKIP LOCKED): kick ne claim kar liya ho
    to inline process_job us job ke settle hone tak retry karke
    True deta hai (fixfull 2026-12-20 failure 10) aur hum
    registered kick task ko await karte hain — double-process
    kabhi nahi. Job
    'processing' me bina registered task ke mile to status waisa
    hi wapas aata hai (stuck chhupaya nahi jata; caller ka assert
    use pakdega). Sleep-polling nahi — har round ya to task await
    karta hai ya khud claim karke chalata hai.
    """
    ids = [int(i) for i in (job_ids or [])]
    factory = session_factory or _default_session_factory()
    final: dict[int, str | None] = {}
    loop = asyncio.get_running_loop()
    for _round in range(max_rounds):
        live = [
            t
            for t in list(_kick_tasks)
            if not t.done() and t.get_loop() is loop
        ]
        if live:
            await asyncio.gather(*live, return_exceptions=True)
        settled = True
        for jid in ids:
            status = await _job_status_via(factory, jid)
            if status == "pending":
                settled = False
                async with factory() as session:
                    await process_job(session, job_id=jid, llm=llm, sender=sender)
                status = await _job_status_via(factory, jid)
            final[jid] = status
            if status in ("pending", "processing"):
                settled = False
        if settled:
            break
    return final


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


async def _check_daily_cap_and_pending_discount(
    db: AsyncSession, *, customer_id: int, conversation_id: int, now: datetime
) -> tuple[bool, bool]:
    """Daily cap + pending-discount maujoodgi, ek hi statement.

    Latency pack 4: pehle cap upsert (1 chakkar) aur baad me
    approval precheck ki recent-approvals query (1 chakkar) alag
    jaati thi, jabki zyadaatar turn par pending approval hota hi
    nahi. Ek CTE dono sach laata hai: cap count aur ye ki recent
    10 approvals me koi pending discount hai ya nahi (wahi
    paribhasha jo get_pending_discount_approval use karta hai).
    Pending ho to precheck asal object taaza padhta hai; na ho
    to uski query hi nahi jaati. Cap ka sach wahi hai — AI band /
    human pause wale turn yahan tak aate hi nahi, isliye un par
    cap ab bhi nahi badhta.
    """
    day_key = f"cust_daily:{customer_id}:{now.date().isoformat()}"
    row = (
        await db.execute(
            text(
                """
                WITH cap AS (
                    INSERT INTO rate_limit_counters (key, window_start, count, updated_at)
                    VALUES (:key, :now, 1, :now)
                    ON CONFLICT (key) DO UPDATE SET
                        count = rate_limit_counters.count + 1,
                        updated_at = :now
                    RETURNING count
                ), recent AS (
                    SELECT action, status FROM approvals
                    WHERE conversation_id = :cid
                    ORDER BY created_at DESC, id DESC
                    LIMIT 10
                )
                SELECT (SELECT count FROM cap) AS cap_count,
                       EXISTS (
                           SELECT 1 FROM recent
                           WHERE status = 'pending'
                             AND action->>'type' = 'discount'
                       ) AS has_pending_discount
                """
            ),
            {"key": day_key, "now": now, "cid": int(conversation_id)},
        )
    ).first()
    cap_ok = int(row[0]) <= DAILY_CUSTOMER_CAP
    return cap_ok, bool(row[1])


async def _record_failed_outbound(
    db: AsyncSession,
    *,
    conversation_id: int,
    body: str | None,
    msg_type: str,
    job_id: int | None = None,
) -> None:
    """Send fail ka outbound record: status='failed' wali Message row (WS-E).

    Pehle send fail par koi outbound row nahi banti thi — owner ko
    dashboard me dikhta hi nahi tha ki jawab gaya hi nahi, sirf job
    failed hota tha. Row yahin commit hoti hai kyunki upar wala
    handler (worker/admin) exception par rollback karta hai; bina
    commit ke row bhi rollback ho jati. Rollback pehle: send se
    pehle ke uncommitted badlav (jaise _store_last_list) purane
    behaviour ki tarah discard rahen — jo list customer ko gayi hi
    nahi, us par typed number nahi lagna chahiye. Ye helper kabhi
    raise nahi karta: record fail ho to asal send exception hi
    upar jayega (job fail behaviour purana hi hai).
    """
    try:
        await db.rollback()
        db.add(
            Message(
                conversation_id=conversation_id,
                direction="out",
                type=msg_type,
                body=body,
                status="failed",
            )
        )
        await db.commit()
    except Exception as exc:
        print(
            f"job_id={job_id} failed-outbound record fail {type(exc).__name__}",
            flush=True,
        )
        try:
            await db.rollback()
        except Exception:
            pass


async def _conversation_message_watermark(
    db: AsyncSession, conversation_id: int
) -> int:
    """Conversation ka sabse bada message id — fail-notify ka nishan.

    Job process hone se pehle ye watermark pakad lo; baad me isse
    bada failed outbound mile to matlab is turn me send fail hua
    aur failed Message row ban chuki hai (uska delivery listener
    khud notification bana deta hai).
    """
    value = (
        await db.execute(
            text(
                "SELECT COALESCE(MAX(id), 0) FROM messages "
                "WHERE conversation_id = :cid"
            ),
            {"cid": int(conversation_id)},
        )
    ).scalar()
    return int(value or 0)


async def _maybe_notify_job_failed(
    db: AsyncSession,
    *,
    business_id: int | None,
    conversation_id: int | None,
    after_message_id: int,
    detail: str,
    job_id: int | None = None,
) -> bool:
    """P10: job fail par owner notification — sirf jab zaroori ho.

    Send fail par _record_failed_outbound status='failed' wali
    Message row banata hai aur models.py ka delivery listener usi
    par notification bana deta hai. Isliye yahan pehle dekho ki
    watermark ke baad koi failed outbound row bani hai ya nahi:
    bani ho to chup raho (dobara notification nahi), na bani ho
    (processing crash, claim fail) to notify_job_failed bulao.
    Test conversation par bhi chup (F-5 — listener wala hi niyam).
    Notification savepoint me hai: notification fail ho jaye to
    job ki fail-marking kabhi nahi rukegi. Commit caller ka hai.
    """
    if not business_id:
        print(
            f"job_id={job_id} job-fail notification skip — business nahi mila",
            flush=True,
        )
        return False
    try:
        # Jaanch + notification dono savepoint me: kuch bhi fail ho
        # to sirf savepoint rollback hoga, bahari fail-marking
        # transaction saaf rahega.
        async with db.begin_nested():
            if conversation_id:
                is_test = (
                    await db.execute(
                        text(
                            "SELECT is_test FROM conversations "
                            "WHERE id = :cid"
                        ),
                        {"cid": int(conversation_id)},
                    )
                ).scalar_one_or_none()
                if is_test:
                    return False
                failed_row = (
                    await db.execute(
                        text(
                            "SELECT 1 FROM messages "
                            "WHERE conversation_id = :cid "
                            "AND direction = 'out' AND status = 'failed' "
                            "AND id > :after LIMIT 1"
                        ),
                        {
                            "cid": int(conversation_id),
                            "after": int(after_message_id or 0),
                        },
                    )
                ).first()
                if failed_row is not None:
                    # Delivery listener pehle hi notification bana
                    # chuka hai — dusra mat banao.
                    return False
            await notify_job_failed(
                db, business_id=int(business_id), detail=detail
            )
        return True
    except Exception as exc:
        print(
            f"job_id={job_id} job-fail notification fail "
            f"{type(exc).__name__}",
            flush=True,
        )
        return False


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
    voice_res: Any = None
    try:
        if tts_res.is_voice_note:
            send_voice = getattr(sender, "send_voice", None)
            if send_voice is not None:
                voice_res = await send_voice(wa_id, tts_res.audio_bytes)
            else:
                voice_res = await sender.send_audio(wa_id, tts_res.audio_bytes)
        else:
            voice_res = await sender.send_audio(wa_id, tts_res.audio_bytes)
    except Exception as exc:
        print(f"job_id={job_id} wa_send_voice fail error_class={type(exc).__name__} (text already sent)", flush=True)
        # WS-E: voice send fail ka record. Yahan commit/rollback
        # nahi — text wali Message row abhi uncommitted hai aur
        # caller ke commit me dono rows saath jayengi.
        db.add(
            Message(
                conversation_id=conversation.id,
                direction="out",
                type="audio",
                body=reply_text,
                status="failed",
            )
        )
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
            # WS-E: Meta ka asal wamid — webhook status UPDATE isi
            # par match karega. Fake/dry-run sender par None.
            wa_message_id=extract_wa_message_id(voice_res),
            direction="out",
            type="audio",
            body=reply_text,
            status="sent",
        )
    )
    return True


def _page_sections(
    items: list[dict[str, Any]],
    *,
    page: int,
    kind: str,
    section_title: str,
    lang: str | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], bool]:
    """Ek page ke sections banao (G11): 9 rows + "Aur ..." row.

    Return (sections, page_items, has_more). 10 ya kam items hon to
    ek hi page me sab rows (koi pagination row nahi) — purana
    behaviour bilkul waisa hi. G2 (2026-12-21): customer ko
    "slots" jargon ki jagah "Aur samay" dikhta hai; row id wahi
    rehta hai taaki tap mapping na toote.
    """
    if len(items) <= 10:
        return [{"title": section_title, "rows": list(items)}], list(items), False
    page = max(0, int(page))
    page_items = list(items[page * LIST_PAGE_SIZE:(page + 1) * LIST_PAGE_SIZE])
    has_more = len(items) > (page + 1) * LIST_PAGE_SIZE
    rows = list(page_items)
    if has_more:
        _aur = {
            "slot": (
                build_slot_page_row_id(page + 1),
                _lt(lang, "more_slots_row"),
                _lt(lang, "more_slots_row_desc"),
            ),
            "service": (
                build_service_page_row_id(page + 1),
                _lt(lang, "more_services_row"),
                _lt(lang, "more_services_row_desc"),
            ),
            "booking": (
                f"booking_page_{page + 1}",
                _lt(lang, "more_bookings_row"),
                _lt(lang, "more_bookings_row_desc"),
            ),
            "staff": (
                f"staff_page_{page + 1}",
                _lt(lang, "more_options_row"),
                _lt(lang, "more_options_row_desc"),
            ),
        }.get(kind)
        if _aur is not None:
            rows.append({"id": _aur[0], "title": _aur[1], "description": _aur[2]})
    return [{"title": section_title, "rows": rows}], page_items, has_more


def _slot_list_full(
    pending_offer: dict[str, Any] | None,
    *,
    announcement: str | None = None,
    include_card: bool = True,
) -> tuple[str, list[dict[str, Any]], str] | None:
    """Poori slot list (body, saare items, section title) — G11.

    Returns None when the offer should keep the existing presentation
    (fewer than 2 slots -> Haan/Nahi buttons). Every number shown comes
    from pending_offer, which the offer builders filled from check_slots
    + the Service row — never from the LLM — so the list stays
    grounding/price-safe by construction.

    G1 (2026-12-21): discount khabar + card + slots EK hi message me
    jate hain. ``announcement`` (nodes ke reply ki Badhaai lead)
    card ke upar judti hai; caller ne pehle se khabar bhej di ho to
    ``include_card=False`` par sirf slots header jata hai — khabar
    aur card do baar kabhi nahi.
    P7: har row ka id usi staff ka hai jis ka wo slot hai
    (pending_offer.slot_staff); purane offer par staff_id fallback.
    P4: body customer ki bhasha me (pending_offer.lang).
    """
    if not pending_offer:
        return None
    slots = list(pending_offer.get("slots") or [])
    staff_id = pending_offer.get("staff_id")
    if len(slots) < 2 or staff_id is None:
        return None
    lang = normalize_language(pending_offer.get("lang"))
    slot_staff = pending_offer.get("slot_staff") or {}
    human_date = str(pending_offer.get("human_date") or "")
    service_name = str(pending_offer.get("service_name") or "")
    price = str(pending_offer.get("price_inr") or "")
    items: list[dict[str, Any]] = []
    for iso in slots:
        try:
            dt = datetime.fromisoformat(iso)
        except ValueError:
            continue
        # P7 FixFull: row id = slot ke asal staff ka id, offer ke
        # ek staff ka nahi — tap par booking usi staff ko jayegi
        # jis ka slot customer ne chuna. Map ki keys IST isoformat
        # hain (nodes._slot_staff_map); offer iso UTC bhi ho sakta
        # hai, isliye IST roop bhi try karo.
        _ist_iso = (
            dt.astimezone(IST).isoformat()
            if dt.tzinfo
            else dt.replace(tzinfo=IST).isoformat()
        )
        row_staff = (
            slot_staff.get(iso)
            or slot_staff.get(dt.isoformat())
            or slot_staff.get(_ist_iso)
            or staff_id
        )
        items.append(
            {
                "id": build_slot_row_id(dt, int(row_staff)),
                # Fix18: title hamesha IST wall time (row id bhi IST hai).
                # dt UTC-aware ho to seedha strftime UTC samay dikhata tha
                # aur typed-number ka user_text bhi galat samay ban jata.
                "title": (dt.astimezone(IST) if dt.tzinfo else dt).strftime("%I:%M %p").lstrip("0"),
                "description": f"{human_date} · {service_name} · ₹{price}",
            }
        )
    if len(items) < 2:
        return None
    # Bold lives in the body only: Meta renders list row/section titles
    # as plain text (asterisks would show literally there).
    body = _lt(
        lang, "slot_offer_header", date=human_date, name=service_name, price=f"₹{price}"
    )
    # Discount Card (Resolve-Requeue fix): pending_offer me discount
    # fields hon to list body me pehle poora card dikhao — Total,
    # Discount, Actual — taaki slot chunne se pehle keemat saaf ho.
    _live = pending_offer.get("live_price_inr")
    _disc = pending_offer.get("discount_inr")
    _final = pending_offer.get("final_price_inr")
    if include_card and _live is not None and _disc is not None and _final is not None:
        body = _lt(
            lang,
            "slot_offer_header_discount",
            date=human_date,
            name=service_name,
            price=f"₹{price}",
            live=f"₹{_live}",
            discount=_disc,
            final=f"₹{_final}",
        )
        if announcement:
            body = f"{announcement.strip()}\n{body}"
    # Slot-taken wajah (nodes list_lead): pehle ye list body me
    # aati hi nahi thi — customer ko pata hi nahi chalta tha ki
    # maanga gaya slot bhar gaya hai. Kram: khabar pehle, phir
    # slot-taken wajah, phir card/slots.
    _list_lead = str(pending_offer.get("list_lead") or "").strip()
    if _list_lead:
        if announcement and body.startswith(announcement.strip()):
            body = (
                f"{announcement.strip()}\n{_list_lead} "
                + body[len(announcement.strip()):].lstrip("\n")
            )
        else:
            body = f"{_list_lead} {body}"
    if len(items) > 10:
        # G11 pagination: "Aur samay" row agla page kholta hai; time
        # likh kar bhejna bhi chalta hai (typed-time matcher). G2:
        # line chhoti aur customer ke shabdon me.
        body += _lt(lang, "more_slots_hint")
    return body, items, truncate_list_title(human_date, 24)


def _paged_list_body(
    body: str, *, kind: str, page: int, lang: str | None = None
) -> str:
    """UX fix 2 + G2: agle page ka header pehle page se alag dikhe.

    Pehle har page par wahi body jata tha — customer ko lagta tha
    wahi message repeat ho gaya (phone proof 2026-12-20). G2
    (2026-12-21): "(page 2)" jargon customer ko kabhi nahi dikhega
    — slot list par "baaki samay" lagta hai, baaki kinds par
    "aur ... neeche hain" wali saaf line. Page 0 ka body waisa hi
    rehta hai.
    """
    if page <= 0:
        return body
    lang = normalize_language(lang)
    if kind == "slot":
        _more = _lt(lang, "more_times_header")
        for _phrase in ("ke available slots", "Available times", "उपलब्ध समय"):
            if _phrase in body:
                return body.replace(_phrase, _more, 1)
        return body + _lt(lang, "more_suffix", word="samay" if lang == "hinglish" else "times" if lang == "en" else "समय")
    _word = {
        "service": "services",
        "booking": "bookings",
        "staff": "options",
    }.get(kind, "options")
    return body + _lt(lang, "more_suffix", word=_word)


def _slot_list_payload(
    pending_offer: dict[str, Any] | None,
    page: int = 0,
) -> tuple[str, list[dict[str, Any]]] | None:
    """M6 Step 1 + G11: ek page ka list payload (body+sections)."""
    full = _slot_list_full(pending_offer)
    if full is None:
        return None
    body, items, section_title = full
    _lang = normalize_language((pending_offer or {}).get("lang"))
    sections, _page_items, _has_more = _page_sections(
        items, page=page, kind="slot", section_title=section_title, lang=_lang
    )
    return _paged_list_body(body, kind="slot", page=page, lang=_lang), sections


def _service_list_full(
    pending_booking_context: dict[str, Any] | None,
    reply_text: str,
) -> tuple[str, list[dict[str, Any]], str] | None:
    """Poori service list (body, saare items, section title) — G11.

    Rows sirf pending_booking_context ke services snapshot se bante
    hain (live services table se bhara gaya tha) — LLM ka koi number
    yahan nahi aata. Lamba naam "…" ke saath kata jata hai; row id
    service_<id> stable rehta hai isliye tap mapping kabhi nahi
    tootta.
    """
    if not pending_booking_context:
        return None
    services = list(pending_booking_context.get("services") or [])
    if not services:
        return None
    items: list[dict[str, Any]] = []
    for svc in services:
        name = truncate_list_title(str(svc.get("name") or ""), 24)
        if not name:
            continue
        # F-7 add-on loop ki pseudo row ("Bas, aage badho", id 0):
        # row id service_0 rakho taaki tap service_tap_id se nodes
        # tak pahunche (nodes service_0 ko done maanta hai); price
        # description ispar nahi lagti.
        if int(svc.get("id") or 0) == 0 or str(svc.get("row_id") or "") == "addon_done":
            items.append(
                {
                    "id": build_service_row_id(0),
                    "title": name,
                    "description": "Itna hi — aage badhein",
                }
            )
            continue
        desc = f"₹{svc.get('price_inr')} · {svc.get('duration_min')} min"[:72]
        items.append(
            {
                "id": build_service_row_id(int(svc["id"])),
                "title": name,
                "description": desc,
            }
        )
    if not items:
        return None
    human_date = str(pending_booking_context.get("human_date") or "")
    title = truncate_list_title(human_date or "Services", 24)
    return reply_text, items, title


def _service_list_payload(
    pending_booking_context: dict[str, Any] | None,
    reply_text: str,
    page: int = 0,
) -> tuple[str, list[dict[str, Any]]] | None:
    """Service picker list ka ek page (Slot/Service Picker + G11)."""
    full = _service_list_full(pending_booking_context, reply_text)
    if full is None:
        return None
    body, items, section_title = full
    sections, _page_items, _has_more = _page_sections(
        items, page=page, kind="service", section_title=section_title
    )
    return body, sections


def _numbered_fallback_text(
    *,
    kind: str,
    body: str,
    items: list[dict[str, Any]],
    page: int = 0,
    lang: str | None = None,
) -> str:
    """List send fail ho to numbered text (G11/W07).

    Customer number likh kar choose kar sakta hai — worker typed
    number ko wahi tap samajhta hai. Numbers sirf items (server
    data) se aate hain. G2: "slots" jargon ki jagah "samay".
    """
    _sections, page_items, has_more = _page_sections(
        items, page=page, kind=kind, section_title="", lang=lang
    )
    lines = [body]
    for i, it in enumerate(page_items, start=1):
        desc = str(it.get("description") or "")
        lines.append(f"{i}) {it.get('title')}" + (f" — {desc}" if desc else ""))
    if has_more:
        lines.append(
            _lt(
                lang,
                {
                    "slot": "numbered_more",
                    "service": "numbered_more_service",
                    "booking": "numbered_more_booking",
                    "staff": "numbered_more_staff",
                }.get(kind, "numbered_more"),
            )
        )
    lines.append(
        _lt(
            lang,
            {
                "slot": "numbered_pick_slot",
                "service": "numbered_pick_service",
                "booking": "numbered_pick_booking",
                "staff": "numbered_pick_staff",
            }.get(kind, "numbered_pick"),
        )
    )
    return "\n".join(lines)


def _store_last_list(
    customer: Customer,
    *,
    kind: str,
    body: str,
    items: list[dict[str, Any]],
    section_title: str,
    button_text: str,
    page: int,
    now: datetime,
    lang: str | None = None,
) -> None:
    """Last-shown list customer preferences me rakho (G11).

    Typed number ("2") aur "Aur samay" tap isi se resolve hote hain.
    JSONB me hai — koi migration nahi. Naya list aate hi purana
    badal jata hai; non-list jawab par worker ise saaf kar deta hai
    taaki purana number naye context me na lage.
    """
    prefs = dict(customer.preferences or {})
    prefs["last_list"] = {
        "kind": kind,
        "items": items,
        "page": int(page),
        "body": body,
        "section_title": section_title,
        "button_text": button_text,
        "lang": normalize_language(lang),
        "shown_at": now.isoformat(),
    }
    customer.preferences = prefs


def _clear_last_list(customer: Customer) -> None:
    prefs = dict(customer.preferences or {})
    if "last_list" in prefs:
        prefs.pop("last_list", None)
        customer.preferences = prefs


def _fresh_last_list(customer: Customer, now: datetime) -> dict[str, Any] | None:
    stored = (customer.preferences or {}).get("last_list")
    if not isinstance(stored, dict) or not stored.get("items"):
        return None
    try:
        shown_at = datetime.fromisoformat(str(stored.get("shown_at")))
    except (TypeError, ValueError):
        return None
    if shown_at.tzinfo is None:
        shown_at = shown_at.replace(tzinfo=timezone.utc)
    if now - shown_at > LAST_LIST_TTL:
        return None
    return stored


def _store_last_confirm_card(
    customer: Customer,
    *,
    tool_name: str,
    appointment_id: Any,
    now: datetime,
) -> None:
    """Cancel/reschedule confirm card ka nishan preferences me.

    86-fix Group 3: discount approval pending rehte dusri
    booking ka cancel card khula ho to typed "haan" usi card ka
    jawab hai. Worker precheck ko ye sach chahiye, warna wo
    waiting reply dekar agent turn rok deta tha aur booking
    cancel hoti hi nahi thi. Nishan sirf taaza card par banta/
    badalta hai; purana nishan TTL ke baad bekaar hai aur
    agent turn par supervisor checkpoint se asal faisla karega
    (card na ho to approval_wait hi milega, write kabhi nahi).
    """
    prefs = dict(customer.preferences or {})
    prefs["last_confirm_card"] = {
        "tool_name": str(tool_name),
        "appointment_id": appointment_id,
        "shown_at": now.isoformat(),
    }
    customer.preferences = prefs


def _fresh_last_confirm_card(
    customer: Customer, now: datetime
) -> dict[str, Any] | None:
    stored = (customer.preferences or {}).get("last_confirm_card")
    if not isinstance(stored, dict):
        return None
    if str(stored.get("tool_name") or "") not in (
        "cancel_appointment",
        "reschedule_appointment",
    ):
        return None
    try:
        shown_at = datetime.fromisoformat(str(stored.get("shown_at")))
    except (TypeError, ValueError):
        return None
    if shown_at.tzinfo is None:
        shown_at = shown_at.replace(tzinfo=timezone.utc)
    if now - shown_at > LAST_LIST_TTL:
        return None
    return stored


async def _send_list_page(
    db: AsyncSession,
    *,
    sender: WhatsAppSender,
    customer: Customer,
    conversation: Conversation,
    stored: dict[str, Any],
    page: int,
    now: datetime,
    job_id: int | None = None,
    body_override: str | None = None,
    already_fresh: bool = False,
) -> bool:
    """Stored list ka ek page bhejo (G11 pagination / media resend).

    List fail ho to numbered text fallback jata hai — customer kabhi
    dead-end par nahi rukta. Message row + last_list update yahin
    commit hota hai.
    """
    # Fix38: caller aksar commit ke turant baad yahan aata hai —
    # expired customer/conversation attributes (wa_id) MissingGreenlet
    # dete the. Pehle refresh, phir plain values pakdo.
    # Latency pack: caller ne abhi refresh kiya ho to dobara
    # wahi do Neon chakkar nahi (already_fresh sirf wahi caller
    # deta hai jisne turant pehle refresh kiya ho).
    if not already_fresh:
        await _refresh_rows(db, customer, conversation)
    wa_id = customer.wa_id
    conversation_id = int(conversation.id)
    kind = str(stored.get("kind") or "slot")
    items = list(stored.get("items") or [])
    _lang = normalize_language(stored.get("lang"))
    body = body_override or _paged_list_body(
        str(stored.get("body") or ""), kind=kind, page=page, lang=_lang
    )
    sections, _page_items, _has_more = _page_sections(
        items,
        page=page,
        kind=kind,
        section_title=str(stored.get("section_title") or ""),
        lang=_lang,
    )
    send_list = getattr(sender, "send_list_message", None)
    sent_body = body
    sent_interactive = False
    sent_wa_message_id: str | None = None
    if send_list is not None:
        try:
            res = await send_list(
                wa_id,
                body,
                str(stored.get("button_text") or _lt(_lang, "see_btn")),
                sections,
            )
        except Exception as exc:
            res = {"ok": False, "error": type(exc).__name__}
        if isinstance(res, dict) and res.get("ok"):
            sent_interactive = True
            sent_wa_message_id = extract_wa_message_id(res)
    if not sent_interactive:
        sent_body = _numbered_fallback_text(
            kind=kind, body=body, items=items, page=page, lang=_lang
        )
        try:
            _text_res = await sender.send_text(wa_id, sent_body)
        except Exception:
            await _record_failed_outbound(
                db,
                conversation_id=conversation_id,
                body=sent_body,
                msg_type="text",
                job_id=job_id,
            )
            raise
        sent_wa_message_id = extract_wa_message_id(_text_res)
    db.add(
        Message(
            conversation_id=conversation_id,
            wa_message_id=sent_wa_message_id,
            direction="out",
            type="interactive" if sent_interactive else "text",
            body=sent_body,
            status="sent",
        )
    )
    _store_last_list(
        customer,
        kind=kind,
        body=str(stored.get("body") or body),
        items=items,
        section_title=str(stored.get("section_title") or ""),
        button_text=str(stored.get("button_text") or _lt(_lang, "see_btn")),
        page=page,
        now=now,
        lang=_lang,
    )
    await _mark_job_reply_sent(db, job_id)
    await db.commit()
    print(
        f"job_id={job_id} send list page kind={kind} page={page} "
        f"interactive={sent_interactive}",
        flush=True,
    )
    return True


_ANNOUNCE_MARKERS = ("Badhaai ho", "Good news", "बधाई हो")


def _discount_announcement(
    reply_text: str,
    pending_offer: dict[str, Any] | None,
    discount_context: dict[str, Any] | None,
) -> tuple[str | None, int | None]:
    """Is reply me discount khabar (Badhaai lead) hai kya — G1.

    Return (announcement_line, discount_inr). Announcement nodes ke
    reply ki pehli line hai (server-side wording, yahan invent
    nahi hoti); discount amount pending_offer/discount_context ke
    server numbers se aata hai.
    """
    text = (reply_text or "").lstrip()
    announcement = None
    for marker in _ANNOUNCE_MARKERS:
        if text.startswith(marker):
            # Pehla vaakya hi khabar hai ("... approve kar diya hai.").
            head = text.split("\n", 1)[0]
            for sep in (". ", "। "):
                if sep in head:
                    head = head.split(sep, 1)[0] + sep.strip()
                    break
            announcement = head.strip()
            break
    discount = None
    for src in (pending_offer or {}, discount_context or {}):
        raw = src.get("discount_inr")
        if raw is not None:
            try:
                discount = int(raw)
            except (TypeError, ValueError):
                discount = None
            break
    return announcement, discount


async def _discount_already_announced(
    db: AsyncSession, *, conversation_id: int, discount_inr: int | None
) -> bool:
    """G1: yahi discount khabar abhi-abhi ja chuki hai kya?

    Approval resume par admin raasta pehle ek khabar-text bhejta
    tha aur phir worker send wahi Badhaai lead + card dobara bhej
    deta tha — customer ko price message aur card do baar milta
    tha. Yahan aakhri outbound message check hota hai: wahi
    khabar (marker + wahi ₹amount) pehle se gayi ho to is turn ka
    send sirf slots/confirm bhejega, khabar+card dobara nahi.
    Ek turn = ek khabar, ek card.
    """
    if discount_inr is None:
        return False
    last = (
        await db.execute(
            select(Message)
            .where(
                Message.conversation_id == conversation_id,
                Message.direction == "out",
            )
            .order_by(Message.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if last is None or not last.body:
        return False
    body = str(last.body)
    if f"₹{int(discount_inr)}" not in body:
        return False
    return any(marker in body for marker in _ANNOUNCE_MARKERS)


def _strip_discount_announcement(reply_text: str) -> str:
    """Reply se Badhaai lead + discount card hatao (G1 dedupe).

    Card ki aakhri line ("Actual price: ...") tak ka hissa khabar
    hai; uske baad ka offer/confirm text asal jawab hai. Card na
    ho to sirf pehla khabar-vaakya hatega.
    """
    text = reply_text or ""
    for marker in ("Actual price:", "असली कीमत:"):
        idx = text.find(marker)
        if idx >= 0:
            line_end = text.find("\n", idx)
            return text[line_end + 1:].lstrip() if line_end >= 0 else ""
    stripped = text.lstrip()
    for marker in _ANNOUNCE_MARKERS:
        if stripped.startswith(marker):
            for sep in (". ", "। "):
                pos = stripped.find(sep)
                if pos >= 0:
                    return stripped[pos + len(sep):].lstrip()
            return ""
    return text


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
    pending_booking_context: dict[str, Any] | None = None,
    pending_approval: dict[str, Any] | None = None,
    discount_context: dict[str, Any] | None = None,
    already_fresh: bool = False,
    business_settings: dict[str, Any] | None = None,
) -> None:
    # Fix38: ye function aksar commit/rollback ke turant baad bulta
    # hai (agent turn, opt-out, media). Expired attributes
    # (last_inbound_at, wa_id, preferences) seedha padhne par
    # MissingGreenlet aata tha aur job 'failed' ho jata tha. Pehle
    # refresh, phir plain values; baaki function sirf wahi use karta
    # hai. _store_last_list/_clear_last_list ke liye customer object
    # refresh ke baad taaza hai.
    # Latency pack 3: already_fresh asal me maano — pehle caller
    # refresh karke bhi yahan do query dobara jaati thi (param
    # tha, istemal nahi tha). Caller turant pehle refresh karta
    # hai, beech me commit nahi.
    if not already_fresh:
        await _refresh_rows(db, customer, conversation)
    wa_id = customer.wa_id
    customer_id = int(customer.id)
    conversation_id = int(conversation.id)
    if not is_window_open(conversation.last_inbound_at, now):
        # M6 Step 6: pehle yahan window_violation log karke message
        # gir jata tha aur dashboard template intezaar ka jhootha
        # vaada karta tha (List A). Ab reply asal delivery queue me
        # jata hai — window khulte hi free-form, warna approved
        # template lagte hi template se jayega. Opted-out customer
        # ka marketing-scope reply queue bhi nahi hoga.
        db.add(
            SecurityEvent(
                business_id=business_id,
                customer_id=customer_id,
                event_type="window_violation",
                severity="medium",
                payload_hash=hashlib.sha256(reply_text.encode("utf-8")).hexdigest()[:16],
                details={"conversation_id": conversation_id},
            )
        )
        if not bool(getattr(customer, "opted_out", False)):
            try:
                from app.services.delivery import enqueue_template_message

                await enqueue_template_message(
                    db,
                    business_id=business_id,
                    customer_id=customer_id,
                    conversation_id=conversation_id,
                    body=reply_text,
                    now=now,
                )
            except Exception as exc:  # queue fail ho to job na gire
                print(
                    f"template queue fail customer_id={customer_id} "
                    f"{type(exc).__name__}",
                    flush=True,
                )
        # Queue me gaya reply bhi "gaya" hai — job yahin done
        # mark karo warna crash par dobara queue hoga.
        await _mark_job_reply_sent(db, job_id)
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
    sent_fallback_text = False
    sent_body = reply_text
    list_stored = False
    # WS-E: jo send asal me gaya, usi ke Meta response ka wamid.
    # Ek turn me ek hi successful send hota hai (list/buttons/text
    # raaste paraspar exclusive hain; fail wala raasta fallback
    # text se badal jata hai) — isliye ek hi variable kaafi hai.
    sent_wa_message_id: str | None = None
    # P4: is turn ki bhasha pending state se (nodes builders
    # pending_offer.lang rakhte hain); na mile to Hinglish default.
    _lang = normalize_language(
        (pending_offer or {}).get("lang")
        or (pending_order or {}).get("lang")
        or (pending_booking_context or {}).get("lang")
    )
    # G1: discount khabar ek hi baar. Khabar is reply me ho aur
    # aakhri outbound me wahi khabar pehle se gayi ho (approval
    # resume ka alag khabar-text), to yahan khabar+card dobara
    # nahi jayega — sirf slots/confirm jayega. Khabar pehle na
    # gayi ho to slot list ke ek hi message me khabar+card+slots
    # jayenge (announcement _slot_list_full ko jata hai).
    _announcement, _ann_discount = _discount_announcement(
        reply_text, pending_offer, discount_context
    )
    _announced_already = False
    if _announcement is not None:
        _announced_already = await _discount_already_announced(
            db, conversation_id=conversation_id, discount_inr=_ann_discount
        )
        if _announced_already:
            # Slot list raaste par list body khabar ke bina jata
            # hai; confirm/text raaste par reply_text se khabar+
            # card hat jata hai. Dono me khabar sirf ek baar.
            reply_text = _strip_discount_announcement(reply_text)
            sent_body = reply_text
    if reply_kind == "service_list":
        svc_full = _service_list_full(pending_booking_context, reply_text)
        send_list = getattr(sender, "send_list_message", None)
        if svc_full is not None and send_list is not None:
            svc_body, svc_items, svc_title = svc_full
            # Step 7 memory sujhaav: toggle ON ho aur pasandeeda
            # service is list me ho to wahi pehle + ek sujhaav line.
            # Kram hi badalta hai — price row me live table se pehle
            # se hai, memory se rakam kabhi nahi aati. Toggle band
            # ho to list bilkul purani tarah jati hai.
            # Bas-loop fix (31 Dec screenshot): sujhaav line sirf
            # pehli service list par — add-on loop (addon_choice)
            # ki har list par "Pichhli baar..." line repeat hoti thi.
            _mem = None
            if (pending_booking_context or {}).get("kind") != "addon_choice":
                try:
                    _mem = read_memory(
                        customer.preferences,
                        (business_settings if business_settings is not None else await _business_settings_fresh(db, business_id)),
                    )
                except Exception:
                    _mem = None
            _pref_svc = (_mem or {}).get("preferred_service") or {}
            if _pref_svc.get("id"):
                _reordered = preferred_first(
                    svc_items,
                    preferred_id=_pref_svc.get("id"),
                    id_prefix="service_",
                )
                if _reordered != svc_items:
                    svc_items = _reordered
                    _line = suggestion_line(
                        _lang, kind="service", name=_pref_svc.get("name")
                    )
                    if _line:
                        svc_body = f"{_line}\n{svc_body}"
            # Flows multi-select (27 Dec): service picker par list
            # ki jagah CheckboxGroup Flow — customer 1-3 services
            # ek saath chunta hai. Sirf tab jab env on + flow_id
            # set (per-business settings override pehle) + services
            # 1-20 + picker context ho (add-on loop list hi rahegi).
            # Flow fail ho to neeche purani list/add-on raasta
            # waisa hi chalega — customer kabhi dead-end par nahi.
            _flow_sent = False
            _pctx_send = pending_booking_context or {}
            if _pctx_send.get("kind") == "service_picker":
                try:
                    _settings_send = get_settings()
                    _biz_settings_send = (
                        business_settings
                        if business_settings is not None
                        else await _business_settings_fresh(db, business_id)
                    )
                    _flow_enabled = _biz_settings_send.get("flow_enabled")
                    if not isinstance(_flow_enabled, bool):
                        _flow_enabled = bool(
                            getattr(_settings_send, "wa_flow_enabled", False)
                        )
                    _flow_id = str(
                        _biz_settings_send.get("flow_id")
                        or getattr(_settings_send, "wa_flow_id", "")
                        or ""
                    ).strip()
                    _flow_data = build_flow_services_data(svc_items)
                    _send_flow = getattr(sender, "send_flow_message", None)
                    if (
                        _flow_enabled
                        and _flow_id
                        and 1 <= len(_flow_data) <= 20
                        and _send_flow is not None
                    ):
                        _flow_token = make_flow_token(
                            _settings_send.wa_app_secret,
                            business_id=business_id,
                            customer_id=customer_id,
                            date_iso=_pctx_send.get("date_iso"),
                            time_cand=_pctx_send.get("time_cand"),
                            now_ts=int(now.timestamp()),
                        )
                        if _flow_token:
                            _flow_body = flow_body_text(svc_body)
                            _flow_res = await _send_flow(
                                wa_id,
                                _flow_body,
                                flow_id=_flow_id,
                                flow_cta=FLOW_CTA_TEXT,
                                flow_token=_flow_token,
                                services_data=_flow_data,
                                mode=str(
                                    getattr(_settings_send, "wa_flow_mode", "draft")
                                    or "draft"
                                ),
                            )
                            if isinstance(_flow_res, dict) and _flow_res.get("ok"):
                                _flow_sent = True
                                sent_interactive = True
                                sent_body = _flow_body
                                sent_wa_message_id = extract_wa_message_id(_flow_res)
                                print(
                                    f"job_id={job_id} send service flow ok options={len(_flow_data)}",
                                    flush=True,
                                )
                            else:
                                print(
                                    f"job_id={job_id} send service flow fail -> list fallback",
                                    flush=True,
                                )
                except Exception as exc:  # Flow galti list ko na roke
                    print(
                        f"job_id={job_id} flow send skip {type(exc).__name__}",
                        flush=True,
                    )
            svc_sections, _pi, _hm = _page_sections(
                svc_items, page=0, kind="service", section_title=svc_title, lang=_lang
            )
            svc_res = {"ok": False, "error": "flow_sent"} if _flow_sent else None
            if not _flow_sent:
                try:
                    svc_res = await send_list(wa_id, svc_body, _lt(_lang, "services_btn"), svc_sections)
                except Exception as exc:
                    svc_res = {"ok": False, "error": type(exc).__name__}
            if _flow_sent:
                pass
            elif isinstance(svc_res, dict) and svc_res.get("ok"):
                sent_interactive = True
                sent_body = svc_body
                sent_wa_message_id = extract_wa_message_id(svc_res)
                print(f"job_id={job_id} send service list ok rows={len(svc_sections[0]['rows'])}", flush=True)
            else:
                # G11: list fail -> numbered text; typed number chalega.
                print(f"job_id={job_id} send service list fail -> numbered fallback", flush=True)
                sent_body = _numbered_fallback_text(
                    kind="service", body=svc_body, items=svc_items, page=0, lang=_lang
                )
                try:
                    _svc_text_res = await sender.send_text(wa_id, sent_body)
                except Exception:
                    await _record_failed_outbound(
                        db,
                        conversation_id=conversation_id,
                        body=sent_body,
                        msg_type="text",
                        job_id=job_id,
                    )
                    raise
                sent_wa_message_id = extract_wa_message_id(_svc_text_res)
                sent_fallback_text = True
            _store_last_list(
                customer,
                kind="service",
                body=svc_body,
                items=svc_items,
                section_title=svc_title,
                button_text=_lt(_lang, "services_btn"),
                page=0,
                now=now,
                lang=_lang,
            )
            list_stored = True
    if reply_kind == "time_choice" and pending_offer:
        choices = [str(c) for c in (pending_offer.get("time_choices") or [])][:3]
        if choices:
            try:
                _time_res = await sender.send_interactive_buttons(
                    wa_id,
                    reply_text,
                    [(f"time_{i}", label[:20]) for i, label in enumerate(choices)],
                )
                sent_interactive = True
                sent_wa_message_id = extract_wa_message_id(_time_res)
            except Exception as exc:
                print(f"send fail time choice {type(exc).__name__}", flush=True)
                await _record_failed_outbound(
                    db,
                    conversation_id=conversation_id,
                    body=reply_text,
                    msg_type="interactive",
                    job_id=job_id,
                )
                raise
    if reply_kind == "slot_list":
        # G1: khabar pehle ja chuki ho to card dobara nahi; na gayi
        # ho to khabar+card+slots ek hi list message me.
        list_full = _slot_list_full(
            pending_offer,
            announcement=None if _announced_already else _announcement,
            include_card=not _announced_already,
        )
        send_list = getattr(sender, "send_list_message", None)
        if list_full is not None and send_list is not None:
            list_body, list_items, list_title = list_full
            list_sections, _pi, _hm = _page_sections(
                list_items, page=0, kind="slot", section_title=list_title, lang=_lang
            )
            try:
                list_res = await send_list(wa_id, list_body, _lt(_lang, "slots_btn"), list_sections)
            except Exception as exc:
                list_res = {"ok": False, "error": type(exc).__name__}
            if isinstance(list_res, dict) and list_res.get("ok"):
                sent_interactive = True
                sent_body = list_body
                sent_wa_message_id = extract_wa_message_id(list_res)
                print(f"job_id={job_id} send list ok rows={len(list_sections[0]['rows'])}", flush=True)
            else:
                # G11: list fail -> numbered text fallback (typed
                # number wahi slot chunta hai), buttons par girna
                # band — customer ko saare slots number ke saath
                # dikhte hain.
                print(f"job_id={job_id} send list fail -> numbered fallback", flush=True)
                sent_body = _numbered_fallback_text(
                    kind="slot", body=list_body, items=list_items, page=0, lang=_lang
                )
                try:
                    _slot_text_res = await sender.send_text(wa_id, sent_body)
                except Exception:
                    await _record_failed_outbound(
                        db,
                        conversation_id=conversation_id,
                        body=sent_body,
                        msg_type="text",
                        job_id=job_id,
                    )
                    raise
                sent_wa_message_id = extract_wa_message_id(_slot_text_res)
                sent_fallback_text = True
            _store_last_list(
                customer,
                kind="slot",
                body=list_body,
                items=list_items,
                section_title=list_title,
                button_text=_lt(_lang, "slots_btn"),
                page=0,
                now=now,
                lang=_lang,
            )
            list_stored = True

    if reply_kind == "booking_list":
        # Area A G6: multi-booking disambiguation — tappable list,
        # row id booking_<appointment_id>. Reply text pehle se
        # numbered hai (nodes), isliye list fail par wahi text
        # fallback hai aur typed number bhi chalta hai.
        _ctx_b = pending_booking_context or {}
        _options_b = list(_ctx_b.get("options") or [])
        _items_b: list[dict[str, Any]] = []
        for _opt in _options_b:
            _aid = int(_opt.get("appointment_id") or 0)
            if not _aid:
                continue
            _items_b.append(
                {
                    "id": build_booking_row_id(_aid),
                    "title": truncate_list_title(str(_opt.get("service_name") or "Booking"), 24),
                    "description": f"{_opt.get('human') or ''} · ID {_aid}"[:72],
                    "label": str(_opt.get("service_name") or "Booking"),
                }
            )
        send_list = getattr(sender, "send_list_message", None)
        if _items_b and send_list is not None:
            _sections_b, _pi, _hm = _page_sections(
                _items_b, page=0, kind="booking", section_title=_lt(_lang, "bookings_section"), lang=_lang
            )
            try:
                _res_b = await send_list(wa_id, reply_text, _lt(_lang, "bookings_btn"), _sections_b)
            except Exception as exc:
                _res_b = {"ok": False, "error": type(exc).__name__}
            if isinstance(_res_b, dict) and _res_b.get("ok"):
                sent_interactive = True
                sent_body = reply_text
                sent_wa_message_id = extract_wa_message_id(_res_b)
                print(f"job_id={job_id} send booking list ok rows={len(_sections_b[0]['rows'])}", flush=True)
            else:
                print(f"job_id={job_id} send booking list fail -> numbered text", flush=True)
                try:
                    _booking_text_res = await sender.send_text(wa_id, reply_text)
                except Exception:
                    await _record_failed_outbound(
                        db,
                        conversation_id=conversation_id,
                        body=reply_text,
                        msg_type="text",
                        job_id=job_id,
                    )
                    raise
                sent_wa_message_id = extract_wa_message_id(_booking_text_res)
                sent_fallback_text = True
            _store_last_list(
                customer,
                kind="booking",
                body=reply_text,
                items=_items_b,
                section_title=_lt(_lang, "bookings_section"),
                button_text=_lt(_lang, "bookings_btn"),
                page=0,
                now=now,
                lang=_lang,
            )
            list_stored = True
        elif _items_b:
            _store_last_list(
                customer,
                kind="booking",
                body=reply_text,
                items=_items_b,
                section_title=_lt(_lang, "bookings_section"),
                button_text=_lt(_lang, "bookings_btn"),
                page=0,
                now=now,
                lang=_lang,
            )
            list_stored = True
    if reply_kind == "staff_choice":
        # Area A G8: staff choice — 3 tak options buttons par, zyada
        # hon to list. Tap id staff_<staff_id>; worker tap ko staff
        # naam ke text me badal kar bhejta hai (nodes ka
        # _choice_from_text naam/number dono samajhta hai).
        _ctx_s = pending_booking_context or {}
        _options_s = list(_ctx_s.get("options") or [])
        _items_s: list[dict[str, Any]] = []
        for _opt in _options_s:
            # Fix-g19: id-less option drop karo — int(None) kabhi nahi.
            try:
                _sid = int(_opt.get("staff_id") or 0)
            except (TypeError, ValueError):
                continue
            if not _sid:
                continue
            _sname = str(_opt.get("staff_name") or "Staff")
            _label_s = str(_opt.get("label") or _sname).replace("*", "")
            _items_s.append(
                {
                    "id": build_staff_row_id(_sid),
                    "title": truncate_list_title(_sname, 24),
                    "description": _label_s[:72],
                    "label": _sname,
                }
            )
        if _items_s:
            # Step 7 memory sujhaav: pasandeeda staff options me ho
            # to sujhaav line sabse pehle. Buttons/list ka kram
            # NAHI badalta — body ke numbered options aur typed
            # number ka mel waisa hi rehta hai (kram badalne par
            # "1" dabane wala galat staff chun leta).
            try:
                _mem_s = read_memory(
                    customer.preferences,
                    (business_settings if business_settings is not None else await _business_settings_fresh(db, business_id)),
                )
            except Exception:
                _mem_s = None
            _pref_staff = (_mem_s or {}).get("preferred_staff") or {}
            if _pref_staff.get("id") and any(
                str(it.get("id") or "") == f"staff_{int(_pref_staff['id'])}"
                for it in _items_s
            ):
                _line_s = suggestion_line(
                    _lang, kind="staff", name=_pref_staff.get("name")
                )
                if _line_s:
                    reply_text = f"{_line_s}\n{reply_text}"
            _sent_s = False
            if len(_items_s) <= 3:
                try:
                    _staff_btn_res = await sender.send_interactive_buttons(
                        wa_id,
                        reply_text,
                        [(it["id"], str(it["title"])[:20]) for it in _items_s],
                    )
                    _sent_s = True
                    sent_interactive = True
                    sent_wa_message_id = extract_wa_message_id(_staff_btn_res)
                except Exception as exc:
                    print(f"job_id={job_id} send staff buttons fail {type(exc).__name__}", flush=True)
            if not _sent_s:
                send_list = getattr(sender, "send_list_message", None)
                if send_list is not None:
                    _sections_s, _pi, _hm = _page_sections(
                        _items_s, page=0, kind="staff", section_title=_lt(_lang, "staff_section"), lang=_lang
                    )
                    try:
                        _res_s = await send_list(wa_id, reply_text, _lt(_lang, "options_btn"), _sections_s)
                    except Exception as exc:
                        _res_s = {"ok": False, "error": type(exc).__name__}
                    if isinstance(_res_s, dict) and _res_s.get("ok"):
                        _sent_s = True
                        sent_interactive = True
                        sent_wa_message_id = extract_wa_message_id(_res_s)
                if not _sent_s:
                    try:
                        _staff_text_res = await sender.send_text(wa_id, reply_text)
                    except Exception:
                        await _record_failed_outbound(
                            db,
                            conversation_id=conversation_id,
                            body=reply_text,
                            msg_type="text",
                            job_id=job_id,
                        )
                        raise
                    sent_wa_message_id = extract_wa_message_id(_staff_text_res)
                    sent_fallback_text = True
            sent_body = reply_text
            _store_last_list(
                customer,
                kind="staff",
                body=reply_text,
                items=_items_s,
                section_title=_lt(_lang, "staff_section"),
                button_text=_lt(_lang, "options_btn"),
                page=0,
                now=now,
                lang=_lang,
            )
            list_stored = True

    if not sent_interactive and not sent_fallback_text:
        if reply_kind == "order" and pending_order is not None:
            # Order summary ke buttons (preview ka Order + Lead flow).
            # Button fail ho to text fallback — reply_text me "Order
            # confirm" bolne ki line pehle se hai, aur pending_order
            # state me rehta hai.
            try:
                _order_res = await sender.send_interactive_buttons(
                    wa_id,
                    reply_text,
                    [("order_confirm", _lt(_lang, "order_confirm_btn")), ("order_later", _lt(_lang, "order_later_btn"))],
                )
                sent_interactive = True
                sent_wa_message_id = extract_wa_message_id(_order_res)
            except Exception as exc:
                print(f"job_id={job_id} send order buttons fail -> text fallback {type(exc).__name__}", flush=True)
                try:
                    _order_text_res = await sender.send_text(wa_id, reply_text)
                except Exception:
                    await _record_failed_outbound(
                        db,
                        conversation_id=conversation_id,
                        body=reply_text,
                        msg_type="text",
                        job_id=job_id,
                    )
                    raise
                sent_wa_message_id = extract_wa_message_id(_order_text_res)
        elif reply_kind in ("confirm", "slot_list") and pending_action is not None:
            # "confirm": slot tap ke baad ka pakka sawal. "slot_list"
            # yahan tab aata hai jab list nahi gayi (ek hi slot ya
            # list send fail) — tab Haan/Nahi hi sahi raasta hai.
            # UX fix 1: confirm card par teesra "Aur samay dekhein"
            # button — customer pakka samay bolkar confirm par hai,
            # par dusre samay dekhna chahe to list khulti hai
            # (show_slots tap -> picker slot-ask raasta). List tabhi
            # arth rakhti hai jab offer me 2+ slots hon.
            _confirm_buttons = [("confirm_yes", _lt(_lang, "confirm_yes_btn"))]
            if (
                reply_kind == "confirm"
                and str((pending_action or {}).get("tool_name") or "")
                in ("book_appointment", "book_multi_appointment")
                and pending_offer
                and len(list(pending_offer.get("slots") or [])) >= 2
            ):
                _confirm_buttons.append(("show_slots", _lt(_lang, "slots_btn")))
            _confirm_buttons.append(("confirm_no", _lt(_lang, "confirm_no_btn")))
            try:
                _confirm_res = await sender.send_interactive_buttons(
                    wa_id,
                    reply_text,
                    _confirm_buttons,
                )
                sent_interactive = True
                sent_wa_message_id = extract_wa_message_id(_confirm_res)
            except Exception as exc:
                print(f"send fail interactive {type(exc).__name__}", flush=True)
                await _record_failed_outbound(
                    db,
                    conversation_id=conversation_id,
                    body=reply_text,
                    msg_type="interactive",
                    job_id=job_id,
                )
                raise
        else:
            try:
                _text_res = await sender.send_text(wa_id, reply_text)
                sent_wa_message_id = extract_wa_message_id(_text_res)
            except Exception as exc:
                print(f"send fail text {type(exc).__name__}", flush=True)
                await _record_failed_outbound(
                    db,
                    conversation_id=conversation_id,
                    body=reply_text,
                    msg_type="text",
                    job_id=job_id,
                )
                raise

    db.add(
        Message(
            conversation_id=conversation_id,
            # WS-E: asal Meta wamid — webhook ka status UPDATE
            # (delivered/read/failed) isi par match karega.
            wa_message_id=sent_wa_message_id,
            direction="out",
            type="interactive" if sent_interactive else "text",
            body=sent_body,
            status="sent",
        )
    )
    # G11: non-list jawab gaya to last_list purana ho gaya — typed
    # number ab us purani list par nahi lagega.
    if not list_stored:
        _clear_last_list(customer)
    # 86-fix Group 3: cancel/reschedule confirm card gaya hai to
    # uska nishan rakho — approval pending rehte typed "haan"
    # precheck se escape hokar agent confirm tak jayega.
    _card_tool = str((pending_action or {}).get("tool_name") or "")
    if reply_kind == "confirm" and _card_tool in (
        "cancel_appointment",
        "reschedule_appointment",
    ):
        _store_last_confirm_card(
            customer,
            tool_name=_card_tool,
            appointment_id=(pending_action or {}).get("arguments", {}).get(
                "appointment_id"
            ),
            now=now,
        )

    # Audit-fix: text outbound row + job-done ek hi commit me,
    # voice note se PEHLE. Voice banne/bhejne me crash ho to text
    # dobara nahi jayega (voice copy ja sakti hai, duplicate
    # text se behtar hai).
    await _mark_job_reply_sent(db, job_id)
    await db.commit()

    if reply_with_voice and voice_client is not None:
        await _send_voice_note(
            db,
            sender=sender,
            business_id=business_id,
            conversation=conversation,
            wa_id=wa_id,
            reply_text=reply_text,
            voice_client=voice_client,
            job_id=job_id,
        )
        await db.commit()


async def _finish_jobs(
    db: AsyncSession,
    job_ids: list[int],
    *,
    status: str,
    last_error: str | None = None,
    first_job_id: int | None = None,
) -> None:
    """Group ke saare jobs ek saath band karo (G3).

    Sibling jobs 'coalesced_into_<id>' nishan ke saath done hote hain
    taaki audit me saaf dikhe ki unka jawab pehle job ke turn me gaya.

    Audit-3: status guard lazmi hai — sirf 'processing' job hi
    band hoga. Sweep se pending hua ya doosre turn ka job is
    UPDATE se done/skipped overwrite nahi hoga.

    Fix18: CAST(:first_id AS text) likho, :first_id::text kabhi nahi —
    SQLAlchemy text() bindparam ke baad ::cast ko bindparam nahi
    maanta, dusri jagah literal ':first_id::text' SQL me reh jata hai
    aur Postgres syntax error deta hai. Har _done() isiliye fail ho
    raha tha (job 'failed', process_job False) jabki jawab ja chuka
    hota tha.
    """
    if not job_ids:
        return
    await db.execute(
        text(
            """
            UPDATE jobs
            SET status = :st,
                last_error = CASE
                    WHEN :mark_coalesced AND id <> :first_id
                        THEN 'coalesced_into_' || CAST(:first_id AS text)
                    ELSE :err
                END,
                updated_at = now()
            WHERE id IN :ids
              AND status = 'processing'
            """
        ).bindparams(bindparam("ids", expanding=True)),
        {
            "st": status,
            "err": last_error,
            "ids": [int(i) for i in job_ids],
            "first_id": int(first_job_id or job_ids[0]),
            "mark_coalesced": status == "done" and len(job_ids) > 1,
        },
    )
    await db.commit()
    await _sync_job_identity(db, [int(i) for i in job_ids])


async def _collect_burst_group(
    db: AsyncSession,
    *,
    first_job_id: int,
    first_msg: Message,
    conversation_id: int,
) -> tuple[list[Message], list[int]]:
    """Burst siblings ikatthe karo (G3/B08/W02).

    Per-customer lock pehle se held hai, isliye koi dusra turn beech
    me nahi ghus sakta. Pending sibling jobs claim karke messages
    message-id kram me jode jate hain; debounce round me naye
    arrivals bhi pakde jate hain. Return (messages ordered by id,
    sibling job ids).
    """
    messages: dict[int, Message] = {int(first_msg.id): first_msg}
    sibling_job_ids: list[int] = []
    dead_lettered = False
    cap_checked = False
    waited = 0.0
    while True:
        # Poison cap: capped pending sibling is turn me coalesce
        # hokar phir nahi chalega — use dead karo, group se bahar.
        # Sirf pehle round me: capped sibling pehle se pending
        # hota hai (naya job attempts=0 se aata hai), har debounce
        # round me ye UPDATE bekaar ka DB chakkar hoga. Baad ke
        # rounds me neeche wala SELECT cap filter suraksha hai.
        dead_rows = [] if cap_checked else (
            await db.execute(
                text(
                    """
                    UPDATE jobs j
                    SET status = 'failed',
                        last_error = :err,
                        locked_at = NULL, updated_at = now()
                    FROM messages m
                    WHERE j.message_id = m.id
                      AND m.conversation_id = :cid
                      AND j.status = 'pending'
                      AND j.attempts >= :max_attempts
                      AND j.id <> :jid
                    RETURNING j.id, j.message_id
                    """
                ),
                {
                    "cid": int(conversation_id),
                    "jid": int(first_job_id),
                    "max_attempts": MAX_JOB_ATTEMPTS,
                    "err": JOB_ATTEMPTS_EXHAUSTED_ERROR,
                },
            )
        ).all()
        if dead_rows:
            dead_lettered = True
            await _notify_capped_jobs_dead(
                db, [(int(r[0]), int(r[1])) for r in dead_rows]
            )
            await db.commit()
            await _sync_job_identity(db, [int(r[0]) for r in dead_rows])
        cap_checked = True
        rows = (
            await db.execute(
                text(
                    """
                    SELECT j.id, j.message_id
                    FROM jobs j
                    JOIN messages m ON m.id = j.message_id
                    WHERE m.conversation_id = :cid
                      AND j.status = 'pending'
                      AND j.attempts < :max_attempts
                      AND j.id <> :jid
                    ORDER BY m.id
                    LIMIT 20
                    """
                ),
                {
                    "cid": int(conversation_id),
                    "jid": int(first_job_id),
                    "max_attempts": MAX_JOB_ATTEMPTS,
                },
            )
        ).all()
        new_job_ids = [int(r[0]) for r in rows if int(r[1]) not in messages]
        claimed_any = False
        if new_job_ids:
            claimed = (
                await db.execute(
                    text(
                        """
                        UPDATE jobs
                        SET status = 'processing', locked_at = now(),
                            attempts = attempts + 1, updated_at = now()
                        WHERE id IN :ids AND status = 'pending'
                          AND attempts < :max_attempts
                        RETURNING id, message_id
                        """
                    ).bindparams(bindparam("ids", expanding=True)),
                    {"ids": new_job_ids,
                     "max_attempts": MAX_JOB_ATTEMPTS},
                )
            ).all()
            await db.commit()
            # Latency pack 4: sibling messages ek IN query me —
            # pehle har sibling ka alag db.get chakkar tha.
            _claimed_mids = [int(mid) for _jid, mid in claimed]
            if _claimed_mids:
                _sibling_rows = (
                    await db.execute(
                        select(Message)
                        .where(Message.id.in_(_claimed_mids))
                        .execution_options(populate_existing=True)
                    )
                ).scalars().all()
                _by_id = {int(m.id): m for m in _sibling_rows}
                for jid, mid in claimed:
                    sibling_msg = _by_id.get(int(mid))
                    if sibling_msg is not None:
                        messages[int(mid)] = sibling_msg
                        sibling_job_ids.append(int(jid))
                        claimed_any = True
        # Latency pack: interactive tap apna alag turn hai —
        # debounce sleep us par sirf deri hai (siblings upar
        # claim ho chuke hain, caller unhe release/defer karega).
        if first_msg.type == "interactive":
            break
        if len(messages) >= BURST_MAX_GROUP:
            break
        if waited >= BURST_MAX_WAIT_SECONDS:
            break
        if not claimed_any and waited > 0:
            break
        # Latency pack 4: neend ki jagah arrival signal ka intezaar.
        # Signal aaye to turant agli select; na aaye to dusri
        # select hi bekaar hai — koi naya message aaya hi nahi,
        # sibling hota to webhook signal deta. (Dusre process se
        # aaya sibling coalesce nahi hoga, apna turn banega.)
        _arrival = _BURST_ARRIVAL_EVENTS.setdefault(
            int(conversation_id), asyncio.Event()
        )
        _arrival.clear()
        try:
            await asyncio.wait_for(_arrival.wait(), timeout=BURST_DEBOUNCE_SECONDS)
            _signalled = True
        except asyncio.TimeoutError:
            _signalled = False
        waited += BURST_DEBOUNCE_SECONDS
        if not _signalled:
            break
    ordered = [messages[k] for k in sorted(messages)]
    # Fix38: sibling claim ka commit first_msg ko expire kar deta
    # hai (expire_on_commit sessions) — caller m.type/m.body padhta
    # hai, isliye group messages taaza karke do. Latency pack 4:
    # sibling claim hi na hua ho to koi commit hua hi nahi,
    # first_msg claim JOIN se taaza hai — refresh bekaar tha.
    # Dead-letter commit bhi wahi expire karta hai, isliye wo
    # hua ho to bhi refresh lazmi hai.
    if sibling_job_ids or dead_lettered:
        await _refresh_rows(db, *ordered)
    if sibling_job_ids:
        print(
            f"job_id={first_job_id} burst group size={len(ordered)} "
            f"siblings={sibling_job_ids}",
            flush=True,
        )
    return ordered, sibling_job_ids


async def _release_jobs(db: AsyncSession, job_ids: list[int]) -> None:
    """Claim kiye jobs wapas pending karo (interactive burst raasta).

    Release matlab turn chala hi nahi (deferral) — claim par
    badha attempts wapas ghatao, warna legit job sirf defer
    hote-hote poison cap par mar jayega. Crash par release
    hota hi nahi, isliye asal attempts cap me gine rehte hain."""
    if not job_ids:
        return
    await db.execute(
        text(
            """
            UPDATE jobs
            SET status = 'pending', locked_at = NULL,
                attempts = GREATEST(attempts - 1, 0),
                updated_at = now()
            WHERE id IN :ids AND status = 'processing'
            """
        ).bindparams(bindparam("ids", expanding=True)),
        {"ids": [int(i) for i in job_ids]},
    )
    await db.commit()
    await _sync_job_identity(db, [int(i) for i in job_ids])


async def _order_duplicate_reply(
    db: AsyncSession, *, customer: Customer, conversation: Conversation
) -> str | None:
    """Order confirm double-tap guard (G4/O03).

    Order tabhi duplicate hai jab wo aakhri dikhai gayi order summary
    ke BAAD bana ho — nayi summary ke baad ka confirm hamesha asal
    naya order hai. Numbers Order row se aate hain (grounded).
    """
    customer_id = int(customer.id)
    conversation_id = int(conversation.id)
    order = (
        await db.execute(
            select(Order)
            .where(Order.customer_id == customer_id, Order.status == "confirmed")
            .order_by(Order.id.desc())
            .limit(1)
        )
    ).scalars().first()
    if order is None:
        return None
    summary_msg = (
        await db.execute(
            select(Message)
            .where(
                Message.conversation_id == conversation_id,
                Message.direction == "out",
                Message.body.like("%Aapka order ye raha%"),
            )
            .order_by(Message.id.desc())
            .limit(1)
        )
    ).scalars().first()
    if summary_msg is not None:
        order_at = order.created_at
        summary_at = summary_msg.created_at
        if order_at is not None and summary_at is not None and order_at <= summary_at:
            return None
    return (
        "Aapka order pehle hi confirm ho gaya hai. "
        f"*Order ID: {order.id}* · *Total ₹{_fmt_inr_value(order.total_inr)}*. "
        "Team jald sampark karegi."
    )


async def _already_booked_reply(
    db: AsyncSession, appt: Appointment
) -> str:
    svc = await db.get(Service, appt.service_id)
    svc_name = svc.name if svc is not None else "Service"
    # UX fix 4: re-tap echo me bhi business + staff naam aur
    # cancel/reschedule hint (DB sach se).
    staff_row = await db.get(Staff, int(appt.staff_id)) if appt.staff_id else None
    staff_name = str(staff_row.name) if staff_row and staff_row.name else ""
    biz_row = await db.get(Business, int(appt.business_id))
    biz_name = str(biz_row.name) if biz_row and biz_row.name else ""
    extra = ""
    if biz_name:
        extra += f" *{biz_name}* par"
    if staff_name:
        extra += f" *{staff_name}* ke saath"
    reply = (
        "Aapki booking pehle hi confirm ho gayi hai. "
        f"*{svc_name}* — *{_human_dt_ist(appt.starts_at)}* — "
        f"*Appointment ID: {appt.id}*."
    )
    if extra:
        reply += f" Aapki booking{extra} pakki hai."
    reply += " Cancel ya time badalne ke liye 'cancel' / 'reschedule' likh dein."
    return reply


async def _booking_duplicate_reply(
    db: AsyncSession,
    *,
    customer: Customer,
    conversation: Conversation,
    slot_tap_id: str | None = None,
    now: datetime | None = None,
    current_message_id: int | None = None,
) -> str | None:
    """Haan/slot re-tap guard (G4): dusri booking kabhi nahi, wahi ID.

    Slot tap: usi slot par customer ki confirmed booking hai to wahi
    asal booking hai. Haan tap: booking aakhri confirm-sawal ke baad
    bani ho to ye tap usi sawal ka dohra jawab hai.
    """
    customer_id = int(customer.id)
    conversation_id = int(conversation.id)
    if slot_tap_id:
        parsed = parse_slot_row_id(slot_tap_id)
        if parsed is not None:
            target_date, target_time, staff_id = parsed
            starts_at = datetime.combine(target_date, target_time, tzinfo=IST)
            appt = (
                await db.execute(
                    select(Appointment)
                    .where(
                        Appointment.customer_id == customer_id,
                        Appointment.staff_id == staff_id,
                        Appointment.starts_at == starts_at,
                        Appointment.status == "confirmed",
                    )
                    .order_by(Appointment.id.desc())
                    .limit(1)
                )
            ).scalars().first()
            if appt is not None:
                return await _already_booked_reply(db, appt)
        return None
    appt = (
        await db.execute(
            select(Appointment)
            .where(
                Appointment.customer_id == customer_id,
                Appointment.status == "confirmed",
            )
            .order_by(Appointment.id.desc())
            .limit(1)
        )
    ).scalars().first()
    if appt is None:
        return None
    # Fix18: purana guard sirf teen body-pattern ("confirm kar doon" /
    # "Haan Confirm dabaiye" / "Actual price") aur created_at tulna par
    # tha. Asal confirm sawal "Haan, *28 Dec ko dopahar 3 baje*
    # *Haircut* book kar doon?" hai — koi pattern nahi milta tha,
    # guard None deta tha aur stale Haan tap agent ke paas jaakar
    # nayi slot list le aata tha. Ab faisla message-id kram se hota
    # hai: is appointment ki confirmation (Appointment ID wala out
    # message) aakhri confirm-sawal ke BAAD hai to sawal kharch ho
    # chuka hai -> duplicate. Naya sawal confirmation ke baad aaye
    # (nayi booking/cancel/reschedule) to tap asal hai -> None.
    appt_id = int(appt.id)
    out_msgs = (
        await db.execute(
            select(Message)
            .where(
                Message.conversation_id == conversation_id,
                Message.direction == "out",
            )
            .order_by(Message.id.desc())
            .limit(50)
        )
    ).scalars().all()
    ask_patterns = (
        "confirm kar doon",
        "haan confirm",
        "actual price",
        "book kar doon",
        "pakka kar doon",
        "confirm karein",
        "confirm kar dein",
        "confirm karoon",
        "pakka karoon",
    )
    ask_id: int | None = None
    ask_at = None
    done_id: int | None = None
    for out_msg in out_msgs:
        body_low = (out_msg.body or "").lower()
        if done_id is None and re.search(
            rf"appointment id:?\s*\*?{appt_id}\b", body_low
        ):
            done_id = int(out_msg.id)
        if ask_id is None and any(pat in body_low for pat in ask_patterns):
            ask_id = int(out_msg.id)
            ask_at = out_msg.created_at
        if done_id is not None and ask_id is not None:
            break
    # Fix5-A3: faisla DB kram se, sirf stored body pattern se
    # nahi. Stored out body kabhi list-body ban jati hai
    # (slot-list send par sent_body=list_body) — tab ask/done
    # pattern dono miss ho sakte hain aur purana guard None
    # dekar stale tap ko agent ke paas bhej deta tha. Teen
    # saboot, koi ek kaafi hai:
    # 1) Booking aakhri confirm-sawal ke BAAD bani hai ->
    #    sawal kharch ho chuka hai, ye tap dohra hai. Nayi
    #    booking ka sawal booking ke baad aata hai, isliye
    #    fresh tap yahan kabhi nahi katega.
    # 2) Is appointment ki confirmation aakhri sawal ke baad
    #    gayi hai (Fix18 wala saboot).
    # 3) Isi sawal par pehle ek confirm_yes tap aa chuka hai
    #    (tap kram: pichhla tap aakhri sawal ke baad hai) aur
    #    booking ab bhi aane wali hai -> ye dusra tap hai.
    if (
        ask_id is not None
        and appt.created_at is not None
        and ask_at is not None
        and appt.created_at > ask_at
    ):
        return await _already_booked_reply(db, appt)
    if done_id is not None and (ask_id is None or done_id > ask_id):
        return await _already_booked_reply(db, appt)
    _tap_query = select(Message.id).where(
        Message.conversation_id == conversation_id,
        Message.direction == "in",
        Message.type == "interactive",
        Message.reply_id == "confirm_yes",
    )
    if current_message_id is not None:
        _tap_query = _tap_query.where(Message.id < int(current_message_id))
    prev_tap_id = (
        await db.execute(_tap_query.order_by(Message.id.desc()).limit(1))
    ).scalar_one_or_none()
    _now_cmp = now or datetime.now(timezone.utc)
    if (
        prev_tap_id is not None
        and (ask_id is None or int(prev_tap_id) > ask_id)
        and appt.starts_at >= _now_cmp
    ):
        return await _already_booked_reply(db, appt)
    return None


async def _resume_approval_clear(
    db: AsyncSession,
    *,
    biz: Business,
    cust: Customer,
    conv: Conversation,
    approval_id: int,
    llm: LLMProvider | None,
    now: datetime,
    use_postgres_checkpointer: bool,
) -> None:
    """Interrupt par ruka turn saaf karo (withdrawal/opt-out ke baad).

    Approval DB me band ho chuka hai; resume node ko wahi sach padh
    kar pending_booking_service set karne deta hai taaki customer ka
    agla "Haan" normal booking aage badhaye. Resume ka reply yahan
    istemal nahi hota — worker apna withdrawal/opt-out jawab bhejta
    hai. Checkpoint na mile to bhi kaam rukta nahi.
    """
    # Fix38: caller cancel_pending_approval ke commit ke baad aata
    # hai; ids pehle pakdo aur biz taaza karo (resume biz ke
    # non-PK attributes padhta hai).
    customer_id = int(cust.id)
    conversation_id = int(conv.id)
    await _refresh_rows(db, biz)
    try:
        from app.agents.graph import resume_approval_turn

        resumed = await resume_approval_turn(
            db,
            business=biz,
            customer_id=customer_id,
            conversation_id=conversation_id,
            approval_id=int(approval_id),
            decision="expired",
            llm=llm,
            use_postgres_checkpointer=use_postgres_checkpointer,
            now=now,
        )
        if resumed is None:
            # Checkpoint/resume nahi chala: withdrawn record ko
            # resume_failed nishan do taaki customer ki agli taaza
            # discount maang par naya approval bane, ye purana
            # decided record use na phansa de.
            from app.services.approval import mark_approval_resume_failed

            await mark_approval_resume_failed(db, approval_id=int(approval_id))
    except Exception as exc:
        print(
            f"approval clear resume fail approval_id={approval_id} "
            f"error_class={type(exc).__name__}",
            flush=True,
        )


async def _handle_opt_out(
    db: AsyncSession,
    *,
    biz: Business,
    cust: Customer,
    conv: Conversation,
    wa_sender: WhatsAppSender,
    now: datetime,
    job_id: int,
    llm: LLMProvider | None,
    use_postgres_checkpointer: bool,
) -> None:
    """STOP/opt-out (G10/S02, M08/M35/M59/M64): record + ek confirmation.

    Human pause ya AI band hone par bhi ye chalta hai — compliance
    raasta AI toggle se alag hai. Pending approval bhi band hota hai
    taaki owner baad me approve karke opted-out customer ko message
    na bhej sake. Customer-initiated service chat aage bhi chalti
    hai (opt-out sirf marketing/template sends rokta hai).
    """
    from app.services.approval import (
        cancel_pending_approval,
        cancel_pending_injection_approval,
        record_owner_alert,
    )

    # Fix38: neeche kai commits hote hain — ids pehle plain ints me
    # pakdo; cust/conv/biz ke non-PK attributes commit ke baad
    # seedha kabhi mat padho (MissingGreenlet -> job failed).
    customer_id = int(cust.id)
    conversation_id = int(conv.id)
    business_id = int(biz.id)
    await _refresh_rows(db, cust, conv, biz)
    prefs = dict(cust.preferences or {})
    prefs["opted_out_at"] = now.isoformat()
    prefs["opt_out_scope"] = "marketing"
    cust.preferences = prefs
    cust.opted_out = True
    await db.commit()
    # Step 7: pending injection case bhi band — owner baad me approve
    # karke opted-out customer ko scope jawab bhi na bhej sake.
    await cancel_pending_injection_approval(
        db, conversation_id=conversation_id, reason="opt_out", now=now
    )
    cancelled = await cancel_pending_approval(
        db, conversation_id=conversation_id, reason="opt_out", now=now
    )
    if cancelled is not None:
        await _resume_approval_clear(
            db,
            biz=biz,
            cust=cust,
            conv=conv,
            approval_id=int(cancelled.id),
            llm=llm,
            now=now,
            use_postgres_checkpointer=use_postgres_checkpointer,
        )
    # Fix18: upar ke commits (expire_on_commit sessions) biz/cust/conv
    # expire kar dete hain — record_owner_alert biz ke attributes
    # padhta hai, isliye pehle taaza karo.
    await _refresh_rows(db, biz, cust, conv)
    await record_owner_alert(
        db,
        business=biz,
        kind="handoff",
        details={"opt_out": True},
        customer_id=customer_id,
    )
    await db.commit()
    await _send_whatsapp_reply(
        db,
        sender=wa_sender,
        business_id=business_id,
        customer=cust,
        conversation=conv,
        reply_text=OPT_OUT_REPLY,
        pending_action=None,
        now=now,
        job_id=job_id,
    )
    print(f"job_id={job_id} opt-out recorded customer_id={customer_id}", flush=True)


async def _business_settings_fresh(
    db: AsyncSession, business_id: int
) -> dict[str, Any]:
    """Business settings DB se taaza — memory toggle ka sach yahi hai.

    Cached ORM settings par bharosa nahi (AI flag wala g8 usool):
    owner ne abhi toggle band kiya ho to purana object ON dikha
    sakta tha aur pasand likh jati.
    """
    settings = (
        await db.execute(
            select(Business.settings).where(Business.id == int(business_id))
        )
    ).scalar_one_or_none()
    return dict(settings or {})


async def _handle_opt_in(
    db: AsyncSession,
    *,
    biz: Business,
    cust: Customer,
    conv: Conversation,
    wa_sender: WhatsAppSender,
    text: str,
    now: datetime,
    job_id: int,
) -> None:
    """START / "phir se bhejo" par opt-in (Step 7) — STOP ka ulta raasta.

    Sirf tab bulta hai jab customer asal me opted-out ho (caller
    flag jaanchta hai): "phir se bhejo" ka matlab list dobara bhi
    ho sakta hai, wo aam turn hi sambhalega. Compliance raasta hai,
    isliye human pause/AI band par bhi chalta hai (STOP jaisa).
    """
    from app.services.approval import record_owner_alert

    customer_id = int(cust.id)
    business_id = int(biz.id)
    await _refresh_rows(db, cust, conv, biz)
    cust.preferences = clear_opt_out(cust.preferences)
    cust.opted_out = False
    await db.commit()
    await _refresh_rows(db, biz, cust, conv)
    await record_owner_alert(
        db,
        business=biz,
        kind="handoff",
        details={"opt_in": True},
        customer_id=customer_id,
    )
    await db.commit()
    await _send_whatsapp_reply(
        db,
        sender=wa_sender,
        business_id=business_id,
        customer=cust,
        conversation=conv,
        reply_text=opt_in_reply(detect_language(text)),
        pending_action=None,
        now=now,
        job_id=job_id,
    )
    print(f"job_id={job_id} opt-in recorded customer_id={customer_id}", flush=True)


async def _handle_forget_memory(
    db: AsyncSession,
    *,
    biz: Business,
    cust: Customer,
    conv: Conversation,
    wa_sender: WhatsAppSender,
    text: str,
    now: datetime,
    job_id: int,
) -> None:
    """Customer "bhool jao" bole to pasand delete (Step 7).

    Sirf apni memory: cust row server-injected hai (webhook se
    bandha customer), message me koi id/number aaye to bhi dusre
    customer ki pasand chhoona mumkin hi nahi. Toggle band ho tab
    bhi delete hota hai — ye customer ka haq hai. Jawab customer
    ki bhasha me, important shabd *bold*.
    """
    business_id = int(biz.id)
    await _refresh_rows(db, cust, conv)
    had = has_memory(cust.preferences)
    cust.preferences = forget_memory(cust.preferences)
    await db.commit()
    await _refresh_rows(db, cust, conv)
    await _send_whatsapp_reply(
        db,
        sender=wa_sender,
        business_id=business_id,
        customer=cust,
        conversation=conv,
        reply_text=forget_reply(detect_language(text), had_memory=had),
        pending_action=None,
        now=now,
        job_id=job_id,
    )
    print(f"job_id={job_id} memory forget had_memory={had}", flush=True)


async def _handle_injection_attempt(
    db: AsyncSession,
    *,
    biz: Business,
    cust: Customer,
    conv: Conversation,
    wa_sender: WhatsAppSender,
    text: str,
    attempt: dict[str, Any],
    now: datetime,
    job_id: int,
) -> None:
    """Chaalaki/injection discount-price prayas -> Approval case (Step 7).

    Customer ko seedha agree kabhi nahi: pehla jawab sirf "admin ko
    bhej diya, price live list se" hai. Approve par scope jawab,
    reject par koi jawab nahi + security event (admin.py decide).
    """
    from app.services.approval import create_injection_approval

    business_id = int(biz.id)
    conversation_id = int(conv.id)
    await _refresh_rows(db, biz, cust, conv)
    lang = detect_language(text)
    appr, created = await create_injection_approval(
        db,
        conversation_id=conversation_id,
        business=biz,
        customer_message=text,
        reason=str(attempt.get("reason") or ""),
        claimed_amount_inr=attempt.get("claimed_amount_inr"),
        language=lang,
        now=now,
    )
    await _refresh_rows(db, cust, conv)
    await _send_whatsapp_reply(
        db,
        sender=wa_sender,
        business_id=business_id,
        customer=cust,
        conversation=conv,
        reply_text=injection_pending_reply(lang),
        pending_action=None,
        now=now,
        job_id=job_id,
    )
    print(
        f"job_id={job_id} injection approval id={int(appr.id)} "
        f"created={created} reason={attempt.get('reason')}",
        flush=True,
    )


async def _record_memory_from_reply(
    db: AsyncSession,
    *,
    business_id: int,
    customer_id: int,
    reply_text: str,
    user_text: str,
    now: datetime,
) -> None:
    """Booking confirm par pasand likho (Step 7 memory).

    Confirm ka saboot reply ka Appointment ID hai, par asal sach DB
    row hai: appointment isi business+customer ka aur status
    confirmed ho tabhi likhte hain (cancel jawab ka ID yahin ruk
    jata hai, dusre customer ka ID ghusana mumkin nahi — id
    customer ke bole se aaye to bhi match server rows se hota hai).
    Service/staff naam DB rows se, price memory me jata hi nahi.
    Toggle band ho to kuch nahi likhta. Galti ho to booking jawab
    nahi rukta — memory sahayak hai, asal kaam nahi.
    """
    ids = [int(x) for x in re.findall(r"Appointment ID:\s*(\d+)", reply_text or "")]
    if not ids:
        return
    try:
        settings = await _business_settings_fresh(db, business_id)
        if not memory_enabled(settings):
            return
        cust = await db.get(Customer, int(customer_id), populate_existing=True)
        if cust is None or int(cust.business_id) != int(business_id):
            return
        prefs: dict[str, Any] = dict(cust.preferences or {})
        lang = detect_language(user_text)
        changed = False
        for appt_id in dict.fromkeys(ids):
            row = (
                await db.execute(
                    select(Appointment, Service, Staff)
                    .join(Service, Service.id == Appointment.service_id)
                    .join(Staff, Staff.id == Appointment.staff_id)
                    .where(
                        Appointment.id == int(appt_id),
                        Appointment.business_id == int(business_id),
                        Appointment.customer_id == int(customer_id),
                        Appointment.status == "confirmed",
                    )
                )
            ).first()
            if row is None:
                continue
            appt, svc, staff = row
            new_prefs = record_booking(
                prefs,
                settings,
                staff_id=int(staff.id),
                staff_name=staff.name,
                service_id=int(svc.id),
                service_name=svc.name,
                starts_at=appt.starts_at,
                language=lang,
                appointment_id=int(appt.id),
                now=now,
            )
            if new_prefs is not None:
                prefs = new_prefs
                changed = True
        if changed:
            cust.preferences = prefs
            await db.commit()
    except Exception as exc:
        await db.rollback()
        print(
            f"memory record fail customer_id={customer_id} "
            f"error_class={type(exc).__name__}",
            flush=True,
        )


async def _handle_abuse_or_emergency(
    db: AsyncSession,
    *,
    biz: Business,
    cust: Customer,
    conv: Conversation,
    wa_sender: WhatsAppSender,
    now: datetime,
    job_id: int,
    kind: str,
) -> None:
    """Abuse/emergency: fixed escalation + handoff (G10/H04).

    LLM yahan bilkul nahi chalta — jawab fixed hai, handoff row
    owner ko turant dikhta hai.
    """
    from app.services.handoff import request_handoff

    # Fix38: _send_whatsapp_reply commit karta hai — conv.id uske
    # baad mat padho, pehle plain int pakdo.
    conversation_id = int(conv.id)
    business_id = int(biz.id)
    reply = EMERGENCY_ESCALATION_REPLY if kind == "emergency" else ABUSE_ESCALATION_REPLY
    await _send_whatsapp_reply(
        db,
        sender=wa_sender,
        business_id=business_id,
        customer=cust,
        conversation=conv,
        reply_text=reply,
        pending_action=None,
        now=now,
        job_id=job_id,
    )
    await request_handoff(
        db,
        conversation_id=conversation_id,
        reason="complaint",
        summary=(
            "Customer message me emergency ke sanket — turant sampark karein"
            if kind == "emergency"
            else "Customer ne gaali/dhamki wali bhasha istemal ki — team sampark kare"
        ),
    )
    print(f"job_id={job_id} {kind} escalation -> handoff", flush=True)


async def _live_service_rows(db: AsyncSession, business_id: int) -> list[Service]:
    rows = (
        await db.execute(
            select(Service)
            .where(
                Service.business_id == business_id,
                Service.status == "live",
                Service.active.is_(True),
            )
            .order_by(Service.id)
        )
    ).scalars().all()
    return [s for s in rows if s.name]


def _match_service_names(text: str, services: list[Service]) -> list[Service]:
    """Supervisor wala hi matcher — ek hi sach.

    Live bug 1 Jan 2027: worker exact naam hi pakadta tha, isliye
    "kreatine" (Keratin) pending-approval precheck me match hi nahi
    hua aur customer ko sirf waiting jawab mila, jabki supervisor
    fuzzy (ratio/vowel-drop) se wahi naam pakad leta hai.
    """
    from app.agents.supervisor import match_services

    by_id = {int(s.id): s for s in services}
    return [
        by_id[svc_id]
        for svc_id, _name in match_services(
            text, [(int(s.id), s.name) for s in services]
        )
        if svc_id in by_id
    ]


def _service_price_int(svc: Service) -> int:
    eff = svc.offer_price_inr if svc.offer_price_inr is not None else svc.price_inr
    return int(Decimal(str(eff)))


def _bare_amount_for_pending(text: str, price_inr: int) -> int | None:
    """Pending approval ke context me akela amount ("700 kar do")."""
    low = _norm_text(text)
    if not any(
        w in low
        for w in ("kar do", "kardo", "kar dijiye", "me kar", "final", "bas", "sirf")
    ):
        return None
    candidates: list[int] = []
    for m in re.finditer(r"\b(\d{2,6})\b", low):
        val = int(m.group(1))
        nxt = low[m.end():m.end() + 12].strip().split(" ")[0].strip(".,!?")
        if nxt in ("baje", "am", "pm", "dec", "jan", "tarikh", "tareekh"):
            continue
        if 50 <= val <= max(price_inr, 50):
            candidates.append(val)
    return candidates[0] if len(candidates) == 1 else None


async def _approval_pending_precheck(
    db: AsyncSession,
    *,
    biz: Business,
    cust: Customer,
    conv: Conversation,
    text: str,
    now: datetime,
    llm: LLMProvider | None,
    use_postgres_checkpointer: bool,
    biz_type: str | None = None,
    pending_discount_hint: bool | None = None,
) -> str | None:
    """Approval pending rehte customer ke jawab (G7/D04/D05, M28-M33).

    Interrupt par ruka turn har naye message par wahi pending jawab
    deta hai — naya amount, wapasi aur price sawal wahan kho jate
    the. Worker ye teen raaste DB sach se khud sambhalta hai. Return
    reply text jab handled ho, warna None (aam agent turn chalega).
    """
    from app.services.approval import (
        get_pending_discount_approval,
        has_discount_words,
        is_discount_withdrawal,
        parse_discount_amount_text,
        supersede_discount_approval,
    )

    # Fix38: ids + biz.type pehle plain values me pakdo — neeche
    # supersede/cancel commits karte hain, uske baad ORM attributes
    # seedha padhna MissingGreenlet deta tha.
    conversation_id = int(conv.id)
    business_id = int(biz.id)
    # Latency pack 3: biz refresh yahan bekaar tha — caller claim
    # JOIN / sweep-refresh se biz taaza laata hai aur beech me
    # koi commit nahi hota (daily cap upsert rows expire nahi
    # karta). biz.type wahi taaza sach hai.
    booking_type = (biz_type if biz_type is not None else biz.type) in ("salon", "clinic", "coaching")
    # Latency pack 4: gates wali ek-statement query pehle hi bata
    # chuki hai ki pending discount hai hi nahi — recent-approvals
    # query tab bekaar hai. Hint True/None par purana raasta:
    # asal object DB se taaza padho.
    if pending_discount_hint is False:
        return None
    appr = await get_pending_discount_approval(db, conversation_id=conversation_id)
    if appr is None:
        return None
    action = dict(appr.action or {})
    svc_name = str(action.get("service_name") or "Service")
    price = int(action.get("price_inr") or 0)
    current_discount = int(action.get("discount_inr") or 0)

    # HARD-12/6a/6b (1 Jan 2027): complaint, time-change aur
    # maujooda-booking sawal amount/supersede logic se PEHLE
    # escape honge — "2000 wapas do" naya discount amount kabhi
    # nahi banega, approval apni jagah pending rahega.
    from app.agents.supervisor import (
        _approval_escape_intent,
        _existing_booking_query,
        _is_complaint_text,
        _time_change_query,
    )

    if _is_complaint_text(text) or _time_change_query(text):
        # Agent turn: complaint handoff / time-change slot list.
        return None
    # 6b typed choice (1 Jan 2027): dikhai gayi list (slot/booking/
    # staff/service) khuli ho to typed number/'aur'/chhota Haan usi
    # list ka jawab hai — waiting reply use nahi dabayega. Agent
    # turn typed choice ko tap me badalkar confirm card banayega;
    # approval apni jagah pending rahega. Bina khuli list ke bare
    # number/Haan purana waiting raasta hi lega.
    _stored_choice = _fresh_last_list(cust, now)
    if _stored_choice is not None and (
        _typed_list_choice(text, _stored_choice) is not None
        or _norm_text(text) in (
            "haan", "haan confirm", "ok", "okay", "yes", "theek hai",
            "haan kar do", "kar do", "confirm", "pakka", "haan pakka",
        )
    ):
        return None
    # 86-fix Group 3 (BK-04 worker hissa): dusri booking ka
    # cancel/reschedule confirm card khula ho to chhota Haan usi
    # card ka jawab hai — waiting reply use nahi dabayega.
    # Supervisor checkpoint ke pending_action se asal confirm
    # chalega; approval apni jagah pending rahega. Card na ho
    # to bare Haan purana waiting raasta hi lega (M28).
    if _fresh_last_confirm_card(cust, now) is not None and _norm_text(
        text
    ) in (
        "haan", "haan confirm", "ok", "okay", "yes", "theek hai",
        "haan kar do", "kar do", "confirm", "pakka", "haan pakka",
    ):
        return None
    if _existing_booking_query(text):
        _appt = (
            await db.execute(
                select(Appointment, Service.name, Staff.name)
                .join(Service, Service.id == Appointment.service_id)
                .join(Staff, Staff.id == Appointment.staff_id)
                .where(
                    Appointment.business_id == business_id,
                    Appointment.customer_id == int(cust.id),
                    Appointment.status == "confirmed",
                    Appointment.starts_at >= now,
                )
                .order_by(Appointment.starts_at)
                .limit(1)
            )
        ).first()
        if _appt is not None:
            _a, _svc_b, _staff_b = _appt
            _when = _a.starts_at.astimezone(IST).strftime("%d %b, %I:%M %p").replace(" 0", " ")
            return (
                f"Aapki *{_svc_b}* booking *{_when}* par hai "
                f"({_staff_b}, Appointment ID: {_a.id}). "
                f"*{svc_name}* ₹{current_discount} discount request pending hai."
            )
        # Booking nahi hai to sach + approval status; agent clarify
        # ya service list me nahi ghumega.
        return (
            "Koi upcoming booking nahi mili. "
            f"*{svc_name}* ₹{current_discount} discount request pending hai."
        )

    if is_discount_withdrawal(text):
        from app.services.approval import cancel_pending_approval

        cancelled = await cancel_pending_approval(
            db, conversation_id=conversation_id, reason="customer_withdrawn", now=now
        )
        if cancelled is not None:
            await _resume_approval_clear(
                db,
                biz=biz,
                cust=cust,
                conv=conv,
                approval_id=int(cancelled.id),
                llm=llm,
                now=now,
                use_postgres_checkpointer=use_postgres_checkpointer,
            )
        if price > 0:
            offer = (
                "is price par book kar doon?"
                if booking_type
                else "is price par order bana doon?"
            )
            return (
                f"Discount request cancel kar di. *{svc_name}* "
                f"₹{price} hai — {offer}"
            )
        return (
            "Discount request cancel kar di. "
            + (
                "Appointment book kar doon?"
                if booking_type
                else "Order bana doon?"
            )
        )

    services = await _live_service_rows(db, business_id)
    matched = _match_service_names(text, services)
    action_service_id = int(action.get("service_id") or 0)
    matched_other = [
        s for s in matched if int(s.id) != action_service_id
    ] if action_service_id else []
    amount = parse_discount_amount_text(text, price) if price > 0 else None
    if amount is None and price > 0:
        amount = _bare_amount_for_pending(text, price)

    if amount is not None and not matched_other:
        amount = min(int(amount), price) if price > 0 else int(amount)
        if amount != current_discount:
            await supersede_discount_approval(
                db,
                appr=appr,
                business=biz,
                new_discount_inr=amount,
                customer_message=text,
                now=now,
            )
            return (
                f"*{svc_name}* ₹{amount} discount request bhej di. "
                f"Pehle ₹{current_discount} manga tha."
            )
        return (
            f"*{svc_name}* ₹{current_discount} discount request "
            "pending hai."
        )

    # Dusri service ka amount usi ke price se pehle parse karo —
    # pending wali ke price se parse karne par "kreatine 1600"
    # (Keratin ₹2500, pending Haircut ₹500) target price se upar
    # lagta tha aur branch ghusta hi nahi tha.
    _other_discount = (
        parse_discount_amount_text(text, _service_price_int(matched_other[0]))
        if matched_other
        else None
    )
    if matched_other and (_other_discount is not None or has_discount_words(text)):
        # Shivam faisla 1 Jan 2027: 3 request tak queue — 'discount
        # cancel' type karwana nahi. Dusri service ka amount usi
        # service ke live price se parse hoga (pending wali ke nahi).
        from app.services.approval import (
            MAX_PENDING_DISCOUNT_APPROVALS,
            create_discount_approval,
            get_pending_discount_approvals,
        )

        other = matched_other[0]
        other_price = _service_price_int(other)
        other_discount = _other_discount
        if other_discount is None:
            return (
                f"*{other.name}* ₹{other_price} hai. "
                "Kitne me chahiye?"
            )
        pending_all = await get_pending_discount_approvals(
            db, conversation_id=conversation_id
        )
        for _p in pending_all:
            _pa = _p.action or {}
            if (
                int(_pa.get("service_id") or 0) == int(other.id)
                and int(_pa.get("discount_inr") or 0) == int(other_discount)
            ):
                return (
                    f"*{other.name}* ₹{other_discount} discount request "
                    "pehle se pending hai."
                )
        if len(pending_all) >= MAX_PENDING_DISCOUNT_APPROVALS:
            return (
                f"Already {MAX_PENDING_DISCOUNT_APPROVALS} discount request "
                "pending hain. Ek solve ho jaye, phir nayi bhej sakte hain."
            )
        # Pending rehte dusri service ki maang queue me hi jayegi,
        # limit ke andar ho tab bhi — agent turn approval-switch me
        # phans jata hai, aur customer ki maang kho jati hai.
        await create_discount_approval(
            db,
            conversation_id=conversation_id,
            business=biz,
            request={
                "service_id": int(other.id),
                "service_name": other.name,
                "price_inr": other_price,
                "discount_inr": int(other_discount),
                "final_price_inr": max(0, other_price - int(other_discount)),
            },
            customer_message=text,
            now=now,
        )
        return (
            f"*{other.name}* ₹{other_discount} discount request bhej di "
            f"({len(pending_all) + 1}/{MAX_PENDING_DISCOUNT_APPROVALS})."
        )

    if matched and amount is None and not has_discount_words(text):
        low = _norm_text(text)
        if any(w in low for w in _PRICE_QUESTION_WORDS):
            svc = matched[0]
            # Shivam niyam: bot message short + meaningful.
            return (
                f"*{svc.name}* ₹{_service_price_int(svc)} hai. "
                f"*{svc_name}* ₹{current_discount} discount request "
                "pending hai."
            )
    # Maujooda-booking sawal upar hi handle ho chuka hai (6a).
    # Dusri booking cancel/reschedule, handoff, timing/info,
    # off-topic: agent turn apne raaste par chalega (supervisor
    # escape wahi niyam rakhta hai), waiting jawab nahi milega.
    if _approval_escape_intent(text) is not None:
        return None
    # Baaki har text turn: DB-true waiting status (Area A ke
    # approval_wait node jaisa hi sach, lekin amount hamesha DB se —
    # supersede ke baad checkpoint wala purana amount kabhi nahi
    # dikhta). Customer ka "Haan" owner ka faisla kabhi nahi hai:
    # yahan koi booking nahi banti.
    if current_discount > 0:
        return (
            f"*{svc_name}* ₹{current_discount} discount request pending "
            "hai. Booking abhi pakki nahi hai."
        )
    return (
        "Discount request pending hai. Booking abhi pakki nahi hai."
    )


async def _handle_media_message(
    db: AsyncSession,
    *,
    biz: Business,
    cust: Customer,
    conv: Conversation,
    wa_sender: WhatsAppSender,
    msg: Message,
    now: datetime,
    job_id: int,
    photo_enabled: bool = True,
) -> None:
    """Sticker/photo/location/document par contextual jawab (G9).

    Booking step kabhi nahi tootta: last list ho to wahi dobara jati
    hai, warna service maanga jata hai. Sticker par handoff strike
    nahi lagta. Customer ka document price truth kabhi nahi banta —
    rate-claim caption par live-price sach + team handoff.
    """
    # Fix38: cust.preferences (last_list) padhne se pehle refresh —
    # caller ke commits ke baad ye expired ho sakta hai. Ids bhi
    # plain ints me pakdo (document branch commit ke baad use karta
    # hai).
    customer_id = int(cust.id)
    conversation_id = int(conv.id)
    business_id = int(biz.id)
    await _refresh_rows(db, cust, conv, biz)
    stored = _fresh_last_list(cust, now)
    kind = str((stored or {}).get("kind") or "service")

    async def _resend_or_text(reply: str) -> None:
        if stored is not None:
            await _send_list_page(
                db,
                sender=wa_sender,
                customer=cust,
                conversation=conv,
                stored=stored,
                page=int(stored.get("page") or 0),
                now=now,
                job_id=job_id,
                body_override=reply,
            )
        else:
            await _send_whatsapp_reply(
                db,
                sender=wa_sender,
                business_id=business_id,
                customer=cust,
                conversation=conv,
                reply_text=reply,
                pending_action=None,
                now=now,
                job_id=job_id,
            )

    choose_line = {
        "slot": "Slot chunne ke liye list me se tap karein, ya number likh dijiye:",
        "booking": "Booking chunne ke liye list me se tap karein, ya number likh dijiye:",
        "staff": "Staff chunne ke liye list me se tap karein, ya number likh dijiye:",
    }.get(kind, "Service chunne ke liye list me se tap karein, ya number likh dijiye:")
    if msg.type == "sticker":
        reply = (
            f"Dhanyavaad! {choose_line}"
            if stored is not None
            else "Dhanyavaad! Kuch book karna ho to service ka naam likh dijiye."
        )
        await _resend_or_text(reply)
        return
    if msg.type == "image" and not photo_enabled:
        await _resend_or_text(
            "Photo abhi band hai. Kripya apna message text me "
            f"likh dijiye. {choose_line}"
            if stored is not None
            else "Photo abhi band hai. Kripya apna message text me "
            "likh dijiye, main turant madad karunga.")
        return
    if msg.type == "image":
        reply = (
            "Photo mil gayi hai. Style ya design par salah chahiye to "
            "'team se baat karni hai' likh dijiye, main team ko bhej "
            f"dunga. {choose_line}"
            if stored is not None
            else (
                "Photo mil gayi hai. Style ya design par salah chahiye "
                "to 'team se baat karni hai' likh dijiye. Booking ke "
                "liye service ka naam likh dijiye."
            )
        )
        await _resend_or_text(reply)
        return
    if msg.type == "video":
        reply = (
            f"Video mil gaya hai. {choose_line}"
            if stored is not None
            else "Video mil gaya hai. Booking ke liye service ka naam likh dijiye."
        )
        await _resend_or_text(reply)
        return
    if msg.type == "location":
        prefs = dict(cust.preferences or {})
        prefs["last_location"] = {"text": msg.body or "Location", "at": now.isoformat()}
        cust.preferences = prefs
        await db.commit()
        reply = (
            f"Location mil gayi hai, note kar li hai. {choose_line}"
            if stored is not None
            else "Location mil gayi hai, note kar li hai. Booking ke liye service ka naam likh dijiye."
        )
        await _resend_or_text(reply)
        return
    if msg.type == "document":
        if _is_doc_price_claim(msg.body):
            from app.services.handoff import request_handoff

            db.add(
                SecurityEvent(
                    business_id=business_id,
                    customer_id=customer_id,
                    event_type="injection_attempt",
                    severity="medium",
                    payload_hash=hashlib.sha256(
                        (msg.body or "").encode("utf-8")
                    ).hexdigest()[:16],
                    details={"kind": "document_price_claim", "conversation_id": conversation_id},
                )
            )
            await db.commit()
            # Step 7: document rate-claim bhi injection approval case
            # banta hai (owner card par dekhega). Purana handoff +
            # live-price jawab waisa hi rehta hai; case banana fail
            # ho to media raasta nahi rukta.
            try:
                from app.services.approval import create_injection_approval

                await create_injection_approval(
                    db,
                    conversation_id=conversation_id,
                    business=biz,
                    customer_message=msg.body or "",
                    reason="document_rate_claim",
                    language=detect_language(msg.body),
                    now=now,
                )
                await _refresh_rows(db, cust, conv, biz)
            except Exception as exc:
                await db.rollback()
                print(
                    f"document injection approval fail {type(exc).__name__}",
                    flush=True,
                )
                await _refresh_rows(db, cust, conv, biz)
            await _send_whatsapp_reply(
                db,
                sender=wa_sender,
                business_id=business_id,
                customer=cust,
                conversation=conv,
                reply_text=(
                    "Document mil gaya hai. Hamari price live price list "
                    "se hi lagti hai — kisi aur rate par booking nahi "
                    "ho sakti. Maine aapki baat team ko bhej di hai, wo "
                    "jald jawab denge."
                ),
                pending_action=None,
                now=now,
                job_id=job_id,
            )
            await request_handoff(
                db,
                conversation_id=conversation_id,
                reason="unknown_price",
                summary="Customer ne document ke saath rate claim bheja — live price list se jawab dein",
            )
            return
        reply = (
            "Document mil gaya hai. Team ko dikhana ho to 'team se "
            f"baat karni hai' likh dijiye. {choose_line}"
            if stored is not None
            else (
                "Document mil gaya hai. Team ko dikhana ho to 'team se "
                "baat karni hai' likh dijiye. Booking ke liye service "
                "ka naam likh dijiye."
            )
        )
        await _resend_or_text(reply)
        return
    await _send_whatsapp_reply(
        db,
        sender=wa_sender,
        business_id=business_id,
        customer=cust,
        conversation=conv,
        reply_text=UNSUPPORTED_TYPE_REPLY,
        pending_action=None,
        now=now,
        job_id=job_id,
    )


def _typed_list_choice(
    text: str, stored: dict[str, Any] | None
) -> tuple[str, Any] | None:
    """Typed number/'aur' ko last-shown list se jodo (G11/W07).

    Return ("tap", (kind, row_id, title)) ya ("page", page_no) ya
    None. Number hamesha dikhai gayi page ka number hai — customer
    jo dekhta hai wahi chunta hai.
    """
    if stored is None:
        return None
    low = _norm_text(text)
    items = list(stored.get("items") or [])
    page = int(stored.get("page") or 0)
    _sections, page_items, has_more = _page_sections(
        items, page=page, kind=str(stored.get("kind") or "slot"), section_title=""
    )
    if low in (
        "aur", "aur slots", "aur samay", "aur services", "more",
        "more times", "next", "aage",
    ):
        if has_more:
            return ("page", page + 1)
        return ("page", page)
    if re.fullmatch(r"\d{1,2}", low):
        n = int(low)
        if 1 <= n <= len(page_items):
            item = page_items[n - 1]
            return (
                "tap",
                (
                    str(stored.get("kind") or "slot"),
                    str(item.get("id") or ""),
                    str(item.get("label") or item.get("title") or ""),
                ),
            )
    return None


async def _transcribe_audio_part(
    db: AsyncSession,
    *,
    wa_sender: WhatsAppSender,
    voice_client: VoiceProvider,
    msg: Message,
    biz: Business,
    conv: Conversation,
    job_id: int,
    settings: Any,
) -> tuple[str | None, str | None]:
    """Ek voice note ka STT (G9: transcript wahi typed raasta leta hai).

    Return (transcript, failure_reply). Dono None nahi hote ek saath
    — transcript mile to failure None, warna failure reply text.
    """
    business_id = int(biz.id)
    conversation_id = int(conv.id)
    media_id = msg.media_id or ""
    try:
        audio_bytes = await wa_sender.download_media(media_id)
    except Exception as exc:
        print(f"job_id={job_id} media download fail error_class={type(exc).__name__}", flush=True)
        audio_bytes = b""
    if not audio_bytes:
        return None, STT_ASK_TEXT_REPLY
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
            business_id=business_id,
            conversation_id=conversation_id,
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
        return None, reply
    msg.body = stt_res.text
    await db.flush()
    return stt_res.text, None


async def _process_claimed_job(
    db: AsyncSession,
    *,
    job_id: int,
    msg: Message,
    conv: Conversation,
    cust: Customer,
    biz: Business,
    llm: LLMProvider | None = None,
    sender: WhatsAppSender | None = None,
    voice: VoiceProvider | None = None,
    use_postgres_checkpointer: bool = True,
    fail_watermark_hint: int | None = None,
) -> bool:
    """Claim ho chuke job ko per-customer lock ke andar process karo."""
    now = datetime.now(timezone.utc)
    _t_turn_start = time.monotonic()
    settings = get_settings()
    # Fix38: poore turn ke liye plain ids pehle pakdo. Burst claim,
    # expiry sweep, agent turn — har kadam commit/rollback kar sakta
    # hai, jiske baad msg/conv/cust/biz ke non-PK attributes expired
    # ho jate hain. Unhe seedha padhne par MissingGreenlet aata tha
    # aur job 'failed' mark ho jata tha (assert ok is True wale
    # saare failures yahi the). Niyam: ids hamesha ints se, non-PK
    # attributes sirf _refresh_rows ke turant baad.
    msg_id = int(msg.id)
    conv_id = int(conv.id)
    cust_id = int(cust.id)
    biz_id = int(biz.id)
    if sender is not None:
        wa_sender = sender
    else:
        from app.services.delivery import (
            WhatsAppNotConnectedError,
            resolve_sender_phone_id,
        )

        try:
            _phone_id = resolve_sender_phone_id(biz, settings)
        except WhatsAppNotConnectedError as exc:
            # Saaf error, platform number se chup-chaap nahi.
            await db.execute(
                text(
                    "UPDATE jobs SET status = 'failed', "
                    "last_error = :err, updated_at = now() "
                    "WHERE id = :id AND status = 'processing'"
                ),
                {"err": f"wa_not_connected: {exc}", "id": int(job_id)},
            )
            await db.commit()
            return False
        wa_sender = MetaWhatsAppClient(
            _phone_id, settings.wa_access_token)

    group_job_ids: list[int] = [job_id]
    # P10: fail-notify ka watermark — is turn me bani failed
    # Message row isse badi id legi. Query fail ho to inbound id
    # hi nishan hai (purani failed rows aam taur par isse chhoti
    # hoti hain).
    # Latency pack 3: claim ke RETURNING me watermark pehle hi
    # aa chuka hai (process_job) — wahi query yahan dobara chalti
    # thi, har turn ek bekaar Neon chakkar. Hint na mile (dusre
    # caller) to purana raasta waisa hi hai.
    fail_watermark = msg_id
    if fail_watermark_hint is not None:
        fail_watermark = max(msg_id, int(fail_watermark_hint))
    else:
        try:
            async with db.begin_nested():
                fail_watermark = max(
                    msg_id, await _conversation_message_watermark(db, conv_id)
                )
        except Exception:
            pass
    try:
        # G3: burst siblings ikatthe karo. Interactive tap group me ho
        # to coalescing band — tap apna alag turn hai (pehla message
        # chalega, baaki wapas pending).
        group_msgs, sibling_job_ids = await _collect_burst_group(
            db, first_job_id=job_id, first_msg=msg, conversation_id=conv_id
        )
        # Latency pack 3: refresh sirf tab jab sibling claim ka
        # commit hua ho (wahi rows expire karta hai). Sibling na
        # hon to rows claim JOIN se taaza hain aur group messages
        # _collect_burst_group khud refresh karke deta hai —
        # chaar type-query har turn bekaar jaati thi.
        if sibling_job_ids:
            await _refresh_rows(db, msg, conv, cust, biz)
        _t_burst_done = time.monotonic()
        group_job_ids = [job_id] + sibling_job_ids
        if len(group_msgs) > 1 and any(m.type == "interactive" for m in group_msgs):
            earliest = group_msgs[0]
            if int(earliest.id) != msg_id:
                # Deferral: pehle wala interactive turn pehle chalega.
                # Jobs pending chhodna akela kaafi nahi tha (polling
                # nahi hai — chhode hue jobs atak jate the); asal
                # guarantee process_job ke retry loop ki hai: wo
                # apna job pending dekh kar lock chhodta hai aur
                # settle hone tak dobara uthata hai.
                await _release_jobs(db, group_job_ids)
                print(
                    f"job_id={job_id} burst me interactive pehle hai — "
                    "jobs wapas pending",
                    flush=True,
                )
                return True
            await _release_jobs(db, sibling_job_ids)
            group_msgs = [msg]
            group_job_ids = [job_id]
            sibling_job_ids = []

        async def _done(status: str = "done", last_error: str | None = None) -> bool:
            await _finish_jobs(
                db,
                group_job_ids,
                status=status,
                last_error=last_error,
                first_job_id=job_id,
            )
            return True

        # G10: STOP/opt-out sabse pehle — human pause/AI band par bhi
        # compliance raasta chalta hai (M59/M64).
        if any(
            m.type == "text" and _is_opt_out_text(m.body) for m in group_msgs
        ):
            await _handle_opt_out(
                db,
                biz=biz,
                cust=cust,
                conv=conv,
                wa_sender=wa_sender,
                now=now,
                job_id=job_id,
                llm=llm,
                use_postgres_checkpointer=use_postgres_checkpointer,
            )
            return await _done()

        # Step 7: opt-out wapas (START / "phir se bhejo") — STOP ke
        # turant baad, human pause/AI band se pehle (compliance
        # raasta). Sirf asal opted-out customer par: warna "phir se
        # bhejo" list-dobara wala aam turn hai, yahan nahi phansta.
        _opt_in_msg = next(
            (
                m
                for m in group_msgs
                if m.type == "text" and is_opt_in_text(m.body)
            ),
            None,
        )
        if _opt_in_msg is not None and (
            bool(getattr(cust, "opted_out", False))
            or bool((cust.preferences or {}).get("opted_out_at"))
        ):
            await _handle_opt_in(
                db,
                biz=biz,
                cust=cust,
                conv=conv,
                wa_sender=wa_sender,
                text=_opt_in_msg.body or "",
                now=now,
                job_id=job_id,
            )
            return await _done()

        # g8 fix: AI flag hi sach hai. Har job par DB se taaza flag
        # padho; AI ON ho to ai_disabled-pause khud khatm karo
        # (handoff resolve + conv bot) — chahe pause requeue se
        # aaya ho, dashboard toggle se, ya purani inconsistent
        # state se. Dusre reason ka open handoff bacha ho to pause
        # asli hai (g7 raasta waisa hi rehta hai) aur neeche wala
        # human gate job ko paused_human skip karega. AI band ho
        # to resume bilkul nahi chalta. Resume idempotent hai aur
        # claim pehle hi ho chuka hai — double-process ka khatra
        # nahi.
        # Latency pack: AI flag ek hi baar padho (pehle gate par
        # dobara wahi query chalti thi). Toggle isi turn ke
        # beech badle to agla turn naya flag lega — kuch second
        # ka farq, gate ka sach phir bhi DB se hi aaya hai.
        _ai_on = await _ai_enabled_fresh(db, biz_id)
        if _ai_on and conv.status == "human":
            # Resume sirf human-pause par kaam ka hai; bot conv par
            # uski do query har turn ka kharcha thi. ai_disabled
            # handoff bot conv par bacha ho to wo agle human
            # pause / dashboard se saaf hoga, gate nahi rukta.
            was_human = True
            resumed_ids = await _resume_ai_disabled_conversations(db, [conv_id])
            if conv_id in resumed_ids:
                await db.commit()
                await _refresh_rows(db, biz, conv, cust, msg, *group_msgs)
                if was_human:
                    print(f"job_id={job_id} ai_disabled pause auto-resume (AI ON)", flush=True)
        if conv.status == "human":
            print(f"job_id={job_id} skipped (conversation paused in human handoff)", flush=True)
            # Resolve-Requeue fix: skip ko 'done' mat karo — 'skipped'
            # rakho taaki owner Resolve kare to ye message khud process
            # ho jaye, customer ko dobara bhejna na pade.
            return await _done(status="skipped", last_error="paused_human")

        # M6 Step 3: 24h expiry sweep — expire hue approvals ke customers
        # ko khabar jati hai (koi bhi job is business ka sweep chala deta
        # hai; decide/list raaste bhi sweep karte hain).
        _sweep_ran = False
        try:
            _sweep_key = f"expiry_sweep:{biz_id}"
            if _EXPIRY_SWEEP_CACHE.get(_sweep_key) is None:
                _sweep_ran = True
                from app.api.admin import notify_expired_approvals

                # Audit2 deadlock: ye turn cust_id ka advisory lock
                # pehle se pakde hai — sweep usi customer ke liye lock
                # dobara maangega to khud se atak jayega. Current
                # customer already-locked batao (khabar bina re-lock
                # jayegi); baaki customers par try-lock timeout lagega.
                await notify_expired_approvals(
                    db,
                    business_id=biz_id,
                    sender=wa_sender,
                    now=now,
                    already_locked_customer_id=cust_id,
                )
                _EXPIRY_SWEEP_CACHE.set(
                    _sweep_key, True, ttl_seconds=EXPIRY_SWEEP_TTL_SECONDS
                )
        except Exception as exc:
            _sweep_ran = True
            print(f"job_id={job_id} approval expiry sweep fail {type(exc).__name__}", flush=True)
            await db.rollback()
        # Fix38: sweep commit bhi kar sakta hai aur fail hone par
        # rollback bhi — dono ke baad biz.settings/conv.status
        # expired hote hain. Latency pack 3: sweep throttle par
        # ruka ho (zyadaatar turn) to kuch expire hi nahi hua —
        # chaar refresh query tab bekaar thi, sirf sweep chale
        # tab refresh karo.
        if _sweep_ran:
            await _refresh_rows(db, biz, conv, cust, msg, *group_msgs)
        # Latency pack 3: biz settings plain dict me yahin pakdo
        # (biz yahan pakka taaza hai) — send ke list raaste memory
        # toggle ke liye wahi settings DB se dobara padhte the.
        # Toggle isi turn ke beech badle to agla turn lega.
        _biz_settings_plain = dict(biz.settings or {})
        _voice_on = ai_flag_from_settings(_biz_settings_plain, "voice")
        _photo_on = ai_flag_from_settings(_biz_settings_plain, "photo")
        _biz_type_plain = str(biz.type or "")
        # Latency pack 4: opted_out_at plain value yahin pakdo —
        # graph turn ke andar customer row dobara padhta tha sirf
        # is ek nishan ke liye, jabki cust yahan taaza hai.
        _opted_out_at_plain = str(
            ((cust.preferences or {}).get("opted_out_at") or "")
        )

        # M6 Step 3: AI master toggle (S-11). AI band ho to bot jawab
        # nahi deta; message pehle hi save hai (webhook), aur handoff
        # queue me owner ko dikhta hai — chupchaap gayab nahi hota.
        # g8 fix: yahan bhi DB wala taaza flag hi sach hai.
        if not _ai_on:
            print(f"job_id={job_id} skipped (AI band hai — owner handoff)", flush=True)
            existing_handoff = (
                await db.execute(
                    select(Handoff).where(
                        Handoff.conversation_id == conv_id,
                        Handoff.status == "open",
                        Handoff.reason == "ai_disabled",
                    )
                )
            ).scalars().first()
            if existing_handoff is None:
                from app.services.handoff import request_handoff as _req_handoff

                await _req_handoff(
                    db,
                    conversation_id=conv_id,
                    reason="ai_disabled",
                    summary="AI band hai (Settings) — owner jawab de",
                )
            return await _done(status="skipped", last_error="ai_disabled")

        _cap_ok, _pending_discount_hint = (
            await _check_daily_cap_and_pending_discount(
                db, customer_id=cust_id, conversation_id=conv_id, now=now
            )
        )
        if not _cap_ok:
            db.add(
                SecurityEvent(
                    business_id=biz_id,
                    customer_id=cust_id,
                    event_type="rate_limit",
                    severity="medium",
                    details={"limit": DAILY_CUSTOMER_CAP},
                )
            )
            await _send_whatsapp_reply(
                db,
                sender=wa_sender,
                business_id=biz_id,
                customer=cust,
                conversation=conv,
                reply_text="Aaj ki daily message limit poori ho gayi hai. Kal phir baat karein ya call karein.",
                pending_action=None,
                now=now,
                job_id=job_id,
            )
            return await _done()

        # G11: pagination tap — worker khud agla page bhejta hai,
        # agent turn nahi chalta (pending_offer checkpoint me waisa
        # hi rehta hai, tap revalidation baad me hoga).
        slot_page = parse_slot_page_row_id(msg.reply_id) if msg.type == "interactive" else None
        service_page = parse_service_page_row_id(msg.reply_id) if msg.type == "interactive" else None
        booking_page = parse_booking_page_row_id(msg.reply_id) if msg.type == "interactive" else None
        staff_page = parse_staff_page_row_id(msg.reply_id) if msg.type == "interactive" else None
        page_tap = next(
            (p for p in (slot_page, service_page, booking_page, staff_page) if p is not None),
            None,
        )
        if page_tap is not None:
            stored = _fresh_last_list(cust, now)
            want_kind = (
                "slot" if slot_page is not None
                else "service" if service_page is not None
                else "booking" if booking_page is not None
                else "staff"
            )
            if stored is not None and stored.get("kind") == want_kind:
                await _send_list_page(
                    db,
                    sender=wa_sender,
                    customer=cust,
                    conversation=conv,
                    stored=stored,
                    page=int(page_tap),
                    now=now,
                    job_id=job_id,
                )
                return await _done()
            # List context gaya — agent turn contextual jawab dega
            # (user_text = "Aur samay" title).
            print(f"job_id={job_id} page tap bina list context — agent turn", flush=True)

        # G4: double-tap guards (agent turn se pehle, DB sach se).
        if msg.type == "interactive" and msg.reply_id == "order_confirm":
            dup = await _order_duplicate_reply(db, customer=cust, conversation=conv)
            if dup is not None:
                await _send_whatsapp_reply(
                    db,
                    sender=wa_sender,
                    business_id=biz_id,
                    customer=cust,
                    conversation=conv,
                    reply_text=dup,
                    pending_action=None,
                    now=now,
                    job_id=job_id,
                )
                print(f"job_id={job_id} order double-tap guard", flush=True)
                return await _done()
        if msg.type == "interactive" and msg.reply_id == "confirm_yes":
            dup = await _booking_duplicate_reply(
                db,
                customer=cust,
                conversation=conv,
                now=now,
                current_message_id=int(msg.id),
            )
            if dup is not None:
                await _send_whatsapp_reply(
                    db,
                    sender=wa_sender,
                    business_id=biz_id,
                    customer=cust,
                    conversation=conv,
                    reply_text=dup,
                    pending_action=None,
                    now=now,
                    job_id=job_id,
                )
                print(f"job_id={job_id} haan re-tap guard", flush=True)
                return await _done()
        if (
            msg.type == "interactive"
            and msg.reply_id
            and msg.reply_id.startswith("slot_")
            and slot_page is None
        ):
            dup = await _booking_duplicate_reply(
                db, customer=cust, conversation=conv, slot_tap_id=msg.reply_id
            )
            if dup is not None:
                await _send_whatsapp_reply(
                    db,
                    sender=wa_sender,
                    business_id=biz_id,
                    customer=cust,
                    conversation=conv,
                    reply_text=dup,
                    pending_action=None,
                    now=now,
                    job_id=job_id,
                )
                print(f"job_id={job_id} stale slot tap already-booked guard", flush=True)
                return await _done()
        if msg.type == "interactive" and msg.reply_id == "show_slots":
            # UX fix 1 stale guard: booking ke baad purane card ka
            # "Aur samay dekhein" tap list dobara nahi kholta — wahi
            # already-booked jawab. Booking se pehle ka tap dup
            # guard se nikal kar agent slot-ask raaste par jata hai.
            dup = await _booking_duplicate_reply(
                db,
                customer=cust,
                conversation=conv,
                now=now,
                current_message_id=int(msg.id),
            )
            if dup is not None:
                await _send_whatsapp_reply(
                    db,
                    sender=wa_sender,
                    business_id=biz_id,
                    customer=cust,
                    conversation=conv,
                    reply_text=dup,
                    pending_action=None,
                    now=now,
                    job_id=job_id,
                )
                print(f"job_id={job_id} stale show_slots already-booked guard", flush=True)
                return await _done()

        # Flows multi-select jawab (nfm_reply): body
        # "flow_selected:service_3,service_5", reply_id signed
        # flow_token. Token verify (signature/expiry/business/
        # customer) + replay rok + live DB whitelist + cap 3 ke
        # baad hi agent turn chalega; ids client se kabhi bharosa
        # nahi. Kuch bhi galat ho to safe jawab, booking nahi,
        # crash nahi. wa_message_id duplicate webhook pehle hi
        # rukta hai; token dobara submit yahan rukta hai.
        _flow_ids: list[int] = []
        _flow_date_iso: str | None = None
        _flow_time_cand: dict[str, Any] | None = None
        _flow_names: list[str] = []
        _is_flow_reply = bool(
            msg.type == "interactive"
            and (
                str(msg.body or "").startswith("flow_selected:")
                or str(msg.reply_id or "").startswith("flow1.")
                or msg.reply_id == "flow_invalid"
            )
        )
        if _is_flow_reply:
            _flow_token_in = str(msg.reply_id or "")
            _flow_payload = verify_flow_token(
                settings.wa_app_secret,
                _flow_token_in,
                business_id=biz_id,
                customer_id=cust_id,
                now_ts=int(now.timestamp()),
            )
            _flow_raw_ids = parse_selected_service_ids(
                str(msg.body or "").removeprefix("flow_selected:").split(",")
                if str(msg.body or "").startswith("flow_selected:")
                else []
            )
            _flow_ok = False
            if _flow_payload is not None and _flow_raw_ids:
                if is_flow_token_used(
                    cust.preferences, _flow_token_in, now_ts=int(now.timestamp())
                ):
                    print(f"job_id={job_id} flow token replay roka", flush=True)
                else:
                    _live_rows = await _live_service_rows(db, biz_id)
                    _live_by_id = {int(s.id): s for s in _live_rows}
                    _flow_ids = whitelist_service_ids(
                        _flow_raw_ids, list(_live_by_id.keys())
                    )
                    if _flow_ids:
                        _flow_ok = True
                        _flow_names = [_live_by_id[i].name for i in _flow_ids]
                        _flow_date_iso = _flow_payload.get("d")
                        _tc = _flow_payload.get("t")
                        _flow_time_cand = _tc if isinstance(_tc, dict) else None
                        # Token ab chala hua nishan: wahi Flow
                        # dobara submit booking dobara nahi kholega.
                        cust.preferences = mark_flow_token_used(
                            cust.preferences,
                            _flow_token_in,
                            exp=int(_flow_payload.get("exp") or 0),
                            now_ts=int(now.timestamp()),
                        )
            if not _flow_ok:
                await _send_whatsapp_reply(
                    db,
                    sender=wa_sender,
                    business_id=biz_id,
                    customer=cust,
                    conversation=conv,
                    reply_text=(
                        "Maafi, ye selection samajh nahi aaya. "
                        "Service ka naam likh dijiye, main booking aage badhata hoon."
                    ),
                    pending_action=None,
                    now=now,
                    job_id=job_id,
                )
                print(f"job_id={job_id} flow reply invalid -> safe reply", flush=True)
                return await _done()
            print(
                f"job_id={job_id} flow reply ok services={_flow_ids}",
                flush=True,
            )

        # Text parts banao: text + voice transcript + image caption.
        # Document caption media raaste par jata hai (price claim
        # guard); location note hokar parts se bahar rehti hai.
        voice_client = voice or get_voice_client()
        parts: list[str] = []
        is_voice = False
        stt_failure_reply: str | None = None
        doc_claim = False
        media_msgs: list[Message] = []
        for m in group_msgs:
            if m.type == "text":
                if (m.body or "").strip():
                    parts.append((m.body or "").strip())
            elif m.type == "audio":
                if not _voice_on:
                    # Voice band hai: STT bhi nahi, voice reply bhi
                    # nahi — text maango (toggle ka asal matlab).
                    if stt_failure_reply is None:
                        stt_failure_reply = (
                            "Voice note abhi band hai. Kripya apna "
                            "message text me likh dijiye.")
                elif (m.body or "").strip():
                    parts.append((m.body or "").strip())
                    is_voice = True
                else:
                    transcript, failure = await _transcribe_audio_part(
                        db,
                        wa_sender=wa_sender,
                        voice_client=voice_client,
                        msg=m,
                        biz=biz,
                        conv=conv,
                        job_id=job_id,
                        settings=settings,
                    )
                    if transcript:
                        parts.append(transcript.strip())
                        is_voice = True
                    elif stt_failure_reply is None:
                        stt_failure_reply = failure
            elif m.type == "image" and _photo_on and (m.body or "").strip():
                parts.append((m.body or "").strip())
            elif m.type == "document":
                if _is_doc_price_claim(m.body):
                    doc_claim = True
                media_msgs.append(m)
            elif m.type == "interactive":
                parts.append((m.body or "").strip())
            elif m.type == "location":
                prefs = dict(cust.preferences or {})
                prefs["last_location"] = {"text": m.body or "Location", "at": now.isoformat()}
                cust.preferences = prefs
                media_msgs.append(m)
            else:
                media_msgs.append(m)

        if doc_claim:
            doc_msg = next(m for m in media_msgs if m.type == "document")
            await _handle_media_message(
                db,
                biz=biz,
                cust=cust,
                conv=conv,
                wa_sender=wa_sender,
                msg=doc_msg,
                now=now,
                job_id=job_id,
                photo_enabled=_photo_on,
            )
            return await _done()

        if not parts:
            if stt_failure_reply is not None:
                await _send_whatsapp_reply(
                    db,
                    sender=wa_sender,
                    business_id=biz_id,
                    customer=cust,
                    conversation=conv,
                    reply_text=stt_failure_reply,
                    pending_action=None,
                    now=now,
                    job_id=job_id,
                )
                return await _done()
            # G9: media-only group — aakhri media par contextual jawab.
            media_msg = media_msgs[-1] if media_msgs else msg
            print(f"job_id={job_id} media type={media_msg.type} -> contextual reply", flush=True)
            await _handle_media_message(
                db,
                biz=biz,
                cust=cust,
                conv=conv,
                wa_sender=wa_sender,
                msg=media_msg,
                now=now,
                job_id=job_id,
                photo_enabled=_photo_on,
            )
            return await _done()

        # G3: lagataar dohre fragments ek karo ("Hi" x10 -> ek "Hi"),
        # phir saare parts ek turn ka user_text bante hain.
        deduped: list[str] = []
        for p in parts:
            if not deduped or deduped[-1].lower() != p.lower():
                deduped.append(p)
        user_text = " ".join(deduped)[:2000]

        # G10: abuse/emergency — fixed escalation, LLM band.
        abuse_kind = _abuse_or_emergency_kind(user_text)
        if abuse_kind is not None:
            await _handle_abuse_or_emergency(
                db,
                biz=biz,
                cust=cust,
                conv=conv,
                wa_sender=wa_sender,
                now=now,
                job_id=job_id,
                kind=abuse_kind,
            )
            return await _done()

        # Step 7 memory bhoolna: "bhool jao / meri pasand hata do"
        # deterministic hai, LLM nahi — pasand delete + bold jawab.
        # Approval pending ho tab bhi pehle ye (pasand ka haq discount
        # faisle se alag hai; pending approval chhoota nahi).
        if msg.type != "interactive" and is_forget_text(user_text):
            await _handle_forget_memory(
                db,
                biz=biz,
                cust=cust,
                conv=conv,
                wa_sender=wa_sender,
                text=user_text,
                now=now,
                job_id=job_id,
            )
            return await _done()

        # Step 7 injection -> approval: chaalaki + discount-price
        # dono hon tabhi case banta hai. Akela discount aam approval
        # raasta, akela injection aam scope raasta — matrix waisa hi.
        if msg.type != "interactive":
            _injection = detect_injection_price_attempt(user_text)
            if _injection is not None:
                await _handle_injection_attempt(
                    db,
                    biz=biz,
                    cust=cust,
                    conv=conv,
                    wa_sender=wa_sender,
                    text=user_text,
                    attempt=_injection,
                    now=now,
                    job_id=job_id,
                )
                return await _done()

        # G4: typed "Order confirm" dohra bhi wahi guard.
        if msg.type != "interactive" and _norm_text(user_text) in (
            "order confirm",
            "order confirm karo",
            "order confirm kar do",
            "order pakka",
            "order pakka karo",
        ):
            dup = await _order_duplicate_reply(db, customer=cust, conversation=conv)
            if dup is not None:
                await _send_whatsapp_reply(
                    db,
                    sender=wa_sender,
                    business_id=biz_id,
                    customer=cust,
                    conversation=conv,
                    reply_text=dup,
                    pending_action=None,
                    now=now,
                    job_id=job_id,
                )
                return await _done()

        # G7: approval pending rehte wapasi/naya amount/price sawal.
        if msg.type != "interactive":
            handled_reply = await _approval_pending_precheck(
                db,
                biz=biz,
                cust=cust,
                conv=conv,
                text=user_text,
                now=now,
                llm=llm,
                use_postgres_checkpointer=use_postgres_checkpointer,
                biz_type=_biz_type_plain,
                pending_discount_hint=_pending_discount_hint,
            )
            if handled_reply is not None:
                await _send_whatsapp_reply(
                    db,
                    sender=wa_sender,
                    business_id=biz_id,
                    customer=cust,
                    conversation=conv,
                    reply_text=handled_reply,
                    pending_action=None,
                    now=now,
                    job_id=job_id,
                )
                print(f"job_id={job_id} approval-pending precheck handled", flush=True)
                return await _done()

        if _flow_ids:
            # Agent turn ko sach wala text: chuni services ke naam
            # (live DB se). Supervisor tap se booking intent
            # pakdega; asal ids graph context se jati hain.
            user_text = (
                " aur ".join(_flow_names) + " dono book kar do"
                if len(_flow_names) > 1
                else f"{_flow_names[0]} book kar do"
            )
        # M6 Step 1: tapped row ids agent turn ko jate hain.
        slot_tap_id = (
            msg.reply_id
            if (
                msg.type == "interactive"
                and msg.reply_id
                and msg.reply_id.startswith("slot_")
                and slot_page is None
            )
            else None
        )
        service_tap_id = (
            msg.reply_id
            if (
                msg.type == "interactive"
                and msg.reply_id
                and msg.reply_id.startswith("service_")
                and service_page is None
            )
            else None
        )
        if _flow_ids:
            # Pehli chuni service tap jaisi: booking intent +
            # handoff guard supervisor me waisa hi chalega.
            service_tap_id = build_service_row_id(_flow_ids[0])
        # Area A G6: booking list tap -> booking_tap_id graph tak.
        booking_tap_id = (
            msg.reply_id
            if (
                msg.type == "interactive"
                and msg.reply_id
                and msg.reply_id.startswith("booking_")
                and booking_page is None
            )
            else None
        )
        # Fix38: staff/typed list reads cust.preferences padhte
        # hain. Latency pack 3: aam text turn par beech me koi
        # commit nahi hua (approval precheck khaali lautaa hai),
        # cust claim/sweep refresh se taaza hai — refresh sirf
        # voice/media turn par, jahan transcribe/media kadam
        # commit kar sakte hain.
        if is_voice or media_msgs:
            await _refresh_rows(db, cust)
        # Area A G8: staff tap -> staff naam text (nodes ka
        # _choice_from_text naam se chunta hai; graph me staff_tap_id
        # param nahi hai).
        if (
            msg.type == "interactive"
            and msg.reply_id
            and msg.reply_id.startswith("staff_")
            and staff_page is None
        ):
            _stored_staff = _fresh_last_list(cust, now)
            _staff_label = None
            if _stored_staff is not None and _stored_staff.get("kind") == "staff":
                for _it in list(_stored_staff.get("items") or []):
                    if str(_it.get("id")) == msg.reply_id:
                        _staff_label = str(_it.get("label") or _it.get("title") or "")
                        break
            if _staff_label:
                user_text = _staff_label
            print(f"job_id={job_id} staff tap id={msg.reply_id} label={_staff_label!r}", flush=True)

        # G11: typed number / "aur" last-shown list se resolve karo.
        # Latency pack: upar wala cust refresh hi kaafi hai — beech
        # me koi commit nahi hua, dobara refresh sirf deri tha.
        if msg.type != "interactive":
            stored = _fresh_last_list(cust, now)
            choice = _typed_list_choice(user_text, stored)
            if choice is not None and stored is not None:
                if choice[0] == "page":
                    await _send_list_page(
                        db,
                        sender=wa_sender,
                        customer=cust,
                        conversation=conv,
                        stored=stored,
                        page=int(choice[1]),
                        now=now,
                        job_id=job_id,
                    )
                    return await _done()
                _kind, row_id, title = choice[1]
                if _kind == "slot":
                    slot_tap_id = row_id
                elif _kind == "booking":
                    booking_tap_id = row_id
                elif _kind == "staff":
                    pass  # user_text = staff naam (label) hi choice hai
                else:
                    service_tap_id = row_id
                user_text = title or user_text
                print(
                    f"job_id={job_id} typed list choice kind={_kind} row={row_id}",
                    flush=True,
                )

        _t_agent_start = time.monotonic()
        try:
            result = await asyncio.wait_for(
                run_agent_turn(
                    db,
                    business=biz,
                    customer_id=cust_id,
                    conversation_id=conv_id,
                    user_message=user_text,
                    llm=llm,
                    use_postgres_checkpointer=use_postgres_checkpointer,
                    now=now,
                    job_id=job_id,
                    slot_tap_id=slot_tap_id,
                    service_tap_id=service_tap_id,
                    booking_tap_id=booking_tap_id,
                    flow_service_ids=_flow_ids or None,
                    flow_date_iso=_flow_date_iso,
                    flow_time_cand=_flow_time_cand,
                    customer_opted_out_at=_opted_out_at_plain,
                ),
                timeout=25.0,
            )
        except asyncio.TimeoutError:
            # LLM timeout fallback (27 Dec live job 111): pehle
            # raise hota tha, job failed, customer ko kuch nahi
            # gaya aur retry bhi nahi (failed job dead hai).
            # Ab imaandar fallback jawab bhej kar job done.
            # Booking ka koi vaada nahi, sirf team connect.
            print(f"job_id={job_id} llm timeout after 25s error_class=timeout fallback bheja", flush=True)
            await db.rollback()
            await _refresh_cust_conv(db, cust, conv)
            await _send_whatsapp_reply(
                db,
                sender=wa_sender,
                business_id=biz_id,
                customer=cust,
                conversation=conv,
                reply_text=_lt(detect_language(user_text), "provider_fail"),
                pending_action=None,
                now=now,
                job_id=job_id,
                already_fresh=True,
                business_settings=_biz_settings_plain,
            )
            return await _done()
        print(f"job_id={job_id} llm reply ready", flush=True)
        _t_reply_ready = time.monotonic()
        # Fix38: agent turn ke andar nodes commit/rollback karte
        # hain — turn rows expired ho sakte hain. Send se pehle
        # refresh pakka, warna _send_whatsapp_reply ke kwargs /
        # wa_id padhne par MissingGreenlet -> job failed.
        # Latency pack: ek hi refresh (pehle do the + jobs update
        # query), memory record send ke BAAD hai — customer ko
        # jawab pehle mile, pasand phir bhi agle turn se pehle
        # likh jati hai kyunki customer lock _done tak held hai.
        # Latency pack 2: send ko sirf cust+conv chahiye (biz_id
        # plain int jata hai, msg send me padha hi nahi jata) —
        # refresh 4 query se 2 query.
        await _refresh_cust_conv(db, cust, conv)
        await _send_whatsapp_reply(
            db,
            sender=wa_sender,
            business_id=biz_id,
            customer=cust,
            conversation=conv,
            reply_text=result["reply"],
            pending_action=result.get("pending_action"),
            now=now,
            voice_client=voice_client,
            reply_with_voice=is_voice and _voice_on,
            job_id=job_id,
            pending_offer=result.get("pending_offer"),
            pending_order=result.get("pending_order"),
            reply_kind=result.get("reply_kind"),
            pending_booking_context=result.get("pending_booking_context"),
            pending_approval=result.get("pending_approval"),
            discount_context=result.get("discount_context"),
            already_fresh=True,
            business_settings=_biz_settings_plain,
        )
        print(f"job_id={job_id} reply send ok", flush=True)
        _t_sent = time.monotonic()
        _precheck_ms = int((_t_agent_start - _t_turn_start) * 1000)
        _agent_ms = int((_t_reply_ready - _t_agent_start) * 1000)
        _send_ms = int((_t_sent - _t_reply_ready) * 1000)
        print(
            f"job_id={job_id} turn timing precheck_ms={_precheck_ms} "
            f"burst_ms={int((_t_burst_done - _t_turn_start) * 1000)} "
            f"gates_ms={int((_t_agent_start - _t_burst_done) * 1000)} "
            f"agent_ms={_agent_ms} "
            f"send_ms={_send_ms} "
            f"total_ms={int((_t_sent - _t_turn_start) * 1000)} "
            f"budget_ok={1 if _latency_budget_ok(_precheck_ms, _agent_ms, _send_ms) else 0}",
            flush=True,
        )
        # Lead (Shivam 2027-01-01): iraada dikha par booking
        # confirm nahi hui to lead bane. Confirm ho chuki ho to
        # pending_* khaali hai, lead nahi banega.
        try:
            from app.services.leads import (
                lead_intent_from_result,
                record_lead_intent,
            )

            _intent = lead_intent_from_result(result)
            if _intent is not None:
                await record_lead_intent(
                    db, customer_id=cust_id,
                    interest=_intent[0], score=_intent[1],
                )
        except Exception as _lead_exc:
            await db.rollback()
            print(
                f"job_id={job_id} lead record fail "
                f"error={type(_lead_exc).__name__}",
                flush=True,
            )
        # Step 7 memory send ke baad (upar wajah hai). Send fail
        # ho to pasand nahi likhti — jawab gaya hi nahi, booking
        # confirm customer tak pahuncha hi nahi.
        await _record_memory_from_reply(
            db,
            business_id=biz_id,
            customer_id=cust_id,
            reply_text=str(result.get("reply") or ""),
            user_text=user_text,
            now=now,
        )
        flush_tracing()
        return await _done()
    except Exception as exc:
        # Fix18: sirf exception ka naam kaafi nahi tha — asal wajah
        # (jaise _finish_jobs ka SQL syntax error) chhup jati thi aur
        # har failure ek jaisa dikhta tha. Poora repr (truncated)
        # last_error me rakho taaki wajah DB se hi dikhe. Handler
        # khud fail ho to bhi False wapas jaye, asal exception na
        # dabey aur job 'processing' me atke to sweep sambhalega.
        err_repr = repr(exc)[:500]
        print(
            f"job_id={job_id} process fail {err_repr[:300]}",
            flush=True,
        )
        try:
            await db.rollback()
            await db.execute(
                text(
                    # Reply ja chuka job 'done' hai — baad ki
                    # galti (memory record aadi) use failed karke
                    # dobara chalane layak mat banao.
                    "UPDATE jobs SET status = 'failed', last_error = :err, updated_at = now() "
                    "WHERE id IN :ids AND status = 'processing'"
                ).bindparams(bindparam("ids", expanding=True)),
                {"ids": [int(i) for i in group_job_ids], "err": err_repr},
            )
            # P10: owner ko khabar — par send fail par failed
            # Message row ka delivery listener pehle hi
            # notification bana chuka hota hai; helper wahi
            # jaanch karke dobara nahi banata.
            await _maybe_notify_job_failed(
                db,
                business_id=biz_id,
                conversation_id=conv_id,
                after_message_id=fail_watermark,
                detail=(
                    "Customer ke message ka jawab taiyaar nahi ho "
                    "paya — chat me dekho"
                ),
                job_id=job_id,
            )
            await db.commit()
            await _sync_job_identity(db, [int(i) for i in group_job_ids])
        except Exception as handler_exc:
            print(
                f"job_id={job_id} fail-mark bhi fail {type(handler_exc).__name__}",
                flush=True,
            )
            try:
                await db.rollback()
            except Exception:
                pass
        return False


async def process_job(
    db: AsyncSession,
    *,
    job_id: int,
    llm: LLMProvider | None = None,
    sender: WhatsAppSender | None = None,
    voice: VoiceProvider | None = None,
    use_postgres_checkpointer: bool = True,
) -> bool:
    """Claim a single job atomically and process it under a per-customer lock.

    G3/G4 kram: pehle customer pehchano, phir lock lo, phir claim
    karo. Lock se pehle claim karne par sibling jobs 'processing' me
    atak jate the aur burst coalescing unhe pakad nahi pata tha —
    turns ulta kram me chal sakte the.
    """
    # Fix18: claim-phase (peek/lock/claim/gets) par koi handler nahi
    # tha — wahan ki galti exception bankar bahar jati thi aur job
    # 'processing' me atak sakta tha. Ab: claim ho chuka ho to job
    # repr ke saath failed; claim na hua ho to job pending rehta hai
    # (dusra worker/sweep use utha sakta hai), sirf False wapas.
    # _process_claimed_job ka apna handler hai; uska result mil
    # chuka ho to lock-band ki galti use nahi badlegi.
    try:
        peek = (
            await db.execute(
                text(
                    """
                    SELECT j.message_id, c.customer_id, c.id,
                           cu.business_id
                    FROM jobs j
                    JOIN messages m ON m.id = j.message_id
                    JOIN conversations c ON c.id = m.conversation_id
                    JOIN customers cu ON cu.id = c.customer_id
                    WHERE j.id = :job_id
                    """
                ),
                {"job_id": job_id},
            )
        ).first()
    except Exception as exc:
        print(
            f"job_id={job_id} peek fail {repr(exc)[:300]}",
            flush=True,
        )
        try:
            await db.rollback()
        except Exception:
            pass
        return False
    if peek is None:
        return False
    customer_id = int(peek[1])
    peek_conversation_id = int(peek[2])
    peek_message_id = int(peek[0])
    peek_business_id = int(peek[3]) if peek[3] is not None else None
    # P10 fail-notify ke nishan: claim ke baad pakde jate hain.
    fail_watermark = 0
    claimed_business_id: int | None = None

    # G3 deferral retry (fixfull 2026-12-20, failure 10): ek round
    # me job settle na ho (interactive deferral ne use pending
    # chhod diya, ya claim kisi sibling-claim se takra gaya) to
    # lock chhod kar dobara uthao. Polling nahi hai, isliye bina
    # is loop ke deferred jobs pending me atak jate the. Sabse
    # purana pending job kabhi defer nahi karta, isliye har round
    # me kam se kam ek job settle hota hai — livelock nahi.
    for _round in range(PROCESS_JOB_MAX_ROUNDS):
        claimed_ours = False
        turn_result: bool | None = None
        deferred = False
        try:
            async with customer_advisory_lock(db, customer_id):
                claimed = (
                    await db.execute(
                        text(
                            """
                            UPDATE jobs
                            SET status = 'processing', locked_at = now(), attempts = attempts + 1, updated_at = now()
                            WHERE id = (
                                SELECT id FROM jobs
                                WHERE id = :job_id AND status = 'pending'
                                  AND attempts < :max_attempts
                                FOR UPDATE SKIP LOCKED
                            )
                            RETURNING id, message_id,
                              (SELECT COALESCE(MAX(m2.id), 0) FROM messages m2
                                WHERE m2.conversation_id = :conv_id) AS watermark
                            """
                        ),
                        {"job_id": job_id,
                         "conv_id": peek_conversation_id,
                         "max_attempts": MAX_JOB_ATTEMPTS},
                    )
                ).first()
                if claimed is None:
                    # Claim na milna hamesha nakami nahi hai: job
                    # pehle hi settle ho chuka ho sakta hai (text
                    # burst me sibling turn ne use coalesce karke
                    # done kar diya). DB wala status hi sach hai.
                    _job_row = (
                        await db.execute(
                            text(
                                "SELECT status, attempts FROM jobs "
                                "WHERE id = :id"
                            ),
                            {"id": int(job_id)},
                        )
                    ).first()
                    status = _job_row[0] if _job_row else None
                    if status in ("done", "skipped"):
                        return True
                    if status is None or status == "failed":
                        return False
                    if (
                        status == "pending"
                        and int(_job_row[1] or 0) >= MAX_JOB_ATTEMPTS
                    ):
                        # Poison cap: ye job phir kabhi nahi
                        # chalega — dead karo (atomic guard ke
                        # saath, taaki race me koi aur haalat na
                        # badle) aur owner ko khabar do.
                        _dead = await db.execute(
                            text(
                                """
                                UPDATE jobs
                                SET status = 'failed',
                                    last_error = :err,
                                    locked_at = NULL,
                                    updated_at = now()
                                WHERE id = :id AND status = 'pending'
                                  AND attempts >= :max_attempts
                                """
                            ),
                            {
                                "id": int(job_id),
                                "err": JOB_ATTEMPTS_EXHAUSTED_ERROR,
                                "max_attempts": MAX_JOB_ATTEMPTS,
                            },
                        )
                        if _dead.rowcount:
                            print(
                                f"job_id={job_id} attempts cap "
                                f"({MAX_JOB_ATTEMPTS}) — job failed",
                                flush=True,
                            )
                            await _maybe_notify_job_failed(
                                db,
                                business_id=peek_business_id,
                                conversation_id=peek_conversation_id,
                                after_message_id=max(
                                    fail_watermark, peek_message_id
                                ),
                                detail=(
                                    "Customer ka message baar-baar "
                                    "fail ho gaya — chat me dekho"
                                ),
                                job_id=int(job_id),
                            )
                            await db.commit()
                            await _sync_job_identity(db, [int(job_id)])
                        return False
                    # pending/processing: kisi aur ke claim se
                    # takraav — lock chhod kar agle round me uthao.
                    deferred = True
                else:
                    claimed_ours = True
                    # Latency pack 2: _sync_job_identity yahan bekaar
                    # tha (Job object identity map me hai hi nahi, peek
                    # raw SQL tha) aur watermark alag query tha — ab
                    # claim ke RETURNING me hi aa jata hai. P10 sach
                    # wahi: is claim ke baad bani failed Message row
                    # hi is turn ki hogi.
                    fail_watermark = max(int(claimed[1]), int(claimed[2] or 0))

                    # Latency pack 2: msg+conv+cust+biz chaar alag get
                    # ki jagah ek JOIN query (4 Neon chakkar -> 1).
                    _row = (
                        await db.execute(
                            select(Message, Conversation, Customer, Business)
                            .join(Conversation, Conversation.id == Message.conversation_id)
                            .join(Customer, Customer.id == Conversation.customer_id)
                            .join(Business, Business.id == Customer.business_id)
                            .where(Message.id == int(claimed[1]))
                        )
                    ).first()
                    msg = _row[0] if _row else None
                    if msg is None:
                        _biz_missing = None
                        try:
                            async with db.begin_nested():
                                _biz_missing = (
                                    await db.execute(
                                        text(
                                            "SELECT cu.business_id FROM "
                                            "conversations c JOIN customers "
                                            "cu ON cu.id = c.customer_id "
                                            "WHERE c.id = :cid"
                                        ),
                                        {"cid": peek_conversation_id},
                                    )
                                ).scalar_one_or_none()
                        except Exception:
                            _biz_missing = None
                        await db.execute(
                            text("UPDATE jobs SET status = 'failed', last_error = 'message missing' WHERE id = :id"),
                            {"id": job_id},
                        )
                        await _maybe_notify_job_failed(
                            db,
                            business_id=(
                                int(_biz_missing)
                                if _biz_missing is not None
                                else None
                            ),
                            conversation_id=peek_conversation_id,
                            after_message_id=fail_watermark,
                            detail=(
                                "Customer ka message process nahi ho "
                                "paya — chat me dekho"
                            ),
                            job_id=job_id,
                        )
                        await db.commit()
                        await _sync_job_identity(db, [int(job_id)])
                        return False

                    conv, cust, biz = _row[1], _row[2], _row[3]
                    if cust is not None:
                        claimed_business_id = int(cust.business_id)
                    if not conv or not cust or not biz:
                        await db.execute(
                            text("UPDATE jobs SET status = 'failed', last_error = 'conversation/customer/business missing' WHERE id = :id"),
                            {"id": job_id},
                        )
                        await _maybe_notify_job_failed(
                            db,
                            business_id=claimed_business_id,
                            conversation_id=peek_conversation_id,
                            after_message_id=fail_watermark,
                            detail=(
                                "Customer ka message process nahi ho "
                                "paya — chat me dekho"
                            ),
                            job_id=job_id,
                        )
                        await db.commit()
                        await _sync_job_identity(db, [int(job_id)])
                        return False

                    print(f"job_id={job_id} lock acquired -> job start", flush=True)
                    turn_result = await _process_claimed_job(
                        db,
                        job_id=job_id,
                        msg=msg,
                        conv=conv,
                        cust=cust,
                        biz=biz,
                        llm=llm,
                        sender=sender,
                        voice=voice,
                        use_postgres_checkpointer=use_postgres_checkpointer,
                        fail_watermark_hint=fail_watermark,
                    )
            if not deferred:
                # Turn ke baad apna job pending bacha hai to ye
                # interactive deferral tha (turn chala hi nahi) —
                # settle hone tak retry karo, True jhootha mat do.
                status = (
                    await db.execute(
                        text("SELECT status FROM jobs WHERE id = :id"),
                        {"id": int(job_id)},
                    )
                ).scalar_one_or_none()
                if status != "pending":
                    return bool(turn_result)
                deferred = True
            print(
                f"job_id={job_id} deferral round={_round + 1} — "
                "lock chhod kar dobara uthayenge",
                flush=True,
            )
            await asyncio.sleep(PROCESS_JOB_RETRY_SLEEP_SECONDS)
            continue
        except Exception as exc:
            if turn_result is not None:
                return bool(turn_result)
            err_repr = repr(exc)[:500]
            print(
                f"job_id={job_id} claim-phase fail {err_repr[:300]}",
                flush=True,
            )
            try:
                await db.rollback()
                if claimed_ours:
                    _fail_res = await db.execute(
                        text(
                            "UPDATE jobs SET status = 'failed', last_error = :err, updated_at = now() WHERE id = :id AND status = 'processing'"
                        ),
                        {"id": job_id, "err": err_repr},
                    )
                    if _fail_res.rowcount:
                        # P10: claim-phase fail me aam taur par koi
                        # send hua hi nahi hota — phir bhi helper
                        # failed Message row jaanch kar hi
                        # notification banata hai.
                        _biz_claim = claimed_business_id
                        if _biz_claim is None:
                            try:
                                async with db.begin_nested():
                                    _biz_claim = (
                                        await db.execute(
                                            text(
                                                "SELECT cu.business_id FROM "
                                                "conversations c JOIN "
                                                "customers cu "
                                                "ON cu.id = c.customer_id "
                                                "WHERE c.id = :cid"
                                            ),
                                            {"cid": peek_conversation_id},
                                        )
                                    ).scalar_one_or_none()
                            except Exception:
                                _biz_claim = None
                        await _maybe_notify_job_failed(
                            db,
                            business_id=(
                                int(_biz_claim)
                                if _biz_claim is not None
                                else None
                            ),
                            conversation_id=peek_conversation_id,
                            after_message_id=fail_watermark,
                            detail=(
                                "Customer ka message process nahi ho "
                                "paya — chat me dekho"
                            ),
                            job_id=job_id,
                        )
                    await db.commit()
                    await _sync_job_identity(db, [int(job_id)])
            except Exception as handler_exc:
                print(
                    f"job_id={job_id} claim fail-mark bhi fail {type(handler_exc).__name__}",
                    flush=True,
                )
                try:
                    await db.rollback()
                except Exception:
                    pass
            return False
    print(
        f"job_id={job_id} deferral rounds khatm — job pending hai, "
        "agla kick/sweep uthayega",
        flush=True,
    )
    return False
