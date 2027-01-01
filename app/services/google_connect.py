"""M7 Step 7: ek-tap Google Sheet + Calendar connect.

Admin tech se belong nahi karta — Settings me button dabaye, Google
ka page khule, Gmail chunke Allow dabaye, bas. Koi key/ID admin
nahi bharta. Sheet apne aap banti hai, Calendar jud jata hai, aur
booking bane/badle/cancel ho to dono jagah sync hota hai.

Suraksha (har feature par "hack kaise hoga" wala pass):
- OAuth state HMAC-signed hai, 10 minute expiry, business_id +
  admin_id + return target (web/mobile) + service bandhe hain.
  Callback par state verify hue bina code exchange nahi hota —
  doosre business ka connection koi apne naam nahi kar sakta.
- Refresh token DB me Fernet-encrypted rehta hai, asal token
  kabhi response/log/chat me nahi jata. Encryption key env
  GOOGLE_TOKEN_ENCRYPTION_KEY se, na ho to JWT_SECRET se derived
  (admin ko ek aur secret nahi sambhalna; JWT secret badle to
  dobara connect karna hoga, app saaf bolega).
- business_id hamesha server session/token se (state bhi server
  hi banata hai), client se kabhi nahi.
- Sync fail ho to booking kabhi nahi rukti: mapping row peeche
  retry hoti hai (backoff), Settings me failed haalat dikhti hai.
- Token revoke/expire (invalid_grant) par connection
  needs_reconnect ho jata hai — chup-chaap fail nahi, Settings me
  "dobara connect karo" dikhta hai.
- Disconnect par us service ka sync band; dobara connect chalta hai.
- n8n par Sheet/Calendar nirbharta khatam: sync ab seedha yahan se
  hota hai (delivery.py ka sync route band, owner alert alag raha).
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import hmac
import json
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import (
    Appointment,
    Business,
    Customer,
    GoogleBookingSync,
    GoogleConnection,
    Service,
    Staff,
)

# Kam se kam scope: spreadsheets (poori Drive ki saari sheet)
# ki jagah drive.file — sirf app ki banayi Sheet. Calendar bhi
# sirf events. Live Google proof par ye pakka hoga; 403 aaye to
# needs_reconnect saaf dikhega, sync chup-chaap nahi marega.
GOOGLE_SCOPES = (
    "openid email profile "
    "https://www.googleapis.com/auth/drive.file "
    "https://www.googleapis.com/auth/calendar.events"
)
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
SHEETS_API = "https://sheets.googleapis.com/v4/spreadsheets"
CALENDAR_API = "https://www.googleapis.com/calendar/v3/calendars"
SHEET_TAB = "Bookings"
SHEET_COLUMNS = [
    "Booking ID", "Customer", "Phone", "Service", "Staff",
    "Date", "Time", "Status", "Price",
]
STATE_TTL_SECONDS = 600
log = logging.getLogger(__name__)
# Nonce single-use registry (is process me). Replay par wahi
# link dobara nahi chalega. Multi-instance par DB nonce table
# lagegi — abhi ek instance par ye deewar kaam karti hai.
_USED_NONCES: dict[str, int] = {}
_ENCRYPTION_KEY_WARNED = False
# Sheet banane ki race rokne ke liye per-business lock.
_SHEET_LOCKS: dict[int, asyncio.Lock] = {}
# Process me ek baar format ho chuki Sheet IDs (existing Sheet
# par bhi naya design lage, har sync par dobara nahi).
_FORMATTED_SHEETS: set[str] = set()
MAX_SYNC_ATTEMPTS = 8
SERVICES = ("sheet", "calendar")


class GoogleError(Exception):
    """Google wali galti — message me token kabhi nahi hota."""

    def __init__(self, code: str, message: str, *,
                 needs_reconnect: bool = False):
        super().__init__(message)
        self.code = code
        self.message = message
        self.needs_reconnect = needs_reconnect


def _now(now: datetime | None = None) -> datetime:
    return now or datetime.now(timezone.utc)


def _format_phone(raw: Any) -> str:
    """Sheet/Calendar ke liye phone hamesha padhne layak text.

    wa_id raw "917309772423" chipka hua dikhta tha aur Sheet use
    number samajh sakti thi. Chuna gaya roop: +91 ke baad space,
    phir 10 digit. Dobara chalane par wahi roop rehta hai
    (idempotent), taaki purani rows bhi surakshit sudhar jayein.
    """
    if raw is None:
        return ""
    if isinstance(raw, float) and raw.is_integer():
        raw = int(raw)
    text = str(raw).strip()
    if not text:
        return ""
    # Sheet ne number bana diya ho to scientific roop aa sakta
    # hai (9.17309772423E+11) — asal ank wapas nikalo.
    if "e" in text.lower() and all(
            ch in "0123456789.eE+-" for ch in text):
        try:
            from decimal import Decimal

            text = str(int(Decimal(text)))
        except Exception:
            pass
    digits = "".join(ch for ch in text if ch.isdigit())
    if not digits or digits != "".join(
            ch for ch in text if ch.isalnum()):
        # test_admin_ jaisi pehchan phone nahi hai — chhuo mat.
        return text
    if len(digits) == 12 and digits.startswith("91"):
        return f"+91 {digits[2:]}"
    if len(digits) == 11 and digits.startswith("0"):
        return f"+91 {digits[1:]}"
    if len(digits) == 10:
        return f"+91 {digits}"
    if 7 <= len(digits) <= 15:
        return f"+{digits}"
    return text


def encryption_key_valid(settings: Any = None) -> bool:
    """Encryption key set hai to sahi Fernet roop me hai ya nahi.

    Khaali key chalegi (JWT-derived fallback hai, config me
    likha hai) — galat roop wali key nahi chalegi: wo Allow ke
    baad encrypt par fail hoti thi aur owner ko generic
    "dobara try karo" milta tha, jo kabhi kaam nahi karta.
    """
    cfg = settings or get_settings()
    raw_key = (getattr(cfg, "google_token_encryption_key", "")
               or "").strip()
    if not raw_key:
        return True
    try:
        from cryptography.fernet import Fernet

        Fernet(raw_key.encode("utf-8"))
    except Exception:
        return False
    return True


def google_configured(settings: Any = None) -> bool:
    cfg = settings or get_settings()
    # Audit-3: encryption key galat ho to configured hi nahi —
    # Settings me pehle hi saaf "setup baki hai" dikhega, Allow
    # ke baad fail nahi hoga.
    return bool(
        (getattr(cfg, "google_client_id", "") or "").strip()
        and (getattr(cfg, "google_client_secret", "") or "").strip()
        and encryption_key_valid(cfg)
    )


def _redirect_uri(settings: Any) -> str:
    uri = (getattr(settings, "google_redirect_uri", "") or "").strip()
    return uri or (
        "https://whatsapp-ai-employee.onrender.com/api/google/callback"
    )


# ---------------------------------------------------------------- state

def _state_key(settings: Any) -> bytes:
    secret = (getattr(settings, "jwt_secret", "") or "").encode("utf-8")
    return hashlib.sha256(secret + b":google-oauth-state").digest()


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def _session_fingerprint(raw: str | None) -> str:
    if not raw:
        return ""
    return hashlib.sha256(str(raw).encode("utf-8")).hexdigest()[:32]


def make_oauth_state(*, business_id: int, admin_id: int,
                     return_to: str, service: str,
                     settings: Any = None,
                     now: datetime | None = None,
                     session_fingerprint: str | None = None) -> str:
    """Signed state: business/admin/return/service bandhe, expiry ke saath.

    session_fingerprint mile (web cookie / mobile session ka
    hash) to state usi session se bandh jata hai — link leak ho
    to doosre session se callback nahi chalega. Caller ko ye
    pass karna hai; na mile to bhi nonce single-use hai.
    """
    cfg = settings or get_settings()
    if return_to not in ("web", "mobile"):
        raise GoogleError("bad_return", "Galat return target.")
    if service not in SERVICES:
        raise GoogleError("bad_service", "Galat Google service.")
    payload = {
        "business_id": int(business_id),
        "admin_id": int(admin_id),
        "return_to": return_to,
        "service": service,
        "nonce": secrets.token_urlsafe(16),
        "exp": int(_now(now).timestamp()) + STATE_TTL_SECONDS,
    }
    fingerprint = _session_fingerprint(session_fingerprint)
    if fingerprint:
        payload["sfp"] = fingerprint
    body = _b64url(json.dumps(payload, separators=(",", ":")).encode())
    sig = _b64url(
        hmac.new(_state_key(cfg), body.encode(), hashlib.sha256).digest()
    )
    return f"{body}.{sig}"


def verify_oauth_state(state: str, *, settings: Any = None,
                       now: datetime | None = None,
                       session_fingerprint: str | None = None,
                       consume_nonce: bool = True) -> dict[str, Any]:
    cfg = settings or get_settings()
    try:
        body, sig = (state or "").split(".", 1)
        expected = _b64url(
            hmac.new(_state_key(cfg), body.encode(), hashlib.sha256).digest()
        )
        if not hmac.compare_digest(sig, expected):
            raise GoogleError("bad_state", "Google connect link sahi nahi hai.")
        payload = json.loads(_b64url_decode(body))
    except GoogleError:
        raise
    except Exception:
        raise GoogleError(
            "bad_state", "Google connect link sahi nahi hai.") from None
    if int(payload.get("exp") or 0) < int(_now(now).timestamp()):
        raise GoogleError(
            "state_expired",
            "Google connect link purana ho gaya. Settings se dobara try karo.")
    if payload.get("return_to") not in ("web", "mobile"):
        raise GoogleError("bad_state", "Google connect link sahi nahi hai.")
    if payload.get("service") not in SERVICES:
        raise GoogleError("bad_state", "Google connect link sahi nahi hai.")
    if not payload.get("business_id") or not payload.get("admin_id"):
        raise GoogleError("bad_state", "Google connect link sahi nahi hai.")
    expected_sfp = str(payload.get("sfp") or "")
    if expected_sfp:
        actual_sfp = _session_fingerprint(session_fingerprint)
        if not actual_sfp or not hmac.compare_digest(
                actual_sfp, expected_sfp):
            raise GoogleError(
                "bad_state",
                "Google connect link is session ke liye nahi hai. "
                "Settings se dobara try karo.")
    if consume_nonce:
        nonce = str(payload.get("nonce") or "")
        if not nonce:
            raise GoogleError(
                "bad_state", "Google connect link sahi nahi hai.")
        moment = int(_now(now).timestamp())
        for used, exp in list(_USED_NONCES.items()):
            if exp < moment:
                _USED_NONCES.pop(used, None)
        if nonce in _USED_NONCES:
            raise GoogleError(
                "state_reused",
                "Google connect link pehle hi use ho chuka hai. "
                "Settings se dobara try karo.")
        _USED_NONCES[nonce] = int(payload.get("exp") or moment)
    return payload


# ------------------------------------------------------------- encryption

def encryption_key_configured(settings: Any = None) -> bool:
    cfg = settings or get_settings()
    return bool((getattr(cfg, "google_token_encryption_key", "")
                 or "").strip())


def _fernet_candidates(settings: Any) -> list:
    """Pehle env key, phir purani derived key.

    Env key baad me set ho to purane token derived key se khul
    jayenge (data nahi tootega), naye token env key se bandhenge.
    Env key na ho to derived chalegi par chetaavni log hogi —
    chup-chaap kamzor haalat nahi rahegi.
    """
    global _ENCRYPTION_KEY_WARNED
    from cryptography.fernet import Fernet

    candidates = []
    raw_key = (getattr(settings, "google_token_encryption_key", "")
               or "").strip()
    if raw_key:
        try:
            candidates.append(Fernet(raw_key.encode("utf-8")))
        except Exception:
            raise GoogleError(
                "bad_encryption_key",
                "Google connect ka setup adhoora hai "
                "(encryption key sahi nahi hai). Ye dobara try "
                "karne se nahi hoga — team ko batao.") from None
    elif not _ENCRYPTION_KEY_WARNED:
        _ENCRYPTION_KEY_WARNED = True
        log.warning(
            "GOOGLE_TOKEN_ENCRYPTION_KEY set nahi hai — Google "
            "refresh token JWT-derived key se encrypted hai. "
            "Env key set karo; purane token phir bhi khulenge.")
    secret = (getattr(settings, "jwt_secret", "") or "").encode("utf-8")
    derived = base64.urlsafe_b64encode(
        hashlib.sha256(secret + b":google-refresh-token").digest()
    )
    candidates.append(Fernet(derived))
    return candidates


def _fernet(settings: Any):
    return _fernet_candidates(settings)[0]


def encrypt_refresh_token(token: str, *, settings: Any = None) -> str:
    cfg = settings or get_settings()
    return _fernet(cfg).encrypt(token.encode("utf-8")).decode("ascii")


def decrypt_refresh_token(cipher: str, *, settings: Any = None) -> str:
    cfg = settings or get_settings()
    for candidate in _fernet_candidates(cfg):
        try:
            return candidate.decrypt(
                cipher.encode("ascii")).decode("utf-8")
        except Exception:
            continue
    raise GoogleError(
        "token_unreadable",
        "Google connection dobara karna hoga.",
        needs_reconnect=True) from None


# ---------------------------------------------------------------- client

class GoogleClient:
    """Google HTTP calls — test me httpx.MockTransport ghus jata hai,
    asal Google call test me kabhi nahi (voice client wala pattern)."""

    def __init__(self, settings: Any = None,
                 transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings or get_settings()
        self.transport = transport

    def auth_url(self, state: str) -> str:
        params = {
            "client_id": (self.settings.google_client_id or "").strip(),
            "redirect_uri": _redirect_uri(self.settings),
            "response_type": "code",
            "scope": GOOGLE_SCOPES,
            "access_type": "offline",
            "prompt": "consent",
            "include_granted_scopes": "true",
            "state": state,
        }
        return f"{AUTH_URL}?{urlencode(params)}"

    async def _request(self, method: str, url: str, *,
                       access_token: str | None = None,
                       json_body: Any = None,
                       form: dict[str, str] | None = None,
                       ok_statuses: tuple[int, ...] = (200, 201),
                       ) -> tuple[int, dict[str, Any]]:
        headers = {"Accept": "application/json"}
        if access_token:
            headers["Authorization"] = f"Bearer {access_token}"
        try:
            async with httpx.AsyncClient(
                timeout=20.0, transport=self.transport,
                follow_redirects=False,
            ) as client:
                resp = await client.request(
                    method, url, headers=headers,
                    json=json_body, data=form)
        except httpx.HTTPError as exc:
            raise GoogleError(
                "network", "Google tak baat nahi pahunchi.") from exc
        body: dict[str, Any] = {}
        if resp.content:
            try:
                parsed = resp.json()
                if isinstance(parsed, dict):
                    body = parsed
            except Exception:
                body = {}
        if resp.status_code in ok_statuses:
            return resp.status_code, body
        err = body.get("error")
        err_code = ""
        if isinstance(err, dict):
            err_code = str(err.get("status") or err.get("code") or "")
        elif isinstance(err, str):
            err_code = err
        if err_code == "invalid_grant" or resp.status_code == 401:
            raise GoogleError(
                "invalid_grant",
                "Google connection dobara karna hoga.",
                needs_reconnect=True)
        if resp.status_code == 403:
            # Permission gayi (doosra account, scope badla, Sheet
            # share hati) — sync chup-chaap na mare, Settings me
            # needs_reconnect saaf dikhe. Quota wala 403 retry
            # se theek ho sakta hai, wo alag rakho.
            detail = ""
            if isinstance(err, dict):
                detail = (str(err.get("message") or "") + " "
                          + str(err.get("status") or "")).lower()
            if "quota" in detail or "rate" in detail:
                raise GoogleError(
                    "http_403",
                    "Google ne jawab nahi diya. Thodi der baad "
                    "try hoga.")
            raise GoogleError(
                "permission_denied",
                "Google permission nahi mili. Settings se "
                "dobara connect karo.",
                needs_reconnect=True)
        raise GoogleError(
            f"http_{resp.status_code}",
            "Google ne jawab nahi diya. Thodi der baad try hoga.")

    async def revoke_token(self, token: str) -> None:
        """Disconnect par Google taraf se bhi permission kaato."""
        await self._request(
            "POST", "https://oauth2.googleapis.com/revoke",
            form={"token": token}, ok_statuses=(200, 400))

    async def exchange_code(self, code: str) -> dict[str, Any]:
        _status, body = await self._request("POST", TOKEN_URL, form={
            "code": code,
            "client_id": (self.settings.google_client_id or "").strip(),
            "client_secret": (self.settings.google_client_secret
                              or "").strip(),
            "redirect_uri": _redirect_uri(self.settings),
            "grant_type": "authorization_code",
        })
        return body

    async def refresh_access_token(self, refresh_token: str) -> str:
        _status, body = await self._request("POST", TOKEN_URL, form={
            "refresh_token": refresh_token,
            "client_id": (self.settings.google_client_id or "").strip(),
            "client_secret": (self.settings.google_client_secret
                              or "").strip(),
            "grant_type": "refresh_token",
        })
        token = str(body.get("access_token") or "")
        if not token:
            raise GoogleError(
                "invalid_grant", "Google connection dobara karna hoga.",
                needs_reconnect=True)
        return token

    async def userinfo(self, access_token: str) -> dict[str, Any]:
        _status, body = await self._request(
            "GET", USERINFO_URL, access_token=access_token)
        return body

    async def create_spreadsheet(self, access_token: str,
                                 title: str) -> str:
        _status, body = await self._request(
            "POST", SHEETS_API, access_token=access_token, json_body={
                "properties": {"title": title},
                "sheets": [{
                    "properties": {
                        "title": SHEET_TAB,
                        "gridProperties": {"frozenRowCount": 1},
                    }
                }],
            })
        sheet_id = str(body.get("spreadsheetId") or "")
        if not sheet_id:
            raise GoogleError("sheet_create", "Sheet nahi ban payi.")
        await self.sheet_update_row(access_token, sheet_id, 1,
                                    SHEET_COLUMNS)
        # Formatting sirf design hai — fail ho jaye to bhi
        # Sheet ID wapas jaye, warna bani hui Sheet ka ID
        # database me save hi nahi hoga (test 2027-01-01).
        try:
            await self.format_spreadsheet(access_token, sheet_id)
        except Exception:
            log.warning("sheet format fail")
        return sheet_id

    async def sheet_find_row(self, access_token: str, spreadsheet_id: str,
                             booking_id: int) -> int | None:
        # Open-ended range: 9999+ row par bhi purani row milegi,
        # duplicate nahi banega.
        rng = quote(f"{SHEET_TAB}!A2:A", safe="")
        _status, body = await self._request(
            "GET",
            f"{SHEETS_API}/{spreadsheet_id}/values/{rng}",
            access_token=access_token)
        values = body.get("values") or []
        for idx, row in enumerate(values):
            if row and str(row[0]).strip() == str(booking_id):
                return idx + 2
        return None

    async def sheet_row_booking_id(self, access_token: str,
                                   spreadsheet_id: str,
                                   row: int) -> str:
        """Ek row ke pehle cell ka Booking ID (verify ke liye)."""
        rng = quote(f"{SHEET_TAB}!A{int(row)}", safe="")
        _status, body = await self._request(
            "GET",
            f"{SHEETS_API}/{spreadsheet_id}/values/{rng}",
            access_token=access_token)
        values = body.get("values") or []
        if values and values[0]:
            return str(values[0][0]).strip()
        return ""

    async def sheet_append_row(self, access_token: str,
                               spreadsheet_id: str,
                               values: list[Any]) -> int | None:
        rng = quote(f"{SHEET_TAB}!A:I", safe="")
        _status, body = await self._request(
            "POST",
            f"{SHEETS_API}/{spreadsheet_id}/values/{rng}:append"
            "?valueInputOption=RAW&insertDataOption=INSERT_ROWS",
            access_token=access_token,
            json_body={"values": [values]})
        updated = str((body.get("updates") or {}).get("updatedRange")
                      or "")
        # updatedRange jaisa "Bookings!A5:I5" — row number nikalo.
        try:
            cell = updated.split("!")[-1].split(":")[0]
            digits = "".join(ch for ch in cell if ch.isdigit())
            return int(digits) if digits else None
        except Exception:
            return None

    async def sheet_update_row(self, access_token: str,
                               spreadsheet_id: str, row: int,
                               values: list[Any]) -> None:
        rng = quote(f"{SHEET_TAB}!A{row}:I{row}", safe="")
        await self._request(
            "PUT",
            f"{SHEETS_API}/{spreadsheet_id}/values/{rng}"
            "?valueInputOption=RAW",
            access_token=access_token,
            json_body={"values": [values]})

    async def format_spreadsheet(self, access_token: str,
                                 spreadsheet_id: str) -> None:
        """Professional Sheet design (style inspiration, apne
        columns ke hisaab se): dark green header, white bold,
        freeze row, sahi column width, Status dropdown + rang,
        banded rows. Data nahi chhuta, sirf formatting."""
        if spreadsheet_id in _FORMATTED_SHEETS:
            return
        _status, meta = await self._request(
            "GET",
            f"{SHEETS_API}/{spreadsheet_id}"
            "?fields=sheets(properties,bandedRanges,"
            "conditionalFormats)",
            access_token=access_token)
        sheets = meta.get("sheets") or []
        target = None
        for sh in sheets:
            if (sh.get("properties") or {}).get("title") == SHEET_TAB:
                target = sh
                break
        if target is None and sheets:
            target = sheets[0]
        if target is None:
            return
        gid = int((target.get("properties") or {}).get("sheetId", 0))
        dark = {"red": 0.12, "green": 0.30, "blue": 0.20}
        white = {"red": 1, "green": 1, "blue": 1}

        def rng(r1, r2, c1, c2):
            return {"sheetId": gid, "startRowIndex": r1,
                    "endRowIndex": r2, "startColumnIndex": c1,
                    "endColumnIndex": c2}

        requests: list[dict[str, Any]] = [
            {"updateSheetProperties": {
                "properties": {"sheetId": gid, "tabColor": dark,
                               "gridProperties": {"frozenRowCount": 1}},
                "fields": "tabColor,gridProperties.frozenRowCount"}},
            {"repeatCell": {
                "range": rng(0, 1, 0, len(SHEET_COLUMNS)),
                "cell": {"userEnteredFormat": {
                    "backgroundColor": dark,
                    "textFormat": {"foregroundColor": white,
                                   "bold": True, "fontSize": 11},
                    "verticalAlignment": "MIDDLE"}},
                "fields": "userEnteredFormat(backgroundColor,"
                          "textFormat,verticalAlignment)"}},
            {"updateDimensionProperties": {
                "range": {"sheetId": gid, "dimension": "ROWS",
                          "startIndex": 0, "endIndex": 1},
                "properties": {"pixelSize": 32},
                "fields": "pixelSize"}},
            # Status (H) dropdown — owner galti se kuch aur na likhe
            {"setDataValidation": {
                "range": rng(1, 1000, 7, 8),
                "rule": {"condition": {
                    "type": "ONE_OF_LIST",
                    "values": [{"userEnteredValue": v} for v in (
                        "confirmed", "completed", "cancelled",
                        "no_show")]},
                    "showCustomUi": True, "strict": False}}},
            # Phone (C) hamesha TEXT — lambe ank number bankar
            # scientific notation me na katein, +91 bhi bacha rahe.
            {"repeatCell": {
                "range": rng(1, 1000, 2, 3),
                "cell": {"userEnteredFormat": {"numberFormat": {
                    "type": "TEXT", "pattern": "@"}}},
                "fields": "userEnteredFormat.numberFormat"}},
            # Price (I) number format
            {"repeatCell": {
                "range": rng(1, 1000, 8, 9),
                "cell": {"userEnteredFormat": {"numberFormat": {
                    "type": "NUMBER", "pattern": "#,##0"}}},
                "fields": "userEnteredFormat.numberFormat"}},
        ]
        widths = [95, 170, 160, 155, 125, 110, 80, 135, 90]
        for i, w in enumerate(widths):
            requests.append({"updateDimensionProperties": {
                "range": {"sheetId": gid, "dimension": "COLUMNS",
                          "startIndex": i, "endIndex": i + 1},
                "properties": {"pixelSize": w},
                "fields": "pixelSize"}})
        # Status rang: Confirmed blue, Completed green,
        # Cancelled red (app ke rang hi)
        if not target.get("conditionalFormats"):
            for value, bg, fg in (
                ("confirmed", {"red": .85, "green": .91, "blue": 1},
                 {"red": .05, "green": .25, "blue": .65}),
                ("completed", {"red": .85, "green": .96, "blue": .87},
                 {"red": .05, "green": .45, "blue": .15}),
                ("cancelled", {"red": 1, "green": .87, "blue": .87},
                 {"red": .65, "green": .08, "blue": .08}),
                ("no_show", {"red": .93, "green": .93, "blue": .93},
                 {"red": .35, "green": .35, "blue": .35}),
            ):
                requests.append({"addConditionalFormatRule": {
                    "rule": {"ranges": [rng(1, 1000, 7, 8)],
                             "booleanRule": {
                                 "condition": {"type": "TEXT_EQ",
                                               "values": [{
                                                   "userEnteredValue":
                                                   value}]},
                                 "format": {
                                     "backgroundColor": bg,
                                     "textFormat": {
                                         "foregroundColor": fg,
                                         "bold": True}}}},
                    "index": 0}})
        if not target.get("bandedRanges"):
            requests.append({"addBanding": {"bandedRange": {
                "range": rng(0, 1000, 0, len(SHEET_COLUMNS)),
                "rowProperties": {
                    "headerColor": dark,
                    "firstBandColor": white,
                    "secondBandColor": {"red": .95, "green": .97,
                                        "blue": .96}}}}})
        await self._request(
            "POST", f"{SHEETS_API}/{spreadsheet_id}:batchUpdate",
            access_token=access_token,
            json_body={"requests": requests})
        # Purani rows ke chipke hue ank bhi ek baar sudhar jayein
        # (format process me ek hi baar chalta hai, deploy ke baad
        # pehle sync par). Fail ho to formatted mat maano — agle
        # sync par dobara koshish hogi, booking sync nahi rukegi
        # kyunki bulane wala is galti ko pakadta hai.
        await self.sheet_fix_phone_column(access_token, spreadsheet_id)
        _FORMATTED_SHEETS.add(spreadsheet_id)

    async def sheet_fix_phone_column(self, access_token: str,
                                     spreadsheet_id: str) -> int:
        """Phone column (C) ki purani values +91 roop me likho.

        Sirf tab likhta hai jab kuch badle; khaali cell khaali
        rehte hain. Kitni rows sudhri, wo ginti wapas.
        """
        rng = quote(f"{SHEET_TAB}!C2:C1000", safe="")
        _status, body = await self._request(
            "GET", f"{SHEETS_API}/{spreadsheet_id}/values/{rng}",
            access_token=access_token)
        rows = body.get("values") or []
        if not rows:
            return 0
        old = [str(row[0]).strip() if row else "" for row in rows]
        new = [_format_phone(value) for value in old]
        if new == old:
            return 0
        rng = quote(f"{SHEET_TAB}!C2:C{1 + len(rows)}", safe="")
        await self._request(
            "PUT",
            f"{SHEETS_API}/{spreadsheet_id}/values/{rng}"
            "?valueInputOption=RAW",
            access_token=access_token,
            json_body={"values": [[value] for value in new]})
        return sum(1 for a, b in zip(old, new) if a != b)


    async def calendar_upsert_event(self, access_token: str,
                                    calendar_id: str, event_id: str,
                                    body: dict[str, Any]) -> str:
        cal = quote(calendar_id or "primary", safe="")
        status, resp = await self._request(
            "POST", f"{CALENDAR_API}/{cal}/events",
            access_token=access_token,
            json_body={**body, "id": event_id},
            ok_statuses=(200, 201, 409))
        if status == 409:
            # Event pehle se hai (retry) — wahi update karo, duplicate nahi.
            _s, resp = await self._request(
                "PATCH", f"{CALENDAR_API}/{cal}/events/{event_id}",
                access_token=access_token, json_body=body)
        return str(resp.get("id") or event_id)

    async def calendar_delete_event(self, access_token: str,
                                    calendar_id: str,
                                    event_id: str) -> None:
        cal = quote(calendar_id or "primary", safe="")
        await self._request(
            "DELETE", f"{CALENDAR_API}/{cal}/events/{event_id}",
            access_token=access_token,
            ok_statuses=(200, 204, 404, 410))


# ------------------------------------------------------------- connection

async def get_connection(db: AsyncSession,
                         business_id: int) -> GoogleConnection | None:
    return (
        await db.execute(
            select(GoogleConnection).where(
                GoogleConnection.business_id == int(business_id))
        )
    ).scalar_one_or_none()


def _reauth_services(conn: GoogleConnection | None) -> set[str]:
    """Disconnect ke baad Allow lazmi wale service (marker).

    Alag column nahi hai, isliye last_error me
    "reauth_required:sheet" jaisa marker rehta hai; payload me
    ye kabhi nahi dikhta.
    """
    raw = str(getattr(conn, "last_error", "") or "")
    services: set[str] = set()
    for part in raw.split(";"):
        part = part.strip()
        if part.startswith("reauth_required:"):
            for name in part.split(":", 1)[1].split(","):
                if name.strip() in SERVICES:
                    services.add(name.strip())
    return services


def _set_last_error(conn: GoogleConnection,
                    code: str | None) -> None:
    marker_services = _reauth_services(conn)
    parts: list[str] = []
    if code:
        parts.append(str(code))
    if marker_services:
        parts.append("reauth_required:"
                     + ",".join(sorted(marker_services)))
    conn.last_error = ";".join(parts) or None


def _visible_last_error(conn: GoogleConnection | None) -> str:
    raw = str(getattr(conn, "last_error", "") or "")
    visible = [part.strip() for part in raw.split(";")
               if part.strip()
               and not part.strip().startswith("reauth_required:")]
    return visible[0] if visible else ""


def connection_payload(conn: GoogleConnection | None, *,
                       configured: bool,
                       failed_syncs: int = 0,
                       pending_syncs: int = 0,
                       encryption_key_set: bool = True,
                       ) -> dict[str, Any]:
    """Settings ko jane wala sach — token kabhi isme nahi hota."""
    if conn is None:
        return {
            "configured": configured,
            "connected": False,
            "email": "",
            "sheet_enabled": False,
            "calendar_enabled": False,
            "status": "not_connected",
            "needs_reconnect": False,
            "failed_syncs": 0,
            "pending_syncs": 0,
            "backfill_incomplete": False,
            "encryption_key_configured": encryption_key_set,
            "last_error": "",
        }
    last_error = _visible_last_error(conn)
    return {
        "configured": configured,
        "connected": bool(conn.sheet_enabled or conn.calendar_enabled),
        "email": conn.google_email or "",
        "sheet_enabled": bool(conn.sheet_enabled),
        "calendar_enabled": bool(conn.calendar_enabled),
        "status": conn.status or "connected",
        "needs_reconnect": conn.status == "needs_reconnect",
        "failed_syncs": int(failed_syncs or 0),
        "pending_syncs": int(pending_syncs or 0),
        "backfill_incomplete": last_error == "backfill_incomplete",
        "encryption_key_configured": encryption_key_set,
        "last_error": last_error,
    }


async def google_settings_payload(db: AsyncSession, business_id: int,
                                  settings: Any = None) -> dict[str, Any]:
    """Settings ka Google hissa — kabhi poori Settings na giraye.

    Migration abhi live DB par na lagi ho (google_connections table
    na ho) ya DB ki koi aur gadbad ho, to bhi baaki Settings khulni
    chahiye; Google section honest not-connected/unavailable dikhaye.
    """
    cfg = settings or get_settings()
    try:
        conn = await get_connection(db, business_id)
        failed = pending = 0
        if conn is not None:
            rows = (await db.execute(
                select(GoogleBookingSync.status).where(
                    GoogleBookingSync.business_id == int(business_id),
                    GoogleBookingSync.status.in_(
                        ("failed", "pending", "processing")),
                ).limit(500))).scalars().all()
            failed = sum(1 for r in rows if r == "failed")
            pending = sum(1 for r in rows if r != "failed")
    except Exception as exc:  # noqa: BLE001 — Settings resilient rahe
        await db.rollback()
        log.warning("google settings payload fail biz=%s: %s: %s",
                    business_id, type(exc).__name__, exc)
        payload = connection_payload(
            None, configured=google_configured(cfg),
            encryption_key_set=encryption_key_configured(cfg))
        # Jhootha "Not connected" nahi — unavailable alag sach hai.
        payload["status"] = "unavailable"
        payload["unavailable"] = True
        return payload
    payload = connection_payload(
        conn, configured=google_configured(cfg),
        failed_syncs=failed, pending_syncs=pending,
        encryption_key_set=encryption_key_configured(cfg))
    payload["unavailable"] = False
    return payload


async def _ensure_spreadsheet(db: AsyncSession, conn: GoogleConnection,
                              biz: Business, access_token: str,
                              client: GoogleClient) -> None:
    if conn.spreadsheet_id:
        # Existing Sheet par bhi naya design lage (process me
        # ek baar). Formatting fail ho to sync na ruke.
        fmt = getattr(client, "format_spreadsheet", None)
        if fmt is not None:
            try:
                await fmt(access_token, conn.spreadsheet_id)
            except Exception:
                log.warning("sheet format fail")
        return
    lock = _SHEET_LOCKS.setdefault(int(biz.id), asyncio.Lock())
    async with lock:
        # Lock ke andar DB se dobara dekho — doosri request ne
        # Sheet bana di ho to doosri Sheet nahi banegi.
        fresh = await get_connection(db, biz.id)
        if fresh is not None and fresh.spreadsheet_id:
            conn.spreadsheet_id = fresh.spreadsheet_id
            return
        title = f"{biz.name} Bookings"[:100]
        sheet_id = await client.create_spreadsheet(
            access_token, title)
        result = await db.execute(
            update(GoogleConnection)
            .where(GoogleConnection.business_id == int(biz.id),
                   (GoogleConnection.spreadsheet_id.is_(None))
                   | (GoogleConnection.spreadsheet_id == ""))
            .values(spreadsheet_id=sheet_id, updated_at=_now()))
        await db.commit()
        if result.rowcount:
            conn.spreadsheet_id = sheet_id
        else:
            fresh = await get_connection(db, biz.id)
            conn.spreadsheet_id = (
                fresh.spreadsheet_id if fresh else sheet_id)


BACKFILL_MAX = 5000


async def _backfill_upcoming(db: AsyncSession, business_id: int,
                             *, force: bool = False) -> int:
    """Connect hote hi bookings Sheet/Calendar me jayein.

    force=True (band service dobara chalu / doosra account):
    pichhle 30 din + aane wali saari bookings (cancelled bhi)
    dobara queue hoti hain — band rehne ke dauran ke change
    dobara chalu par sync ho jayenge. Bina force sirf aane
    wali confirmed. 200 par chup-chaap rukna band: batch me
    poora, hadd paar ho to last_error=backfill_incomplete
    Settings payload me saaf dikhega.
    """
    if force:
        conditions = [
            Appointment.business_id == int(business_id),
            Appointment.starts_at >= _now() - timedelta(days=30),
        ]
    else:
        conditions = [
            Appointment.business_id == int(business_id),
            Appointment.status == "confirmed",
            Appointment.starts_at >= _now() - timedelta(days=1),
        ]
    made = 0
    offset = 0
    incomplete = False
    while True:
        ids = (
            await db.execute(
                select(Appointment.id).where(*conditions)
                .order_by(Appointment.starts_at.asc(),
                          Appointment.id.asc())
                .limit(200).offset(offset)
            )
        ).scalars().all()
        if not ids:
            break
        for appt_id in ids:
            if force:
                if await _force_queue_sync(db, int(appt_id)):
                    made += 1
            elif await queue_google_sync(
                    db, int(appt_id), event="booking_created",
                    commit=False, force=False):
                made += 1
        offset += len(ids)
        if offset >= BACKFILL_MAX:
            incomplete = len(ids) == 200
            break
        if len(ids) < 200:
            break
    conn = await get_connection(db, business_id)
    if conn is not None:
        if incomplete:
            _set_last_error(conn, "backfill_incomplete")
            conn.updated_at = _now()
        elif _visible_last_error(conn) == "backfill_incomplete":
            _set_last_error(conn, None)
            conn.updated_at = _now()
    await db.commit()
    return made


async def _force_queue_sync(db: AsyncSession,
                            appointment_id: int) -> bool:
    """Dedupe bypass karke mapping pending karo (flush-only)."""
    appt = await db.get(Appointment, int(appointment_id))
    if appt is None:
        return False
    conn = await get_connection(db, appt.business_id)
    if conn is None or not (conn.sheet_enabled
                            or conn.calendar_enabled):
        return False
    mapping = (
        await db.execute(
            select(GoogleBookingSync).where(
                GoogleBookingSync.appointment_id == int(appt.id))
        )
    ).scalar_one_or_none()
    now = _now()
    if mapping is None:
        mapping = GoogleBookingSync(
            business_id=int(appt.business_id),
            appointment_id=int(appt.id))
        db.add(mapping)
    mapping.status = "pending"
    mapping.attempts = 0
    mapping.next_retry_at = now
    mapping.last_error = None
    mapping.updated_at = now
    await db.flush()
    return True


async def complete_google_connect(db: AsyncSession, *, code: str,
                                  state_payload: dict[str, Any],
                                  settings: Any = None,
                                  client: GoogleClient | None = None,
                                  ) -> dict[str, Any]:
    """Callback ka asal kaam: code -> token (encrypted) -> Sheet taiyaar."""
    cfg = settings or get_settings()
    google = client or GoogleClient(cfg)
    business_id = int(state_payload["business_id"])
    service = str(state_payload["service"])
    biz = await db.get(Business, business_id)
    if biz is None:
        raise GoogleError("no_business", "Business nahi mila.")
    tokens = await google.exchange_code(code)
    access_token = str(tokens.get("access_token") or "")
    refresh_token = str(tokens.get("refresh_token") or "")
    if not access_token:
        raise GoogleError("no_access", "Google se permission nahi mili.")
    info = await google.userinfo(access_token)
    email = str(info.get("email") or "")

    conn = await get_connection(db, business_id)
    existed_before = conn is not None
    if conn is None:
        if not refresh_token:
            raise GoogleError(
                "no_refresh",
                "Google ne dobara connect ki permission nahi di. "
                "Settings se phir Allow karo.")
        conn = GoogleConnection(business_id=business_id)
        db.add(conn)
    if refresh_token:
        conn.refresh_token_encrypted = encrypt_refresh_token(
            refresh_token, settings=cfg)
    elif not conn.refresh_token_encrypted:
        raise GoogleError(
            "no_refresh",
            "Google ne dobara connect ki permission nahi di. "
            "Settings se phir Allow karo.")
    old_email = (conn.google_email or "").strip().lower()
    new_email = email.strip().lower()
    account_changed = bool(
        old_email and new_email and old_email != new_email)
    was_disabled = not (
        conn.sheet_enabled if service == "sheet"
        else conn.calendar_enabled)
    if account_changed:
        # Doosra Google account: purani Sheet ID is account me
        # hai hi nahi — atki ID par sync hamesha 403 marega.
        # Nayi Sheet banegi, mapping ke purane row/event saaf.
        conn.spreadsheet_id = None
        conn.calendar_id = "primary"
        await db.execute(
            update(GoogleBookingSync)
            .where(GoogleBookingSync.business_id == business_id)
            .values(sheet_row=None, sheet_status=None,
                    calendar_event_id=None,
                    last_synced_status=None,
                    last_synced_starts_at=None,
                    updated_at=_now()))
    conn.google_email = email or conn.google_email
    conn.calendar_id = conn.calendar_id or "primary"
    if service == "sheet":
        conn.sheet_enabled = True
    else:
        conn.calendar_enabled = True
    conn.status = "connected"
    # Allow ho gaya — is service ka reauth marker hatao.
    remaining = _reauth_services(conn) - {service}
    conn.last_error = (
        "reauth_required:" + ",".join(sorted(remaining))
        if remaining else None)
    conn.connected_at = _now()
    conn.updated_at = _now()
    await db.commit()
    await db.refresh(conn)

    if conn.sheet_enabled:
        try:
            await _ensure_spreadsheet(db, conn, biz, access_token, google)
        except GoogleError as exc:
            # Token save ho chuka hai; Sheet agli sync par ban
            # jayegi. 403 par needs_reconnect saaf dikhega.
            if exc.needs_reconnect:
                conn.status = "needs_reconnect"
            _set_last_error(conn, exc.code)
            conn.updated_at = _now()
            await db.commit()
    await _backfill_upcoming(
        db, business_id,
        force=account_changed
        or (existed_before and was_disabled))
    return await google_settings_payload(db, business_id, cfg)


async def enable_existing_service(db: AsyncSession, *, biz: Business,
                                  service: str, settings: Any = None,
                                  client: GoogleClient | None = None,
                                  ) -> dict[str, Any] | None:
    """Pehle se connected hai to doosri service bina OAuth chalu karo.

    None matlab OAuth lagega (connection nahi hai ya dobara
    connect chahiye)."""
    cfg = settings or get_settings()
    google = client or GoogleClient(cfg)
    conn = await get_connection(db, biz.id)
    if conn is None or not conn.refresh_token_encrypted:
        return None
    if conn.status == "needs_reconnect":
        return None
    if service in _reauth_services(conn):
        # Owner ne ye service disconnect ki thi — bina Allow
        # (OAuth) sync phir chalu nahi hoga.
        return None
    was_disabled = not (
        conn.sheet_enabled if service == "sheet"
        else conn.calendar_enabled)
    if service == "sheet":
        conn.sheet_enabled = True
    else:
        conn.calendar_enabled = True
    conn.status = "connected"
    conn.updated_at = _now()
    await db.commit()
    await db.refresh(conn)
    if conn.sheet_enabled and not conn.spreadsheet_id:
        try:
            access = await google.refresh_access_token(
                decrypt_refresh_token(conn.refresh_token_encrypted,
                                      settings=cfg))
            await _ensure_spreadsheet(db, conn, biz, access, google)
        except GoogleError as exc:
            if exc.needs_reconnect:
                conn.status = "needs_reconnect"
            _set_last_error(conn, exc.code)
            conn.updated_at = _now()
            await db.commit()
            if exc.needs_reconnect:
                return None
    # Band rehne ke dauran ke change bhi jayein.
    await _backfill_upcoming(db, biz.id, force=was_disabled)
    return await google_settings_payload(db, biz.id, cfg)


async def disconnect_service(db: AsyncSession, *, business_id: int,
                             service: str,
                             settings: Any = None,
                             client: GoogleClient | None = None,
                             ) -> dict[str, Any]:
    cfg = settings or get_settings()
    google = client or GoogleClient(cfg)
    conn = await get_connection(db, business_id)
    if conn is not None:
        if service == "sheet":
            conn.sheet_enabled = False
        elif service == "calendar":
            conn.calendar_enabled = False
        # Dobara chalu karne par Allow lazmi (ek tap par bina
        # Allow sync phir chalu nahi hoga).
        marker = _reauth_services(conn) | (
            {service} if service in SERVICES else set())
        visible = _visible_last_error(conn)
        conn.last_error = ";".join(
            part for part in (
                visible,
                "reauth_required:" + ",".join(sorted(marker))
                if marker else "") if part) or None
        if not conn.sheet_enabled and not conn.calendar_enabled:
            conn.status = "disconnected"
            # Pending sync ab nahi jayegi — saaf skipped.
            await db.execute(
                update(GoogleBookingSync)
                .where(
                    GoogleBookingSync.business_id == int(business_id),
                    GoogleBookingSync.status.in_(["pending", "failed"]),
                )
                .values(status="skipped", updated_at=_now())
            )
            # Token Google taraf revoke + DB se delete — purana
            # token kahin pada nahi rahega, dobara connect par
            # Allow lazmi hai. Revoke fail ho to bhi local
            # delete pakka hai.
            encrypted = conn.refresh_token_encrypted
            conn.refresh_token_encrypted = None
            conn.spreadsheet_id = None
            conn.calendar_id = None
            if encrypted:
                try:
                    revoke = getattr(google, "revoke_token", None)
                    if revoke is not None:
                        await revoke(decrypt_refresh_token(
                            encrypted, settings=cfg))
                except Exception:
                    log.warning(
                        "google token revoke fail biz=%s "
                        "(local delete ho gaya)", business_id)
        conn.updated_at = _now()
        await db.commit()
    return await google_settings_payload(db, business_id, cfg)


# ------------------------------------------------------------------ sync

def _sync_dedupe_key(status: str | None, staff_id: Any,
                     staff_name: str | None) -> str:
    """Dedupe key = status + staff id + staff naam.

    Sirf status+samay par dedupe karne se staff-only change
    (booking doosre staff ko di / staff ka naam badla)
    Sheet/Calendar tak kabhi nahi pahunchta tha — purana staff
    hi dikhta rehta tha. Key last_synced_status me rehti hai
    (alag column nahi hai); purani plain-status value nayi key
    se match nahi karegi, isliye deploy ke baad ek baar wahi
    row/event update hoga — duplicate row/event nahi banega
    (sheet_row + deterministic event id wahi rehte hain).
    """
    return f"{status or ''}|staff:{staff_id or ''}:{staff_name or ''}"


async def queue_google_sync(db: AsyncSession, appointment_id: int, *,
                            event: str = "booking_created",
                            commit: bool = True,
                            force: bool = True) -> bool:
    """Booking event ko Google sync queue me dalo. Kabhi raise nahi
    karta — booking ispar nahi rukegi. True matlab row pending hai.

    force=True sirf asal nayi booking/status/staff change wale
    raaston ke liye hai: pending/failed mapping turant dobara
    due ho jati hai. Backstop/backfill force=False bulata hai,
    taaki har minute ki jaanch attempts aur next_retry_at reset
    karke asal error aur failed haalat chhupa na de."""
    try:
        appt = await db.get(Appointment, int(appointment_id))
        if appt is None:
            return False
        conn = await get_connection(db, appt.business_id)
        if conn is None or not (conn.sheet_enabled
                                or conn.calendar_enabled):
            return False
        mapping = (
            await db.execute(
                select(GoogleBookingSync).where(
                    GoogleBookingSync.appointment_id == int(appt.id))
            )
        ).scalar_one_or_none()
        if (mapping is not None and not force
                and mapping.status in ("pending", "failed",
                                       "processing")):
            # Pehle se queue me hai: attempts, next_retry_at aur
            # last_error bilkul mat chhuo. Retry apne samay par
            # chalega aur hadd paar hone par failed saaf dikhega.
            return True
        if mapping is not None and mapping.status == "synced":
            # Backstop sweep dobara bulaye to duplicate kaam nahi:
            # wahi status + wahi staff (id+naam) + wahi samay
            # pehle sync ho chuka hai. Staff-only change par key
            # badlegi, isliye Sheet/Calendar dobara sync hoga —
            # wahi row/event update, duplicate nahi. Lekin Sheet
            # band thi aur ab chalu hai (sheet_status purana) to
            # queue lazmi hai.
            sheet_done = (
                not conn.sheet_enabled
                or mapping.sheet_status == appt.status)
            staff = (
                await db.get(Staff, int(appt.staff_id))
                if appt.staff_id else None)
            if (sheet_done
                    and mapping.last_synced_status
                    == _sync_dedupe_key(
                        appt.status, appt.staff_id,
                        staff.name if staff is not None else None)
                    and mapping.last_synced_starts_at == appt.starts_at):
                return False
        now = _now()
        if mapping is None:
            mapping = GoogleBookingSync(
                business_id=int(appt.business_id),
                appointment_id=int(appt.id),
            )
            db.add(mapping)
        mapping.status = "pending"
        mapping.attempts = 0
        mapping.next_retry_at = now
        mapping.last_error = None
        mapping.updated_at = now
        if commit:
            await db.commit()
        else:
            await db.flush()
        return True
    except Exception as exc:
        try:
            await db.rollback()
        except Exception:
            pass
        log.warning("google sync queue fail appt=%s %s",
                    appointment_id, type(exc).__name__)
        return False


def _sheet_values(appt: Appointment, cust: Customer, svc: Service,
                  staff: Staff, biz: Business) -> list[Any]:
    tz = ZoneInfo(biz.timezone or "Asia/Kolkata")
    local = appt.starts_at.astimezone(tz)
    price = appt.price_inr
    if price is None:
        price = int(svc.offer_price_inr or svc.price_inr or 0)
    return [
        int(appt.id),
        cust.name or "",
        _format_phone(cust.wa_id),
        svc.name or "",
        staff.name or "",
        local.strftime("%Y-%m-%d"),
        local.strftime("%H:%M"),
        appt.status or "",
        int(price),
    ]


def _calendar_body(appt: Appointment, cust: Customer, svc: Service,
                   staff: Staff, biz: Business) -> dict[str, Any]:
    tz_name = biz.timezone or "Asia/Kolkata"
    return {
        "summary": f"{svc.name} — {cust.name or 'Customer'}",
        "description": (
            f"Booking ID: {appt.id}\n"
            f"Customer: {cust.name or ''}\n"
            f"Phone: {_format_phone(cust.wa_id)}\n"
            f"Staff: {staff.name or ''}\n"
            f"Status: {appt.status}"
        ),
        "start": {"dateTime": appt.starts_at.isoformat(),
                  "timeZone": tz_name},
        "end": {"dateTime": appt.ends_at.isoformat(),
                "timeZone": tz_name},
    }


def _event_id(appointment_id: int) -> str:
    # Google event id: chhote akshar + ank; deterministic = retry par
    # duplicate event kabhi nahi.
    return f"waai{int(appointment_id)}"


async def _sync_one(db: AsyncSession, mapping: GoogleBookingSync, *,
                    settings: Any, client: GoogleClient,
                    now: datetime) -> str:
    # Plain IDs pehle pakad lo — rollback ke baad ORM object expire
    # ho jata hai aur mapping.id jaisi sync read MissingGreenlet
    # deti hai (28 Dec test fail ki jad yahi thi).
    mapping_id = int(mapping.id)
    appointment_id = int(mapping.appointment_id)
    row = (
        await db.execute(
            select(Appointment, Customer, Service, Staff, Business)
            .join(Customer, Customer.id == Appointment.customer_id)
            .join(Service, Service.id == Appointment.service_id)
            .join(Staff, Staff.id == Appointment.staff_id)
            .join(Business, Business.id == Appointment.business_id)
            .where(Appointment.id == appointment_id)
        )
    ).first()
    if row is None:
        mapping.status = "skipped"
        mapping.updated_at = now
        await db.commit()
        return "skipped"
    appt, cust, svc, staff, biz = row
    business_id = int(appt.business_id)
    if str(cust.wa_id or "").startswith("test_admin_"):
        mapping.status = "skipped"
        mapping.updated_at = now
        await db.commit()
        return "skipped"
    conn = await get_connection(db, appt.business_id)
    if conn is None or not (conn.sheet_enabled or conn.calendar_enabled):
        mapping.status = "skipped"
        mapping.updated_at = now
        await db.commit()
        return "skipped"
    # Sheet ke baad commit hoga; uske baad ORM object expire ho
    # sakte hain, isliye Calendar/final hisse ke plain value
    # pehle pakad lo (MissingGreenlet wala purana jaal).
    appt_status = appt.status
    appt_starts_at = appt.starts_at
    appt_staff_id = appt.staff_id
    staff_name = staff.name
    sheet_enabled = bool(conn.sheet_enabled)
    calendar_enabled = bool(conn.calendar_enabled)
    calendar_id = conn.calendar_id or "primary"
    calendar_body = (
        _calendar_body(appt, cust, svc, staff, biz)
        if calendar_enabled else None)
    try:
        if conn.status == "needs_reconnect":
            raise GoogleError(
                "invalid_grant", "Google connection dobara karna hoga.",
                needs_reconnect=True)
        refresh = decrypt_refresh_token(
            conn.refresh_token_encrypted or "", settings=settings)
        access = await client.refresh_access_token(refresh)

        if sheet_enabled:
            await _ensure_spreadsheet(db, conn, biz, access, client)
            values = _sheet_values(appt, cust, svc, staff, biz)
            # Row number par andha bharosa nahi: owner ne row
            # delete/insert ki ho to galat booking overwrite ho
            # jati. Pehle cell me Booking ID verify karo, na
            # mile to poori column me dhoondho, phir bhi na mile
            # to nayi row append.
            row_no = mapping.sheet_row
            verify_row = getattr(
                client, "sheet_row_booking_id", None)
            if row_no and verify_row is not None:
                found_id = await verify_row(
                    access, conn.spreadsheet_id, int(row_no))
                if found_id != str(int(appt.id)):
                    row_no = None
            elif row_no:
                # Verify raasta na ho to find se pakka karo.
                row_no = await client.sheet_find_row(
                    access, conn.spreadsheet_id, int(appt.id))
            if not row_no:
                row_no = await client.sheet_find_row(
                    access, conn.spreadsheet_id, int(appt.id))
            if row_no:
                await client.sheet_update_row(
                    access, conn.spreadsheet_id, int(row_no), values)
                mapping.sheet_row = int(row_no)
            else:
                appended = await client.sheet_append_row(
                    access, conn.spreadsheet_id, values)
                mapping.sheet_row = appended
            mapping.sheet_status = appt_status
            mapping.updated_at = now
            if calendar_enabled:
                # Sheet progress pehle pakka karo. Calendar fail
                # ho jaye to rollback sheet_row/sheet_status na
                # mitaye; retry wahi row dhoondhkar update karegi,
                # duplicate row nahi banegi.
                await db.commit()
                await db.refresh(mapping)
                await db.refresh(conn)

        if calendar_enabled:
            event_id = mapping.calendar_event_id or _event_id(
                appointment_id)
            if appt_status == "cancelled":
                await client.calendar_delete_event(
                    access, calendar_id, event_id)
                mapping.calendar_event_id = event_id
            else:
                mapping.calendar_event_id = (
                    await client.calendar_upsert_event(
                        access, calendar_id, event_id,
                        calendar_body))

        mapping.status = "synced"
        mapping.attempts = int(mapping.attempts or 0) + 1
        mapping.last_error = None
        mapping.next_retry_at = None
        mapping.synced_at = now
        # Dedupe key status+staff ke saath — staff-only change
        # par queue_google_sync dobara sync karega (upar dekho).
        mapping.last_synced_status = _sync_dedupe_key(
            appt_status, appt_staff_id, staff_name)
        mapping.last_synced_starts_at = appt_starts_at
        mapping.updated_at = now
        _set_last_error(conn, None)
        conn.updated_at = now
        await db.commit()
        return "synced"
    except GoogleError as exc:
        await db.rollback()
        fresh = await db.get(GoogleBookingSync, mapping_id)
        fresh_conn = await get_connection(db, business_id)
        if fresh is None:
            return "failed"
        fresh.attempts = int(fresh.attempts or 0) + 1
        fresh.last_error = exc.code
        fresh.updated_at = now
        if exc.needs_reconnect:
            fresh.status = "failed"
            fresh.next_retry_at = now + timedelta(hours=6)
            if fresh_conn is not None:
                fresh_conn.status = "needs_reconnect"
                _set_last_error(fresh_conn, exc.code)
                fresh_conn.updated_at = now
        elif fresh.attempts >= MAX_SYNC_ATTEMPTS:
            fresh.status = "failed"
            fresh.next_retry_at = now + timedelta(hours=6)
            if fresh_conn is not None:
                _set_last_error(fresh_conn, exc.code)
                fresh_conn.updated_at = now
        else:
            fresh.status = "pending"
            backoff = min(3600, 60 * (2 ** fresh.attempts))
            fresh.next_retry_at = now + timedelta(seconds=backoff)
            if fresh_conn is not None:
                # Sync chup-chaap na mare: retry ke dauran bhi
                # Settings me last_error dikhe.
                _set_last_error(fresh_conn, exc.code)
                fresh_conn.updated_at = now
        await db.commit()
        return "failed"
    except Exception as exc:
        await db.rollback()
        fresh = await db.get(GoogleBookingSync, mapping_id)
        if fresh is not None:
            fresh.attempts = int(fresh.attempts or 0) + 1
            fresh.last_error = f"crash:{type(exc).__name__}"
            fresh.status = (
                "failed" if fresh.attempts >= MAX_SYNC_ATTEMPTS
                else "pending")
            fresh.next_retry_at = now + timedelta(
                seconds=min(3600, 60 * (2 ** fresh.attempts)))
            fresh.updated_at = now
            await db.commit()
        log.warning("google sync fail appt=%s %s",
                    appointment_id, type(exc).__name__)
        return "failed"


async def process_google_syncs(db: AsyncSession, *,
                               now: datetime | None = None,
                               settings: Any = None,
                               client: GoogleClient | None = None,
                               limit: int = 20) -> dict[str, int]:
    """Due sync rows chalao — delivery sweep ke saath har minute.
    Ek row gire to baaki nahi rukti, booking to bilkul nahi."""
    cfg = settings or get_settings()
    google = client or GoogleClient(cfg)
    moment = _now(now)
    # Crash me atki processing rows wapas pending.
    await db.execute(
        update(GoogleBookingSync)
        .where(
            GoogleBookingSync.status == "processing",
            GoogleBookingSync.updated_at < moment - timedelta(minutes=10),
        )
        .values(status="pending", next_retry_at=moment)
    )
    await db.commit()
    claimed = (
        await db.execute(
            select(GoogleBookingSync)
            .where(
                GoogleBookingSync.status.in_(["pending", "failed"]),
                GoogleBookingSync.next_retry_at.is_not(None),
                GoogleBookingSync.next_retry_at <= moment,
            )
            .order_by(GoogleBookingSync.next_retry_at.asc(),
                      GoogleBookingSync.id.asc())
            .limit(int(limit))
            .with_for_update(skip_locked=True)
        )
    ).scalars().all()
    ids = [int(r.id) for r in claimed]
    for r in claimed:
        r.status = "processing"
        r.updated_at = moment
    await db.commit()
    counts: dict[str, int] = {}
    for row_id in ids:
        mapping = await db.get(GoogleBookingSync, row_id)
        if mapping is None:
            continue
        outcome = await _sync_one(
            db, mapping, settings=cfg, client=google, now=moment)
        counts[outcome] = counts.get(outcome, 0) + 1
    return counts
