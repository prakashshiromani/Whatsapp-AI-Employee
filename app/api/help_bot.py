"""Help Bot API — mobile + web, ek hi service (M7 Step 7).

Mobile (owner-only, business_id token se):
  GET  /api/mobile/v1/help-bot/qa
  POST /api/mobile/v1/help-bot/message {text, language?}
  POST /api/mobile/v1/help-bot/voice   (multipart audio;
       mode=transcribe par sirf {text}, draft/change nahi)
  POST /api/mobile/v1/help-bot/photo   (multipart image + caption?)
  POST /api/mobile/v1/help-bot/drafts/{id}/confirm
  POST /api/mobile/v1/help-bot/changes/{id}/undo
Web (session owner-only):
  GET  /dashboard/help-bot           (page; template UI wala hissa)
  GET  /dashboard/help-bot/qa
  POST /dashboard/help-bot/message
  POST /dashboard/help-bot/photo     (multipart image + caption?)
  POST /dashboard/help-bot/drafts/{id}/confirm
  POST /dashboard/help-bot/changes/{id}/undo

Jawab shape contract wala hai: {ok:true, reply, kind, draft} /
{ok:false, error:{code,message}}. Mobile auth maujooda
require_mobile_owner (401 token_invalid / 403 staff) reuse hota
hai; web auth dashboard ka cookie session + _owner_gate.
business_id client se kabhi nahi — token/session ke biz se.

Voice: maujooda Sarvam STT (app/providers/voice.py) reuse.
Photo: maujooda LLM provider sirf text bhejta hai, vision backend
hai hi nahi — photo padhne ka daava nahi; caption/manual details
se draft, warna saaf clarify.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import (
    APIRouter,
    Cookie,
    Depends,
    File,
    Form,
    Request,
    UploadFile,
)
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.mobile import (
    MobileContext,
    MobileError,
    _counter_hit,
    require_mobile_owner,
)
from app.config import get_settings
from app.db.connection import get_db
from app.services import help_bot as hb

router = APIRouter(tags=["help-bot"])
log = logging.getLogger(__name__)

# Dictation STT ka kul budget — isse zyada der ho to saaf error,
# app ka spinner kabhi hamesha ke liye na atke.
VOICE_STT_TIMEOUT_SECONDS = 25.0

MESSAGE_RATE_LIMIT = 30  # message / minute / admin
MEDIA_RATE_LIMIT = 10  # voice/photo / minute / admin
MAX_AUDIO_BYTES = 10 * 1024 * 1024
MAX_PHOTO_BYTES = 5 * 1024 * 1024
MAX_PDF_BYTES = 10 * 1024 * 1024  # onboarding wala hi cap


class HelpBotLangBody(BaseModel):
    language: str | None = Field(default=None, max_length=20)


class HelpBotMessageBody(BaseModel):
    text: str = Field(default="", max_length=hb.MAX_TEXT_CHARS)
    language: str | None = Field(default=None, max_length=20)
    # Client business_id bheje bhi to ignore — field hai hi nahi,
    # pydantic extra ko chupchaap gira deta hai, server biz token
    # /session se hi aata hai.


def _error_response(exc: hb.HelpBotError) -> JSONResponse:
    return JSONResponse(
        {"ok": False,
         "error": {"code": exc.code, "message": exc.message}},
        status_code=exc.status_code,
    )


async def _rate_gate(db: AsyncSession, admin_id: int, *,
                     media: bool = False,
                     language: Any = None) -> None:
    """Maujooda fixed-window counter pattern (rate_limit_counters)."""
    limit = MEDIA_RATE_LIMIT if media else MESSAGE_RATE_LIMIT
    key = (f"help_bot_media:{admin_id}" if media
           else f"help_bot:{admin_id}")
    retry_after = await _counter_hit(
        db, key, limit=limit, window_seconds=60)
    if retry_after:
        lang = hb.normalize_language(language)
        raise MobileError(
            429, "rate_limited", hb.pick_text(
                lang,
                "Bahut zyada message ho gaye. Thodi der baad "
                "try karo.",
                "Too many messages. Please try again in a "
                "little while.",
                "बहुत ज़्यादा संदेश हो गए। थोड़ी देर बाद कोशिश "
                "करें।"),
            retry_after=retry_after)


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


def _audio_mime(data: bytes) -> str | None:
    """Asal bytes se voice type — client ka daava nahi chalega."""
    if data.startswith(b"OggS"):
        return "audio/ogg"
    if data.startswith(b"RIFF") and data[8:12] == b"WAVE":
        return "audio/wav"
    if data.startswith(b"ID3") or data[:2] in (
            b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return "audio/mpeg"
    if len(data) >= 12 and data[4:8] == b"ftyp":
        brand = data[8:12]
        if brand.startswith(b"M4A") or brand.startswith(b"mp4"):
            return "audio/mp4"
        return "audio/mp4"
    if data.startswith(b"\x1a\x45\xdf\xa3"):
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


def extract_pdf_text(data: bytes, filename: str, lang: str) -> str:
    """PDF bytes -> text (business_pdf wala hi extraction reuse).

    Asal bytes se type check (%PDF magic), 10 MB cap. Scanned PDF
    me text na nikle to saaf error — jhootha success nahi, owner
    ko caption me details likhne ko bolo.
    """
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
    from app.rag.ingest import (
        DocumentValidationError, validate_and_extract_text)

    name = filename or "upload.pdf"
    if not name.lower().endswith(".pdf"):
        name = "upload.pdf"
    try:
        _safe, text = validate_and_extract_text(name, data)
    except DocumentValidationError:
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


async def _handle_pdf(db, biz, admin_id, file, caption, language):
    """PDF + caption -> draft raasta. Bina Haan kuch apply nahi."""
    lang = hb.normalize_language(language, caption or "")
    data = await file.read(MAX_PDF_BYTES + 1)
    # PDF extraction sync CPU kaam hai — threadpool, event loop
    # (baaki requests) atke nahi.
    text = await asyncio.to_thread(
        extract_pdf_text, data, getattr(file, "filename", ""), lang)
    cap = " ".join(str(caption or "").split())
    combined = (cap + "\n" + text).strip() if cap else text
    truncated = len(combined) > hb.MAX_TEXT_CHARS
    combined = combined[:hb.MAX_TEXT_CHARS]
    payload = await hb.handle_message(
        db, biz, admin_id, combined, language=language)
    if truncated:
        # "Padh liya" jhooth nahi: kitna padha, kitna chhoota,
        # saaf bolo; normalize warnings draft card par hain.
        prefix = hb.pick_text(
            lang,
            f"PDF lamba tha — pehle {hb.MAX_TEXT_CHARS} akshar "
            "hi padhe hain, baaki hissa nahi padha gaya. Jo "
            "details reh gayi hon wo type karke bata do.",
            f"The PDF was long — only the first "
            f"{hb.MAX_TEXT_CHARS} characters were read, the "
            "rest was not read. Type any missing details.",
            f"PDF लंबा था — पहले {hb.MAX_TEXT_CHARS} अक्षर ही "
            "पढ़े हैं, बाकी हिस्सा नहीं पढ़ा गया।")
        payload["truncated"] = True
        payload["warnings"] = [prefix] + list(
            payload.get("warnings") or [])
    else:
        prefix = hb.pick_text(
            lang, "PDF padh liya hai.",
            "I have read the PDF.", "PDF पढ़ लिया है।")
    payload["reply"] = prefix + " " + str(payload.get("reply") or "")
    return payload


# ------------------------------------------------------------- mobile

@router.get("/api/mobile/v1/help-bot/qa")
async def mobile_help_bot_qa(
    language: str | None = None,
    ctx: MobileContext = Depends(require_mobile_owner),
) -> Any:
    lang = hb.normalize_language(language)
    return {"ok": True, "items": hb.qa_items(ctx.biz, lang)}


@router.post("/api/mobile/v1/help-bot/message")
async def mobile_help_bot_message(
    body: HelpBotMessageBody,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    await _rate_gate(db, ctx.admin.id,
                     language=body.language)
    try:
        return await hb.handle_message(
            db, ctx.biz, ctx.admin.id, body.text,
            language=body.language)
    except hb.HelpBotError as exc:
        raise MobileError(exc.status_code, exc.code,
                          exc.message) from None


@router.post("/api/mobile/v1/help-bot/voice")
async def mobile_help_bot_voice(
    file: UploadFile = File(...),
    language: str | None = Form(default=None),
    mode: str | None = Form(default=None),
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Voice -> Sarvam STT. mode=transcribe (dictation, Prakash
    28 Dec): sirf suna hua {text} lautao, draft/change kuch na
    banao — text app ke typing bar me aata hai, send owner khud
    dabata hai. Bina mode ke purana raasta (seedha message)."""
    await _rate_gate(db, ctx.admin.id, media=True,
                     language=language)
    lang = hb.normalize_language(language)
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
        payload = await hb.handle_message(
            db, ctx.biz, ctx.admin.id, transcript,
            language=language)
    except hb.HelpBotError as exc:
        raise MobileError(exc.status_code, exc.code,
                          exc.message) from None
    payload["transcript"] = transcript
    return payload


@router.post("/api/mobile/v1/help-bot/photo")
async def mobile_help_bot_photo(
    file: UploadFile = File(...),
    caption: str | None = Form(default=None),
    language: str | None = Form(default=None),
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Photo + caption. Vision backend hai hi nahi (LLM provider
    sirf text bhejta hai) — photo padhne ka daava nahi hoga.
    Caption me details hon to unse draft, warna saaf clarify."""
    await _rate_gate(db, ctx.admin.id, media=True,
                     language=language)
    lang = hb.normalize_language(language, caption or "")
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
    if not details:
        return {"ok": True, "kind": "clarify", "reply": prefix,
                "draft": None}
    try:
        payload = await hb.handle_message(
            db, ctx.biz, ctx.admin.id, caption or "",
            language=language)
    except hb.HelpBotError as exc:
        raise MobileError(exc.status_code, exc.code,
                          exc.message) from None
    payload["reply"] = prefix + " " + str(payload.get("reply") or "")
    return payload


@router.post("/api/mobile/v1/help-bot/pdf")
async def mobile_help_bot_pdf(
    file: UploadFile = File(...),
    caption: str | None = Form(default=None),
    language: str | None = Form(default=None),
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """PDF attachment (Muse jaisa, Prakash 28 Dec): text nikalkar
    draft banta hai, Haan dabane par hi apply hota hai."""
    await _rate_gate(db, ctx.admin.id, media=True,
                     language=language)
    try:
        return await _handle_pdf(
            db, ctx.biz, ctx.admin.id, file, caption, language)
    except hb.HelpBotError as exc:
        raise MobileError(exc.status_code, exc.code,
                          exc.message) from None


@router.post("/api/mobile/v1/help-bot/drafts/{draft_id}/confirm")
async def mobile_help_bot_confirm(
    draft_id: int,
    body: HelpBotLangBody | None = None,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    await _rate_gate(db, ctx.admin.id,
                     language=body.language if body else None)
    try:
        return await hb.confirm_draft(
            db, ctx.biz, ctx.admin.id, draft_id,
            language=body.language if body else None)
    except hb.HelpBotError as exc:
        raise MobileError(exc.status_code, exc.code,
                          exc.message) from None


@router.post("/api/mobile/v1/help-bot/changes/{change_id}/undo")
async def mobile_help_bot_undo(
    change_id: int,
    body: HelpBotLangBody | None = None,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    await _rate_gate(db, ctx.admin.id,
                     language=body.language if body else None)
    try:
        return await hb.undo_change(
            db, ctx.biz, ctx.admin.id, change_id,
            language=body.language if body else None)
    except hb.HelpBotError as exc:
        raise MobileError(exc.status_code, exc.code,
                          exc.message) from None


# ---------------------------------------------------------------- web

async def _web_owner(db: AsyncSession, request: Request,
                     access_token: str | None):
    """Cookie session + owner gate (dashboard wala hi sach).

    Return (admin, biz) ya ready-made response (redirect/403).
    JSON endpoints par bina login 401 JSON milega, page par login
    redirect — dashboard ke baaki routes jaisa hi vyavhaar.
    """
    from app.api import dashboard as dash

    admin, biz = await dash._get_dashboard_admin(db, access_token)
    if admin is None or biz is None:
        if request.url.path == "/dashboard/help-bot" and \
                request.method == "GET":
            return dash._login_redirect(request)
        return JSONResponse(
            {"ok": False,
             "error": {"code": "unauthenticated",
                       "message": "Login required."}},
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
    lang = hb.normalize_language(getattr(admin, "ui_language", None))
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
    lang = hb.normalize_language(
        language or getattr(admin, "ui_language", None))
    return {"ok": True, "items": hb.qa_items(biz, lang)}


@router.post("/dashboard/help-bot/message")
async def dashboard_help_bot_message(
    body: HelpBotMessageBody,
    request: Request,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    owner = await _web_owner(db, request, access_token)
    if not isinstance(owner, tuple):
        return owner
    admin, biz = owner
    try:
        await _rate_gate(
            db, admin.id,
            language=body.language
            or getattr(admin, "ui_language", None))
    except MobileError as exc:
        return JSONResponse(
            {"ok": False,
             "error": {"code": exc.code, "message": exc.message}},
            status_code=exc.status_code)
    try:
        return await hb.handle_message(
            db, biz, admin.id, body.text,
            language=body.language
            or getattr(admin, "ui_language", None))
    except hb.HelpBotError as exc:
        return _error_response(exc)


@router.post("/dashboard/help-bot/photo")
async def dashboard_help_bot_photo(
    request: Request,
    file: UploadFile = File(...),
    caption: str | None = Form(default=None),
    language: str | None = Form(default=None),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Web photo + caption — mobile wala hi honest raasta.

    Vision backend hai hi nahi; caption me details hon to unse
    draft, warna saaf clarify. Photo padhne ka daava nahi.
    """
    owner = await _web_owner(db, request, access_token)
    if not isinstance(owner, tuple):
        return owner
    admin, biz = owner
    try:
        await _rate_gate(
            db, admin.id, media=True,
            language=language
            or getattr(admin, "ui_language", None))
    except MobileError as exc:
        return JSONResponse(
            {"ok": False,
             "error": {"code": exc.code, "message": exc.message}},
            status_code=exc.status_code)
    lang = hb.normalize_language(
        language or getattr(admin, "ui_language", None),
        caption or "")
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
    prefix = hb.photo_reply_prefix(lang)
    details = " ".join(str(caption or "").split())
    if not details:
        return {"ok": True, "kind": "clarify", "reply": prefix,
                "draft": None}
    try:
        payload = await hb.handle_message(
            db, biz, admin.id, caption or "", language=language)
    except hb.HelpBotError as exc:
        return _error_response(exc)
    payload["reply"] = prefix + " " + str(payload.get("reply") or "")
    return payload


@router.post("/dashboard/help-bot/pdf")
async def dashboard_help_bot_pdf(
    request: Request,
    file: UploadFile = File(...),
    caption: str | None = Form(default=None),
    language: str | None = Form(default=None),
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Web PDF attachment — mobile wala hi draft raasta."""
    owner = await _web_owner(db, request, access_token)
    if not isinstance(owner, tuple):
        return owner
    admin, biz = owner
    try:
        await _rate_gate(
            db, admin.id, media=True,
            language=language
            or getattr(admin, "ui_language", None))
    except MobileError as exc:
        return JSONResponse(
            {"ok": False,
             "error": {"code": exc.code, "message": exc.message}},
            status_code=exc.status_code)
    try:
        return await _handle_pdf(
            db, biz, admin.id, file, caption,
            language or getattr(admin, "ui_language", None))
    except hb.HelpBotError as exc:
        return _error_response(exc)


@router.post("/dashboard/help-bot/drafts/{draft_id}/confirm")
async def dashboard_help_bot_confirm(
    draft_id: int,
    request: Request,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    owner = await _web_owner(db, request, access_token)
    if not isinstance(owner, tuple):
        return owner
    admin, biz = owner
    try:
        await _rate_gate(
            db, admin.id,
            language=getattr(admin, "ui_language", None))
    except MobileError as exc:
        return JSONResponse(
            {"ok": False,
             "error": {"code": exc.code, "message": exc.message}},
            status_code=exc.status_code)
    try:
        return await hb.confirm_draft(
            db, biz, admin.id, draft_id,
            language=getattr(admin, "ui_language", None))
    except hb.HelpBotError as exc:
        return _error_response(exc)


@router.post("/dashboard/help-bot/changes/{change_id}/undo")
async def dashboard_help_bot_undo(
    change_id: int,
    request: Request,
    access_token: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    owner = await _web_owner(db, request, access_token)
    if not isinstance(owner, tuple):
        return owner
    admin, biz = owner
    try:
        await _rate_gate(
            db, admin.id,
            language=getattr(admin, "ui_language", None))
    except MobileError as exc:
        return JSONResponse(
            {"ok": False,
             "error": {"code": exc.code, "message": exc.message}},
            status_code=exc.status_code)
    try:
        return await hb.undo_change(
            db, biz, admin.id, change_id,
            language=getattr(admin, "ui_language", None))
    except hb.HelpBotError as exc:
        return _error_response(exc)
