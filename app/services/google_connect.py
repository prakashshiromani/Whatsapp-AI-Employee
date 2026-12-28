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

import base64
import hashlib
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

GOOGLE_SCOPES = (
    "openid email profile "
    "https://www.googleapis.com/auth/spreadsheets "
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


def google_configured(settings: Any = None) -> bool:
    cfg = settings or get_settings()
    return bool(
        (getattr(cfg, "google_client_id", "") or "").strip()
        and (getattr(cfg, "google_client_secret", "") or "").strip()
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


def make_oauth_state(*, business_id: int, admin_id: int,
                     return_to: str, service: str,
                     settings: Any = None,
                     now: datetime | None = None) -> str:
    """Signed state: business/admin/return/service bandhe, expiry ke saath."""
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
    body = _b64url(json.dumps(payload, separators=(",", ":")).encode())
    sig = _b64url(
        hmac.new(_state_key(cfg), body.encode(), hashlib.sha256).digest()
    )
    return f"{body}.{sig}"


def verify_oauth_state(state: str, *, settings: Any = None,
                       now: datetime | None = None) -> dict[str, Any]:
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
    return payload


# ------------------------------------------------------------- encryption

def _fernet(settings: Any):
    from cryptography.fernet import Fernet

    raw_key = (getattr(settings, "google_token_encryption_key", "")
               or "").strip()
    if raw_key:
        try:
            return Fernet(raw_key.encode("utf-8"))
        except Exception:
            raise GoogleError(
                "bad_encryption_key",
                "Google setup me dikkat hai. Dobara try karo.") from None
    secret = (getattr(settings, "jwt_secret", "") or "").encode("utf-8")
    derived = base64.urlsafe_b64encode(
        hashlib.sha256(secret + b":google-refresh-token").digest()
    )
    return Fernet(derived)


def encrypt_refresh_token(token: str, *, settings: Any = None) -> str:
    cfg = settings or get_settings()
    return _fernet(cfg).encrypt(token.encode("utf-8")).decode("ascii")


def decrypt_refresh_token(cipher: str, *, settings: Any = None) -> str:
    cfg = settings or get_settings()
    try:
        return _fernet(cfg).decrypt(cipher.encode("ascii")).decode("utf-8")
    except GoogleError:
        raise
    except Exception:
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
        raise GoogleError(
            f"http_{resp.status_code}",
            "Google ne jawab nahi diya. Thodi der baad try hoga.")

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
        return sheet_id

    async def sheet_find_row(self, access_token: str, spreadsheet_id: str,
                             booking_id: int) -> int | None:
        rng = quote(f"{SHEET_TAB}!A2:A10000", safe="")
        _status, body = await self._request(
            "GET",
            f"{SHEETS_API}/{spreadsheet_id}/values/{rng}",
            access_token=access_token)
        values = body.get("values") or []
        for idx, row in enumerate(values):
            if row and str(row[0]).strip() == str(booking_id):
                return idx + 2
        return None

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


def connection_payload(conn: GoogleConnection | None, *,
                       configured: bool,
                       failed_syncs: int = 0) -> dict[str, Any]:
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
            "last_error": "",
        }
    return {
        "configured": configured,
        "connected": bool(conn.sheet_enabled or conn.calendar_enabled),
        "email": conn.google_email or "",
        "sheet_enabled": bool(conn.sheet_enabled),
        "calendar_enabled": bool(conn.calendar_enabled),
        "status": conn.status or "connected",
        "needs_reconnect": conn.status == "needs_reconnect",
        "failed_syncs": int(failed_syncs or 0),
        "last_error": conn.last_error or "",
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
        failed = 0
        if conn is not None:
            failed = len((
                await db.execute(
                    select(GoogleBookingSync.id).where(
                        GoogleBookingSync.business_id == int(business_id),
                        GoogleBookingSync.status == "failed",
                    ).limit(100)
                )
            ).scalars().all())
    except Exception as exc:  # noqa: BLE001 — Settings resilient rahe
        await db.rollback()
        print(f"google settings payload fail biz={business_id}: "
              f"{type(exc).__name__}: {exc}")
        payload = connection_payload(
            None, configured=google_configured(cfg))
        payload["unavailable"] = True
        return payload
    payload = connection_payload(
        conn, configured=google_configured(cfg), failed_syncs=failed)
    payload["unavailable"] = False
    return payload


async def _ensure_spreadsheet(db: AsyncSession, conn: GoogleConnection,
                              biz: Business, access_token: str,
                              client: GoogleClient) -> None:
    if conn.spreadsheet_id:
        return
    title = f"{biz.name} Bookings"[:100]
    conn.spreadsheet_id = await client.create_spreadsheet(
        access_token, title)
    conn.updated_at = _now()
    await db.commit()


async def _backfill_upcoming(db: AsyncSession, business_id: int) -> int:
    """Connect hote hi aane wali bookings bhi Sheet/Calendar me jayein."""
    ids = (
        await db.execute(
            select(Appointment.id).where(
                Appointment.business_id == int(business_id),
                Appointment.status == "confirmed",
                Appointment.starts_at >= _now() - timedelta(days=1),
            ).order_by(Appointment.starts_at.asc()).limit(200)
        )
    ).scalars().all()
    made = 0
    for appt_id in ids:
        if await queue_google_sync(db, int(appt_id),
                                   event="booking_created",
                                   commit=False):
            made += 1
    await db.commit()
    return made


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
    conn.google_email = email or conn.google_email
    conn.calendar_id = conn.calendar_id or "primary"
    if service == "sheet":
        conn.sheet_enabled = True
    else:
        conn.calendar_enabled = True
    conn.status = "connected"
    conn.last_error = None
    conn.connected_at = _now()
    conn.updated_at = _now()
    await db.commit()
    await db.refresh(conn)

    if conn.sheet_enabled:
        try:
            await _ensure_spreadsheet(db, conn, biz, access_token, google)
        except GoogleError as exc:
            # Token save ho chuka hai; Sheet agli sync par ban jayegi.
            conn.last_error = exc.code
            conn.updated_at = _now()
            await db.commit()
    await _backfill_upcoming(db, business_id)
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
            conn.last_error = exc.code
            conn.updated_at = _now()
            await db.commit()
            if exc.needs_reconnect:
                return None
    await _backfill_upcoming(db, biz.id)
    return await google_settings_payload(db, biz.id, cfg)


async def disconnect_service(db: AsyncSession, *, business_id: int,
                             service: str,
                             settings: Any = None) -> dict[str, Any]:
    cfg = settings or get_settings()
    conn = await get_connection(db, business_id)
    if conn is not None:
        if service == "sheet":
            conn.sheet_enabled = False
        elif service == "calendar":
            conn.calendar_enabled = False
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
        conn.updated_at = _now()
        await db.commit()
    return await google_settings_payload(db, business_id, cfg)


# ------------------------------------------------------------------ sync

async def queue_google_sync(db: AsyncSession, appointment_id: int, *,
                            event: str = "booking_created",
                            commit: bool = True) -> bool:
    """Booking event ko Google sync queue me dalo. Kabhi raise nahi
    karta — booking ispar nahi rukegi. True matlab row pending hai."""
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
        if mapping is not None and mapping.status == "synced":
            # Backstop sweep dobara bulaye to duplicate kaam nahi:
            # wahi status + wahi samay pehle sync ho chuka hai.
            if (mapping.last_synced_status == appt.status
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
        print(f"google sync queue fail appt={appointment_id} "
              f"{type(exc).__name__}", flush=True)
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
        cust.wa_id or "",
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
            f"Phone: {cust.wa_id or ''}\n"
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
    try:
        if conn.status == "needs_reconnect":
            raise GoogleError(
                "invalid_grant", "Google connection dobara karna hoga.",
                needs_reconnect=True)
        refresh = decrypt_refresh_token(
            conn.refresh_token_encrypted or "", settings=settings)
        access = await client.refresh_access_token(refresh)

        if conn.sheet_enabled:
            await _ensure_spreadsheet(db, conn, biz, access, client)
            values = _sheet_values(appt, cust, svc, staff, biz)
            row_no = mapping.sheet_row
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
            mapping.sheet_status = appt.status

        if conn.calendar_enabled:
            event_id = mapping.calendar_event_id or _event_id(appt.id)
            if appt.status == "cancelled":
                await client.calendar_delete_event(
                    access, conn.calendar_id or "primary", event_id)
                mapping.calendar_event_id = event_id
            else:
                mapping.calendar_event_id = (
                    await client.calendar_upsert_event(
                        access, conn.calendar_id or "primary", event_id,
                        _calendar_body(appt, cust, svc, staff, biz)))

        mapping.status = "synced"
        mapping.attempts = int(mapping.attempts or 0) + 1
        mapping.last_error = None
        mapping.next_retry_at = None
        mapping.synced_at = now
        mapping.last_synced_status = appt.status
        mapping.last_synced_starts_at = appt.starts_at
        mapping.updated_at = now
        conn.last_error = None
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
                fresh_conn.last_error = exc.code
                fresh_conn.updated_at = now
        elif fresh.attempts >= MAX_SYNC_ATTEMPTS:
            fresh.status = "failed"
            fresh.next_retry_at = now + timedelta(hours=6)
            if fresh_conn is not None:
                fresh_conn.last_error = exc.code
                fresh_conn.updated_at = now
        else:
            fresh.status = "pending"
            backoff = min(3600, 60 * (2 ** fresh.attempts))
            fresh.next_retry_at = now + timedelta(seconds=backoff)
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
        print(f"google sync fail appt={appointment_id} "
              f"{type(exc).__name__}", flush=True)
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
