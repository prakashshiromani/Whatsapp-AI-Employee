"""Help Bot API — mobile + web, ek hi service (M7 Step 7).

Mobile (business_id token se; Q&A + apni chat history owner/
team dono ko, draft banana/confirm/reject/undo owner-only):
  GET  /api/mobile/v1/help-bot/qa
  GET  /api/mobile/v1/help-bot/state
       -> {ok, pending_draft|null, last_change|null,
           chats[], active_chat_id, messages[]}
  GET  /api/mobile/v1/help-bot/chats -> {ok, chats[]}
  POST /api/mobile/v1/help-bot/chats -> nayi khaali chat
  GET  /api/mobile/v1/help-bot/chats/{id}
       -> {ok, chat, messages[], pending_draft, last_change}
  DELETE /api/mobile/v1/help-bot/chats/{id}
  POST /api/mobile/v1/help-bot/qa/save {question, answer,
       chat_id?} — Q&A tap bhi history me save hota hai
  Chat history server par save hoti hai (help_bot_chats /
  help_bot_chat_messages): app band karke kholo, purani baat
  wapas. Har message/confirm/reject/undo apni chat_id ke saath
  save hota hai; chat_id na bhejo to nayi chat banti hai aur
  jawab me chat_id aata hai. Dusre business/admin ki chat 404.
  POST /api/mobile/v1/help-bot/message {text, language?}
  POST /api/mobile/v1/help-bot/voice   (multipart audio + mode
       LAZMI: mode=transcribe par sirf {text}, mode=message par
       transcript se draft; mode gayab/galat = 422)
  POST /api/mobile/v1/help-bot/photo   (multipart image + caption?)
  POST /api/mobile/v1/help-bot/pdf     (multipart pdf + caption?)
  POST /api/mobile/v1/help-bot/drafts/{id}/confirm
  POST /api/mobile/v1/help-bot/drafts/{id}/reject
  POST /api/mobile/v1/help-bot/changes/{id}/undo
Web (session owner-only): wahi raaste /dashboard/help-bot ke
neeche — page, qa, state, message, photo, pdf,
drafts/{id}/confirm, drafts/{id}/reject, changes/{id}/undo.
Web 401 = {ok:false, error:{code:"session_expired", message}}
(page GET par login redirect purana hi).

Idempotency (H15): message/confirm/undo/reject (mobile+web) par
optional header `X-Idempotency-Key` (<=128 akshar). Wahi key +
wahi payload dobara aaye to purana safal jawab hi laut-ta hai,
duplicate draft/change nahi banta. Wahi key + alag payload =
409 idempotency_key_reused. Bhandar in-memory hai (wajah
notes-api.md me): ek process ke andar pakka, restart/multi-
worker par purani key bhool sakta hai — DB table ke liye
migration chahiye jo is pack ke dayre me nahi hai.

Jawab shape contract wala hai: {ok:true, reply, kind, draft,
warnings:[saari]} / {ok:false, error:{code,message}}. Draft
payload me expires_at (ISO-8601 UTC) hamesha hota hai. Expire
draft confirm = 410 draft_expired, reject kiya draft confirm =
409 draft_rejected. Mobile auth: Q&A/history require_mobile_admin
(owner+team),
draft/badlav require_mobile_owner (team ko 403). Team ka
message/photo/pdf/voice bhi owner-only hai kyunki usse draft
ban sakta hai aur naya draft business ke purane pending draft
ko expire kar deta hai — team owner ka draft nahi maar sakta.
Web auth dashboard cookie session + _owner_gate (owner-only,
waisa hi rakha hai; app token se web raaste nahi chalte).
business_id client se kabhi nahi — token/session ke biz se.

Voice: maujooda Sarvam STT (app/providers/voice.py) reuse.
Photo: vision backend hai hi nahi — photo padhne ka daava nahi;
caption/manual details se draft, warna saaf clarify.
"""
from __future__ import annotations

import asyncio
import copy
import hashlib
import logging
import re
import time
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

from fastapi import (
    APIRouter,
    Cookie,
    Depends,
    File,
    Form,
    Header,
    Request,
    UploadFile,
)
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.mobile import (
    MobileContext,
    MobileError,
    _counter_hit,
    require_mobile_admin,
    require_mobile_owner,
)
from app.config import get_settings
from app.db.connection import get_db
from app.db.models import (
    HelpBotChange,
    HelpBotChat,
    HelpBotChatMessage,
    HelpBotDraft,
)
from app.services import help_bot as hb

router = APIRouter(tags=["help-bot"])
log = logging.getLogger(__name__)

# Dictation STT ka kul budget — isse zyada der ho to saaf error,
# app ka spinner kabhi hamesha ke liye na atke.
VOICE_STT_TIMEOUT_SECONDS = 25.0
# PDF extraction ka kul budget + page hadd (Medium): bhaari PDF
# thread hamesha ke liye na roke.
PDF_EXTRACT_TIMEOUT_SECONDS = 20.0
MAX_PDF_PAGES = 50

MESSAGE_RATE_LIMIT = 30  # message / minute / admin
MEDIA_RATE_LIMIT = 10  # voice/photo/pdf / minute / admin
# Confirm/undo/reject message ginati se ALAG (Medium): 30 message
# ke baad bhi Haan dab sake, warna draft atka reh jata tha.
ACTION_RATE_LIMIT = 30  # confirm/undo/reject / minute / admin
MAX_AUDIO_BYTES = 10 * 1024 * 1024
MAX_PHOTO_BYTES = 5 * 1024 * 1024
MAX_PDF_BYTES = 10 * 1024 * 1024  # onboarding wala hi cap
# Caption hadd service wali text hadd ke barabar; isse lamba
# caption kat-ta hai par warning ke saath, chup-chaap nahi.
MAX_CAPTION_CHARS = hb.MAX_TEXT_CHARS
# Message par API hadd service se badi rakhi hai taaki >8000 par
# service ka warning-wala raasta chale (Low: pehle API 422 de
# deta tha, warning kabhi aati hi nahi thi). Ye sirf abuse-cap hai.
MAX_MESSAGE_CHARS = 100_000
MAX_IDEMPOTENCY_KEY_CHARS = 128
IDEMPOTENCY_TTL_SECONDS = 24 * 60 * 60
IDEMPOTENCY_MAX_ENTRIES = 10_000


class HelpBotLangBody(BaseModel):
    language: str | None = Field(default=None, max_length=20)
    chat_id: int | None = None


class HelpBotMessageBody(BaseModel):
    text: str = Field(default="", max_length=MAX_MESSAGE_CHARS)
    language: str | None = Field(default=None, max_length=20)
    chat_id: int | None = None
    # Client business_id bheje bhi to ignore — field hai hi nahi,
    # pydantic extra ko chupchaap gira deta hai, server biz token
    # /session se hi aata hai.


class HelpBotQaSaveBody(BaseModel):
    question: str = Field(default="", max_length=2000)
    answer: str = Field(default="", max_length=8000)
    language: str | None = Field(default=None, max_length=20)
    chat_id: int | None = None


def _lang(raw: Any, text: str = "") -> str:
    """Ek hi bhasha-raasta (Low: hi-IN). Service normalize se
    pehle aam locale roop yahin suljha do."""
    value = str(raw or "").strip().lower().replace("_", "-")
    if value in ("hi-in", "hi", "hindi", "hin", "devanagari"):
        return "hindi"
    if value in ("hinglish", "hi-en", "roman", "hi-latn"):
        return "hinglish"
    if value.startswith("en"):
        return "english"
    return hb.normalize_language(raw, text)


def _error_response(exc: hb.HelpBotError) -> JSONResponse:
    return JSONResponse(
        {"ok": False,
         "error": {"code": exc.code, "message": exc.message}},
        status_code=exc.status_code,
    )


def _mobile_error_response(exc: MobileError) -> JSONResponse:
    """Web par MobileError (khaaskar 429) contract shape me,
    retry_after body + header dono me (Medium)."""
    error: dict[str, Any] = {"code": exc.code,
                             "message": exc.message}
    headers = {}
    retry_after = getattr(exc, "retry_after", None)
    if retry_after:
        error["retry_after"] = int(retry_after)
        headers["Retry-After"] = str(int(retry_after))
    return JSONResponse({"ok": False, "error": error},
                        status_code=exc.status_code,
                        headers=headers)


async def _rate_gate(db: AsyncSession, admin_id: int, *,
                     kind: str = "message",
                     language: Any = None) -> None:
    """Maujooda fixed-window counter pattern (rate_limit_counters).

    kind: message | media | action — teeno ki ginati alag, taaki
    message bhar jaane par confirm/undo na ruke.
    """
    limits = {"message": MESSAGE_RATE_LIMIT,
              "media": MEDIA_RATE_LIMIT,
              "action": ACTION_RATE_LIMIT}
    limit = limits[kind]
    key = f"help_bot_{kind}:{admin_id}" if kind != "message" \
        else f"help_bot:{admin_id}"
    retry_after = await _counter_hit(
        db, key, limit=limit, window_seconds=60)
    if retry_after:
        lang = _lang(language)
        seconds = int(retry_after)
        raise MobileError(
            429, "rate_limited", hb.pick_text(
                lang,
                f"Bahut zyada request ho gayi. {seconds} second "
                "baad dobara try karo.",
                f"Too many requests. Please try again in "
                f"{seconds} seconds.",
                f"बहुत ज़्यादा रिक्वेस्ट हो गईं। {seconds} सेकंड "
                "बाद दोबारा कोशिश करें।"),
            retry_after=retry_after)


# ------------------------------------------------------- idempotency
# In-memory bhandar: (business_id, admin_id, scope, key) ->
# (fingerprint, payload, monotonic samay). Ek process me do
# ek-saath retry bhi lock se ek hi baar chalte hain.
_idem_store: dict[tuple, tuple[str, dict, float]] = {}
_idem_locks: dict[tuple, asyncio.Lock] = {}


def _idem_prune(now: float) -> None:
    stale = [k for k, (_f, _p, ts) in _idem_store.items()
             if now - ts > IDEMPOTENCY_TTL_SECONDS]
    for k in stale:
        _idem_store.pop(k, None)
        _idem_locks.pop(k, None)
    while len(_idem_store) > IDEMPOTENCY_MAX_ENTRIES:
        oldest = min(_idem_store,
                     key=lambda k: _idem_store[k][2])
        _idem_store.pop(oldest, None)
        _idem_locks.pop(oldest, None)


async def _idempotent(
    key: str | None, *, scope: str, business_id: int,
    admin_id: int, fingerprint_src: str, language: Any,
    factory: Callable[[], Awaitable[dict]],
) -> dict:
    """X-Idempotency-Key wala raasta (H15).

    Key na ho to seedha factory (purana vyavhaar). Key ho to:
    wahi key+wahi payload = purana safal jawab; wahi key+alag
    payload = 409; pehli baar fail ho to kuch save nahi (retry
    asal me dobara chalega — fail par duplicate ka khatra nahi,
    draft/change bana hi nahi tha).
    """
    if key is None or not str(key).strip():
        return await factory()
    clean_key = str(key).strip()
    if len(clean_key) > MAX_IDEMPOTENCY_KEY_CHARS:
        lang = _lang(language)
        raise hb.HelpBotError(422, "validation_error", hb.pick_text(
            lang,
            "Idempotency key bahut lambi hai.",
            "The idempotency key is too long.",
            "Idempotency key बहुत लंबी है।"))
    store_key = (int(business_id), int(admin_id), scope, clean_key)
    fingerprint = hashlib.sha256(
        fingerprint_src.encode("utf-8", "replace")).hexdigest()
    lock = _idem_locks.setdefault(store_key, asyncio.Lock())
    async with lock:
        now = time.monotonic()
        _idem_prune(now)
        hit = _idem_store.get(store_key)
        if hit is not None:
            old_fingerprint, payload, _ts = hit
            if old_fingerprint != fingerprint:
                lang = _lang(language)
                raise hb.HelpBotError(
                    409, "idempotency_key_reused", hb.pick_text(
                        lang,
                        "Ye idempotency key pehle kisi aur "
                        "request par istemal ho chuki hai. Nayi "
                        "key bhejo.",
                        "This idempotency key was already used "
                        "for a different request. Send a new key.",
                        "यह idempotency key पहले किसी और रिक्वेस्ट "
                        "पर इस्तेमाल हो चुकी है। नई key भेजें।"))
            return copy.deepcopy(payload)
        payload = await factory()
        _idem_store[store_key] = (
            fingerprint, copy.deepcopy(payload), time.monotonic())
        return payload


# ------------------------------------------------- payload finalize

def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat()
    return str(value)


async def _finalize(db: AsyncSession, biz: Any, payload: Any,
                    language: Any = None) -> Any:
    """Har safal jawab par pakka karo (C4 + H11):

    - warnings: payload + draft dono ki SAARI warnings, dedupe
      karke payload["warnings"] aur draft["warnings"] dono me;
      reply me jo warning na ho wo jod do (pehli 3 wali seema
      khatam — owner ko aadha sach nahi milega).
    - draft.expires_at: hamesha maujood (service shape me na ho
      to DB row se), ISO-8601 UTC.
    """
    if not isinstance(payload, dict):
        return payload
    draft = payload.get("draft")
    warnings: list[str] = []
    for source in (payload.get("warnings"),
                   draft.get("warnings")
                   if isinstance(draft, dict) else None):
        for item in source or []:
            text = str(item).strip()
            if text and text not in warnings:
                warnings.append(text)
    if warnings:
        payload["warnings"] = warnings
        if isinstance(draft, dict):
            draft["warnings"] = warnings
        reply = str(payload.get("reply") or "")
        missing = [w for w in warnings if w not in reply]
        if missing:
            payload["reply"] = (reply + " " +
                                " ".join(missing)).strip()
    if isinstance(draft, dict) and draft.get("id") is not None \
            and not draft.get("expires_at"):
        row = (await db.execute(
            select(HelpBotDraft.expires_at).where(
                HelpBotDraft.id == int(draft["id"]),
                HelpBotDraft.business_id == biz.id))
        ).scalar_one_or_none()
        draft["expires_at"] = _iso(row)
    elif isinstance(draft, dict):
        draft["expires_at"] = _iso(draft.get("expires_at"))
    return payload



# ------------------------------------------------- chat history
# Chat server par save hoti hai — app band karke kholo ya web
# par jao, purani baat wapas milti hai. Sirf owner: har query
# business_id + admin_user_id dono se bandhi hai, dusre ki chat
# 404 (existence leak nahi). Draft/change apni chat se jude
# rehte hain; chat delete ho to draft/change SET NULL se bache
# rehte hain, pending draft gayab nahi hota.

def _chat_not_found(lang: str) -> hb.HelpBotError:
    return hb.HelpBotError(404, "chat_not_found", hb.pick_text(
        lang,
        "Ye chat nahi mili. Purani chat list se chuno ya nayi "
        "baat shuru karo.",
        "This chat was not found. Pick one from the chat list "
        "or start a new chat.",
        "यह चैट नहीं मिली। चैट सूची से चुनें या नई बात शुरू करें।"))


async def _own_chat(db, biz_id: int, admin_id: int,
                    chat_id: int, lang: str) -> HelpBotChat:
    chat = (await db.execute(
        select(HelpBotChat).where(
            HelpBotChat.id == int(chat_id),
            HelpBotChat.business_id == int(biz_id),
            HelpBotChat.admin_user_id == int(admin_id)))
    ).scalar_one_or_none()
    if chat is None:
        raise _chat_not_found(lang)
    return chat


def _chat_id_or_none(raw: Any) -> int | None:
    """chat_id asal int/None me badlo.

    Direct call (test) me FastAPI Form(default=None) object as-is
    aa jata hai — int(Form) TypeError deta tha. Form/Query jaise
    wrapper ka .default unwrap karo; khali/galat value = None
    (nayi chat), kabhi crash nahi."""
    for _ in range(3):
        if raw is None or isinstance(raw, bool):
            return None
        if isinstance(raw, int):
            return raw
        if isinstance(raw, str):
            text = raw.strip()
            return int(text) if text.isdigit() else None
        raw = getattr(raw, "default", None)
    return None


async def _check_chat(db, biz_id: int, admin_id: int,
                      chat_id: Any, language: Any) -> None:
    """Message chalane se PEHLE chat jaanch — galat chat_id par
    draft hi na bane."""
    cid = _chat_id_or_none(chat_id)
    if cid is not None:
        await _own_chat(db, biz_id, admin_id, cid,
                        _lang(language))


def _chat_title(text: str) -> str:
    clean = " ".join(str(text or "").split())
    return clean[:60]


async def _ensure_chat(db, biz, admin_id: int, chat_id: Any,
                       language: Any,
                       title_seed: str = "") -> HelpBotChat:
    lang = _lang(language)
    cid = _chat_id_or_none(chat_id)
    if cid is not None:
        return await _own_chat(db, biz.id, admin_id, cid, lang)
    chat = HelpBotChat(
        business_id=int(biz.id), admin_user_id=int(admin_id),
        title=_chat_title(title_seed), language=lang)
    db.add(chat)
    await db.flush()
    return chat


def _payload_ids(payload: dict) -> tuple[int | None, int | None]:
    draft = payload.get("draft")
    draft_id = None
    if isinstance(draft, dict) and draft.get("id") is not None:
        draft_id = int(draft["id"])
    elif payload.get("draft_id") is not None:
        draft_id = int(payload["draft_id"])
    change_id = None
    if payload.get("change_id") is not None:
        change_id = int(payload["change_id"])
    return draft_id, change_id


async def _save_exchange(
        db, biz, admin_id: int, chat_id: Any, language: Any,
        owner_text: str | None, owner_kind: str,
        payload: dict, source_text: str = "") -> dict:
    """Owner ka message + bot jawab history me save karo.

    Draft/change ko is chat se jod do taaki pending draft aur
    Undo apni chat ke saath sahi rahein. Jawab me chat_id jata
    hai — client agli baat usi chat me bhejega.
    """
    if not isinstance(payload, dict):
        return payload
    if chat_id is None:
        # Confirm/reject/undo bina chat_id aaye to draft/change
        # ki apni chat me save ho — nayi khaali chat na bane.
        d_id, c_id = _payload_ids(payload)
        found = None
        if d_id is not None:
            found = (await db.execute(
                select(HelpBotDraft.chat_id).where(
                    HelpBotDraft.id == d_id,
                    HelpBotDraft.business_id == int(biz.id)))
            ).scalar_one_or_none()
        if found is None and c_id is not None:
            found = (await db.execute(
                select(HelpBotChange.chat_id).where(
                    HelpBotChange.id == c_id,
                    HelpBotChange.business_id == int(biz.id)))
            ).scalar_one_or_none()
        if found is not None:
            chat_id = int(found)
    chat = await _ensure_chat(
        db, biz, admin_id, chat_id, language,
        title_seed=owner_text or "")
    chat_id_plain = int(chat.id)
    if owner_text is not None and str(owner_text).strip():
        db.add(HelpBotChatMessage(
            chat_id=chat_id_plain, business_id=int(biz.id),
            role="owner", kind=owner_kind or "message",
            text=str(owner_text)[:8000],
            payload={"source_text": source_text}
            if source_text else {}))
    draft_id, change_id = _payload_ids(payload)
    snapshot = copy.deepcopy(payload)
    snapshot.pop("chat_id", None)
    db.add(HelpBotChatMessage(
        chat_id=chat_id_plain, business_id=int(biz.id),
        role="bot",
        kind=str(payload.get("kind") or owner_kind or "message"),
        text=str(payload.get("reply") or "")[:8000],
        payload=snapshot, draft_id=draft_id,
        change_id=change_id))
    if draft_id is not None:
        await db.execute(
            update(HelpBotDraft)
            .where(HelpBotDraft.id == draft_id,
                   HelpBotDraft.business_id == int(biz.id))
            .values(chat_id=chat_id_plain))
    if change_id is not None:
        await db.execute(
            update(HelpBotChange)
            .where(HelpBotChange.id == change_id,
                   HelpBotChange.business_id == int(biz.id))
            .values(chat_id=chat_id_plain))
    if not (chat.title or "").strip() and owner_text:
        chat.title = _chat_title(owner_text)
    chat.updated_at = datetime.now(timezone.utc)
    await db.commit()
    payload["chat_id"] = chat_id_plain
    payload["chat_title"] = chat.title or ""
    return payload


def _chat_shape(chat: HelpBotChat, count: int = 0,
                preview: str = "") -> dict:
    return {
        "id": int(chat.id),
        "title": chat.title or "",
        "language": chat.language,
        "message_count": int(count or 0),
        "preview": preview or "",
        "created_at": _iso(chat.created_at),
        "updated_at": _iso(chat.updated_at),
    }


async def _list_chats(db, biz_id: int, admin_id: int) -> list:
    rows = (await db.execute(
        select(
            HelpBotChat,
            func.count(HelpBotChatMessage.id),
        )
        .outerjoin(
            HelpBotChatMessage,
            HelpBotChatMessage.chat_id == HelpBotChat.id)
        .where(
            HelpBotChat.business_id == int(biz_id),
            HelpBotChat.admin_user_id == int(admin_id))
        .group_by(HelpBotChat.id)
        .order_by(HelpBotChat.updated_at.desc(),
                  HelpBotChat.id.desc())
        .limit(50))
    ).all()
    chats = []
    for chat, count in rows:
        preview = ""
        if count:
            last = (await db.execute(
                select(HelpBotChatMessage.text).where(
                    HelpBotChatMessage.chat_id == int(chat.id))
                .order_by(HelpBotChatMessage.id.desc())
                .limit(1))
            ).scalar_one_or_none()
            preview = " ".join(str(last or "").split())[:80]
        chats.append(_chat_shape(chat, int(count or 0), preview))
    return chats


async def _chat_messages(db, biz_id: int,
                         chat_id: int) -> list:
    """Chat ke message kram se. Draft/change ki haalat DB se
    taaza — purana pending card expire/apply ho chuka ho to
    waisa hi dikhega, andha Haan nahi milega."""
    rows = (await db.execute(
        select(HelpBotChatMessage).where(
            HelpBotChatMessage.chat_id == int(chat_id),
            HelpBotChatMessage.business_id == int(biz_id))
        .order_by(HelpBotChatMessage.id.desc()).limit(500))
    ).scalars().all()
    rows = list(reversed(rows))
    draft_ids = {int(r.draft_id) for r in rows
                 if r.draft_id is not None}
    change_ids = {int(r.change_id) for r in rows
                  if r.change_id is not None}
    drafts: dict[int, HelpBotDraft] = {}
    if draft_ids:
        for d in (await db.execute(
                select(HelpBotDraft).where(
                    HelpBotDraft.id.in_(draft_ids),
                    HelpBotDraft.business_id == int(biz_id)))
                  ).scalars().all():
            drafts[int(d.id)] = d
    changes: dict[int, HelpBotChange] = {}
    if change_ids:
        for c in (await db.execute(
                select(HelpBotChange).where(
                    HelpBotChange.id.in_(change_ids),
                    HelpBotChange.business_id == int(biz_id)))
                  ).scalars().all():
            changes[int(c.id)] = c
    out = []
    for r in rows:
        payload = copy.deepcopy(r.payload or {})
        draft = payload.get("draft")
        if r.draft_id is not None and int(r.draft_id) in drafts:
            row = drafts[int(r.draft_id)]
            fresh = hb.draft_shape(row)
            fresh["expires_at"] = _iso(row.expires_at)
            if isinstance(draft, dict):
                fresh["warnings"] = (
                    draft.get("warnings")
                    or fresh.get("warnings") or [])
            payload["draft"] = fresh
            payload["draft_status"] = row.status
        if r.change_id is not None \
                and int(r.change_id) in changes:
            crow = changes[int(r.change_id)]
            payload["change_status"] = crow.status
            payload["can_undo"] = crow.status == "applied"
        out.append({
            "id": int(r.id),
            "role": r.role,
            "kind": r.kind,
            "text": r.text,
            "payload": payload,
            "draft": payload.get("draft"),
            "draft_id": int(r.draft_id)
            if r.draft_id is not None else None,
            "draft_status": payload.get("draft_status"),
            "change_id": int(r.change_id)
            if r.change_id is not None else None,
            "change_status": payload.get("change_status"),
            "can_undo": payload.get("can_undo"),
            "warnings": payload.get("warnings") or [],
            "source_text": payload.get("source_text") or "",
            "created_at": _iso(r.created_at),
        })
    return out


async def _create_chat(db, biz, admin_id: int,
                       language: Any) -> dict:
    chat = HelpBotChat(
        business_id=int(biz.id), admin_user_id=int(admin_id),
        title="", language=_lang(language))
    db.add(chat)
    await db.commit()
    await db.refresh(chat)
    return {"ok": True, "chat": _chat_shape(chat),
            "chat_id": int(chat.id), "messages": []}


async def _delete_chat(db, biz, admin_id: int, chat_id: int,
                       language: Any) -> dict:
    chat = await _own_chat(db, biz.id, admin_id, chat_id,
                           _lang(language))
    chat_id_plain = int(chat.id)
    # Message cascade se jayenge; draft/change chat_id SET NULL
    # se bache rahenge — pending draft/Undo gayab nahi hoga.
    await db.execute(
        delete(HelpBotChat).where(
            HelpBotChat.id == chat_id_plain,
            HelpBotChat.business_id == int(biz.id),
            HelpBotChat.admin_user_id == int(admin_id)))
    await db.commit()
    return {"ok": True, "deleted_chat_id": chat_id_plain}


async def _save_qa(db, biz, admin_id: int, body: Any,
                   language: Any) -> dict:
    """Q&A tap history me — sirf asal KB wala sawaal-jawab,
    client ka banaya jawab save nahi hoga."""
    lang = _lang(language)
    question = str(getattr(body, "question", "") or "").strip()
    answer = str(getattr(body, "answer", "") or "").strip()
    items = hb.qa_items(biz, lang)
    match = next(
        (i for i in items
         if i.get("q") == question and i.get("a") == answer),
        None)
    if match is None:
        raise hb.HelpBotError(422, "validation_error",
                              hb.pick_text(
            lang,
            "Ye sawaal-jawab list me nahi hai, isliye save "
            "nahi kiya.",
            "This question and answer is not in the list, so "
            "it was not saved.",
            "यह सवाल-जवाब सूची में नहीं है, इसलिए सेव नहीं किया।"))
    payload = {"ok": True, "kind": "answer", "reply": answer,
               "draft": None}
    return await _save_exchange(
        db, biz, admin_id, getattr(body, "chat_id", None),
        lang, question, "qa", payload)


def _clean_caption(caption: str | None,
                   lang: str) -> tuple[str, str | None]:
    """Caption hadd (Medium): >MAX_CAPTION_CHARS kat-ta hai,
    warning ke saath. Return (caption, warning|None)."""
    text = str(caption or "")
    if len(text) <= MAX_CAPTION_CHARS:
        return text, None
    warning = hb.pick_text(
        lang,
        f"Chetaavni: caption bahut lamba tha, pehle "
        f"{MAX_CAPTION_CHARS} akshar hi liye gaye hain — baaki "
        "details reh sakti hain, draft dhyaan se check karo.",
        f"Warning: the caption was very long; only the first "
        f"{MAX_CAPTION_CHARS} characters were used — some "
        "details may be missing, check the draft carefully.",
        f"चेतावनी: कैप्शन बहुत लंबा था, पहले {MAX_CAPTION_CHARS} "
        "अक्षर ही लिए गए हैं — बाकी जानकारी रह सकती है, ड्राफ़्ट "
        "ध्यान से देखें।")
    return text[:MAX_CAPTION_CHARS], warning


def _add_warnings(payload: dict, extra: list[str]) -> dict:
    """Payload ke aage warnings jodo; _finalize reply me bhi
    saari pahuncha dega."""
    clean = [w for w in extra if w]
    if clean:
        payload["warnings"] = clean + list(
            payload.get("warnings") or [])
    return payload


def _photo_mime(data: bytes) -> str | None:
    """Magic bytes se asal image type (logo wala hi niyam)."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(data) >= 12 and data[:4] == b"RIFF" \
            and data[8:12] == b"WEBP":
        return "image/webp"
    return None


MAX_VOICE_SECONDS = 120

# ftyp brand jo sirf audio hain. isom/iso2/mp41/mp42/avc1 jaise
# brand video container hain — pehle ye sab audio/mp4 pass ho
# jate the (Low: audio type check me video bhi pass).
_AUDIO_FTYP_BRANDS = (b"M4A", b"M4B", b"M4P", b"mp4a", b"F4A")


def _audio_mime(data: bytes) -> str | None:
    """Asal bytes se voice type — client ka daava nahi chalega.
    Video container (mp4/mov/mkv/webm-video/ogg-theora) pass
    nahi hoga."""
    if data.startswith(b"OggS"):
        head = data[:4096]
        if b"theora" in head.lower():
            return None  # ogg video
        return "audio/ogg"
    if data.startswith(b"RIFF") and data[8:12] == b"WAVE":
        return "audio/wav"
    if data.startswith(b"RIFF") and data[8:12] == b"AVI ":
        return None  # avi video
    if data.startswith(b"ID3") or data[:2] in (
            b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return "audio/mpeg"
    if len(data) >= 12 and data[4:8] == b"ftyp":
        brand = data[8:12]
        if any(brand.startswith(b) for b in _AUDIO_FTYP_BRANDS):
            return "audio/mp4"
        return None  # mp4/mov video container
    if data.startswith(b"\x1a\x45\xdf\xa3"):
        head = data[:4096].lower()
        if b"matroska" in head:
            return None  # mkv video
        return "audio/webm"
    if data.startswith(b"#!AMR"):
        return "audio/amr"
    if data.startswith(b"fLaC"):
        return "audio/flac"
    if len(data) >= 2 and data[0] == 0xFF and \
            (data[1] & 0xF6) == 0xF0:
        return "audio/aac"
    return None


def _audio_duration_seconds(data: bytes,
                            mime: str) -> float | None:
    """Header se duration jahan pakka pata chale (wav/m4a).

    Baaki format me size cap + STT timeout hi hadd hai — jhootha
    duration andaza nahi lagayenge.
    """
    try:
        if mime == "audio/wav" and len(data) >= 44:
            byte_rate = int.from_bytes(data[28:32], "little")
            if byte_rate > 0:
                return max(0.0, (len(data) - 44) / byte_rate)
        if mime == "audio/mp4":
            idx = data.find(b"mvhd")
            if idx >= 0 and idx + 32 <= len(data):
                version = data[idx + 4]
                if version == 1 and idx + 36 <= len(data):
                    timescale = int.from_bytes(
                        data[idx + 24:idx + 28], "big")
                    duration = int.from_bytes(
                        data[idx + 28:idx + 36], "big")
                else:
                    timescale = int.from_bytes(
                        data[idx + 16:idx + 20], "big")
                    duration = int.from_bytes(
                        data[idx + 20:idx + 24], "big")
                if timescale > 0:
                    return duration / timescale
    except Exception:
        return None
    return None


def _pdf_page_count(data: bytes) -> int | None:
    """Page ginati jahan pakki mile: pypdf ho to usse, warna
    /Type /Page marker ginati (andaza hai, isliye hadd se bahut
    upar ho tabhi roko — compressed object stream me marker
    dikhta hi nahi, tab None)."""
    try:
        from pypdf import PdfReader  # type: ignore
        import io
        return len(PdfReader(io.BytesIO(data)).pages)
    except Exception:
        pass
    count = len(re.findall(rb"/Type\s*/Page[^s]", data))
    return count or None


def extract_pdf_text(data: bytes, filename: str, lang: str) -> str:
    """PDF bytes -> text (business_pdf wala hi extraction reuse).

    Asal bytes se type check (%PDF magic), 10 MB cap, page hadd.
    Wajah alag-alag (Medium): khaali file / PDF nahi / encrypted
    (pdf_encrypted) / corrupt (pdf_corrupt) / page zyada
    (pdf_too_many_pages) / scanned-text-nahi (pdf_no_text).
    """
    if not data:
        raise hb.HelpBotError(422, "validation_error", hb.pick_text(
            lang, "PDF file khaali hai, dobara bhejo.",
            "The PDF file is empty, send it again.",
            "PDF फ़ाइल खाली है, दोबारा भेजें।"))
    if len(data) > MAX_PDF_BYTES:
        raise hb.HelpBotError(422, "validation_error", hb.pick_text(
            lang, "PDF 10 MB se badi hai, chhoti file bhejo.",
            "The PDF is bigger than 10 MB, send a smaller file.",
            "PDF 10 MB से बड़ी है, छोटी फ़ाइल भेजें।"))
    if not data.startswith(b"%PDF-"):
        raise hb.HelpBotError(422, "validation_error", hb.pick_text(
            lang, "Sirf PDF file chalegi.",
            "Only a PDF file will work.",
            "सिर्फ़ PDF फ़ाइल चलेगी।"))
    pages = _pdf_page_count(data)
    if pages is not None and pages > MAX_PDF_PAGES:
        raise hb.HelpBotError(
            422, "pdf_too_many_pages", hb.pick_text(
                lang,
                f"PDF me {pages} page hain, hadd {MAX_PDF_PAGES} "
                "page hai. Sirf kaam ke page wali chhoti PDF "
                "bhejo, ya details caption me likh do.",
                f"The PDF has {pages} pages; the limit is "
                f"{MAX_PDF_PAGES} pages. Send a smaller PDF "
                "with only the needed pages, or write the "
                "details in the caption.",
                f"PDF में {pages} पेज हैं, हद {MAX_PDF_PAGES} पेज "
                "है। सिर्फ़ काम के पेज वाली छोटी PDF भेजें, या "
                "जानकारी कैप्शन में लिख दें।"))
    if b"/Encrypt" in data:
        raise hb.HelpBotError(422, "pdf_encrypted", hb.pick_text(
            lang,
            "PDF par password laga hai, isliye padh nahi sakta. "
            "Password hatakar bhejo, ya details caption me likh "
            "do.",
            "The PDF is password-protected, so I cannot read "
            "it. Remove the password and send it again, or "
            "write the details in the caption.",
            "PDF पर पासवर्ड लगा है, इसलिए पढ़ नहीं सकता। "
            "पासवर्ड हटाकर भेजें, या जानकारी कैप्शन में लिख दें।"))
    from app.rag.ingest import (
        DocumentValidationError, validate_and_extract_text)

    name = filename or "upload.pdf"
    if not name.lower().endswith(".pdf"):
        name = "upload.pdf"
    try:
        _safe, text = validate_and_extract_text(name, data)
    except DocumentValidationError as exc:
        detail = str(exc).lower()
        if any(w in detail for w in (
                "encrypt", "password", "protected")):
            raise hb.HelpBotError(
                422, "pdf_encrypted", hb.pick_text(
                    lang,
                    "PDF par password laga hai, isliye padh nahi "
                    "sakta. Password hatakar bhejo, ya details "
                    "caption me likh do.",
                    "The PDF is password-protected, so I cannot "
                    "read it. Remove the password and send it "
                    "again, or write the details in the caption.",
                    "PDF पर पासवर्ड लगा है, इसलिए पढ़ नहीं सकता। "
                    "पासवर्ड हटाकर भेजें, या जानकारी कैप्शन में "
                    "लिख दें।")) from None
        if any(w in detail for w in (
                "corrupt", "damaged", "invalid", "parse",
                "broken", "eof", "xref")):
            raise hb.HelpBotError(
                422, "pdf_corrupt", hb.pick_text(
                    lang,
                    "PDF file kharab lag rahi hai, khul nahi "
                    "rahi. Dobara banakar bhejo, ya details "
                    "caption me likh do.",
                    "The PDF file looks damaged and will not "
                    "open. Create it again and resend, or write "
                    "the details in the caption.",
                    "PDF फ़ाइल खराब लग रही है, खुल नहीं रही। "
                    "दोबारा बनाकर भेजें, या जानकारी कैप्शन में "
                    "लिख दें।")) from None
        # Baaki wajah (text nahi mila type) scanned wali hi hai.
        text = ""
    text = (text or "").strip()
    if not text:
        raise hb.HelpBotError(422, "pdf_no_text", hb.pick_text(
            lang,
            "PDF me likha text nahi mila (photo/scan wali PDF "
            "nahi padh sakta). Details caption me likhkar bhejo.",
            "No written text was found in the PDF (a scanned or "
            "photo PDF cannot be read). Write the details in "
            "the caption instead.",
            "PDF में लिखा टेक्स्ट नहीं मिला (स्कैन/फ़ोटो वाली PDF "
            "नहीं पढ़ सकता)। जानकारी कैप्शन में लिखकर भेजें।"))
    return text


async def _handle_pdf(db, biz, admin_id, file, caption, language,
                      chat_id=None):
    """PDF + caption -> draft raasta. Bina Haan kuch apply nahi.

    H10: scanned PDF (pdf_no_text) ke saath caption me details
    hon to caption se hi draft banta hai, scanned wali chetaavni
    warnings + reply dono me. Caption bhi khaali ho tabhi error.
    """
    lang = _lang(language, caption or "")
    caption, caption_warning = _clean_caption(caption, lang)
    data = await file.read(MAX_PDF_BYTES + 1)
    # PDF extraction sync CPU kaam hai — threadpool + timeout,
    # event loop (baaki requests) atke nahi (Medium).
    try:
        text = await asyncio.wait_for(
            asyncio.to_thread(
                extract_pdf_text, data,
                getattr(file, "filename", ""), lang),
            timeout=PDF_EXTRACT_TIMEOUT_SECONDS)
    except (asyncio.TimeoutError, TimeoutError):
        log.warning("help-bot PDF extraction timeout (%ss, %d bytes)",
                    PDF_EXTRACT_TIMEOUT_SECONDS, len(data))
        raise hb.HelpBotError(
            503, "pdf_timeout", hb.pick_text(
                lang,
                "PDF padhne me bahut der lag rahi hai. Chhoti "
                "PDF bhejo, ya details caption me likh do.",
                "Reading the PDF is taking too long. Send a "
                "smaller PDF, or write the details in the "
                "caption.",
                "PDF पढ़ने में बहुत देर लग रही है। छोटी PDF "
                "भेजें, या जानकारी कैप्शन में लिख दें।")) from None
    except hb.HelpBotError as exc:
        details = " ".join(str(caption or "").split())
        if exc.code != "pdf_no_text" or not details:
            raise
        warning = hb.pick_text(
            lang,
            "Chetaavni: PDF photo/scan wali hai, usme se kuch "
            "nahi padh paya. Draft sirf caption me likhi "
            "details se bana hai — PDF wali baaki details isme "
            "nahi hain, dhyaan se check karo.",
            "Warning: the PDF is a scanned/photo PDF and "
            "nothing could be read from it. The draft is made "
            "only from the caption details — anything only in "
            "the PDF is not included, check carefully.",
            "चेतावनी: PDF स्कैन/फ़ोटो वाली है, उसमें से कुछ "
            "नहीं पढ़ पाया। ड्राफ़्ट सिर्फ़ कैप्शन में लिखी "
            "जानकारी से बना है — PDF वाली बाकी जानकारी इसमें "
            "नहीं है, ध्यान से देखें।")
        payload = await hb.handle_message(
            db, biz, admin_id, caption or "", language=language)
        payload["pdf_no_text"] = True
        _add_warnings(payload,
                      [warning] +
                      ([caption_warning] if caption_warning
                       else []))
        payload = await _finalize(db, biz, payload, language)
        owner_text = (caption or "").strip() or (
            "PDF: " + str(getattr(file, "filename", "") or ""))
        return await _save_exchange(
            db, biz, admin_id, chat_id, language,
            owner_text, "pdf", payload,
            source_text=caption or "")
    cap = " ".join(str(caption or "").split())
    combined = (cap + "\n" + text).strip() if cap else text
    truncated = len(combined) > hb.MAX_TEXT_CHARS
    combined = combined[:hb.MAX_TEXT_CHARS]
    payload = await hb.handle_message(
        db, biz, admin_id, combined, language=language)
    extra: list[str] = []
    if caption_warning:
        extra.append(caption_warning)
    if truncated:
        # "Padh liya" jhooth nahi: kitna padha, kitna chhoota,
        # saaf bolo; saari warnings _finalize reply me jodega.
        extra.append(hb.pick_text(
            lang,
            f"PDF lamba tha — pehle {hb.MAX_TEXT_CHARS} akshar "
            "hi padhe hain, baaki hissa nahi padha gaya. Jo "
            "details reh gayi hon wo type karke bata do.",
            f"The PDF was long — only the first "
            f"{hb.MAX_TEXT_CHARS} characters were read, the "
            "rest was not read. Type any missing details.",
            f"PDF लंबा था — पहले {hb.MAX_TEXT_CHARS} अक्षर ही "
            "पढ़े हैं, बाकी हिस्सा नहीं पढ़ा गया।"))
        payload["truncated"] = True
        prefix = extra[-1]
    else:
        prefix = hb.pick_text(
            lang, "PDF padh liya hai.",
            "I have read the PDF.", "PDF पढ़ लिया है।")
    _add_warnings(payload, extra)
    payload["reply"] = prefix + " " + str(payload.get("reply") or "")
    payload = await _finalize(db, biz, payload, language)
    owner_text = cap or (
        "PDF: " + str(getattr(file, "filename", "") or ""))
    return await _save_exchange(
        db, biz, admin_id, chat_id, language,
        owner_text, "pdf", payload, source_text=cap)


# ------------------------------------------- draft gate / reject / state

def _draft_expired_error(lang: str) -> hb.HelpBotError:
    return hb.HelpBotError(410, "draft_expired", hb.pick_text(
        lang,
        "Draft ka samay khatam ho gaya hai. Dobara bolo, naya "
        "draft bana dunga.",
        "This draft has expired. Say it again and I will make "
        "a new draft.",
        "ड्राफ़्ट का समय खत्म हो गया है। दोबारा बोलें, नया "
        "ड्राफ़्ट बना दूँगा।"))


def _is_expired(draft: HelpBotDraft) -> bool:
    expires = draft.expires_at
    if expires is None:
        return False
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) > expires


async def _own_draft_row(db: AsyncSession, biz: Any, draft_id: int,
                         lang: str, *, lock: bool = False,
                         ) -> HelpBotDraft:
    # Audit-2: biz ORM object bhi ho sakta hai aur plain id bhi.
    # Confirm fail par service rollback karti hai, rollback ke
    # baad expired biz.id chhoona MissingGreenlet deta tha —
    # isliye caller plain id bhej sakta hai.
    biz_id = int(biz) if isinstance(biz, int) else int(biz.id)
    query = select(HelpBotDraft).where(
        HelpBotDraft.id == int(draft_id),
        HelpBotDraft.business_id == biz_id)
    if lock:
        # populate_existing: identity map me pada purana status
        # (dusri jagah confirm/reject ho chuka ho) lock query ke
        # taaze row se badal jaye, stale par faisla na ho.
        query = query.with_for_update().execution_options(
            populate_existing=True)
    draft = (await db.execute(query)).scalar_one_or_none()
    if draft is None:
        # Dusre business ka draft bhi 404 — existence leak nahi.
        raise hb.HelpBotError(404, "not_found", hb.pick_text(
            lang, "Draft nahi mila.", "Draft not found.",
            "ड्राफ़्ट नहीं मिला।"))
    return draft


async def _confirm_with_gate(db, biz, admin_id, draft_id, language):
    """Confirm se pehle saaf error code pakke karo (H11):
    expire = 410 draft_expired (service status=expired par
    draft_not_pending deta tha), reject kiya = 409
    draft_rejected. Asal apply service ka hi hai."""
    lang = _lang(language)
    biz_id_plain = int(biz.id)
    draft = await _own_draft_row(db, biz_id_plain, draft_id, lang)
    # DB status 'discarded' hai (ck_help_bot_drafts_status me
    # 'rejected' hai hi nahi); error code draft_rejected hi rahega.
    if draft.status == "discarded":
        raise hb.HelpBotError(409, "draft_rejected", hb.pick_text(
            lang,
            "Ye draft Nahi karke band kiya gaya tha, ab apply "
            "nahi hoga. Dobara bolo, naya draft bana dunga.",
            "This draft was rejected, so it cannot be applied "
            "now. Say it again and I will make a new draft.",
            "यह ड्राफ़्ट नहीं करके बंद किया गया था, अब लागू नहीं "
            "होगा। दोबारा बोलें, नया ड्राफ़्ट बना दूँगा।"))
    if draft.status == "expired" or (
            draft.status == "pending" and _is_expired(draft)):
        if draft.status == "pending":
            await db.execute(
                update(HelpBotDraft)
                .where(HelpBotDraft.id == int(draft_id),
                       HelpBotDraft.business_id == biz_id_plain,
                       HelpBotDraft.status == "pending")
                .values(status="expired"))
            await db.commit()
        raise _draft_expired_error(lang)
    try:
        payload = await hb.confirm_draft(
            db, biz, admin_id, draft_id, language=language)
    except hb.HelpBotError as exc:
        if exc.code == "draft_not_pending":
            # Race: beech me reject/expire ho gaya ho to saaf code.
            fresh = await _own_draft_row(
                db, biz_id_plain, draft_id, lang)
            if fresh.status == "expired" or _is_expired(fresh):
                raise _draft_expired_error(lang) from None
            if fresh.status == "discarded":
                raise hb.HelpBotError(
                    409, "draft_rejected", exc.message) from None
        raise
    return await _finalize(db, biz, payload, language)


async def _reject_draft(db, biz, admin_id, draft_id, language):
    """Server par reject (Medium): status=discarded (DB constraint
    me 'rejected' hai hi nahi — wo likhne par commit fail hota
    tha), dusri jagah (dusra device/web) confirm nahi hoga.
    Dobara reject wahi safal jawab (idempotent vyavhaar),
    applied par 409. Jawab ka kind='rejected' mobile/web
    contract hai, DB status 'discarded' jayega."""
    lang = _lang(language)
    draft = await _own_draft_row(db, biz, draft_id, lang, lock=True)
    if draft.status == "applied":
        raise hb.HelpBotError(409, "already_applied", hb.pick_text(
            lang, "Ye draft pehle hi apply ho chuka hai.",
            "This draft has already been applied.",
            "यह ड्राफ़्ट पहले ही लागू हो चुका है।"))
    if draft.status == "expired" or (
            draft.status == "pending" and _is_expired(draft)):
        if draft.status == "pending":
            draft.status = "expired"
            await db.commit()
        raise _draft_expired_error(lang)
    if draft.status != "discarded":
        draft.status = "discarded"
        await db.commit()
    reply = hb.pick_text(
        lang,
        "Theek hai, ye draft band kar diya — kuch save nahi "
        "hua.",
        "Okay, this draft is closed — nothing was saved.",
        "ठीक है, यह ड्राफ़्ट बंद कर दिया — कुछ सेव नहीं हुआ।")
    return {"ok": True, "reply": reply, "kind": "rejected",
            "draft_id": int(draft_id), "status": "discarded",
            "draft": None}


async def _help_bot_state(db, biz, admin_id=None,
                          chat_id=None, language=None,
                          owner_view: bool = True) -> dict:
    """H12 + history: mount/refresh par pending draft, last
    change (Undo), purani chat list aur khuli chat ke message
    server se wapas. Khuli chat: jo maangi wo, warna pending
    draft wali chat, warna sabse nayi chat — draft/Undo apni
    chat ke saath sahi rehte hain. Expire ho chuka pending
    draft pending nahi dikhega."""
    # Team view (owner_view=False): pending draft + last change
    # business-wide owner ki cheezein hain, team ko nahi dikhengi
    # aur pending draft wali chat active bhi nahi banegi (wo
    # owner ki chat ho sakti hai, uske message leak honge).
    # Team ko sirf apni chat history + Q&A milega.
    draft = None
    if owner_view:
        draft = (await db.execute(
            select(HelpBotDraft).where(
                HelpBotDraft.business_id == biz.id,
                HelpBotDraft.status == "pending")
            .order_by(HelpBotDraft.id.desc()).limit(1))
        ).scalar_one_or_none()
    pending = None
    if draft is not None:
        if _is_expired(draft):
            await db.execute(
                update(HelpBotDraft)
                .where(HelpBotDraft.id == int(draft.id),
                       HelpBotDraft.status == "pending")
                .values(status="expired"))
            await db.commit()
        else:
            pending = hb.draft_shape(draft)
            pending["expires_at"] = _iso(draft.expires_at)
            pending["chat_id"] = int(draft.chat_id) \
                if draft.chat_id is not None else None
            pending["warnings"] = list(
                pending.get("warnings") or [])
    change = None
    if owner_view:
        change = (await db.execute(
            select(HelpBotChange).where(
                HelpBotChange.business_id == biz.id,
                HelpBotChange.status == "applied")
            .order_by(HelpBotChange.id.desc()).limit(1))
        ).scalar_one_or_none()
    last_change = None
    if change is not None:
        last_change = {
            "id": int(change.id),
            "chat_id": int(change.chat_id)
            if change.chat_id is not None else None,
            "draft_id": int(change.draft_id)
            if change.draft_id is not None else None,
            "title": change.title,
            "status": change.status,
            "can_undo": True,
            "changes": [row for row in (change.changes or [])
                        if not (isinstance(row, dict)
                                and "_meta" in row)],
        }
    chats: list = []
    active_chat_id = None
    messages: list = []
    if admin_id is not None:
        chats = await _list_chats(db, biz.id, admin_id)
        if _chat_id_or_none(chat_id) is not None:
            chat = await _own_chat(
                db, biz.id, admin_id, _chat_id_or_none(chat_id),
                _lang(language))
            active_chat_id = int(chat.id)
        elif pending is not None \
                and pending.get("chat_id") is not None:
            active_chat_id = int(pending["chat_id"])
        elif chats:
            active_chat_id = int(chats[0]["id"])
        if active_chat_id is not None:
            messages = await _chat_messages(
                db, biz.id, active_chat_id)
    return {"ok": True, "pending_draft": pending,
            "last_change": last_change, "chats": chats,
            "active_chat_id": active_chat_id,
            "messages": messages}


# ------------------------------------------------------------- mobile

@router.get("/api/mobile/v1/help-bot/qa")
async def mobile_help_bot_qa(
    language: str | None = None,
    ctx: MobileContext = Depends(require_mobile_admin),
) -> Any:
    lang = _lang(language)
    return {"ok": True, "items": hb.qa_items(ctx.biz, lang)}


@router.get("/api/mobile/v1/help-bot/state")
async def mobile_help_bot_state(
    chat_id: int | None = None,
    language: str | None = None,
    ctx: MobileContext = Depends(require_mobile_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """H12 + history: pending draft, Undo, chat list, khuli
    chat ke message. Team ko pending draft/Undo nahi dikhega
    (owner_view), sirf apni Q&A history milegi."""
    try:
        return await _help_bot_state(
            db, ctx.biz, ctx.admin.id, chat_id, language,
            owner_view=(ctx.admin.role == "owner"))
    except hb.HelpBotError as exc:
        raise MobileError(exc.status_code, exc.code,
                          exc.message) from None


@router.get("/api/mobile/v1/help-bot/chats")
async def mobile_help_bot_chats(
    ctx: MobileContext = Depends(require_mobile_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    return {"ok": True,
            "chats": await _list_chats(db, ctx.biz.id,
                                       ctx.admin.id)}


@router.post("/api/mobile/v1/help-bot/chats")
async def mobile_help_bot_new_chat(
    body: HelpBotLangBody | None = None,
    ctx: MobileContext = Depends(require_mobile_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    return await _create_chat(
        db, ctx.biz, ctx.admin.id,
        body.language if body else None)


@router.get("/api/mobile/v1/help-bot/chats/{chat_id}")
async def mobile_help_bot_chat(
    chat_id: int,
    language: str | None = None,
    ctx: MobileContext = Depends(require_mobile_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    try:
        chat = await _own_chat(db, ctx.biz.id, ctx.admin.id,
                               chat_id, _lang(language))
        state = await _help_bot_state(
            db, ctx.biz, ctx.admin.id, chat_id, language,
            owner_view=(ctx.admin.role == "owner"))
    except hb.HelpBotError as exc:
        raise MobileError(exc.status_code, exc.code,
                          exc.message) from None
    state["chat"] = _chat_shape(chat)
    return state


@router.delete("/api/mobile/v1/help-bot/chats/{chat_id}")
async def mobile_help_bot_delete_chat(
    chat_id: int,
    language: str | None = None,
    ctx: MobileContext = Depends(require_mobile_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    try:
        return await _delete_chat(
            db, ctx.biz, ctx.admin.id, chat_id, language)
    except hb.HelpBotError as exc:
        raise MobileError(exc.status_code, exc.code,
                          exc.message) from None


@router.post("/api/mobile/v1/help-bot/qa/save")
async def mobile_help_bot_qa_save(
    body: HelpBotQaSaveBody,
    ctx: MobileContext = Depends(require_mobile_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    try:
        await _check_chat(db, ctx.biz.id, ctx.admin.id,
                          body.chat_id, body.language)
        return await _save_qa(db, ctx.biz, ctx.admin.id, body,
                              body.language)
    except hb.HelpBotError as exc:
        raise MobileError(exc.status_code, exc.code,
                          exc.message) from None


@router.post("/api/mobile/v1/help-bot/message")
async def mobile_help_bot_message(
    body: HelpBotMessageBody,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
    x_idempotency_key: str | None = Header(
        default=None, alias="X-Idempotency-Key"),
) -> Any:
    async def _do() -> dict:
        await _rate_gate(db, ctx.admin.id,
                         language=body.language)
        try:
            await _check_chat(db, ctx.biz.id, ctx.admin.id,
                              body.chat_id, body.language)
            payload = await hb.handle_message(
                db, ctx.biz, ctx.admin.id, body.text,
                language=body.language)
        except hb.HelpBotError as exc:
            raise MobileError(exc.status_code, exc.code,
                              exc.message) from None
        payload = await _finalize(db, ctx.biz, payload,
                                  body.language)
        return await _save_exchange(
            db, ctx.biz, ctx.admin.id, body.chat_id,
            body.language, body.text, "message", payload,
            source_text=body.text)

    try:
        return await _idempotent(
            x_idempotency_key, scope="mobile:message",
            business_id=ctx.biz.id, admin_id=ctx.admin.id,
            fingerprint_src=f"{body.chat_id}:{body.text}",
            language=body.language, factory=_do)
    except hb.HelpBotError as exc:
        raise MobileError(exc.status_code, exc.code,
                          exc.message) from None


@router.post("/api/mobile/v1/help-bot/voice")
async def mobile_help_bot_voice(
    file: UploadFile = File(...),
    language: str | None = Form(default=None),
    mode: str | None = Form(default=None),
    chat_id: int | None = Form(default=None),
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Voice -> Sarvam STT. mode LAZMI hai (Medium): sirf
    "transcribe" (dictation: sirf suna {text}, draft nahi) ya
    "message" (transcript se draft). Mode gayab/galat = 422 —
    dictation chup-chaap draft kabhi nahi banega."""
    lang = _lang(language)
    if mode not in ("transcribe", "message"):
        raise MobileError(422, "validation_error", hb.pick_text(
            lang,
            "Voice mode sahi nahi hai. App update karke dobara "
            "try karo, ya type karke bata do.",
            "The voice mode is not valid. Update the app and "
            "try again, or type instead.",
            "वॉइस मोड सही नहीं है। ऐप अपडेट करके दोबारा कोशिश "
            "करें, या लिखकर बताएँ।"))
    await _rate_gate(db, ctx.admin.id, kind="media",
                     language=language)
    data = await file.read(MAX_AUDIO_BYTES + 1)
    if len(data) > MAX_AUDIO_BYTES:
        raise MobileError(422, "validation_error", hb.pick_text(
            lang,
            "Voice file bahut badi hai, chhoti recording bhejo.",
            "The voice file is too big, send a shorter recording.",
            "वॉइस फ़ाइल बहुत बड़ी है, छोटी रिकॉर्डिंग भेजें।"))
    if not data:
        raise MobileError(422, "validation_error", hb.pick_text(
            lang, "Voice file khaali hai.",
            "The voice file is empty.", "वॉइस फ़ाइल खाली है।"))
    detected_mime = _audio_mime(data)
    if detected_mime is None:
        raise MobileError(422, "validation_error", hb.pick_text(
            lang,
            "Ye voice file samajh nahi aayi. Dobara recording "
            "bhejo ya type karke bata do.",
            "This voice file could not be recognised. Send a "
            "new recording or type instead.",
            "यह वॉइस फ़ाइल समझ नहीं आई। दोबारा रिकॉर्डिंग "
            "भेजें या लिखकर बताएँ।"))
    duration = _audio_duration_seconds(data, detected_mime)
    if duration is not None and duration > MAX_VOICE_SECONDS:
        raise MobileError(422, "validation_error", hb.pick_text(
            lang,
            f"Recording bahut lambi hai (hadd "
            f"{MAX_VOICE_SECONDS} second). Chhoti recording "
            "bhejo.",
            f"The recording is too long (limit "
            f"{MAX_VOICE_SECONDS} seconds). Send a shorter "
            "recording.",
            f"रिकॉर्डिंग बहुत लंबी है (हद {MAX_VOICE_SECONDS} "
            "सेकंड)। छोटी रिकॉर्डिंग भेजें।"))
    settings = get_settings()
    if not settings.sarvam_api_key:
        # STT server par configured nahi — honest error, jhootha
        # transcript kabhi nahi.
        raise MobileError(
            503, "voice_unavailable", hb.pick_text(
                lang,
                "Voice abhi chalu nahi hai. Type karke bata do.",
                "Voice is not on yet. Please type instead.",
                "वॉइस अभी चालू नहीं है। लिखकर बताएँ।"))
    from app.providers.voice import get_voice_client

    # Asal bytes wala type hi STT ko jayega, client ka daava nahi.
    mime = detected_mime
    try:
        result = await asyncio.wait_for(
            get_voice_client().transcribe(data, mime_type=mime),
            timeout=VOICE_STT_TIMEOUT_SECONDS)
    except (asyncio.TimeoutError, TimeoutError):
        log.warning("help-bot voice STT timeout (%ss, mime=%s, %d bytes)",
                    VOICE_STT_TIMEOUT_SECONDS, mime, len(data))
        raise MobileError(
            503, "voice_unavailable", hb.pick_text(
                lang,
                "Voice me bahut der lag rahi hai. Dobara bolo ya "
                "type karke bata do.",
                "Voice is taking too long. Say it again or type "
                "instead.",
                "आवाज़ में बहुत देर लग रही है। दोबारा बोलें या "
                "लिखकर बताएँ।")) from None
    except Exception:
        log.exception("help-bot voice STT fail (mime=%s, %d bytes)",
                      mime, len(data))
        raise MobileError(
            503, "voice_unavailable", hb.pick_text(
                lang,
                "Voice samajh nahi aayi. Type karke bata do.",
                "I could not understand the voice. Please type "
                "instead.",
                "आवाज़ समझ नहीं आई। लिखकर बताएँ।")) from None
    transcript = (result.text or "").strip()
    if result.status != "ok" or not transcript:
        raise MobileError(
            422, "voice_unclear", hb.pick_text(
                lang,
                "Awaaz saaf samajh nahi aayi. Dobara bolo ya type "
                "karke bata do.",
                "I could not hear that clearly. Say it again or "
                "type instead.",
                "आवाज़ साफ़ समझ नहीं आई। दोबारा बोलें या लिखकर "
                "बताएँ।"))
    if mode == "transcribe":
        return {"ok": True, "text": transcript,
                "transcript": transcript}
    try:
        await _check_chat(db, ctx.biz.id, ctx.admin.id,
                          chat_id, language)
        payload = await hb.handle_message(
            db, ctx.biz, ctx.admin.id, transcript,
            language=language)
    except hb.HelpBotError as exc:
        raise MobileError(exc.status_code, exc.code,
                          exc.message) from None
    payload["transcript"] = transcript
    payload = await _finalize(db, ctx.biz, payload, language)
    return await _save_exchange(
        db, ctx.biz, ctx.admin.id, chat_id, language,
        transcript, "voice", payload, source_text=transcript)


@router.post("/api/mobile/v1/help-bot/photo")
async def mobile_help_bot_photo(
    file: UploadFile = File(...),
    caption: str | None = Form(default=None),
    language: str | None = Form(default=None),
    chat_id: int | None = Form(default=None),
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Photo + caption. Vision backend hai hi nahi (LLM provider
    sirf text bhejta hai) — photo padhne ka daava nahi hoga.
    Caption me details hon to unse draft, warna saaf clarify."""
    await _rate_gate(db, ctx.admin.id, kind="media",
                     language=language)
    lang = _lang(language, caption or "")
    caption, caption_warning = _clean_caption(caption, lang)
    data = await file.read(MAX_PHOTO_BYTES + 1)
    if len(data) > MAX_PHOTO_BYTES:
        raise MobileError(422, "validation_error", hb.pick_text(
            lang, "Photo bahut badi hai, chhoti photo bhejo.",
            "The photo is too big, send a smaller photo.",
            "फ़ोटो बहुत बड़ी है, छोटी फ़ोटो भेजें।"))
    if _photo_mime(data) is None:
        raise MobileError(422, "validation_error", hb.pick_text(
            lang, "Sirf PNG, JPG ya WebP photo chalegi.",
            "Only a PNG, JPG or WebP photo will work.",
            "सिर्फ़ PNG, JPG या WebP फ़ोटो चलेगी।"))
    prefix = hb.photo_reply_prefix(lang)
    details = " ".join(str(caption or "").split())
    try:
        await _check_chat(db, ctx.biz.id, ctx.admin.id,
                          chat_id, language)
    except hb.HelpBotError as exc:
        raise MobileError(exc.status_code, exc.code,
                          exc.message) from None
    if not details:
        payload = {"ok": True, "kind": "clarify", "reply": prefix,
                   "draft": None}
        if caption_warning:
            _add_warnings(payload, [caption_warning])
        payload = await _finalize(db, ctx.biz, payload, language)
        return await _save_exchange(
            db, ctx.biz, ctx.admin.id, chat_id, language,
            hb.pick_text(lang, "Photo bheji", "Photo sent",
                         "फ़ोटो भेजी"),
            "photo", payload)
    try:
        payload = await hb.handle_message(
            db, ctx.biz, ctx.admin.id, caption or "",
            language=language)
    except hb.HelpBotError as exc:
        raise MobileError(exc.status_code, exc.code,
                          exc.message) from None
    if caption_warning:
        _add_warnings(payload, [caption_warning])
    payload["reply"] = prefix + " " + str(payload.get("reply") or "")
    payload = await _finalize(db, ctx.biz, payload, language)
    return await _save_exchange(
        db, ctx.biz, ctx.admin.id, chat_id, language,
        caption or "", "photo", payload,
        source_text=caption or "")


@router.post("/api/mobile/v1/help-bot/pdf")
async def mobile_help_bot_pdf(
    file: UploadFile = File(...),
    caption: str | None = Form(default=None),
    language: str | None = Form(default=None),
    chat_id: int | None = Form(default=None),
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """PDF attachment (Muse jaisa, Prakash 28 Dec): text nikalkar
    draft banta hai, Haan dabane par hi apply hota hai."""
    await _rate_gate(db, ctx.admin.id, kind="media",
                     language=language)
    try:
        await _check_chat(db, ctx.biz.id, ctx.admin.id,
                          chat_id, language)
        return await _handle_pdf(
            db, ctx.biz, ctx.admin.id, file, caption, language,
            chat_id=chat_id)
    except hb.HelpBotError as exc:
        raise MobileError(exc.status_code, exc.code,
                          exc.message) from None


@router.post("/api/mobile/v1/help-bot/drafts/{draft_id}/confirm")
async def mobile_help_bot_confirm(
    draft_id: int,
    body: HelpBotLangBody | None = None,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
    x_idempotency_key: str | None = Header(
        default=None, alias="X-Idempotency-Key"),
) -> Any:
    language = body.language if body else None
    chat_id = body.chat_id if body else None

    async def _do() -> dict:
        await _rate_gate(db, ctx.admin.id, kind="action",
                         language=language)
        try:
            await _check_chat(db, ctx.biz.id, ctx.admin.id,
                              chat_id, language)
            payload = await _confirm_with_gate(
                db, ctx.biz, ctx.admin.id, draft_id, language)
            payload.setdefault("draft_id", draft_id)
            payload.setdefault("kind", "confirmed")
            return await _save_exchange(
                db, ctx.biz, ctx.admin.id, chat_id, language,
                None, "confirmed", payload)
        except hb.HelpBotError as exc:
            raise MobileError(exc.status_code, exc.code,
                              exc.message) from None

    try:
        return await _idempotent(
            x_idempotency_key, scope="mobile:confirm",
            business_id=ctx.biz.id, admin_id=ctx.admin.id,
            fingerprint_src=f"draft:{draft_id}",
            language=language, factory=_do)
    except hb.HelpBotError as exc:
        raise MobileError(exc.status_code, exc.code,
                          exc.message) from None


@router.post("/api/mobile/v1/help-bot/drafts/{draft_id}/reject")
async def mobile_help_bot_reject(
    draft_id: int,
    body: HelpBotLangBody | None = None,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
    x_idempotency_key: str | None = Header(
        default=None, alias="X-Idempotency-Key"),
) -> Any:
    language = body.language if body else None
    chat_id = body.chat_id if body else None

    async def _do() -> dict:
        await _rate_gate(db, ctx.admin.id, kind="action",
                         language=language)
        try:
            await _check_chat(db, ctx.biz.id, ctx.admin.id,
                              chat_id, language)
            payload = await _reject_draft(
                db, ctx.biz, ctx.admin.id, draft_id, language)
            payload.setdefault("kind", "rejected")
            return await _save_exchange(
                db, ctx.biz, ctx.admin.id, chat_id, language,
                None, "rejected", payload)
        except hb.HelpBotError as exc:
            raise MobileError(exc.status_code, exc.code,
                              exc.message) from None

    try:
        return await _idempotent(
            x_idempotency_key, scope="mobile:reject",
            business_id=ctx.biz.id, admin_id=ctx.admin.id,
            fingerprint_src=f"draft:{draft_id}",
            language=language, factory=_do)
    except hb.HelpBotError as exc:
        raise MobileError(exc.status_code, exc.code,
                          exc.message) from None


@router.post("/api/mobile/v1/help-bot/changes/{change_id}/undo")
async def mobile_help_bot_undo(
    change_id: int,
    body: HelpBotLangBody | None = None,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
    x_idempotency_key: str | None = Header(
        default=None, alias="X-Idempotency-Key"),
) -> Any:
    language = body.language if body else None
    chat_id = body.chat_id if body else None

    async def _do() -> dict:
        await _rate_gate(db, ctx.admin.id, kind="action",
                         language=language)
        try:
            await _check_chat(db, ctx.biz.id, ctx.admin.id,
                              chat_id, language)
            payload = await hb.undo_change(
                db, ctx.biz, ctx.admin.id, change_id,
                language=language)
            payload.setdefault("change_id", change_id)
            payload.setdefault("kind", "undone")
            payload = await _finalize(db, ctx.biz, payload,
                                      language)
            return await _save_exchange(
                db, ctx.biz, ctx.admin.id, chat_id, language,
                None, "undone", payload)
        except hb.HelpBotError as exc:
            raise MobileError(exc.status_code, exc.code,
                              exc.message) from None

    try:
        return await _idempotent(
            x_idempotency_key, scope="mobile:undo",
            business_id=ctx.biz.id, admin_id=ctx.admin.id,
            fingerprint_src=f"change:{change_id}",
            language=language, factory=_do)
    except hb.HelpBotError as exc:
        raise MobileError(exc.status_code, exc.code,
                          exc.message) from None


# ---------------------------------------------------------------- web

def _web_lang(request: Request, admin: Any = None,
              explicit: Any = None) -> str:
    """Web bhasha ka EK hi source (Medium uljhan suljhi):
    explicit language param > admin.ui_language > browser
    Accept-Language > english. Page context, Q&A, message,
    confirm/undo/reject, 401 — sab yahin se. Template ko
    `lang` aur `help_bot_lang` dono me yahi value jati hai."""
    if explicit:
        return _lang(explicit)
    ui_language = getattr(admin, "ui_language", None)
    if ui_language:
        return _lang(ui_language)
    accept = (request.headers.get("accept-language") or "").lower()
    if accept.startswith("hi"):
        return "hindi"
    return "english"


async def _web_owner(db: AsyncSession, request: Request,
                     access_token: str | None):
    """Cookie session + owner gate (dashboard wala hi sach).

    Return (admin, biz) ya ready-made response (redirect/403).
    JSON endpoints par bina login 401 {code:"session_expired"}
    owner ki bhasha me (H14 + Low) — web is code par chat saaf
    karke login bhejega, Retry loop nahi. Page par login
    redirect purana hi.
    """
    from app.api import dashboard as dash

    admin, biz = await dash._get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        if request.url.path == "/dashboard/help-bot" and \
                request.method == "GET":
            return dash._login_redirect(request)
        lang = _web_lang(
            request, explicit=request.query_params.get("language"))
        return JSONResponse(
            {"ok": False,
             "error": {"code": "session_expired",
                       "message": hb.pick_text(
                           lang,
                           "Login ka samay khatam ho gaya hai. "
                           "Dobara login karo.",
                           "Your login has expired. Please log "
                           "in again.",
                           "लॉगिन का समय खत्म हो गया है। दोबारा "
                           "लॉगिन करें।")}},
            status_code=401)
    gate = await dash._owner_gate(
        db, request, admin, biz, request.url.path)
    if gate is not None:
        # _owner_gate JSON maangne par {ok,message} deta hai;
        # contract shape yahan pakka karo.
        if isinstance(gate, JSONResponse):
            return JSONResponse(
                {"ok": False,
                 "error": {"code": "forbidden",
                           "message": dash._OWNER_ONLY_MESSAGE}},
                status_code=403)
        return gate
    return admin, biz


@router.get("/dashboard/help-bot")
async def dashboard_help_bot_page(
    request: Request,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Page route — template (help_bot.html) UI wala hissa dega.

    Template na ho to saaf fallback page (500 kabhi nahi); UI
    template aate hi wahi render hoga, context dashboard wala hi
    hai (_ctx: bell badge, language, tpl labels).
    """
    from app.api import dashboard as dash

    owner = await _web_owner(db, request, access_token)
    if not isinstance(owner, tuple):
        return owner
    admin, biz = owner
    lang = _web_lang(request, admin)
    try:
        dash._templates.get_template("help_bot.html")
    except Exception:
        fallback = hb.pick_text(
            lang,
            "Help Bot ka page abhi taiyaar ho raha hai. Tab tak "
            "app se ya dashboard ke baaki screens se kaam karo.",
            "The Help Bot page is still being prepared. Use "
            "the app or the other dashboard screens meanwhile.",
            "Help Bot का पेज अभी तैयार हो रहा है। तब तक ऐप या "
            "डैशबोर्ड की बाकी स्क्रीन से काम करें।")
        back = hb.pick_text(
            lang, "Dashboard par wapas jao",
            "Back to dashboard", "डैशबोर्ड पर वापस जाएँ")
        return HTMLResponse(
            "<!doctype html><html><head>"
            "<meta charset=\"utf-8\"><title>Help Bot</title></head>"
            "<body style=\"font-family:sans-serif;padding:24px\">"
            f"<h1>Help Bot</h1><p>{fallback}</p>"
            f"<p><a href=\"/dashboard\">{back}</a>"
            "</p></body></html>")
    ctx = await dash._ctx(
        db, admin, biz, title="Help Bot", nav="help_bot",
        extra={"qa_items": hb.qa_items(biz, lang),
               # Ek hi value, dono naam — template jo bhi padhe,
               # bhasha ek hi rahegi (Medium).
               "lang": lang,
               "help_bot_lang": lang})
    return dash._templates.TemplateResponse(
        request, "help_bot.html", ctx)


@router.get("/dashboard/help-bot/qa")
async def dashboard_help_bot_qa(
    request: Request,
    language: str | None = None,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    owner = await _web_owner(db, request, access_token)
    if not isinstance(owner, tuple):
        return owner
    admin, biz = owner
    lang = _web_lang(request, admin, language)
    return {"ok": True, "items": hb.qa_items(biz, lang)}


@router.get("/dashboard/help-bot/state")
async def dashboard_help_bot_state(
    request: Request,
    chat_id: int | None = None,
    language: str | None = None,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """H12 web + history: pending draft, Undo, chat list,
    khuli chat ke message."""
    owner = await _web_owner(db, request, access_token)
    if not isinstance(owner, tuple):
        return owner
    admin, biz = owner
    lang = _web_lang(request, admin, language)
    try:
        return await _help_bot_state(
            db, biz, admin.id, chat_id, lang)
    except hb.HelpBotError as exc:
        return _error_response(exc)


@router.get("/dashboard/help-bot/chats")
async def dashboard_help_bot_chats(
    request: Request,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    owner = await _web_owner(db, request, access_token)
    if not isinstance(owner, tuple):
        return owner
    admin, biz = owner
    return {"ok": True,
            "chats": await _list_chats(db, biz.id, admin.id)}


@router.post("/dashboard/help-bot/chats")
async def dashboard_help_bot_new_chat(
    request: Request,
    body: HelpBotLangBody | None = None,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    owner = await _web_owner(db, request, access_token)
    if not isinstance(owner, tuple):
        return owner
    admin, biz = owner
    lang = _web_lang(request, admin,
                     body.language if body else None)
    return await _create_chat(db, biz, admin.id, lang)


@router.get("/dashboard/help-bot/chats/{chat_id}")
async def dashboard_help_bot_chat(
    chat_id: int,
    request: Request,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    owner = await _web_owner(db, request, access_token)
    if not isinstance(owner, tuple):
        return owner
    admin, biz = owner
    lang = _web_lang(request, admin)
    try:
        chat = await _own_chat(db, biz.id, admin.id, chat_id,
                               lang)
        state = await _help_bot_state(
            db, biz, admin.id, chat_id, lang)
    except hb.HelpBotError as exc:
        return _error_response(exc)
    state["chat"] = _chat_shape(chat)
    return state


@router.delete("/dashboard/help-bot/chats/{chat_id}")
async def dashboard_help_bot_delete_chat(
    chat_id: int,
    request: Request,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    owner = await _web_owner(db, request, access_token)
    if not isinstance(owner, tuple):
        return owner
    admin, biz = owner
    lang = _web_lang(request, admin)
    try:
        return await _delete_chat(db, biz, admin.id, chat_id,
                                  lang)
    except hb.HelpBotError as exc:
        return _error_response(exc)


@router.post("/dashboard/help-bot/qa/save")
async def dashboard_help_bot_qa_save(
    body: HelpBotQaSaveBody,
    request: Request,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    owner = await _web_owner(db, request, access_token)
    if not isinstance(owner, tuple):
        return owner
    admin, biz = owner
    lang = _web_lang(request, admin, body.language)
    try:
        await _check_chat(db, biz.id, admin.id, body.chat_id,
                          lang)
        return await _save_qa(db, biz, admin.id, body, lang)
    except hb.HelpBotError as exc:
        return _error_response(exc)


@router.post("/dashboard/help-bot/message")
async def dashboard_help_bot_message(
    body: HelpBotMessageBody,
    request: Request,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
    x_idempotency_key: str | None = Header(
        default=None, alias="X-Idempotency-Key"),
) -> Any:
    owner = await _web_owner(db, request, access_token)
    if not isinstance(owner, tuple):
        return owner
    admin, biz = owner
    lang = _web_lang(request, admin, body.language)

    async def _do() -> dict:
        await _rate_gate(db, admin.id, language=lang)
        await _check_chat(db, biz.id, admin.id, body.chat_id,
                          lang)
        payload = await hb.handle_message(
            db, biz, admin.id, body.text, language=lang)
        payload = await _finalize(db, biz, payload, lang)
        return await _save_exchange(
            db, biz, admin.id, body.chat_id, lang,
            body.text, "message", payload,
            source_text=body.text)

    try:
        return await _idempotent(
            x_idempotency_key, scope="web:message",
            business_id=biz.id, admin_id=admin.id,
            fingerprint_src=f"{body.chat_id}:{body.text}",
            language=lang, factory=_do)
    except MobileError as exc:
        return _mobile_error_response(exc)
    except hb.HelpBotError as exc:
        return _error_response(exc)


def _web_photo_prefix(lang: str) -> str:
    """Web photo jawab (Low): web par voice raasta hai hi nahi,
    isliye voice ka zikr nahi — sirf type/caption."""
    return hb.pick_text(
        lang,
        "**Photo** main abhi padh nahi sakta, isliye photo se "
        "kuch nahi liya. Details type karke ya caption me "
        "likhkar bata do, draft bana dunga.",
        "I **cannot read photos yet**, so I took nothing from "
        "the photo. Type the details or write them in the "
        "caption and I will make a draft.",
        "**फ़ोटो** मैं अभी पढ़ नहीं सकता, इसलिए फ़ोटो से कुछ "
        "नहीं लिया। जानकारी टाइप करके या कैप्शन में लिखकर "
        "बताएँ, ड्राफ़्ट बना दूँगा।")


@router.post("/dashboard/help-bot/photo")
async def dashboard_help_bot_photo(
    request: Request,
    file: UploadFile = File(...),
    caption: str | None = Form(default=None),
    language: str | None = Form(default=None),
    chat_id: int | None = Form(default=None),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Web photo + caption — mobile wala hi honest raasta,
    bas jawab me voice ka raasta nahi bataya jata (Low).

    Vision backend hai hi nahi; caption me details hon to unse
    draft, warna saaf clarify. Photo padhne ka daava nahi.
    """
    owner = await _web_owner(db, request, access_token)
    if not isinstance(owner, tuple):
        return owner
    admin, biz = owner
    lang = _web_lang(request, admin, language)
    try:
        await _rate_gate(db, admin.id, kind="media", language=lang)
    except MobileError as exc:
        return _mobile_error_response(exc)
    caption, caption_warning = _clean_caption(caption, lang)
    data = await file.read(MAX_PHOTO_BYTES + 1)
    if len(data) > MAX_PHOTO_BYTES:
        return JSONResponse(
            {"ok": False,
             "error": {"code": "validation_error",
                       "message": hb.pick_text(
                           lang,
                           "Photo bahut badi hai, chhoti photo "
                           "bhejo.",
                           "The photo is too big, send a "
                           "smaller photo.",
                           "फ़ोटो बहुत बड़ी है, छोटी फ़ोटो "
                           "भेजें।")}},
            status_code=422)
    if _photo_mime(data) is None:
        return JSONResponse(
            {"ok": False,
             "error": {"code": "validation_error",
                       "message": hb.pick_text(
                           lang,
                           "Sirf PNG, JPG ya WebP photo chalegi.",
                           "Only a PNG, JPG or WebP photo will "
                           "work.",
                           "सिर्फ़ PNG, JPG या WebP फ़ोटो "
                           "चलेगी।")}},
            status_code=422)
    prefix = _web_photo_prefix(lang)
    details = " ".join(str(caption or "").split())
    try:
        await _check_chat(db, biz.id, admin.id, chat_id, lang)
    except hb.HelpBotError as exc:
        return _error_response(exc)
    if not details:
        payload = {"ok": True, "kind": "clarify", "reply": prefix,
                   "draft": None}
        if caption_warning:
            _add_warnings(payload, [caption_warning])
        payload = await _finalize(db, biz, payload, lang)
        return await _save_exchange(
            db, biz, admin.id, chat_id, lang,
            hb.pick_text(lang, "Photo bheji", "Photo sent",
                         "फ़ोटो भेजी"),
            "photo", payload)
    try:
        payload = await hb.handle_message(
            db, biz, admin.id, caption or "", language=lang)
    except hb.HelpBotError as exc:
        return _error_response(exc)
    if caption_warning:
        _add_warnings(payload, [caption_warning])
    payload["reply"] = prefix + " " + str(payload.get("reply") or "")
    payload = await _finalize(db, biz, payload, lang)
    return await _save_exchange(
        db, biz, admin.id, chat_id, lang,
        caption or "", "photo", payload,
        source_text=caption or "")


@router.post("/dashboard/help-bot/pdf")
async def dashboard_help_bot_pdf(
    request: Request,
    file: UploadFile = File(...),
    caption: str | None = Form(default=None),
    language: str | None = Form(default=None),
    chat_id: int | None = Form(default=None),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Web PDF attachment — mobile wala hi draft raasta."""
    owner = await _web_owner(db, request, access_token)
    if not isinstance(owner, tuple):
        return owner
    admin, biz = owner
    lang = _web_lang(request, admin, language)
    try:
        await _rate_gate(db, admin.id, kind="media", language=lang)
    except MobileError as exc:
        return _mobile_error_response(exc)
    try:
        await _check_chat(db, biz.id, admin.id, chat_id, lang)
        return await _handle_pdf(
            db, biz, admin.id, file, caption, lang,
            chat_id=chat_id)
    except hb.HelpBotError as exc:
        return _error_response(exc)


@router.post("/dashboard/help-bot/drafts/{draft_id}/confirm")
async def dashboard_help_bot_confirm(
    draft_id: int,
    request: Request,
    body: HelpBotLangBody | None = None,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
    x_idempotency_key: str | None = Header(
        default=None, alias="X-Idempotency-Key"),
) -> Any:
    owner = await _web_owner(db, request, access_token)
    if not isinstance(owner, tuple):
        return owner
    admin, biz = owner
    lang = _web_lang(request, admin)

    chat_id = body.chat_id if body else None

    async def _do() -> dict:
        await _rate_gate(db, admin.id, kind="action",
                         language=lang)
        await _check_chat(db, biz.id, admin.id, chat_id, lang)
        payload = await _confirm_with_gate(
            db, biz, admin.id, draft_id, lang)
        payload.setdefault("draft_id", draft_id)
        payload.setdefault("kind", "confirmed")
        return await _save_exchange(
            db, biz, admin.id, chat_id, lang,
            None, "confirmed", payload)

    try:
        return await _idempotent(
            x_idempotency_key, scope="web:confirm",
            business_id=biz.id, admin_id=admin.id,
            fingerprint_src=f"draft:{draft_id}",
            language=lang, factory=_do)
    except MobileError as exc:
        return _mobile_error_response(exc)
    except hb.HelpBotError as exc:
        return _error_response(exc)


@router.post("/dashboard/help-bot/drafts/{draft_id}/reject")
async def dashboard_help_bot_reject(
    draft_id: int,
    request: Request,
    body: HelpBotLangBody | None = None,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
    x_idempotency_key: str | None = Header(
        default=None, alias="X-Idempotency-Key"),
) -> Any:
    owner = await _web_owner(db, request, access_token)
    if not isinstance(owner, tuple):
        return owner
    admin, biz = owner
    lang = _web_lang(request, admin)

    chat_id = body.chat_id if body else None

    async def _do() -> dict:
        await _rate_gate(db, admin.id, kind="action",
                         language=lang)
        await _check_chat(db, biz.id, admin.id, chat_id, lang)
        payload = await _reject_draft(
            db, biz, admin.id, draft_id, lang)
        payload.setdefault("kind", "rejected")
        return await _save_exchange(
            db, biz, admin.id, chat_id, lang,
            None, "rejected", payload)

    try:
        return await _idempotent(
            x_idempotency_key, scope="web:reject",
            business_id=biz.id, admin_id=admin.id,
            fingerprint_src=f"draft:{draft_id}",
            language=lang, factory=_do)
    except MobileError as exc:
        return _mobile_error_response(exc)
    except hb.HelpBotError as exc:
        return _error_response(exc)


@router.post("/dashboard/help-bot/changes/{change_id}/undo")
async def dashboard_help_bot_undo(
    change_id: int,
    request: Request,
    body: HelpBotLangBody | None = None,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
    x_idempotency_key: str | None = Header(
        default=None, alias="X-Idempotency-Key"),
) -> Any:
    owner = await _web_owner(db, request, access_token)
    if not isinstance(owner, tuple):
        return owner
    admin, biz = owner
    lang = _web_lang(request, admin)

    chat_id = body.chat_id if body else None

    async def _do() -> dict:
        await _rate_gate(db, admin.id, kind="action",
                         language=lang)
        await _check_chat(db, biz.id, admin.id, chat_id, lang)
        payload = await hb.undo_change(
            db, biz, admin.id, change_id, language=lang)
        payload.setdefault("change_id", change_id)
        payload.setdefault("kind", "undone")
        payload = await _finalize(db, biz, payload, lang)
        return await _save_exchange(
            db, biz, admin.id, chat_id, lang,
            None, "undone", payload)

    try:
        return await _idempotent(
            x_idempotency_key, scope="web:undo",
            business_id=biz.id, admin_id=admin.id,
            fingerprint_src=f"change:{change_id}",
            language=lang, factory=_do)
    except MobileError as exc:
        return _mobile_error_response(exc)
    except hb.HelpBotError as exc:
        return _error_response(exc)
