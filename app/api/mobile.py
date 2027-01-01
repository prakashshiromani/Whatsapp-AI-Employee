"""M7 Mobile API (/api/mobile/v1) — Step 0/4/5 + More screens pack.

Niyam (spec step0-mobile-api-spec-v1.md, Prakash 27 Dec 2026):
- Website cookie login bilkul nahi chhuega: alag router, alag token.
  Dashboard ke routes/cookie waise ke waise hain.
- Owner + team (role='staff', Dashboard access) dono app login
  kar sakte hain. Roz ka kaam (Today, Bookings, Leads, Handoff,
  Approvals list, apni notifications, apna password) team ko
  milega; badlav wale kaam (approvals decide, Services & Price,
  Settings, Documents, team login, Google, logo, staff, discount,
  AI toggle, onboarding) require_mobile_owner se 403 rahenge.
  Push token register bhi owner-only hai, taaki owner ke push
  team ke phone par na jayein.
- business_id hamesha token ke AdminUser row se server-injected hai.
  Client bhej bhi de to ignore hoga (query me padha hi nahi jata).
- App web APK jaisa hi hoga (same screens/words/symbols/sounds/
  animations, language default English); jahan web se zyada achha
  improve ho sakta hai wahan improvement frontend par hoga — ye API
  web ke asal data se bandhi rahegi, naya number invent nahi hoga.
- Har jawab ek hi shape me: {ok:true,data:{...}} ya
  {ok:false,error:{code,message}}.
"""
from __future__ import annotations

import hashlib
import math
import re
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pwdlib import PasswordHash
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, or_, select, text, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.admin import get_admin_wa_sender, get_doc_embedder, get_doc_qdrant
from app.api.auth import (
    LOGIN_LIMIT,
    _client_ip,
    _login_failures,
    _record_login_failure,
    _reserve_login_attempt,
    _reset_login_failures,
)
from app.api.dashboard_q60 import approval_price_parts
from app.config import get_settings
from app.db.connection import get_db
from app.db.models import (
    AdminUser,
    Appointment,
    Approval,
    Business,
    Conversation,
    Customer,
    DeliveryQueue,
    Document,
    EvalCase,
    Handoff,
    Job,
    Lead,
    Message,
    MobileSession,
    Notification,
    Order,
    OrderItem,
    RateLimitCounter,
    SecurityEvent,
    Service,
    Staff,
    StaffService,
    UsageLog,
)
from app.security.mobile_tokens import (
    ACCESS_TTL_SECONDS,
    REFRESH_GRACE_SECONDS,
    MobileTokenError,
    clamp_pagination,
    classify_refresh,
    create_access_token,
    decode_access_token,
    error_body,
    hash_refresh_token,
    refresh_ttl_days,
    new_refresh_token,
    ok_body,
)
from app.services.testchat import test_customer_ids

router = APIRouter(prefix="/api/mobile/v1", tags=["mobile"])
_password_hash = PasswordHash.recommended()
# Unknown username par dummy verify — timing enumeration rokne ke liye,
# website login wala hi pattern (dashboard.py _DUMMY_PASSWORD_HASH).
_DUMMY_PASSWORD_HASH = _password_hash.hash("dummy-password-timing-equalizer")

READ_RATE_LIMIT = 120  # request / minute / admin
# 2027-01-01: push-token ka alag bucket — purana app token loop
# me spam kare to bhi Help Bot/notifications block nahi honge.
PUSH_TOKEN_RATE_LIMIT = 30  # request / minute / admin
REFRESH_RATE_LIMIT = 30  # koshish / 15 minute / IP
BOOKING_STATUSES = ("confirmed", "cancelled", "completed", "no_show")
APPROVAL_STATUSES = ("pending", "approved", "rejected", "expired")


class MobileError(Exception):
    def __init__(self, status_code: int, code: str, message: str,
                 retry_after: int | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.retry_after = retry_after


# APIRouter ke paas exception_handler nahi hota, sirf FastAPI app ke
# paas hota hai — isliye ye handler main.py me app par register hote
# hain (app.add_exception_handler). Yahan sirf function bane hain.
async def mobile_error_handler(_request: Request, exc: MobileError) -> JSONResponse:
    headers = {}
    if exc.retry_after:
        headers["Retry-After"] = str(exc.retry_after)
    return JSONResponse(
        error_body(exc.code, exc.message),
        status_code=exc.status_code,
        headers=headers,
    )


async def mobile_validation_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    # Ye handler app par global register hota hai, isliye path check
    # lazmi hai: sirf /api/mobile/ wale path par mobile wala error
    # shape milega, website ke baaki saare path par FastAPI ka
    # default validation jawab hi jayega — website nahi badlegi.
    if not request.url.path.startswith("/api/mobile/"):
        from fastapi.exception_handlers import (
            request_validation_exception_handler,
        )

        return await request_validation_exception_handler(request, exc)
    return JSONResponse(
        error_body("validation_error", "Request sahi nahi hai."),
        status_code=422,
    )


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _user_shape(admin: AdminUser) -> dict[str, Any]:
    return {
        "id": admin.id,
        "username": admin.username,
        "role": admin.role,
        # App ki language default English hai (Prakash, 27 Dec) —
        # ye field web wali pasand hai, app apna default rakhega.
        "ui_language": admin.ui_language,
    }


def _ai_active(biz: Business) -> bool:
    return bool(((biz.settings or {}).get("ai") or {}).get("enabled", True))


def _whatsapp_connected(biz: Business) -> bool:
    # Asal sach: is business ke naam live Number ID hai ya nahi.
    # Pending claim connected nahi hai; env demo ID bhi nahi.
    return bool(getattr(biz, "wa_phone_number_id", None))


def _contract_fields(admin: AdminUser, biz: Business) -> dict[str, Any]:
    """Mobile agent contract (audit-fix): ye fields /me aur /home
    dono par pakke milenge, top-level par bhi aur nested me bhi."""
    return {
        # App UI chhupane ke liye role top-level par bhi (user.role
        # ke saath-saath): "owner" ya "staff".
        "role": admin.role,
        "business_type": biz.type or "salon",
        "timezone": biz.timezone or "Asia/Kolkata",
        "ui_language": admin.ui_language or "hinglish",
        "whatsapp_connected": _whatsapp_connected(biz),
        "ai_active": _ai_active(biz),
    }


def _business_shape(biz: Business) -> dict[str, Any]:
    return {
        "id": biz.id,
        "name": biz.name,
        "type": biz.type,
        "business_type": biz.type or "salon",
        "timezone": biz.timezone,
        "whatsapp_connected": _whatsapp_connected(biz),
        "ai_active": _ai_active(biz),
        "wa_claim_status": getattr(biz, "wa_claim_status", None),
        "onboarding_status": biz.onboarding_status,
        # Logo app me har jagah dikhe (topbar + Settings) — web
        # wala hi cache-bust hash, taaki naya logo turant dikhe,
        # purana cache na atke. URL /api/mobile/v1 ke hisaab se hai,
        # app Authorization header ke saath mangta hai.
        "has_logo": bool(getattr(biz, "logo_data", None)),
        "logo_url": (
            "/logo?v=" + hashlib.sha256(biz.logo_data).hexdigest()[:8]
            if getattr(biz, "logo_data", None)
            else ""
        ),
    }


def _security_event(
    business_id: int | None,
    event_type: str,
    *,
    endpoint: str,
    action: str,
    username: str = "",
    ip: str = "",
) -> SecurityEvent:
    # _login_event / _owner_gate wala pattern: payload/token kabhi
    # nahi, sirf username hash + ip reference.
    details: dict[str, Any] = {"endpoint": endpoint, "action": action}
    if username:
        details["username_hash"] = hashlib.sha256(
            username.strip().lower().encode("utf-8")
        ).hexdigest()
    if ip:
        details["ip"] = ip
    return SecurityEvent(
        business_id=business_id,
        event_type=event_type,
        severity="medium",
        details=details,
    )


async def _counter_hit(
    db: AsyncSession, key: str, *, limit: int, window_seconds: int
) -> int | None:
    """Fixed-window counter (rate_limit_counters table, maujooda).

    Limit paar ho to bache seconds, warna None. Login wala counter
    isse nahi chalta — wo auth.py ka shared helper hi hai.
    """
    # Audit-fix: atomic upsert — concurrent request race me count
    # kho nahi hoga (admin upload counter wala hi pattern).
    now = _now()
    cutoff = now - timedelta(seconds=window_seconds)
    row = (
        await db.execute(
            text(
                """
                INSERT INTO rate_limit_counters
                    (key, window_start, count, updated_at)
                VALUES (:key, :now, 1, :now)
                ON CONFLICT (key) DO UPDATE SET
                    count = CASE
                        WHEN rate_limit_counters.window_start <= :cutoff
                        THEN 1
                        ELSE rate_limit_counters.count + 1
                    END,
                    window_start = CASE
                        WHEN rate_limit_counters.window_start <= :cutoff
                        THEN :now
                        ELSE rate_limit_counters.window_start
                    END,
                    updated_at = :now
                RETURNING count, window_start
                """
            ),
            {"key": key, "now": now, "cutoff": cutoff},
        )
    ).first()
    await db.commit()
    count, window_start = int(row[0]), row[1]
    if window_start is not None and window_start.tzinfo is None:
        window_start = window_start.replace(tzinfo=timezone.utc)
    if count > limit:
        elapsed = (now - (window_start or now)).total_seconds()
        return max(1, int(window_seconds - elapsed))
    return None


# Audit-fix: har read request par DB write-commit band. Read rate
# limit process-memory me hai (ek process = Render free ka sach);
# refresh/signup jaise suraksha counter DB atomic hi rehte hain.
_read_rate_state: dict[tuple[int, str], tuple[datetime, int]] = {}


def _read_rate_hit(admin_id: int, *, limit: int = READ_RATE_LIMIT,
                   window_seconds: int = 60,
                   bucket: str = "api") -> int | None:
    now = _now()
    key = (admin_id, bucket)
    start, count = _read_rate_state.get(key, (now, 0))
    if now - start >= timedelta(seconds=window_seconds):
        start, count = now, 0
    count += 1
    _read_rate_state[key] = (start, count)
    if len(_read_rate_state) > 10000:  # memory cap, purane saaf
        for key in [k for k, (s, _c) in _read_rate_state.items()
                    if now - s >= timedelta(seconds=window_seconds)]:
            _read_rate_state.pop(key, None)
    if count > limit:
        return max(1, int(window_seconds - (now - start).total_seconds()))
    return None


def _token_pair(
    admin: AdminUser, biz: Business, session: MobileSession, refresh_token: str
) -> dict[str, Any]:
    return ok_body(
        {
            "access_token": create_access_token(
                admin.id, session.id, get_settings().jwt_secret,
                token_version=int(
                    getattr(admin, "token_version", 0) or 0),
            ),
            "refresh_token": refresh_token,
            "access_expires_in": ACCESS_TTL_SECONDS,
            "refresh_expires_at": _iso(session.expires_at),
            "role": admin.role,
            "user": _user_shape(admin),
            "business": _business_shape(biz),
        }
    )


def _new_mobile_session(
    admin: AdminUser, device_name: str | None
) -> tuple[MobileSession, str]:
    """Login/signup dono ke liye ek hi session banane wala code.

    Commit caller karta hai (signup me business+owner+session ek hi
    transaction me jate hain). Refresh token sirf hash me DB jata hai.
    """
    refresh_token = new_refresh_token()
    session = MobileSession(
        admin_user_id=admin.id,
        business_id=admin.business_id,
        refresh_token_hash=hash_refresh_token(refresh_token),
        device_name=(device_name or "").strip()[:80] or None,
        expires_at=_now() + timedelta(days=refresh_ttl_days()),
        last_used_at=_now(),
    )
    admin.last_login_at = _now()
    return session, refresh_token


async def _session_admin_business(
    db: AsyncSession, session: MobileSession
) -> tuple[AdminUser, Business] | None:
    """Ek join query me session ke admin + business (latency sabak)."""
    row = (
        await db.execute(
            select(AdminUser, Business)
            .join(Business, Business.id == AdminUser.business_id)
            .where(AdminUser.id == session.admin_user_id)
        )
    ).first()
    if row is None:
        return None
    admin, biz = row
    if session.business_id != admin.business_id:
        # Aisa hona nahi chahiye; sach AdminUser row hai, session band.
        session.revoked_at = _now()
        await db.commit()
        return None
    return admin, biz


# ---------------------------------------------------------------- auth

class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=1, max_length=512)
    device_name: str | None = Field(default=None, max_length=80)


class SignupRequest(BaseModel):
    # Fields default khaali hain taaki missing/khaali value par
    # pydantic 422 ki jagah signup wala saaf validation jawab
    # (400, code "validation") jaye — web form jaisa hi.
    business_name: str = Field(default="", max_length=200)
    username: str = Field(default="", max_length=64)
    password: str = Field(default="", max_length=128)
    password2: str = Field(default="", max_length=128)
    device_name: str | None = Field(default=None, max_length=80)


class RefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=1, max_length=512)


class LogoutRequest(BaseModel):
    refresh_token: str | None = Field(default=None, max_length=512)


@router.post("/auth/login")
async def mobile_login(
    body: LoginRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> Any:
    ip = _client_ip(request)
    username_clean = body.username.strip()
    admin = (
        await db.execute(
            select(AdminUser).where(
                func.lower(AdminUser.username) == username_clean.lower()
            ).order_by(AdminUser.id.asc())
        )
    ).scalars().first()
    business_id = admin.business_id if admin is not None else None
    # Rate limit pehle, wahi shared counter jo website ka hai — app
    # alag darwaza bana kar limit bypass nahi hogi.
    attempts, remaining_minutes = await _reserve_login_attempt(db, ip)
    if attempts > LOGIN_LIMIT:
        db.add(_security_event(business_id, "rate_limit",
                               endpoint="/api/mobile/v1/auth/login",
                               action="mobile_login_rate_limit",
                               username=username_clean, ip=ip))
        await db.commit()
        raise MobileError(
            429, "rate_limited",
            "Bahut zyada koshish ho gayi. 15 minute baad dobara try karo.",
            retry_after=(remaining_minutes or 15) * 60,
        )
    if admin is None:
        _password_hash.verify(body.password, _DUMMY_PASSWORD_HASH)
        password_ok = False
    else:
        password_ok = _password_hash.verify(body.password, admin.password_hash)
    if not password_ok:
        db.add(_security_event(business_id, "auth_failure",
                               endpoint="/api/mobile/v1/auth/login",
                               action="mobile_login_failed",
                               username=username_clean, ip=ip))
        await db.commit()
        raise MobileError(401, "invalid_credentials",
                          "Username ya password galat hai.")
    await _reset_login_failures(db, ip)
    if admin.role not in ("owner", "staff"):
        # Owner + team (staff) dono login karenge; koi aur role
        # kabhi aaye to app me nahi ghusega. Galat password ka
        # jawab upar owner/team dono ke liye ek hi 401 hai.
        db.add(_security_event(business_id, "auth_failure",
                               endpoint="/api/mobile/v1/auth/login",
                               action="role_reject",
                               username=username_clean, ip=ip))
        await db.commit()
        raise MobileError(
            403, "forbidden",
            "Ye login app me nahi chal sakta.",
        )
    biz = await db.get(Business, admin.business_id)
    if biz is None:
        raise MobileError(401, "invalid_credentials",
                          "Username ya password galat hai.")
    session, refresh_token = _new_mobile_session(admin, body.device_name)
    db.add(session)
    await db.commit()
    await db.refresh(session)
    return _token_pair(admin, biz, session, refresh_token)


@router.post("/auth/signup")
async def mobile_signup(
    body: SignupRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """App ke andar "Start a new setup" — website redirect nahi.

    Logic web signup ki hu-bahu hai (source: app/api/dashboard.py
    signup_submit): wahi validation, wahi Hinglish message, wahi
    shared login rate-limit counter, wahi Business/AdminUser/
    SecurityEvent banta hai. Fark sirf itna: jawab HTML/cookie ki
    jagah mobile login jaisa token pair hai, aur error mobile shape
    {ok:false,error:{code,message}} me jata hai.
    """
    ip = _client_ip(request)
    biz_name = " ".join((body.business_name or "").split())
    username_clean = (body.username or "").strip().lower()

    async def _fail(message: str, status_code: int = 400,
                    code: str = "validation") -> None:
        # Web _fail jaisa: har galat koshish shared counter me ginti
        # hai, taaki app alag darwaza bana kar limit bypass na kare.
        db.add(_security_event(None, "auth_failure",
                               endpoint="/api/mobile/v1/auth/signup",
                               action="mobile_signup_failed",
                               username=username_clean, ip=ip))
        await db.commit()
        raise MobileError(status_code, code, message)

    attempts, remaining_minutes = await _reserve_login_attempt(db, ip)
    if attempts > LOGIN_LIMIT:
        db.add(_security_event(None, "rate_limit",
                               endpoint="/api/mobile/v1/auth/signup",
                               action="mobile_signup_rate_limit",
                               username=username_clean, ip=ip))
        await db.commit()
        message = (
            f"Bahut zyada koshish ho gayi. {remaining_minutes} minute "
            "baad dobara try karo."
            if remaining_minutes
            else "Bahut zyada koshish ho gayi. 15 minute baad dobara "
                 "try karo."
        )
        raise MobileError(429, "rate_limited", message,
                          retry_after=(remaining_minutes or 15) * 60)
    if not biz_name or len(biz_name) > 120:
        await _fail("Business ka naam likho")
    if not re.fullmatch(r"[A-Za-z0-9_.\-]{3,32}", username_clean):
        await _fail(
            "Username 3-32 akshar ka rakho "
            "(sirf angrezi akshar, number, _ . -)"
        )
    if len(body.password or "") < 8:
        await _fail("Password kam se kam 8 akshar ka rakho")
    if len(body.password or "") > 128:
        await _fail("Password zyada se zyada 128 akshar ka rakho")
    if body.password != body.password2:
        await _fail("Dono password ek jaise nahi hain")
    # Duplicate check case-insensitive: signup username lowercase
    # store hota hai, par team login se bana "Owner" bhi takrayega.
    existing = (
        await db.execute(
            select(AdminUser).where(
                func.lower(AdminUser.username) == username_clean
            ).order_by(AdminUser.id.asc())
        )
    ).scalars().first()
    if existing is not None:
        await _fail("Ye username pehle se hai", status_code=409,
                    code="username_taken")
    # Audit-fix: fake business rok — safal signup bhi ginti hai.
    # Ek IP se din me 5 naye business kaafi hain; self-signup
    # band NAHI hai, sirf cap hai. Counter naam mobile_ se hai
    # taaki test reset use saaf kar sake.
    ip_hash = hashlib.sha256(ip.encode("utf-8")).hexdigest()[:16]
    signup_retry = await _counter_hit(
        db, f"mobile_signup_success:{ip_hash}",
        limit=5, window_seconds=24 * 60 * 60,
    )
    if signup_retry:
        raise MobileError(
            429, "rate_limited",
            "Aaj is network se bahut naye setup ban gaye. "
            "Kal dobara try karo.",
            retry_after=signup_retry,
        )
    biz = Business(
        name=biz_name,
        type="salon",
        timezone="Asia/Kolkata",
        # owner_wa_id NOT NULL hai par signup par WhatsApp number
        # abhi nahi milta — khaali string "abhi nahi diya" ka sach
        # hai; number onboarding Step 4 me judta hai (web jaisa).
        owner_wa_id="",
        opening_hours={},
        settings={},
        onboarding_status="pending",
    )
    db.add(biz)
    try:
        await db.flush()
        admin = AdminUser(
            business_id=biz.id,
            username=username_clean,
            password_hash=_password_hash.hash(body.password),
            role="owner",
        )
        db.add(admin)
        db.add(
            SecurityEvent(
                business_id=biz.id,
                event_type="owner_alert",
                severity="low",
                details={
                    "endpoint": "/api/mobile/v1/auth/signup",
                    "action": "business_signup",
                    "username_hash": hashlib.sha256(
                        username_clean.encode("utf-8")
                    ).hexdigest()[:16],
                    "ip": ip,
                },
            )
        )
        await db.flush()
        # Auto-login: wahi session/token pair jo mobile login deta
        # hai — app seedha onboarding par jayega (pending status
        # business shape me saath jata hai).
        session, refresh_token = _new_mobile_session(
            admin, body.device_name
        )
        db.add(session)
        await _reset_login_failures(db, ip)
        await db.commit()
    except IntegrityError:
        await db.rollback()
        await _fail("Ye username pehle se hai", status_code=409,
                    code="username_taken")
    await db.refresh(admin)
    await db.refresh(biz)
    await db.refresh(session)
    return _token_pair(admin, biz, session, refresh_token)


@router.post("/auth/refresh")
async def mobile_refresh(
    body: RefreshRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> Any:
    ip = _client_ip(request)
    ip_hash = hashlib.sha256(ip.encode("utf-8")).hexdigest()[:16]
    retry_after = await _counter_hit(
        db, f"mobile_refresh:{ip_hash}",
        limit=REFRESH_RATE_LIMIT, window_seconds=15 * 60,
    )
    if retry_after:
        raise MobileError(429, "rate_limited",
                          "Bahut zyada koshish ho gayi. Thodi der baad try karo.",
                          retry_after=retry_after)
    presented = hash_refresh_token(body.refresh_token)
    # Audit-3: rotation atomic — session row lock (FOR UPDATE)
    # ke saath padho, taaki parallel refresh ek doosre ka naya
    # token overwrite karke owner ko logout na kare. Doosra
    # refresh lock ke baad taaza hash dekhega aur prev-grace
    # raaste se naya pair le lega.
    session = (
        await db.execute(
            select(MobileSession).where(
                (MobileSession.refresh_token_hash == presented)
                | (MobileSession.prev_refresh_token_hash == presented)
            ).with_for_update()
        )
    ).scalar_one_or_none()
    now = _now()
    if session is None or session.revoked_at is not None or now >= session.expires_at:
        raise MobileError(401, "token_invalid",
                          "Session khatam ho gaya hai. Dobara login karo.")
    kind = classify_refresh(
        presented_hash=presented,
        current_hash=session.refresh_token_hash,
        prev_hash=session.prev_refresh_token_hash,
        prev_valid_until=session.prev_valid_until,
        now=now,
    )
    if kind == "prev_reuse":
        # Grace ke baad purana token = copy/chori ka sanket.
        session.revoked_at = now
        db.add(_security_event(session.business_id, "auth_failure",
                               endpoint="/api/mobile/v1/auth/refresh",
                               action="mobile_refresh_reuse", ip=ip))
        await db.commit()
        raise MobileError(401, "token_invalid",
                          "Session khatam ho gaya hai. Dobara login karo.")
    if kind == "unknown":
        raise MobileError(401, "token_invalid",
                          "Session khatam ho gaya hai. Dobara login karo.")
    pair = await _session_admin_business(db, session)
    if pair is None:
        raise MobileError(401, "token_invalid",
                          "Session khatam ho gaya hai. Dobara login karo.")
    admin, biz = pair
    # Audit-2 BLOCKER fix: yahan claims naam ki cheez hai hi nahi
    # (refresh token se aaye hain, access token ke claims nahi) —
    # purana tv check har refresh par NameError deta tha. tv ka
    # asal check require_mobile_admin me hai (access token par);
    # password badalne par sessions revoke hote hain, aur bacha
    # hua apna session refresh par naya tv wala token le lega.
    if admin.role not in ("owner", "staff"):
        session.revoked_at = now
        await db.commit()
        raise MobileError(403, "forbidden",
                          "Ye login app me nahi chal sakta.")
    # Rotation: naya refresh token, purana prev me grace ke saath.
    # prev_grace retry par bhi naya valid pair milta hai — hash-only
    # DB se wahi purana pair dobara dena mumkin nahi, aur zaroori
    # bhi nahi; app ko chalne wala pair mil gaya, yahi maksad hai.
    refresh_token = new_refresh_token()
    session.prev_refresh_token_hash = session.refresh_token_hash
    session.prev_valid_until = now + timedelta(seconds=REFRESH_GRACE_SECONDS)
    session.refresh_token_hash = hash_refresh_token(refresh_token)
    session.last_used_at = now
    await db.commit()
    return _token_pair(admin, biz, session, refresh_token)


class MobileContext:
    def __init__(self, admin: AdminUser, biz: Business, session: MobileSession):
        self.admin = admin
        self.biz = biz
        self.session = session


async def require_mobile_admin(
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> MobileContext:
    """Bearer access token + sid session check, har request par.

    Owner + team (staff) dono chalenge — ye roz ke kaam wala
    gate hai. Badlav wale endpoint require_mobile_owner par
    hain, wahan team ko 403 milega. business_id token ke
    AdminUser row se hi aata hai, client ka bheja kabhi nahi.
    """
    auth = request.headers.get("authorization") or ""
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    if not token:
        raise MobileError(401, "token_invalid", "Login zaroori hai.")
    try:
        claims = decode_access_token(token, get_settings().jwt_secret)
    except MobileTokenError as exc:
        if exc.kind == "expired":
            raise MobileError(401, "token_expired",
                              "Session refresh karna hai.") from None
        raise MobileError(401, "token_invalid",
                          "Session khatam ho gaya hai. Dobara login karo.") from None
    session = await db.get(MobileSession, int(claims["sid"]))
    now = _now()
    if (
        session is None
        or session.revoked_at is not None
        or now >= session.expires_at
        or session.admin_user_id != int(claims["sub"])
    ):
        raise MobileError(401, "token_invalid",
                          "Session khatam ho gaya hai. Dobara login karo.")
    pair = await _session_admin_business(db, session)
    if pair is None:
        raise MobileError(401, "token_invalid",
                          "Session khatam ho gaya hai. Dobara login karo.")
    admin, biz = pair
    # Audit-2: token_version (tv) check — password badalne par
    # token_version badhta hai, purana access token yahin marega
    # (session revoke ke saath doosri parat). tv na ho (purana
    # token) to 0 mana jayega, jaisa create_access_token deta hai.
    try:
        _tv = int(claims.get("tv") or 0)
    except (TypeError, ValueError):
        _tv = -1
    if _tv != int(getattr(admin, "token_version", 0) or 0):
        raise MobileError(401, "token_invalid",
                          "Session khatam ho gaya hai. Dobara login karo.")
    if admin.role not in ("owner", "staff"):
        db.add(_security_event(biz.id, "auth_failure",
                               endpoint=request.url.path,
                               action="role_reject",
                               username=admin.username,
                               ip=_client_ip(request)))
        await db.commit()
        raise MobileError(403, "forbidden",
                          "Ye login app me nahi chal sakta.")
    # Push-token spam apne bucket me rahega, baaki app nahi rukega.
    if request.url.path.endswith("/push-token"):
        retry_after = _read_rate_hit(
            admin.id, limit=PUSH_TOKEN_RATE_LIMIT, bucket="push-token")
    else:
        retry_after = _read_rate_hit(admin.id)
    if retry_after:
        raise MobileError(429, "rate_limited",
                          "Bahut zyada request ho gayi. Thodi der baad try karo.",
                          retry_after=retry_after)
    return MobileContext(admin, biz, session)


async def require_mobile_owner(
    ctx: MobileContext = Depends(require_mobile_admin),
) -> MobileContext:
    """Owner-only gate — badlav wale saare endpoint yahan hain.

    Team (staff) login khul gaya hai, isliye ye gate hi asal
    rok hai: approvals decide, Services & Price, Settings,
    Documents, team login, Google connect/disconnect, logo,
    staff, discount limit, AI toggle, onboarding/Review setup
    aur push-token register team ko 403 milega, chahe app UI
    me button dikhe ya na dikhe.
    """
    if ctx.admin.role != "owner":
        raise MobileError(
            403, "forbidden", "Ye kaam sirf owner kar sakta hai.")
    return ctx


@router.post("/auth/logout")
async def mobile_logout(
    request: Request,
    body: LogoutRequest | None = None,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Idempotent logout: access expired ho to refresh se bhi chalega."""
    session: MobileSession | None = None
    auth = request.headers.get("authorization") or ""
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    if token:
        try:
            claims = decode_access_token(token, get_settings().jwt_secret)
            session = await db.get(MobileSession, int(claims["sid"]))
        except MobileTokenError:
            session = None
    if session is None and body is not None and body.refresh_token:
        presented = hash_refresh_token(body.refresh_token)
        session = (
            await db.execute(
                select(MobileSession).where(
                    (MobileSession.refresh_token_hash == presented)
                    | (MobileSession.prev_refresh_token_hash == presented)
                )
            )
        ).scalar_one_or_none()
    if session is not None and session.revoked_at is None:
        session.revoked_at = _now()
        # Step 5: logout ke baad is device par push nahi jayega.
        session.expo_push_token = None
        session.push_platform = None
        session.push_updated_at = None
        await db.commit()
    return ok_body({"logged_out": True})


@router.get("/me")
async def mobile_me(ctx: MobileContext = Depends(require_mobile_admin)) -> Any:
    return ok_body(
        {
            **_contract_fields(ctx.admin, ctx.biz),
            "user": _user_shape(ctx.admin),
            "business": _business_shape(ctx.biz),
        }
    )


# ---------------------------------------------------------------- push (Step 5)

class PushTokenRequest(BaseModel):
    expo_push_token: str = Field(min_length=10, max_length=300)
    platform: str | None = Field(default=None, max_length=20)


def _valid_expo_push_token(token: str) -> bool:
    token = token.strip()
    return (
        (token.startswith("ExponentPushToken[")
         or token.startswith("ExpoPushToken["))
        and token.endswith("]")
        and len(token) > 20
    )


@router.post("/push-token")
async def mobile_push_token_register(
    body: PushTokenRequest,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Is device ka Expo push token current session se jodo.

    Owner-only (require_mobile_owner): push owner ke liye hain
    (nayi booking, approval, handoff alert). Team session par
    token register hi nahi hoga, isliye owner ke push team ke
    phone par ja hi nahi sakte — rok server par hai, sirf app
    UI par nahi. Team ko yahan 403 milega; app team login par
    register try hi na kare.

    business_id token se server-injected hai; client ka bheja
    business id padha hi nahi jata. Wahi token kisi aur session
    (doosra business bhi) par ho to wahan se saaf ho jayega —
    ek device par ek hi account ka push jayega, leak nahi hoga.
    """
    token = body.expo_push_token.strip()
    if not _valid_expo_push_token(token):
        raise MobileError(422, "invalid_push_token",
                          "Push token sahi nahi hai.")
    # Ek device, ek account: wahi token kisi aur session
    # (doosra business bhi) par ho to wahan se saaf — warna
    # is device par pichhle account ke push aate rahenge
    # (leak). Token pesh karna hi device ka saboot hai.
    await db.execute(
        update(MobileSession)
        .where(
            MobileSession.expo_push_token == token,
            MobileSession.id != ctx.session.id,
        )
        .values(expo_push_token=None, push_platform=None,
                push_updated_at=None)
    )
    ctx.session.expo_push_token = token
    ctx.session.push_platform = (body.platform or "").strip() or None
    ctx.session.push_updated_at = _now()
    await db.commit()
    return ok_body({"push_registered": True})


@router.delete("/push-token")
async def mobile_push_token_unregister(
    ctx: MobileContext = Depends(require_mobile_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Is session ka push token saaf karo (logout se pehle app bulata hai)."""
    ctx.session.expo_push_token = None
    ctx.session.push_platform = None
    ctx.session.push_updated_at = None
    await db.commit()
    return ok_body({"push_registered": False})


@router.get("/push-token/status")
async def mobile_push_token_status(
    ctx: MobileContext = Depends(require_mobile_admin),
) -> Any:
    """Token server par hai ya nahi — sirf haan/na, token kabhi
    wapas nahi jata. Band-app push check ka step 1 yahi hai."""
    return ok_body({
        "push_registered": bool(ctx.session.expo_push_token),
        "platform": ctx.session.push_platform,
        "updated_at": (
            ctx.session.push_updated_at.isoformat()
            if ctx.session.push_updated_at else None
        ),
    })


# ---------------------------------------------------------------- read

def _day_bounds(d: date, tz: ZoneInfo) -> tuple[datetime, datetime]:
    # dashboard.py _day_bounds wala hi hisaab.
    start = datetime.combine(d, time.min, tzinfo=tz)
    return start, start + timedelta(days=1)


def _appt_price_inr(appt: Appointment, service: Service) -> int:
    # Q49: snapshot pehle, warna live price (dashboard _appt_price).
    if appt.price_inr is not None:
        return int(appt.price_inr)
    live = service.offer_price_inr if service.offer_price_inr is not None \
        else service.price_inr
    return int(Decimal(str(live)))


def _booking_shape(
    appt: Appointment, customer: Customer, service: Service,
    staff: Staff | None,
) -> dict[str, Any]:
    return {
        "id": appt.id,
        "customer_name": customer.name or customer.wa_id,
        # Faisla (Prakash, 27 Dec 2026): customer ka poora number
        # app me dikhega, web par bhi poora dikhta hai. Suraksha:
        # ye shape sirf authenticated owner/team ko jata hai aur
        # query business_id server se bandhi hai (_booking_query),
        # isliye doosre business ke customer ka number kabhi
        # nahi jayega.
        "customer_phone": customer.wa_id,
        "service_name": service.name,
        "staff_name": staff.name if staff is not None else None,
        "starts_at": _iso(appt.starts_at),
        "ends_at": _iso(appt.ends_at),
        "status": appt.status,
        "price_inr": _appt_price_inr(appt, service),
        "discount_inr": int(appt.discount_inr or 0),
    }


def _booking_query(business_id: int):
    # Web Home/Bookings wala join; business_id server se hi aata hai.
    # Booking-join sabak (27 Dec): select_from lazmi hai, warna
    # SQLAlchemy join ka FROM tay nahi kar pata.
    return (
        select(Appointment, Customer, Service, Staff)
        .select_from(Appointment)
        .join(Customer, Customer.id == Appointment.customer_id)
        .join(Service, Service.id == Appointment.service_id)
        .outerjoin(Staff, Staff.id == Appointment.staff_id)
        .where(
            Appointment.business_id == business_id,
            Appointment.customer_id.notin_(test_customer_ids()),
        )
    )


async def _pending_approvals_count(db: AsyncSession, business_id: int) -> int:
    # dashboard _pending_approvals_count wala hi sach: stale pehle
    # expire, test-chat bahar.
    from app.services.approval import expire_stale_approvals

    await expire_stale_approvals(db, business_id=business_id)
    return (
        await db.execute(
            select(func.count(Approval.id))
            .join(Conversation, Conversation.id == Approval.conversation_id)
            .join(Customer, Customer.id == Conversation.customer_id)
            .where(
                Customer.business_id == business_id,
                Approval.status == "pending",
                Conversation.is_test.is_not(True),
            )
        )
    ).scalar_one()


async def _unread_count(db: AsyncSession, admin_id: int) -> int:
    # Q65: bell badge = read_at IS NULL (dashboard _notif_unseen_count).
    return (
        await db.execute(
            select(func.count(Notification.id)).where(
                Notification.admin_user_id == admin_id,
                Notification.read_at.is_(None),
            )
        )
    ).scalar_one()


@router.get("/home")
async def mobile_home(
    ctx: MobileContext = Depends(require_mobile_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    # ID 16 bug repair: approved discount booking par laga na ho
    # to collection galat ginega — pehle sudharo, phir ginno.
    try:
        from app.services.approval import repair_approved_discounts

        await repair_approved_discounts(db, business_id=ctx.biz.id)
    except Exception:
        await db.rollback()
    tz = ZoneInfo(ctx.biz.timezone or "Asia/Kolkata")
    today = datetime.now(tz).date()
    day_start, day_end = _day_bounds(today, tz)
    rows = (
        await db.execute(
            _booking_query(ctx.biz.id)
            .where(
                Appointment.starts_at >= day_start,
                Appointment.starts_at < day_end,
            )
            .order_by(Appointment.starts_at.asc(), Appointment.id.asc())
        )
    ).all()
    bookings = [_booking_shape(a, c, s, st) for a, c, s, st in rows]
    # Web Home order: aane wali confirmed pehle, phir ho chuki
    # confirmed, phir baaki (dashboard A-HM2 wala niyam).
    now = _now()

    def _order(item: dict[str, Any]) -> tuple[int, str]:
        starts = item["starts_at"] or ""
        if item["status"] == "confirmed" and starts >= _iso(now):
            return (0, starts)
        if item["status"] == "confirmed":
            return (1, starts)
        return (2, starts)

    bookings.sort(key=_order)
    active = [b for b in bookings if b["status"] in ("confirmed", "completed")]
    open_handoffs = (
        await db.execute(
            select(func.count(Handoff.id))
            .join(Conversation, Conversation.id == Handoff.conversation_id)
            .join(Customer, Customer.id == Conversation.customer_id)
            .where(
                Customer.business_id == ctx.biz.id,
                Handoff.status == "open",
                Conversation.is_test.is_not(True),
            )
        )
    ).scalar_one()
    hot_leads = (
        await db.execute(
            select(func.count(Lead.id))
            .join(Customer, Customer.id == Lead.customer_id)
            .where(
                Customer.business_id == ctx.biz.id,
                Lead.score == "hot",
                Lead.stage.in_(["new", "contacted"]),
                Lead.customer_id.notin_(test_customer_ids()),
            )
        )
    ).scalar_one()
    # Step 3 web-match: web Home par "This week's collection" hai
    # (home.html week_collection + chart, dashboard
    # _week_collection_chart: Mon-Sun, confirmed+completed, Q49
    # snapshot pehle). Purana collection_inr aaj ka jod tha — wo
    # field waisa hi rakha hai (purane test/app na tootein), asal
    # web number week_collection_inr + week_chart me jata hai.
    monday = today - timedelta(days=today.weekday())
    week_start, _ = _day_bounds(monday, tz)
    _, week_end = _day_bounds(monday + timedelta(days=6), tz)
    week_rows = (
        await db.execute(
            select(Appointment.starts_at, Appointment.price_inr,
                   Service.price_inr, Service.offer_price_inr)
            .join(Service, Service.id == Appointment.service_id)
            .where(
                Appointment.business_id == ctx.biz.id,
                Appointment.starts_at >= week_start,
                Appointment.starts_at < week_end,
                Appointment.status.in_(["confirmed", "completed"]),
                Appointment.customer_id.notin_(test_customer_ids()),
            )
        )
    ).all()
    week_totals = [0] * 7
    # Audit3-C: chart ke aane wale din expected rahenge, par
    # collection total sirf beeti booking ka — future paisa
    # collection me nahi (web report wala hi niyam).
    week_collected_inr = 0
    for starts_at, snap_price, price, offer in week_rows:
        idx = (starts_at.astimezone(tz).date() - monday).days
        if 0 <= idx < 7:
            amt = snap_price if snap_price is not None else (
                offer if offer is not None else price or 0)
            week_totals[idx] += int(Decimal(str(amt)))
            _starts = starts_at if starts_at.tzinfo \
                else starts_at.replace(tzinfo=timezone.utc)
            if _starts < now:
                week_collected_inr += int(Decimal(str(amt)))
    week_chart = [
        {
            "date": (monday + timedelta(days=i)).isoformat(),
            "amount_inr": week_totals[i],
            "is_today": i == today.weekday(),
            "is_future": i > today.weekday(),
        }
        for i in range(7)
    ]
    # Kal se delta (web stat sub-line) + docs strip + cost strip +
    # failed jobs — sab web Home ke asal number, invent kuch nahi.
    y_start, y_end = _day_bounds(today - timedelta(days=1), tz)
    yesterday_count = (
        await db.execute(
            select(func.count(Appointment.id)).where(
                Appointment.business_id == ctx.biz.id,
                Appointment.starts_at >= y_start,
                Appointment.starts_at < y_end,
                Appointment.status.in_(["confirmed", "completed"]),
                Appointment.customer_id.notin_(test_customer_ids()),
            )
        )
    ).scalar_one()
    docs_ready = (
        await db.execute(
            select(func.count(Document.id)).where(
                Document.business_id == ctx.biz.id,
                Document.status == "indexed")
        )
    ).scalar_one()
    docs_processing = (
        await db.execute(
            select(func.count(Document.id)).where(
                Document.business_id == ctx.biz.id,
                Document.status == "pending_index")
        )
    ).scalar_one()
    oldest_processing = (
        await db.execute(
            select(func.min(Document.created_at)).where(
                Document.business_id == ctx.biz.id,
                Document.status == "pending_index")
        )
    ).scalar_one()
    docs_stuck = bool(
        oldest_processing
        and _now() - oldest_processing > timedelta(minutes=10))
    cost_today = Decimal(str((
        await db.execute(
            select(func.coalesce(func.sum(UsageLog.est_cost_inr), 0))
            .where(UsageLog.business_id == ctx.biz.id,
                   UsageLog.created_at >= day_start,
                   UsageLog.created_at < day_end)
        )
    ).scalar_one() or 0))
    cost_7d_start, _ = _day_bounds(today - timedelta(days=6), tz)
    cost_7d = Decimal(str((
        await db.execute(
            select(func.coalesce(func.sum(UsageLog.est_cost_inr), 0))
            .where(UsageLog.business_id == ctx.biz.id,
                   UsageLog.created_at >= cost_7d_start,
                   UsageLog.created_at < day_end)
        )
    ).scalar_one() or 0))
    conv_count = (
        await db.execute(
            select(func.count(func.distinct(UsageLog.conversation_id)))
            .where(UsageLog.business_id == ctx.biz.id,
                   UsageLog.created_at >= day_start,
                   UsageLog.created_at < day_end,
                   UsageLog.conversation_id.is_not(None))
        )
    ).scalar_one()
    # Ek hi sach (2026-12-31): strip "messages failed — resend"
    # kehti hai, isliye count bhi failed MESSAGE ka hoga, failed
    # Job ka nahi. Pehle Job ginne se Home 2 aur Test Chat 0
    # dikhata tha. Wahi helper Test Chat/Settings bhi use karte
    # hain, teeno jagah ek count.
    failed_jobs = await _failed_messages_count(db, ctx.biz.id)
    return ok_body(
        {
            **_contract_fields(ctx.admin, ctx.biz),
            "date": today.isoformat(),
            "timezone": ctx.biz.timezone,
            "business": _business_shape(ctx.biz),
            "user": _user_shape(ctx.admin),
            "today": {
                "bookings_count": len(active),
                "cancelled_today": sum(
                    1 for b in bookings if b["status"] == "cancelled"
                ),
                # Aaj ka collection = beeti active booking ka
                # snapshot jod (Q49); aaj shaam wali future
                # booking expected hai, collection nahi
                # (audit3-C). Expected alag field me hai.
                "collection_inr": sum(
                    b["price_inr"] for b in active
                    if (b["starts_at"] or "") < _iso(now)),
                "expected_today_inr": sum(
                    b["price_inr"] for b in active
                    if b["status"] == "confirmed"
                    and (b["starts_at"] or "") >= _iso(now)),
                "week_collection_inr": week_collected_inr,
                "bookings_delta_vs_yesterday":
                    len(active) - int(yesterday_count),
                "docs_ready": int(docs_ready),
                "docs_processing": int(docs_processing),
                "docs_stuck": docs_stuck,
                "failed_jobs": int(failed_jobs),
                "failed_messages": int(failed_jobs),
                "ai_cost_today_inr": float(cost_today),
                "ai_cost_7d_inr": float(cost_7d),
                "conversations_today": int(conv_count or 0),
                "per_conversation_inr": float(
                    cost_today / conv_count) if conv_count else 0,
                "pending_approvals": await _pending_approvals_count(db, ctx.biz.id),
                "open_handoffs": int(open_handoffs),
                "hot_leads": int(hot_leads),
            },
            "today_bookings": bookings,
            "week_chart": week_chart,
        }
    )


@router.get("/bookings")
async def mobile_bookings(
    date_q: str | None = Query(default=None, alias="date"),
    status: str | None = None,
    limit: int | None = None,
    offset: int | None = None,
    ctx: MobileContext = Depends(require_mobile_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    # Query param ka naam spec me `date` hai; Python me date type se
    # takraav rokne ke liye andar date_q, bahar alias neeche hai.
    tz = ZoneInfo(ctx.biz.timezone or "Asia/Kolkata")
    if date_q:
        try:
            day = date.fromisoformat(date_q)
        except ValueError:
            raise MobileError(422, "validation_error",
                              "Date sahi nahi hai (YYYY-MM-DD).") from None
    else:
        day = datetime.now(tz).date()
    if status is not None and status not in BOOKING_STATUSES:
        raise MobileError(422, "validation_error", "Status sahi nahi hai.")
    lim, off = clamp_pagination(limit, offset, default_limit=50, max_limit=100)
    day_start, day_end = _day_bounds(day, tz)
    query = _booking_query(ctx.biz.id).where(
        Appointment.starts_at >= day_start,
        Appointment.starts_at < day_end,
    )
    if status:
        query = query.where(Appointment.status == status)
    total = (
        await db.execute(
            select(func.count()).select_from(query.subquery())
        )
    ).scalar_one()
    rows = (
        await db.execute(
            query.order_by(Appointment.starts_at.asc(), Appointment.id.asc())
            .limit(lim)
            .offset(off)
        )
    ).all()
    items = [_booking_shape(a, c, s, st) for a, c, s, st in rows]
    # Date chip count badge (Prakash, 27 Dec 2026): aaj se 7 din ka
    # asal count, web chip jaisi hi ginati — saare status, test
    # customer bahar, business_id server se. Pichhli date nahi.
    today = datetime.now(tz).date()
    strip_start, _ = _day_bounds(today, tz)
    _, strip_end = _day_bounds(today + timedelta(days=6), tz)
    strip_rows = (
        await db.execute(
            select(Appointment.starts_at).where(
                Appointment.business_id == ctx.biz.id,
                Appointment.starts_at >= strip_start,
                Appointment.starts_at < strip_end,
                Appointment.customer_id.notin_(test_customer_ids()),
            )
        )
    ).scalars().all()
    counts: dict[str, int] = {}
    for starts_at in strip_rows:
        key = starts_at.astimezone(tz).date().isoformat()
        counts[key] = counts.get(key, 0) + 1
    day_counts = [
        {
            "date": (today + timedelta(days=i)).isoformat(),
            "count": counts.get((today + timedelta(days=i)).isoformat(), 0),
        }
        for i in range(7)
    ]
    return ok_body(
        {
            "date": day.isoformat(),
            "day_counts": day_counts,
            "items": items,
            "total": int(total),
            "limit": lim,
            "offset": off,
            "has_more": off + len(items) < int(total),
        }
    )


@router.get("/bookings/{booking_id}")
async def mobile_booking_detail(
    booking_id: int,
    ctx: MobileContext = Depends(require_mobile_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    row = (
        await db.execute(
            _booking_query(ctx.biz.id).where(Appointment.id == booking_id)
        )
    ).first()
    if row is None:
        # Doosre business ki booking bhi 404 — existence leak nahi.
        raise MobileError(404, "not_found", "Booking nahi mili.")
    appt, customer, service, staff = row
    item = _booking_shape(appt, customer, service, staff)
    item["created_at"] = _iso(appt.created_at)
    item["updated_at"] = _iso(appt.updated_at)
    # Web sheet wali reminder line ka asal data: delivery_queue ki
    # haalat, warna settings se aane wala/band. Shabd app bhasha me.
    from app.services.delivery_core import (
        lead_hours_from_settings,
        reminder_enabled_from_settings,
    )

    dq = (
        await db.execute(
            select(DeliveryQueue)
            .where(
                DeliveryQueue.kind == "booking_reminder",
                DeliveryQueue.appointment_id == appt.id,
            )
            .order_by(DeliveryQueue.id.asc())
        )
    ).scalars().first()
    item["reminder"] = {
        "status": dq.status if dq is not None else None,
        "last_error": dq.last_error if dq is not None else None,
        "enabled": reminder_enabled_from_settings(ctx.biz.settings),
        "lead_hours": lead_hours_from_settings(
            ctx.biz.settings, get_settings().reminder_lead_hours
        ),
    }
    return ok_body(item)


@router.get("/approvals")
async def mobile_approvals(
    status: str = "pending",
    limit: int | None = None,
    offset: int | None = None,
    ctx: MobileContext = Depends(require_mobile_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    if status not in APPROVAL_STATUSES:
        raise MobileError(422, "validation_error", "Status sahi nahi hai.")
    if status == "pending":
        from app.services.approval import expire_stale_approvals

        await expire_stale_approvals(db, business_id=ctx.biz.id)
    lim, off = clamp_pagination(limit, offset, default_limit=50, max_limit=100)
    query = (
        select(Approval, Customer)
        .join(Conversation, Conversation.id == Approval.conversation_id)
        .join(Customer, Customer.id == Conversation.customer_id)
        .where(
            Customer.business_id == ctx.biz.id,
            Approval.status == status,
            Conversation.is_test.is_not(True),
        )
    )
    total = (
        await db.execute(select(func.count()).select_from(query.subquery()))
    ).scalar_one()
    rows = (
        await db.execute(
            query.order_by(Approval.created_at.desc(), Approval.id.desc())
            .limit(lim)
            .offset(off)
        )
    ).all()
    from app.services.approval import discount_limit_percent

    limit_percent = discount_limit_percent(ctx.biz)
    # Audit-fix N+1: page ke saare customer ka itihaas ek query me.
    _cust_ids = sorted({c.id for _a, c in rows})
    _history: dict[int, tuple[int, Any]] = {}
    if _cust_ids:
        for _cid, _cnt, _last in (
            await db.execute(
                select(
                    Appointment.customer_id,
                    func.count(Appointment.id),
                    func.max(Appointment.starts_at),
                ).where(
                    Appointment.business_id == ctx.biz.id,
                    Appointment.customer_id.in_(_cust_ids),
                    Appointment.status.in_(["confirmed", "completed"]),
                ).group_by(Appointment.customer_id)
            )
        ).all():
            _history[int(_cid)] = (int(_cnt), _last)
    items = []
    for approval, customer in rows:
        action = approval.action or {}
        visit_count, last_visit = _history.get(customer.id, (0, None))
        parts = approval_price_parts(action)  # Q67 wala hi sach
        starts_at = action.get("starts_at")
        items.append(
            {
                "id": approval.id,
                "status": approval.status,
                "type": action.get("type"),
                "customer_name": customer.name or customer.wa_id,
                "service_name": action.get("service_name"),
                "discount_inr": parts["discount_inr"] if parts else None,
                "list_price_inr": parts["list_inr"] if parts else None,
                "final_price_inr": parts["final_inr"] if parts else None,
                "customer_message": action.get("customer_message"),
                # Web approvals card wala hi hisaab (dashboard.py):
                # pct_off discount/list se, high_discount 50% se
                # zyada ya payload flag, injection kind/type se.
                "pct_off": (
                    round(parts["discount_inr"] * 100 / parts["list_inr"])
                    if parts and parts.get("list_inr") else None
                ),
                "high_discount": bool(action.get("high_discount")) or bool(
                    parts and parts.get("list_inr")
                    and parts["discount_inr"] * 2 > parts["list_inr"]
                ),
                "is_injection": (
                    action.get("kind") == "injection"
                    or action.get("type") == "injection"
                ),
                "limit_percent": limit_percent,
                "limit_over": (
                    max(1, round(parts["discount_inr"] * 100
                                 / parts["list_inr"]) - limit_percent)
                    if action.get("type") == "discount"
                    and parts and parts.get("list_inr")
                    and parts["discount_inr"] * 100
                    > limit_percent * parts["list_inr"]
                    else None
                ),
                "visit_count": int(visit_count),
                "last_visit_at": _iso(last_visit),
                "attempts": action.get("attempts"),
                "superseded_from": action.get("superseded_from"),
                "amount_inr": action.get("amount_inr"),
                "detail": action.get("detail") or action.get("reason"),
                "starts_at": starts_at if isinstance(starts_at, str) else None,
                "expires_at": _iso(approval.expires_at),
                "created_at": _iso(approval.created_at),
            }
        )
    # Web approvals.html ka "Decided" section: pichhle 10 faisle
    # (approved/rejected/expired), sabse naya faisla sabse upar.
    # Expire/withdrawn par decided_at khaali rehta hai (admin.py
    # expire raasta use set nahi karta) aur Postgres me DESC order
    # me khaali value sabse upar aa jati hai — 27 Dec ko 22 ghante
    # purani Withdrawn row "just now" Reject ke upar dikhi. Isliye
    # sort coalesce(decided_at, created_at) par hai, wahi time jo
    # app row me dikhata hai (decided_at ?? created_at).
    decided_rows = (
        await db.execute(
            select(Approval, Customer)
            .join(Conversation, Conversation.id == Approval.conversation_id)
            .join(Customer, Customer.id == Conversation.customer_id)
            .where(
                Customer.business_id == ctx.biz.id,
                Approval.status.in_(["approved", "rejected", "expired"]),
                Conversation.is_test.is_not(True),
            )
            .order_by(
                func.coalesce(
                    Approval.decided_at, Approval.created_at
                ).desc(),
                Approval.id.desc(),
            )
            .limit(10)
        )
    ).all()
    decided = []
    for approval, customer in decided_rows:
        action = approval.action or {}
        parts = approval_price_parts(action)
        decided.append(
            {
                "id": approval.id,
                # Wapas li hui request expired se alag dikhe (web G7).
                "status": (
                    "withdrawn" if action.get("withdrawn")
                    else approval.status
                ),
                "type": action.get("type"),
                "is_injection": (
                    action.get("kind") == "injection"
                    or action.get("type") == "injection"
                ),
                "customer_name": customer.name or customer.wa_id,
                "service_name": action.get("service_name"),
                "discount_inr": parts["discount_inr"] if parts else None,
                "list_price_inr": parts["list_inr"] if parts else None,
                "final_price_inr": parts["final_inr"] if parts else None,
                "decided_at": _iso(approval.decided_at),
                "created_at": _iso(approval.created_at),
            }
        )
    return ok_body(
        {
            "items": items,
            "decided": decided,
            "total": int(total),
            "limit": lim,
            "offset": off,
            "has_more": off + len(items) < int(total),
        }
    )


@router.get("/notifications")
async def mobile_notifications(
    limit: int | None = None,
    offset: int | None = None,
    ctx: MobileContext = Depends(require_mobile_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    # Web ki sabse slow screen — pagination lazmi, poori list kabhi
    # ek saath nahi (default 30, max 50).
    lim, off = clamp_pagination(limit, offset, default_limit=30, max_limit=50)
    base = select(Notification).where(
        Notification.admin_user_id == ctx.admin.id,
        Notification.business_id == ctx.biz.id,
    )
    total = (
        await db.execute(select(func.count()).select_from(base.subquery()))
    ).scalar_one()
    rows = (
        await db.execute(
            base.order_by(Notification.created_at.desc(), Notification.id.desc())
            .limit(lim)
            .offset(off)
        )
    ).scalars().all()
    items = [
        {
            "id": n.id,
            "type": n.type,
            "title": n.title,
            "body": n.body or "",
            "link": n.link or "/dashboard",
            "unread": n.read_at is None,
            "created_at": _iso(n.created_at),
        }
        for n in rows
    ]
    return ok_body(
        {
            "items": items,
            "total": int(total),
            "limit": lim,
            "offset": off,
            "has_more": off + len(items) < int(total),
            "unread_count": await _unread_count(db, ctx.admin.id),
        }
    )


@router.get("/notifications/badge")
async def mobile_notifications_badge(
    ctx: MobileContext = Depends(require_mobile_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    return ok_body({"unread_count": await _unread_count(db, ctx.admin.id)})


# ------------------------------------------------------------ Step 3 Leads
# Web Leads page (dashboard leads_page) wala hi data: Lead + Customer
# join, business_id server se, test customer bahar, hot pehle.
# Orders bhi web Leads ke neeche dikhte hain, wahi yahan bhi.
# Schema badlav nahi — Lead/Order table pehle se hain, isliye
# cloud-migrate nahi lagega.
_LEAD_SCORE_RANK = {"hot": 0, "warm": 1, "cold": 2}
_LEAD_SCORE_NUM = {"hot": 80, "warm": 50, "cold": 20}


@router.get("/leads")
async def mobile_leads(
    limit: int | None = None,
    offset: int | None = None,
    ctx: MobileContext = Depends(require_mobile_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    lim, off = clamp_pagination(limit, offset, default_limit=50,
                                max_limit=100)
    query = (
        select(Lead, Customer)
        .join(Customer, Customer.id == Lead.customer_id)
        .where(
            Customer.business_id == ctx.biz.id,
            Lead.customer_id.notin_(test_customer_ids()),
            # Lead = booking nahi ki. Converted/lost list me nahi.
            Lead.stage.in_(["new", "contacted"]),
        )
    )
    total = (
        await db.execute(select(func.count()).select_from(query.subquery()))
    ).scalar_one()
    rows = (
        await db.execute(
            query.order_by(Lead.created_at.desc(), Lead.id.desc())
            .limit(lim)
            .offset(off)
        )
    ).all()
    items = [
        {
            "id": lead.id,
            "customer_name": customer.name or customer.wa_id,
            # Poora number sirf authenticated owner/team ko
            # (Prakash ka faisla); query business_id se bandhi hai.
            "customer_phone": customer.wa_id,
            "interest": lead.interest or "—",
            "score": lead.score or "warm",
            "score_num": _LEAD_SCORE_NUM.get(lead.score or "warm", 50),
            "stage": lead.stage or "new",
            "created_at": _iso(lead.created_at),
        }
        for lead, customer in rows
    ]
    # Web niyam: garam lead pehle (score rank), baaki waise hi.
    items.sort(key=lambda x: _LEAD_SCORE_RANK.get(x["score"], 1))
    order_rows = (
        await db.execute(
            select(Order, Customer)
            .join(Customer, Customer.id == Order.customer_id)
            .where(
                Order.business_id == ctx.biz.id,
                Order.customer_id.notin_(test_customer_ids()),
            )
            .order_by(Order.created_at.desc(), Order.id.desc())
            .limit(30)
        )
    ).all()
    # Audit-fix N+1: saare order ke items ek query me.
    _order_ids = [o.id for o, _c in order_rows]
    _items_by_order: dict[int, list] = {}
    if _order_ids:
        for _it, _svc in (
            await db.execute(
                select(OrderItem, Service)
                .join(Service, Service.id == OrderItem.service_id)
                .where(OrderItem.order_id.in_(_order_ids))
            )
        ).all():
            _items_by_order.setdefault(_it.order_id, []).append((_it, _svc))
    orders = []
    for order, customer in order_rows:
        item_rows = _items_by_order.get(order.id, [])
        orders.append(
            {
                "id": order.id,
                "customer_name": customer.name or customer.wa_id,
                "customer_phone": customer.wa_id,
                "items_text": ", ".join(
                    f"{svc.name} ×{it.qty}" for it, svc in item_rows
                ) or "—",
                "total_inr": int(Decimal(str(order.total_inr or 0))),
                "status": order.status,
                "created_at": _iso(order.created_at),
            }
        )
    return ok_body(
        {
            "items": items,
            "orders": orders,
            "total": int(total),
            "hot_count": int((
                await db.execute(
                    select(func.count(Lead.id))
                    .join(Customer, Customer.id == Lead.customer_id)
                    .where(
                        Customer.business_id == ctx.biz.id,
                        Lead.score == "hot",
                        Lead.stage.in_(["new", "contacted"]),
                        Lead.customer_id.notin_(test_customer_ids()),
                    )
                )
            ).scalar_one()),
            "orders_has_more": len(order_rows) >= 30,
            "limit": lim,
            "offset": off,
            "has_more": off + len(items) < int(total),
        }
    )


# ---------------------------------------------------------- Step 4 write
# Web dashboard wale hi write action, wahi niyam, wahi asal logic
# reuse (dashboard.py bookings_status / bookings_undo_complete /
# bookings_reschedule / approvals_decide / notifications routes).
# business_id hamesha token se; doosre business ki row 404.
# Galat haalat par saaf code wala error — app usi code se apni
# bhasha me message dikhati hai, galat mapping kahin nahi.
# Schema badlav nahi — koi nayi table/column nahi, isliye
# cloud-migrate nahi lagega.

class BookingStatusRequest(BaseModel):
    status: str = Field(max_length=20)


class RescheduleRequest(BaseModel):
    new_date: str = Field(max_length=10)
    new_time: str = Field(max_length=8)


class ApprovalDecideRequest(BaseModel):
    decision: str = Field(max_length=20)
    confirm_high_discount: bool = False


async def _own_booking(
    db: AsyncSession, business_id: int, booking_id: int
) -> Appointment:
    appt = (
        await db.execute(
            select(Appointment).where(
                Appointment.id == booking_id,
                Appointment.business_id == business_id,
            )
        )
    ).scalar_one_or_none()
    if appt is None:
        # Doosre business ki booking bhi 404 — existence leak nahi.
        raise MobileError(404, "not_found", "Booking nahi mili.")
    return appt


async def _booking_item(
    db: AsyncSession, business_id: int, booking_id: int
) -> dict[str, Any]:
    row = (
        await db.execute(
            _booking_query(business_id).where(Appointment.id == booking_id)
        )
    ).first()
    if row is None:
        raise MobileError(404, "not_found", "Booking nahi mili.")
    appt, customer, service, staff = row
    return _booking_shape(appt, customer, service, staff)


@router.post("/bookings/{booking_id}/status")
async def mobile_booking_status(
    booking_id: int,
    body: BookingStatusRequest,
    ctx: MobileContext = Depends(require_mobile_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Complete/Cancel/No-show — dashboard bookings_status wale
    transition niyam: sirf confirmed se aage badhega. Wahi status
    dobara bhejo to idempotent safalta (double-tap par error
    nahi); band ho chuki booking par doosra action 409."""
    status = (body.status or "").strip()
    if status not in ("completed", "cancelled", "no_show"):
        raise MobileError(422, "validation_error", "Status sahi nahi hai.")
    appt = await _own_booking(db, ctx.biz.id, booking_id)
    if appt.status == status:
        item = await _booking_item(db, ctx.biz.id, booking_id)
        return ok_body({"booking": item, "already": True})
    if appt.status != "confirmed":
        raise MobileError(
            409, "conflict",
            f"Ye booking pehle hi {appt.status} hai.",
        )
    from app.services.audit2_guards import future_done_blocked
    _blocked = future_done_blocked(appt.starts_at, status)
    if _blocked:
        raise MobileError(409, "future_booking", _blocked)
    # Audit-fix race: conditional UPDATE — do saath request me
    # sirf ek jeetega, doosra saaf 409/idempotent jawab payega.
    result = await db.execute(
        update(Appointment)
        .where(
            Appointment.id == booking_id,
            Appointment.business_id == ctx.biz.id,
            Appointment.status == "confirmed",
        )
        .values(status=status)
    )
    await db.commit()
    if not result.rowcount:
        fresh = await _own_booking(db, ctx.biz.id, booking_id)
        if fresh.status == status:
            item = await _booking_item(db, ctx.biz.id, booking_id)
            return ok_body({"booking": item, "already": True})
        raise MobileError(
            409, "conflict", f"Ye booking pehle hi {fresh.status} hai.")
    await db.refresh(appt)
    if status != "cancelled":
        try:
            from app.services.delivery import kick_delivery
            from app.services.google_connect import queue_google_sync

            if await queue_google_sync(db, int(appt.id)):
                kick_delivery()
        except Exception as exc:
            print(f"google sync hook fail mobile status "
                  f"{type(exc).__name__}", flush=True)
    if status == "cancelled":
        # Dashboard cancel wala hi Sheet/Calendar sync hook.
        # Best-effort — cancel pakka hai, sync retry queue se hoga.
        try:
            from app.services.delivery import enqueue_n8n_booking_event

            await enqueue_n8n_booking_event(
                db, int(appt.id), event="booking_cancelled")
        except Exception as exc:
            print(f"n8n sync hook fail mobile cancel "
                  f"{type(exc).__name__}", flush=True)
    item = await _booking_item(db, ctx.biz.id, booking_id)
    return ok_body({"booking": item, "already": False})


@router.post("/bookings/{booking_id}/undo-complete")
async def mobile_booking_undo_complete(
    booking_id: int,
    ctx: MobileContext = Depends(require_mobile_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Dashboard A-BK1 wala hi niyam: Done galti se dab gaya ho to
    15 minute ke andar wapas confirmed, uske baad saaf mana."""
    appt = await _own_booking(db, ctx.biz.id, booking_id)
    if appt.status != "completed":
        raise MobileError(409, "conflict", "Undo nahi ho saka.")
    updated = appt.updated_at
    if updated is not None and updated.tzinfo is None:
        updated = updated.replace(tzinfo=timezone.utc)
    if updated is None or _now() - updated > timedelta(minutes=15):
        raise MobileError(
            409, "undo_expired", "Undo ka samay beet gaya (15 minute).")
    result = await db.execute(
        update(Appointment)
        .where(
            Appointment.id == booking_id,
            Appointment.business_id == ctx.biz.id,
            Appointment.status == "completed",
            Appointment.updated_at >= _now() - timedelta(minutes=15),
        )
        .values(status="confirmed")
    )
    await db.commit()
    if not result.rowcount:
        raise MobileError(409, "conflict", "Undo nahi ho saka.")
    await db.refresh(appt)
    try:
        from app.services.delivery import kick_delivery
        from app.services.google_connect import queue_google_sync

        if await queue_google_sync(db, int(appt.id)):
            kick_delivery()
    except Exception as exc:
        print(f"google sync hook fail mobile undo "
              f"{type(exc).__name__}", flush=True)
    item = await _booking_item(db, ctx.biz.id, booking_id)
    return ok_body({"booking": item})


@router.post("/bookings/{booking_id}/reschedule")
async def mobile_booking_reschedule(
    booking_id: int,
    body: RescheduleRequest,
    ctx: MobileContext = Depends(require_mobile_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Time badlo — dashboard bookings_reschedule wala hi asal
    engine (reschedule_appointment_detailed: slot validation +
    atomic move). Bhara/band/break/bahar wala slot nahi milega,
    booking wahi rahegi, saaf code wala error milega."""
    from app.services.booking import (
        BookingError,
        HorizonExceededError,
        PastDateError,
        SlotTakenError,
        reschedule_appointment_detailed,
    )

    appt = await _own_booking(db, ctx.biz.id, booking_id)
    try:
        target_date = date.fromisoformat((body.new_date or "").strip())
        hh, mm = (body.new_time or "").strip().split(":")[:2]
        target_time = time(int(hh), int(mm))
    except (ValueError, TypeError):
        raise MobileError(
            422, "validation_error", "Date aur time sahi chuno."
        ) from None
    tz = ZoneInfo(ctx.biz.timezone or "Asia/Kolkata")
    new_starts_at = datetime.combine(target_date, target_time, tzinfo=tz)
    try:
        moved, meta = await reschedule_appointment_detailed(
            db,
            business_id=ctx.biz.id,
            customer_id=appt.customer_id,
            appointment_id=appt.id,
            new_starts_at=new_starts_at,
            now=datetime.now(tz),
        )
    except SlotTakenError:
        raise MobileError(
            409, "slot_taken",
            "Ye time pehle se bhara hai — doosra time chuno.",
        ) from None
    except PastDateError:
        raise MobileError(
            422, "past_date",
            "Ye samay beet gaya hai — aane wala time chuno.",
        ) from None
    except HorizonExceededError:
        raise MobileError(
            422, "horizon_exceeded",
            "Itni door ki booking abhi nahi hoti — nazdeek ka din chuno.",
        ) from None
    except BookingError as exc:
        raw = str(exc).lower()
        if "only confirmed" in raw:
            raise MobileError(
                409, "conflict",
                "Sirf confirmed booking ka time badal sakta hai.",
            ) from None
        if "closed" in raw:
            code, msg = "closed_day", "Us din band hai — doosra din chuno."
        elif "break" in raw:
            code, msg = (
                "staff_break",
                "Ye samay staff ke break me hai — doosra time chuno.",
            )
        elif "outside working hours" in raw:
            code, msg = (
                "outside_hours",
                "Ye samay khulne ke samay ke bahar hai — doosra time chuno.",
            )
        else:
            code, msg = (
                "reschedule_failed",
                "Time nahi badla — doosra time chuno.",
            )
        raise MobileError(422, code, msg) from None
    item = await _booking_item(db, ctx.biz.id, int(moved.id))
    return ok_body({"booking": item, "noop": bool(meta.get("noop"))})


@router.post("/approvals/{approval_id}/decide")
async def mobile_approval_decide(
    approval_id: int,
    body: ApprovalDecideRequest,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
    sender: Any = Depends(get_admin_wa_sender),
) -> Any:
    """Approve/Reject — dashboard approvals_decide wali hi asal
    logic (app.api.admin.decide_approval): owner-only, apne
    business ki approval, expired/decided par 409, 50% se zyada
    discount par extra confirm lazmi, faisle ke baad customer ko
    WhatsApp jawab wahi raaste se. Amount client nahi badal sakta."""
    from app.api.admin import ApprovalDecision, decide_approval

    if body.decision not in ("approved", "rejected"):
        raise MobileError(422, "validation_error", "Galat faisla.")
    try:
        result = await decide_approval(
            approval_id,
            payload=ApprovalDecision(
                decision=body.decision,
                confirm_high_discount=bool(body.confirm_high_discount),
            ),
            admin=ctx.admin,
            db=db,
            sender=sender,
        )
    except HTTPException as exc:
        detail = (
            exc.detail if isinstance(exc.detail, str)
            else "Approval decide nahi hua."
        )
        code = {
            400: "high_discount_confirm_required",
            403: "forbidden",
            404: "not_found",
            409: "conflict",
        }.get(exc.status_code, "server_error")
        raise MobileError(exc.status_code, code, detail) from None
    return ok_body(
        {
            "decision": body.decision,
            "customer_message_sent": bool(
                result.get("customer_message_sent")),
            "note": result.get("note"),
            "pending_count": await _pending_approvals_count(db, ctx.biz.id),
        }
    )


@router.post("/notifications/{notification_id}/read")
async def mobile_notification_read(
    notification_id: int,
    ctx: MobileContext = Depends(require_mobile_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Web par notification dabane se padha mark hota hai
    (dashboard notification_read) — wahi yahan. Sirf apni
    notification; doosre ki id par 404, koi leak nahi.
    Dobara dabana idempotent hai."""
    notif = (
        await db.execute(
            select(Notification).where(
                Notification.id == notification_id,
                Notification.admin_user_id == ctx.admin.id,
                Notification.business_id == ctx.biz.id,
            )
        )
    ).scalar_one_or_none()
    if notif is None:
        raise MobileError(404, "not_found", "Notification nahi mili.")
    now = _now()
    if notif.read_at is None:
        notif.read_at = now
    if notif.seen_at is None:
        notif.seen_at = now
    await db.commit()
    return ok_body(
        {"unread_count": await _unread_count(db, ctx.admin.id)})


@router.post("/notifications/clear-all")
async def mobile_notifications_clear_all(
    ctx: MobileContext = Depends(require_mobile_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Dashboard Q65 wala hi sach: is admin + is business ki
    notification rows asal me delete. Doosre ki kabhi nahi udti."""
    result = await db.execute(
        delete(Notification).where(
            Notification.admin_user_id == ctx.admin.id,
            Notification.business_id == ctx.biz.id,
        )
    )
    await db.commit()
    return ok_body({"cleared": result.rowcount or 0, "unread_count": 0})


# ---------------------------------------------------------------- More screens
# Web More menu ke saare screens ka asal data/action (dashboard.py +
# templates se hu-bahu): Handoffs, Services & Price, Documents +
# price draft, Report, Evals, Security, Test Chat, Settings,
# Setup review (onboarding wizard).
#
# Gate: roz ka kaam team (staff) ko bhi — Handoffs, Test Chat
# (web jaisa, har login wale admin ke liye) require_mobile_admin
# par hain. Baaki sab badlav owner-only (require_mobile_owner):
# Services & Price, Documents + price draft, Report, Evals,
# Security, Settings, Setup review. Team login khul gaya hai,
# isliye ye gate hi asal rok hai. Test Chat ka clear/failed-
# resend web me owner-gated hai (dashboard chat_retry_message
# _owner_gate), isliye wahi rakha.
# business_id hamesha token se; doosre business ki row 404.
# Schema badlav nahi — koi nayi table/column nahi.


def _dash():
    """Dashboard ke web-match helpers (labels/format ka ek hi sach).

    Lazy import: mobile.py dashboard.py ko top par nahi kheenchta,
    taaki router load order kabhi cycle na bane.
    """
    from app.api import dashboard as _dashboard

    return _dashboard


def _http_to_mobile(exc: HTTPException, fallback: str) -> MobileError:
    """Admin logic ke HTTPException ko mobile error shape me badlo."""
    detail = exc.detail
    code = {
        400: "validation_error",
        401: "token_invalid",
        403: "forbidden",
        404: "not_found",
        409: "conflict",
        422: "validation_error",
        429: "rate_limited",
    }.get(exc.status_code, "server_error")
    if isinstance(detail, dict):
        err = detail.get("error") or {}
        if err.get("code") == "WINDOW_CLOSED":
            code = "window_closed"
        message = str(err.get("message") or fallback)
    elif isinstance(detail, str) and detail:
        message = detail
    else:
        message = fallback
    return MobileError(exc.status_code, code, message)


def _jsonable(value: Any) -> Any:
    """Decimal/datetime wale web dict ko JSON-safe banao (value wahi)."""
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, datetime):
        return _iso(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return value


# ---------------------------------------------------------------- Handoffs

class HandoffReplyBody(BaseModel):
    message: str = Field(min_length=1, max_length=2000)


class HandoffResolveBody(BaseModel):
    resolution_note: str | None = Field(default=None, max_length=500)


async def _handoff_rows(db: AsyncSession, business_id: int,
                        *, limit: int = 50, offset: int = 0):
    return (
        await db.execute(
            select(Handoff, Conversation, Customer)
            .join(Conversation, Conversation.id == Handoff.conversation_id)
            .join(Customer, Customer.id == Conversation.customer_id)
            .where(
                Customer.business_id == business_id,
                Handoff.status == "open",
                Conversation.is_test.is_not(True),  # F-5: test chat bahar
            )
            .order_by(Handoff.created_at.desc(), Handoff.id.desc())
            .limit(limit)
            .offset(offset)
        )
    ).all()


async def _handoff_messages_batch(
    db: AsyncSession, conv_ids: list[int], *, per_conv: int = 5
) -> dict[int, list[Message]]:
    """Audit-fix N+1: har conversation ke aakhri N message ek
    window-function query me (per-handoff query band)."""
    if not conv_ids:
        return {}
    rn = func.row_number().over(
        partition_by=Message.conversation_id,
        order_by=(Message.created_at.desc(), Message.id.desc()),
    ).label("rn")
    subq = (
        select(Message.id.label("mid"), rn)
        .where(Message.conversation_id.in_(conv_ids))
        .subquery()
    )
    rows = (
        await db.execute(
            select(Message)
            .join(subq, subq.c.mid == Message.id)
            .where(subq.c.rn <= per_conv)
            .order_by(Message.created_at.desc(), Message.id.desc())
        )
    ).scalars().all()
    grouped: dict[int, list[Message]] = {}
    for m in rows:
        grouped.setdefault(m.conversation_id, []).append(m)
    return grouped


async def _handoff_shape(
    db: AsyncSession, ctx: MobileContext, h: Handoff,
    conv: Conversation, cust: Customer, *, message_limit: int = 5,
    prefetched_messages: list[Message] | None = None,
) -> dict[str, Any]:
    dash = _dash()
    tz = ZoneInfo(ctx.biz.timezone or "Asia/Kolkata")
    if prefetched_messages is not None:
        msg_rows = prefetched_messages[:message_limit]
    else:
        msg_rows = (
            await db.execute(
                select(Message)
                .where(Message.conversation_id == conv.id)
                .order_by(Message.created_at.desc(), Message.id.desc())
                .limit(message_limit)
            )
        ).scalars().all()
    messages = [
        {
            "id": m.id,
            "direction": m.direction,
            "tone": "in" if m.direction == "in" else "out",
            "body": (m.body or f"[{m.type}]")[:300],
            "when": dash._fmt_dt(m.created_at, tz, ctx.admin),
            "created_at": _iso(m.created_at),
            "status": m.status,
            "failed": m.direction == "out" and m.status == "failed",
        }
        for m in reversed(msg_rows)
    ]
    created = h.created_at
    if created is not None and created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    ini, ini_class = dash._ini(cust.name or cust.wa_id)
    return {
        "id": h.id,
        "conversation_id": conv.id,
        "customer_id": cust.id,
        "ini": ini,
        "ini_class": ini_class,
        "customer_name": dash._title_name(cust.name or cust.wa_id),
        # Poora number app me dikhega (Prakash, 27 Dec faisla);
        # query business_id se bandhi hai, leak nahi hoga.
        "customer_phone": cust.wa_id,
        "customer_wa_id": cust.wa_id,
        "reason": h.reason,
        "summary": h.summary or "",
        "status": h.status,
        "wait_minutes": max(
            0,
            int((_now() - created).total_seconds() // 60)
            if created is not None else 0,
        ),
        "when": dash._fmt_dt(h.created_at, tz, ctx.admin),
        "when_rel": dash._rel_time(h.created_at, tz, ctx.admin),
        "created_at": _iso(h.created_at),
        "messages": messages,
    }


@router.get("/handoffs")
async def mobile_handoffs(
    limit: int | None = None,
    offset: int | None = None,
    ctx: MobileContext = Depends(require_mobile_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Web Handoffs page: sirf open, naya pehle, har card ke saath
    aakhri 5 message. Audit-fix: pagination + has_more pakka."""
    lim, off = clamp_pagination(limit, offset, default_limit=50,
                                max_limit=100)
    total = int((
        await db.execute(
            select(func.count(Handoff.id))
            .join(Conversation, Conversation.id == Handoff.conversation_id)
            .join(Customer, Customer.id == Conversation.customer_id)
            .where(
                Customer.business_id == ctx.biz.id,
                Handoff.status == "open",
                Conversation.is_test.is_not(True),
            )
        )
    ).scalar_one())
    rows = await _handoff_rows(db, ctx.biz.id, limit=lim, offset=off)
    batch = await _handoff_messages_batch(
        db, [conv.id for _h, conv, _c in rows])
    items = [
        await _handoff_shape(
            db, ctx, h, conv, cust,
            prefetched_messages=batch.get(conv.id, []))
        for h, conv, cust in rows
    ]
    return ok_body({
        "items": items, "total": total, "open_count": total,
        "limit": lim, "offset": off,
        "has_more": off + len(items) < total,
    })


@router.get("/handoffs/{handoff_id}")
async def mobile_handoff_detail(
    handoff_id: int,
    ctx: MobileContext = Depends(require_mobile_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Ek handoff ki customer chat (aakhri 50 message). Doosre
    business / test-chat ka handoff 404 — existence leak nahi."""
    row = (
        await db.execute(
            select(Handoff, Conversation, Customer)
            .join(Conversation, Conversation.id == Handoff.conversation_id)
            .join(Customer, Customer.id == Conversation.customer_id)
            .where(
                Handoff.id == handoff_id,
                Customer.business_id == ctx.biz.id,
                Conversation.is_test.is_not(True),
            )
        )
    ).first()
    if row is None:
        raise MobileError(404, "not_found", "Handoff nahi mila.")
    h, conv, cust = row
    item = await _handoff_shape(db, ctx, h, conv, cust, message_limit=50)
    item["resolution_note"] = h.resolution_note
    item["resolved_at"] = _iso(h.resolved_at)
    return ok_body({"handoff": item})


@router.post("/handoffs/{handoff_id}/reply")
async def mobile_handoff_reply(
    handoff_id: int,
    body: HandoffReplyBody,
    ctx: MobileContext = Depends(require_mobile_admin),
    db: AsyncSession = Depends(get_db),
    sender: Any = Depends(get_admin_wa_sender),
) -> Any:
    """Customer ko asal WhatsApp jawab — web wala hi raasta
    (admin.reply_handoff: 24h window check + send + Message save).
    Sender dependency se aata hai; test me mock override hoga,
    asal Meta test me kabhi nahi chhuega."""
    from app.api.admin import HandoffReplyRequest, reply_handoff

    message = body.message.strip()
    if not message:
        raise MobileError(422, "validation_error", "Message likho.")
    try:
        result = await reply_handoff(
            handoff_id,
            payload=HandoffReplyRequest(message=message),
            idempotency_key=None,
            admin=ctx.admin,
            db=db,
            sender=sender,
        )
    except HTTPException as exc:
        raise _http_to_mobile(exc, "Jawab nahi gaya.") from None
    return ok_body({
        "status": result.get("status", "sent"),
        "body": message,
        "wa_message_id": result.get("wa_message_id"),
        "sent_at": result.get("sent_at"),
    })


@router.post("/handoffs/{handoff_id}/resolve")
async def mobile_handoff_resolve(
    handoff_id: int,
    body: HandoffResolveBody | None = None,
    ctx: MobileContext = Depends(require_mobile_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Resolve — web wala hi logic (admin.resolve_handoff: status
    resolved, bot wapas, ruke hue message requeue)."""
    from app.api.admin import HandoffResolveRequest, resolve_handoff

    note = ((body.resolution_note if body else None) or "").strip() \
        or "Resolved from dashboard"
    try:
        result = await resolve_handoff(
            handoff_id,
            payload=HandoffResolveRequest(resolution_note=note),
            admin=ctx.admin,
            db=db,
        )
    except HTTPException as exc:
        raise _http_to_mobile(exc, "Handoff nahi mila.") from None
    open_total = int((
        await db.execute(
            select(func.count(Handoff.id))
            .join(Conversation, Conversation.id == Handoff.conversation_id)
            .join(Customer, Customer.id == Conversation.customer_id)
            .where(
                Customer.business_id == ctx.biz.id,
                Handoff.status == "open",
                Conversation.is_test.is_not(True),
            )
        )
    ).scalar_one())
    return ok_body({
        "id": result.get("id", handoff_id),
        "status": result.get("status", "resolved"),
        "resolved_at": result.get("resolved_at"),
        "resolution_note": result.get("resolution_note", note),
        "requeued_jobs": int(result.get("requeued_jobs") or 0),
        "open_count": open_total,
    })


# ---------------------------------------------------------------- Services

class ServiceCreateBody(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    price_inr: Decimal = Field(ge=0, le=Decimal("10000000"))
    duration_min: int | None = Field(default=None, ge=1, le=1440)
    unit_label: str | None = Field(default=None, max_length=40)
    confirm_sane: bool = False


class ServiceUpdateBody(BaseModel):
    name: str | None = Field(default=None, max_length=80)
    price_inr: Decimal | None = Field(
        default=None, ge=0, le=Decimal("10000000"))
    duration_min: int | None = Field(default=None, ge=1, le=1440)
    unit_label: str | None = Field(default=None, max_length=40)
    confirm_sane: bool = False


class ServiceToggleBody(BaseModel):
    active: bool | None = None


async def _services_payload(
    db: AsyncSession, ctx: MobileContext
) -> dict[str, Any]:
    """Web Services page wala hi data (dashboard services_page)."""
    dash = _dash()
    from app.api.dashboard_q60 import mapping_state

    await db.refresh(ctx.biz)
    await db.refresh(ctx.admin)

    rows = (
        await db.execute(
            select(Service)
            .where(Service.business_id == ctx.biz.id,
                   Service.status == "live")
            .order_by(Service.id)
        )
    ).scalars().all()
    staff_rows = (
        await db.execute(
            select(Staff).where(Staff.business_id == ctx.biz.id)
            .order_by(Staff.id)
        )
    ).scalars().all()
    staff = [
        {
            "id": s.id,
            "name": s.name,
            "ini": dash._ini(s.name)[0],
            "ini_class": dash._ini(s.name)[1],
            "state_label": dash._msg(ctx.admin, "settings.staff_active")
            if s.active else dash._msg(ctx.admin, "settings.staff_inactive"),
            "active": s.active,
            "working_hours": s.working_hours or {},
        }
        for s in staff_rows
    ]
    staff_by_id = {s.id: s for s in staff_rows if s.active}
    mapping_rows = (
        await db.execute(
            select(StaffService).where(
                StaffService.staff_id.in_([s.id for s in staff_rows] or [0])
            )
        )
    ).scalars().all()
    chips_by_service: dict[int, list[dict[str, Any]]] = {}
    for m in mapping_rows:
        member = staff_by_id.get(m.staff_id)
        if member is not None:
            chips_by_service.setdefault(m.service_id, []).append(
                {"id": member.id, "name": member.name})
    items = []
    for idx, s in enumerate(rows):
        _icon, sic = dash._service_icon(s.name, idx)
        price = Decimal(str(s.price_inr))
        offer = (Decimal(str(s.offer_price_inr))
                 if s.offer_price_inr is not None else None)
        effective = offer if offer is not None else price
        chips = sorted(chips_by_service.get(s.id, []),
                       key=lambda c: c["id"])
        items.append({
            "id": s.id,
            "name": s.name,
            "sic_class": sic,
            "duration_min": s.duration_min,
            "duration_label": (
                s.unit_label
                or (f"{s.duration_min} min" if s.duration_min else "—")),
            "unit_label": s.unit_label,
            "price_inr": f"{price:.2f}",
            "price_value": (
                str(int(price)) if price == price.to_integral_value()
                else f"{price:.2f}"),
            "price_display": dash._money(price),
            "offer_price_inr": f"{offer:.2f}" if offer is not None else None,
            "offer_display": dash._money(offer) if offer is not None else None,
            "effective_price_inr": f"{effective:.2f}",
            "effective_display": dash._money(effective),
            "price_is_free": price == 0,
            "offer_is_free": offer is not None and offer == 0,
            "effective_is_free": effective == 0,
            "offer_savings": (
                dash._money(price - effective)
                if offer is not None and price > effective else None),
            "active": s.active,
            "status": s.status,
            "staff_chips": chips,
            "staff_all": mapping_state([c["id"] for c in chips]) == "all",
        })
    return {
        "items": items,
        "total": len(items),
        "staff": staff,
        "biz_type": ctx.biz.type or "salon",
        "tpl": dash._tpl(ctx.biz),
        "is_owner": True,
    }


async def _own_service(
    db: AsyncSession, business_id: int, service_id: int
) -> Service:
    svc = (
        await db.execute(
            select(Service).where(
                Service.id == service_id,
                Service.business_id == business_id,
                Service.status == "live",
            )
        )
    ).scalar_one_or_none()
    if svc is None:
        raise MobileError(404, "not_found", "Service nahi mili.")
    return svc


@router.get("/services")
async def mobile_services(
    ctx: MobileContext = Depends(require_mobile_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Services & Price list — team sirf padh sakta hai (app me
    read-only price list), badlav owner-only hai. Price truth
    services table hi hai."""
    return ok_body(await _services_payload(db, ctx))


@router.post("/services")
async def mobile_service_create(
    body: ServiceCreateBody,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Nayi service/item — web create form wala hi niyam
    (dashboard service_create_ui)."""
    name = body.name.strip()
    if not name or body.price_inr < 0:
        raise MobileError(422, "validation_error",
                          "Naam aur price sahi bharo.")
    is_kirana = (ctx.biz.type or "salon") == "kirana"
    duration = body.duration_min
    if not is_kirana:
        if duration is None:
            duration = 30
        if duration <= 0:
            raise MobileError(422, "validation_error",
                              "Duration 0 se bada rakho.")
    from app.services.audit2_guards import (
        duplicate_live_service, sane_service_warning)
    _dup = await duplicate_live_service(db, ctx.biz.id, name)
    if _dup is not None:
        raise MobileError(409, "duplicate_service",
                          f"{_dup.name} pehle se hai — duplicate "
                          "service nahi banegi.")
    _sane = sane_service_warning(
        name, body.price_inr, None if is_kirana else duration)
    if _sane and not body.confirm_sane:
        raise MobileError(409, "sane_warning", _sane)
    svc = Service(
        business_id=ctx.biz.id,
        name=name[:80],
        duration_min=None if is_kirana else duration,
        unit_label=((body.unit_label or "").strip()[:40] or None)
        if is_kirana else None,
        price_inr=body.price_inr,
        status="live",
        active=True,
    )
    db.add(svc)
    try:
        await db.commit()
    except IntegrityError:
        # Audit-2 race: upar wala duplicate check aur commit ke
        # beech doosra create jeet gaya — unique index ka
        # IntegrityError 500 nahi, wahi saaf 409 jayega.
        await db.rollback()
        raise MobileError(409, "duplicate_service",
                          f"{name} pehle se hai — duplicate "
                          "service nahi banegi.") from None
    await db.refresh(svc)
    payload = await _services_payload(db, ctx)
    created = next((i for i in payload["items"] if i["id"] == svc.id), None)
    return ok_body({"service": created, "items": payload["items"],
                    "total": payload["total"]})


@router.post("/services/{service_id}/update")
async def mobile_service_update(
    service_id: int,
    body: ServiceUpdateBody,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Naam/price/duration (kirana: unit) badlo — web pencil
    editor wala hi niyam (dashboard service_update_price).
    Offer naye price se bada/barabar ho jaye to offer saaf."""
    svc = await _own_service(db, ctx.biz.id, service_id)
    from app.services.audit2_guards import (
        duplicate_live_service, sane_service_warning)
    if body.name is not None and body.name.strip():
        _dup = await duplicate_live_service(
            db, ctx.biz.id, body.name.strip(), exclude_id=svc.id)
        if _dup is not None:
            raise MobileError(409, "duplicate_service",
                              f"{_dup.name} pehle se hai — "
                              "duplicate naam nahi hoga.")
        svc.name = body.name.strip()[:80]
    _sane = sane_service_warning(
        svc.name,
        body.price_inr if body.price_inr is not None else svc.price_inr,
        body.duration_min if body.duration_min is not None
        else svc.duration_min)
    if _sane and not body.confirm_sane and (
            body.price_inr is not None or body.duration_min is not None):
        raise MobileError(409, "sane_warning", _sane)
    is_kirana = (ctx.biz.type or "salon") == "kirana"
    if is_kirana:
        if body.unit_label is not None:
            svc.unit_label = body.unit_label.strip()[:40] or None
    elif body.duration_min is not None:
        if body.duration_min < 5 or body.duration_min > 600:
            raise MobileError(
                422, "validation_error",
                "Time 5 se 600 minute ke beech rakho.")
        svc.duration_min = body.duration_min
    if body.price_inr is not None:
        if body.price_inr < 0:
            raise MobileError(422, "validation_error",
                              "Price 0 se kam nahi hoga.")
        svc.price_inr = body.price_inr
        if (svc.offer_price_inr is not None
                and Decimal(str(svc.offer_price_inr)) >= body.price_inr):
            svc.offer_price_inr = None
    _svc_name = svc.name
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise MobileError(409, "duplicate_service",
                          f"{_svc_name} pehle se hai — "
                          "duplicate naam nahi hoga.") from None
    payload = await _services_payload(db, ctx)
    updated = next((i for i in payload["items"] if i["id"] == service_id), None)
    return ok_body({"service": updated, "items": payload["items"],
                    "total": payload["total"]})


@router.post("/services/{service_id}/toggle")
async def mobile_service_toggle(
    service_id: int,
    body: ServiceToggleBody | None = None,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """On/off switch — audit-fix: active explicit lazmi hai.
    Retry par ulta flip nahi hoga; wahi desired state dobara
    bhejne par wahi result (idempotent). App ko active bhejna
    hoga (contract report me likha hai)."""
    if body is None or body.active is None:
        raise MobileError(
            422, "validation_error",
            "active true/false bhejo — switch ki haalat saaf rakho.")
    svc = await _own_service(db, ctx.biz.id, service_id)
    svc.active = bool(body.active)
    await db.commit()
    payload = await _services_payload(db, ctx)
    updated = next((i for i in payload["items"] if i["id"] == service_id), None)
    return ok_body({"service": updated, "items": payload["items"],
                    "total": payload["total"]})


# ---------------------------------------------------------------- Documents

_DOC_SIC = {"price_list": "teal", "policy": "amber",
            "faq": "sky", "menu": "azure"}


async def _document_shape(
    db: AsyncSession, ctx: MobileContext, d: Document
) -> dict[str, Any]:
    """Web Documents row wala hi shape (dashboard documents_page)."""
    dash = _dash()
    from app.services.price_draft import draft_panel_data

    # Audit-fix N+1: har doc par 3 refresh band — caller ek baar
    # refresh karta hai, doc row taaza query se aayi hai.
    tz = ZoneInfo(ctx.biz.timezone or "Asia/Kolkata")

    def _status_line() -> str:
        if d.kind == "price_list" and d.status == "pending_index":
            return dash._msg(ctx.admin, "documents.draft_pending_line")
        if d.kind == "price_list" and d.status == "indexed":
            return dash._msg(ctx.admin, "documents.draft_confirmed_msg")
        if d.status == "indexed":
            days = (datetime.now(tz).date()
                    - d.created_at.astimezone(tz).date()).days
            when = (
                dash._msg(ctx.admin, "rel.today") if days <= 0
                else dash._msg(ctx.admin, "rel.yesterday") if days == 1
                else dash._msg(ctx.admin, "rel.days_ago", n=days)
            )
            return dash._msg(ctx.admin, "documents.ready_line", when=when)
        if d.status == "pending_index":
            return dash._msg(ctx.admin, "documents.reading_line")
        if d.status == "superseded":
            return dash._msg(ctx.admin, "documents.off_line")
        if d.status == "failed":
            return dash._msg(ctx.admin, "documents.failed_line")
        return dash.DOC_KIND_LABELS.get(d.kind, d.kind)

    panel = (
        await draft_panel_data(db, ctx.biz, d)
        if d.kind == "price_list" else None
    )
    return {
        "id": d.id,
        "filename": d.filename,
        "kind": d.kind,
        "kind_label": dash.DOC_KIND_LABELS.get(d.kind, d.kind),
        "sic_class": _DOC_SIC.get(d.kind, "azure"),
        "processing": d.status == "pending_index" and d.kind != "price_list",
        "badge_variant": dash._badge(d.status)[0],
        "status": d.status,
        "status_label": dash.DOC_STATUS_LABELS.get(d.status, d.status),
        "status_line": _status_line(),
        "chunk_count": d.chunk_count,
        "size_bytes": d.size_bytes,
        "version": d.version,
        "draft": _jsonable(panel),
        "show_draft": panel is not None,
        "when": dash._fmt_dt(d.created_at, tz, ctx.admin),
        "created_at": _iso(d.created_at),
    }


async def _documents_payload(
    db: AsyncSession, ctx: MobileContext,
    *, limit: int = 50, offset: int = 0,
) -> dict[str, Any]:
    await db.refresh(ctx.biz)
    await db.refresh(ctx.admin)
    total = int((
        await db.execute(
            select(func.count(Document.id)).where(
                Document.business_id == ctx.biz.id,
                Document.status != "deleted")
        )
    ).scalar_one())
    live_count = int((
        await db.execute(
            select(func.count(Document.id)).where(
                Document.business_id == ctx.biz.id,
                Document.status.notin_(["deleted", "superseded"]))
        )
    ).scalar_one())
    docs = (
        await db.execute(
            select(Document)
            .where(Document.business_id == ctx.biz.id,
                   Document.status != "deleted")
            .order_by(Document.id.desc())
            .limit(limit)
            .offset(offset)
        )
    ).scalars().all()
    items = [await _document_shape(db, ctx, d) for d in docs]
    rollback_doc = next(
        (i["id"] for i in items
         if i["draft"] and i["draft"].get("can_rollback")),
        None,
    )
    return {
        "items": items,
        "total": total,
        "limit": limit,
        "offset": offset,
        "has_more": offset + len(items) < total,
        "live_count": live_count,
        "old_count": total - live_count,
        "can_rollback": rollback_doc is not None,
        "rollback_doc_id": rollback_doc,
        "tpl": _dash()._tpl(ctx.biz),
        "is_owner": True,
    }


async def _own_document(
    db: AsyncSession, business_id: int, doc_id: int,
    *, price_list_only: bool = False,
) -> Document:
    query = select(Document).where(
        Document.id == doc_id,
        Document.business_id == business_id,
        Document.status != "deleted",
    )
    if price_list_only:
        query = query.where(Document.kind == "price_list")
    doc = (await db.execute(query)).scalar_one_or_none()
    if doc is None:
        raise MobileError(404, "not_found", "Document nahi mila.")
    return doc


async def _latest_price_doc(
    db: AsyncSession, business_id: int
) -> Document | None:
    return (
        await db.execute(
            select(Document)
            .where(
                Document.business_id == business_id,
                Document.kind == "price_list",
                Document.status != "deleted",
            )
            .order_by(Document.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


@router.get("/documents")
async def mobile_documents(
    limit: int | None = None,
    offset: int | None = None,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Web Documents page: live + purane version, price-list ke
    neeche draft panel. Audit-fix: pagination + has_more."""
    lim, off = clamp_pagination(limit, offset, default_limit=50,
                                max_limit=100)
    return ok_body(await _documents_payload(db, ctx, limit=lim, offset=off))


@router.post("/documents/upload")
async def mobile_document_upload(
    request: Request,
    file: UploadFile = File(...),
    kind: str = Form(default=""),
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
    qdrant: Any = Depends(get_doc_qdrant),
    embedder: Any = Depends(get_doc_embedder),
) -> Any:
    """PDF upload — web wala hi flow/validation
    (dashboard documents_upload_ui + admin.upload_document:
    10 MB cap, kind guess, price-list par draft banta hai,
    price Confirm se pehle live nahi hota)."""
    dash = _dash()
    from app.api.admin import upload_document

    if kind not in dash.DOC_KIND_LABELS:
        kind = dash._guess_doc_kind(file.filename or "")
    # Audit-fix: file.size par bharosa nahi — admin.upload_document
    # stream padhkar 10 MB cap asal bytes par lagata hai.
    try:
        result = await upload_document(
            request=request,
            file=file,
            kind=kind,  # type: ignore[arg-type]
            admin=ctx.admin,
            db=db,
            qdrant=qdrant,
            embedder=embedder,
        )
    except HTTPException as exc:
        raise _http_to_mobile(exc, "Upload nahi hua.") from None
    # Onboarding Step 2 ka DB saboot — web wala hi niyam.
    if result.get("status") in ("pending_index", "indexed") and (
        ctx.biz.onboarding_status or "pending"
    ) in ("pending", "type_chosen"):
        ctx.biz.onboarding_status = "price_list_uploaded"
        await db.commit()
    doc = await db.get(Document, int(result["id"]))
    shape = await _document_shape(db, ctx, doc) if doc is not None else None
    return ok_body({
        "document": shape,
        "result": _jsonable(result),
        "draft": shape["draft"] if shape else None,
    })


@router.post("/documents/{doc_id}/delete")
async def mobile_document_delete(
    doc_id: int,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
    qdrant: Any = Depends(get_doc_qdrant),
) -> Any:
    """Asal delete — web trash button wala hi logic
    (dashboard documents_delete_ui: draft rows band, rollback
    saaf, status deleted, vectors saaf). Doosre business ka
    doc 404."""
    from app.services.price_draft import (
        clear_rollback_if_doc,
        delete_draft_rows_for_document,
    )

    doc = await _own_document(db, ctx.biz.id, doc_id)
    await delete_draft_rows_for_document(db, doc)
    clear_rollback_if_doc(ctx.biz, doc.id)
    had_chunks = bool(doc.chunk_count)
    embedding_model = doc.embedding_model
    doc.status = "deleted"
    await db.commit()
    vectors_cleared = True
    if had_chunks:
        try:
            from app.rag.ingest import collection_name, delete_document_vectors

            col = collection_name(embedding_model, get_settings().embed_dim)
            delete_document_vectors(
                qdrant, col_name=col, business_id=ctx.biz.id, doc_id=doc_id)
        except Exception:
            # Status deleted hai — list/jawab se bahar; vector saaf
            # fail ho to sach bolenge, aadha daava nahi (web jaisa).
            vectors_cleared = False
    return ok_body({
        "deleted": True,
        "id": doc_id,
        "vectors_cleared": vectors_cleared,
        "message": (
            _dash()._msg(ctx.admin, "documents.deleted_msg")
            if vectors_cleared
            else "Document hat to gaya par AI ki yaad saaf nahi hui, "
                 "dobara try karo"
        ),
    })


# ------------------------------------------------------- Price-list draft
# Web draft panel ke action: Confirm / Rollback / Discard /
# row edit / row delete. Do raaste hain: doc_id wala
# (/documents/{id}/draft/...) aur sabse naye price-list doc wala
# (/documents/draft/...) — dono ek hi asal logic chalate hain.

class DraftRowEditBody(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    price_inr: Decimal = Field(ge=0, le=Decimal("10000000"))
    duration_min: int | None = None


async def _draft_payload(
    db: AsyncSession, ctx: MobileContext, doc: Document | None
) -> dict[str, Any]:
    from app.services.price_draft import draft_panel_data

    await db.refresh(ctx.biz)
    await db.refresh(ctx.admin)
    if doc is not None:
        await db.refresh(doc)
    if doc is None:
        return {"doc_id": None, "draft": None, "document": None}
    panel = await draft_panel_data(db, ctx.biz, doc)
    return {
        "doc_id": doc.id,
        "draft": _jsonable(panel),
        "document": await _document_shape(db, ctx, doc),
    }


@router.get("/documents/draft")
async def mobile_document_draft(
    doc_id: int | None = None,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Price draft panel ka asal data. doc_id na aaye to sabse
    naya price-list doc (onboarding Step 3 wala hi sach)."""
    if doc_id is not None:
        doc = await _own_document(db, ctx.biz.id, doc_id,
                                  price_list_only=True)
    else:
        doc = await _latest_price_doc(db, ctx.biz.id)
    return ok_body(await _draft_payload(db, ctx, doc))


async def _draft_confirm(
    db: AsyncSession, ctx: MobileContext, doc: Document
) -> dict[str, Any]:
    from app.services.price_draft import confirm_draft

    try:
        await confirm_draft(db, ctx.biz, doc, ctx.admin.id)
        await db.commit()
    except ValueError as exc:
        await db.rollback()
        raise MobileError(422, "draft_blocked", str(exc)) from None
    except SQLAlchemyError:
        await db.rollback()
        raise MobileError(
            500, "server_error",
            "Draft confirm nahi hua, dobara try karo.") from None
    payload = await _draft_payload(db, ctx, doc)
    payload["message"] = _dash()._msg(
        ctx.admin, "documents.draft_confirmed_msg")
    return payload


async def _draft_rollback(
    db: AsyncSession, ctx: MobileContext, doc_id: int
) -> dict[str, Any]:
    from app.services.price_draft import rollback_draft

    info = (ctx.biz.settings or {}).get("price_rollback")
    if not isinstance(info, dict) or info.get("doc_id") != doc_id:
        raise MobileError(422, "draft_blocked",
                          "Is document ka rollback nahi hai.")
    try:
        await rollback_draft(db, ctx.biz, admin_id=ctx.admin.id)
        await db.commit()
    except ValueError as exc:
        await db.rollback()
        raise MobileError(422, "draft_blocked", str(exc)) from None
    except SQLAlchemyError:
        await db.rollback()
        raise MobileError(
            500, "server_error",
            "Rollback nahi hua, dobara try karo.") from None
    doc = await db.get(Document, doc_id)
    payload = await _draft_payload(db, ctx, doc)
    payload["message"] = _dash()._msg(
        ctx.admin, "documents.draft_rollback_msg")
    return payload


async def _draft_discard(
    db: AsyncSession, ctx: MobileContext, doc: Document
) -> dict[str, Any]:
    from app.services.price_draft import discard_draft

    if doc.status != "pending_index":
        raise MobileError(422, "draft_blocked",
                          "Ye draft ab discard nahi ho sakta.")
    doc_id = doc.id
    await discard_draft(db, ctx.biz, doc)
    doc.status = "superseded"
    await db.commit()
    return {
        "doc_id": doc_id,
        "draft": None,
        "message": _dash()._msg(ctx.admin, "documents.draft_discarded_msg"),
    }


async def _draft_row_edit(
    db: AsyncSession, ctx: MobileContext, doc_id: int,
    service_id: int, body: DraftRowEditBody,
) -> dict[str, Any]:
    row = (
        await db.execute(
            select(Service).where(
                Service.id == service_id,
                Service.business_id == ctx.biz.id,
                Service.source_document_id == doc_id,
                Service.status == "draft",
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise MobileError(404, "not_found", "Draft row nahi mili.")
    clean_name = " ".join(body.name.split())
    price = body.price_inr
    duration = body.duration_min
    if (not clean_name or len(clean_name) > 100
            or not price.is_finite() or price < 0
            or price > Decimal("99999999.99")
            or (duration is not None and not 0 < duration <= 100000)):
        raise MobileError(422, "validation_error",
                          "Row ki jaankari sahi nahi hai.")
    row.name = clean_name
    row.price_inr = price
    row.duration_min = duration
    await db.commit()
    doc = await db.get(Document, doc_id)
    payload = await _draft_payload(db, ctx, doc)
    payload["message"] = _dash()._msg(
        ctx.admin, "documents.draft_row_saved_msg")
    return payload


async def _draft_row_delete(
    db: AsyncSession, ctx: MobileContext, doc_id: int, service_id: int
) -> dict[str, Any]:
    row = (
        await db.execute(
            select(Service).where(
                Service.id == service_id,
                Service.business_id == ctx.biz.id,
                Service.source_document_id == doc_id,
                Service.status == "draft",
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise MobileError(404, "not_found", "Draft row nahi mili.")
    await db.delete(row)
    await db.commit()
    doc = await db.get(Document, doc_id)
    payload = await _draft_payload(db, ctx, doc)
    payload["message"] = _dash()._msg(
        ctx.admin, "documents.draft_row_deleted_msg")
    return payload


@router.post("/documents/{doc_id}/draft/confirm")
async def mobile_draft_confirm_by_doc(
    doc_id: int,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    doc = await _own_document(db, ctx.biz.id, doc_id, price_list_only=True)
    return ok_body(await _draft_confirm(db, ctx, doc))


@router.post("/documents/draft/confirm")
async def mobile_draft_confirm_latest(
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    doc = await _latest_price_doc(db, ctx.biz.id)
    if doc is None:
        raise MobileError(404, "not_found", "Document nahi mila.")
    return ok_body(await _draft_confirm(db, ctx, doc))


@router.post("/documents/{doc_id}/draft/rollback")
async def mobile_draft_rollback_by_doc(
    doc_id: int,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    await _own_document(db, ctx.biz.id, doc_id, price_list_only=True)
    return ok_body(await _draft_rollback(db, ctx, doc_id))


@router.post("/documents/draft/rollback")
async def mobile_draft_rollback_latest(
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    doc = await _latest_price_doc(db, ctx.biz.id)
    if doc is None:
        raise MobileError(404, "not_found", "Document nahi mila.")
    return ok_body(await _draft_rollback(db, ctx, doc.id))


@router.post("/documents/{doc_id}/draft/discard")
async def mobile_draft_discard_by_doc(
    doc_id: int,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    doc = await _own_document(db, ctx.biz.id, doc_id, price_list_only=True)
    return ok_body(await _draft_discard(db, ctx, doc))


@router.post("/documents/draft/discard")
async def mobile_draft_discard_latest(
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    doc = await _latest_price_doc(db, ctx.biz.id)
    if doc is None:
        raise MobileError(404, "not_found", "Document nahi mila.")
    return ok_body(await _draft_discard(db, ctx, doc))


@router.post("/documents/{doc_id}/draft/row/{service_id}/edit")
async def mobile_draft_row_edit_by_doc(
    doc_id: int,
    service_id: int,
    body: DraftRowEditBody,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    await _own_document(db, ctx.biz.id, doc_id, price_list_only=True)
    return ok_body(await _draft_row_edit(db, ctx, doc_id, service_id, body))


@router.post("/documents/draft/row/{service_id}/edit")
async def mobile_draft_row_edit_latest(
    service_id: int,
    body: DraftRowEditBody,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    doc = await _latest_price_doc(db, ctx.biz.id)
    if doc is None:
        raise MobileError(404, "not_found", "Document nahi mila.")
    return ok_body(await _draft_row_edit(db, ctx, doc.id, service_id, body))


@router.post("/documents/{doc_id}/draft/row/{service_id}/delete")
async def mobile_draft_row_delete_by_doc(
    doc_id: int,
    service_id: int,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    await _own_document(db, ctx.biz.id, doc_id, price_list_only=True)
    return ok_body(await _draft_row_delete(db, ctx, doc_id, service_id))


@router.post("/documents/draft/row/{service_id}/delete")
async def mobile_draft_row_delete_latest(
    service_id: int,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    doc = await _latest_price_doc(db, ctx.biz.id)
    if doc is None:
        raise MobileError(404, "not_found", "Document nahi mila.")
    return ok_body(await _draft_row_delete(db, ctx, doc.id, service_id))


# ---------------------------------------------------------------- Report

@router.get("/report")
async def mobile_report(
    period: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Web Report page ka asal data (dashboard report_page wala
    hi hisaab: period tabs today/week/month/custom, 4 card,
    week collection chart, AI cost, top services, daily chart).
    Har number DB se, test customer bahar (F-5)."""
    dash = _dash()
    from app.api.dashboard_q60 import (
        build_cost_chart,
        delta_class,
        upcoming_expected_total,
    )
    from app.services.testchat import real_customer

    admin, biz = ctx.admin, ctx.biz
    tz = ZoneInfo(biz.timezone or "Asia/Kolkata")
    today = datetime.now(tz).date()
    if period == "today":
        d_from, d_to, period = today, today, "today"
    elif period == "month":
        d_from, d_to, period = today - timedelta(days=29), today, "month"
    elif date_from or date_to:
        period = "custom"
        try:
            d_from = (date.fromisoformat(date_from) if date_from
                      else today - timedelta(days=6))
            d_to = date.fromisoformat(date_to) if date_to else today
        except ValueError:
            # Audit-fix: galat date par chup-chaap week nahi, saaf 422.
            raise MobileError(
                422, "validation_error",
                "Date sahi nahi hai (YYYY-MM-DD).") from None
    else:
        d_from, d_to, period = today - timedelta(days=6), today, "week"
    if d_to < d_from:
        d_from, d_to = d_to, d_from
    # Audit-fix: range cap — poori history memory me nahi aayegi,
    # 0001-01-01 jaisi date par OverflowError 500 bhi nahi.
    if d_from.year < 2000 or (d_to - d_from).days > 365:
        raise MobileError(
            422, "validation_error",
            "Report range zyada se zyada 366 din ka rakho.")
    if d_to > today + timedelta(days=366):
        raise MobileError(
            422, "validation_error", "Date bahut aage ki hai.")

    range_start, _ = _day_bounds(d_from, tz)
    _, range_end = _day_bounds(d_to, tz)
    status_rows = (
        await db.execute(
            select(Appointment.status, func.count(Appointment.id))
            .where(
                Appointment.business_id == biz.id,
                Appointment.starts_at >= range_start,
                Appointment.starts_at < range_end,
                Appointment.customer_id.notin_(test_customer_ids()),
            )
            .group_by(Appointment.status)
        )
    ).all()
    by_status = {str(st): int(cnt) for st, cnt in status_rows}
    total_completed = by_status.get("completed", 0)
    total_confirmed = by_status.get("confirmed", 0)
    total_cancelled = by_status.get("cancelled", 0) + by_status.get("no_show", 0)
    total_bookings = total_completed + total_confirmed + total_cancelled

    span_days = (d_to - d_from).days + 1
    prev_end_d = d_from - timedelta(days=1)
    prev_start_d = prev_end_d - timedelta(days=span_days - 1)
    prev_start, _ = _day_bounds(prev_start_d, tz)
    _, prev_end = _day_bounds(prev_end_d, tz)
    prev_bookings = (
        await db.execute(
            select(func.count(Appointment.id)).where(
                Appointment.business_id == biz.id,
                Appointment.starts_at >= prev_start,
                Appointment.starts_at < prev_end,
                Appointment.customer_id.notin_(test_customer_ids()),
            )
        )
    ).scalar_one()
    delta_n = total_bookings - int(prev_bookings or 0)
    if delta_n == 0:
        delta_label = dash._msg(admin, "report.delta_same")
    else:
        delta_key = {
            "today": "report.delta_yesterday",
            "week": "report.delta_prev_week",
            "month": "report.delta_prev_month",
        }.get(period, "report.delta_prev_range")
        delta_label = dash._msg(admin, delta_key, delta=f"{delta_n:+d}")

    # Audit3-C: Collection = aaya hua paisa; range ke andar ki
    # future confirmed upcoming expected me alag dikhegi,
    # collection me nahi (web report wala hi niyam).
    now = datetime.now(timezone.utc)
    total_revenue = Decimal(str((
        await db.execute(
            select(func.coalesce(func.sum(func.coalesce(
                Appointment.price_inr, Service.offer_price_inr,
                Service.price_inr)), 0))
            .select_from(Appointment)
            .join(Service, Appointment.service_id == Service.id)
            .where(
                Appointment.business_id == biz.id,
                Appointment.starts_at >= range_start,
                Appointment.starts_at < range_end,
                Appointment.starts_at < now,
                Appointment.status.in_(["confirmed", "completed"]),
                Appointment.customer_id.notin_(test_customer_ids()),
            )
        )
    ).scalar_one() or 0))

    total_leads = (
        await db.execute(
            select(func.count(Lead.id))
            .join(Customer, Customer.id == Lead.customer_id)
            .where(
                Customer.business_id == biz.id,
                Lead.created_at >= range_start,
                Lead.created_at < range_end,
                real_customer(),
            )
        )
    ).scalar_one()
    total_hot = (
        await db.execute(
            select(func.count(Lead.id))
            .join(Customer, Customer.id == Lead.customer_id)
            .where(
                Customer.business_id == biz.id,
                Lead.score == "hot",
                Lead.created_at >= range_start,
                Lead.created_at < range_end,
                real_customer(),
            )
        )
    ).scalar_one()

    day_rows = (
        await db.execute(
            select(Appointment.starts_at)
            .where(
                Appointment.business_id == biz.id,
                Appointment.starts_at >= range_start,
                Appointment.starts_at < range_end,
                Appointment.customer_id.notin_(test_customer_ids()),
            )
        )
    ).scalars().all()
    per_day: dict[date, int] = {}
    for starts in day_rows:
        key = starts.astimezone(tz).date()
        per_day[key] = per_day.get(key, 0) + 1
    daily: list[dict[str, Any]] = []
    d = d_from
    while d <= d_to and (d - d_from).days < 62:
        daily.append({
            "date": d.isoformat(),
            "date_label": dash._date_label(admin, d, style="monthshort"),
            "day_num": d.strftime("%d"),
            "mon": dash._month_name(admin, d.month, short=True),
            "count": per_day.get(d, 0),
            "is_today": d == today,
        })
        d += timedelta(days=1)
    label_step = 1 if len(daily) <= 10 else (5 if len(daily) <= 31 else 7)
    for i, x in enumerate(daily):
        x["show_label"] = (
            i % label_step == 0 or i == len(daily) - 1 or x["is_today"])
    requested_days = (d_to - d_from).days + 1
    report_range_note = (
        "Report ka roz wala chart max 62 din ka hai — pehle 62 din "
        "dikh rahe hain. Upar wale total poore chune hue range ke hain."
        if requested_days > 62 else None
    )
    max_daily = max((x["count"] for x in daily), default=0)
    for x in daily:
        x["pct"] = round((x["count"] / max_daily) * 100) if max_daily else 0
    if max_daily <= 0:
        daily_grid = [0]
    elif max_daily == 1:
        daily_grid = [1, 0]
    else:
        daily_grid = [max_daily, math.ceil(max_daily / 2), 0]

    top_rows = (
        await db.execute(
            select(
                Service.name,
                func.count(Appointment.id),
                func.coalesce(func.sum(func.coalesce(
                    Appointment.price_inr, Service.offer_price_inr,
                    Service.price_inr)), 0),
            )
            .join(Appointment, Appointment.service_id == Service.id)
            .where(
                Appointment.business_id == biz.id,
                Appointment.starts_at >= range_start,
                Appointment.starts_at < range_end,
                # Top services collection basis par: future
                # confirmed ka paisa nahi (audit3-C).
                Appointment.starts_at < now,
                Appointment.status.in_(["confirmed", "completed"]),
                Appointment.customer_id.notin_(test_customer_ids()),
            )
            .group_by(Service.name)
            .order_by(func.count(Appointment.id).desc())
            .limit(5)
        )
    ).all()
    top_peak = max((cnt for _n, cnt, _r in top_rows), default=0) or 1
    top_services = [
        {
            "name": name,
            "count": int(cnt),
            "revenue": dash._money(Decimal(str(rev or 0))),
            "revenue_inr": float(Decimal(str(rev or 0))),
            "pct": max(4, round(cnt * 100 / top_peak)),
        }
        for name, cnt, rev in top_rows
    ]

    week_chart, week_total = await dash._week_collection_chart(
        db, biz.id, tz, admin)
    # Upcoming expected: range ke bahar ki future confirmed
    # (purana niyam) + range ke andar future wali (aaj shaam /
    # custom aage) — dono collection se alag (audit3-C).
    up_rows = (
        await db.execute(
            select(Appointment.price_inr, Service.offer_price_inr,
                   Service.price_inr)
            .join(Service, Service.id == Appointment.service_id)
            .where(
                Appointment.business_id == biz.id,
                Appointment.starts_at >= now,
                or_(
                    Appointment.starts_at >= range_end,
                    (Appointment.starts_at >= range_start)
                    & (Appointment.starts_at < range_end),
                ),
                Appointment.status == "confirmed",
                Appointment.customer_id.notin_(test_customer_ids()),
            )
        )
    ).all()
    up_count, up_amount = upcoming_expected_total(up_rows)

    best = max(week_chart, key=lambda c: c["amount"], default=None)
    today_amt = next(
        (c["amount"] for c in week_chart if c["is_today"]), Decimal("0"))
    if best is not None and today_amt > 0 and today_amt >= best["amount"]:
        best_day_label = dash._msg(admin, "report.best_day")
    elif best is not None and best["amount"] > 0:
        best_day_label = dash._msg(
            admin, "report.best_day_named", day=best["day_label"])
    else:
        best_day_label = dash._msg(admin, "report.in_range")

    today_start, today_end = _day_bounds(today, tz)
    cost_start, _ = _day_bounds(today - timedelta(days=6), tz)
    cost_rows = (
        await db.execute(
            select(UsageLog.created_at, UsageLog.est_cost_inr).where(
                UsageLog.business_id == biz.id,
                UsageLog.created_at >= cost_start,
                UsageLog.created_at < today_end,
            )
        )
    ).all()
    cost_by_day = [Decimal("0")] * 7
    for created, cost in cost_rows:
        idx = (created.astimezone(tz).date()
               - (today - timedelta(days=6))).days
        if 0 <= idx < 7:
            cost_by_day[idx] += Decimal(str(cost or 0))
    cost_labels = [
        dash._msg(admin, "report.today_short") if i == 6
        else dash._msg(admin, dash._DAY_KEYS_I18N[
            (today - timedelta(days=6 - i)).weekday()])
        for i in range(7)
    ]
    cost_chart = build_cost_chart(cost_by_day, cost_labels)
    for i, row in enumerate(cost_chart):
        row["cost_inr"] = float(cost_by_day[i])
        row["date"] = (today - timedelta(days=6 - i)).isoformat()
    cost_week = sum(cost_by_day, Decimal("0"))

    usage_rows = (
        await db.execute(
            select(UsageLog).where(
                UsageLog.business_id == biz.id,
                UsageLog.created_at >= today_start,
                UsageLog.created_at < today_end,
            )
        )
    ).scalars().all()
    cost_total = sum(
        (Decimal(str(u.est_cost_inr or 0)) for u in usage_rows),
        Decimal("0"))
    conv_ids = {u.conversation_id for u in usage_rows if u.conversation_id}
    latencies = sorted(u.latency_ms for u in usage_rows if u.latency_ms)
    avg_ms = round(sum(latencies) / len(latencies)) if latencies else None
    p95_ms = None
    if latencies:
        p95_ms = latencies[max(0, math.ceil(0.95 * len(latencies)) - 1)]

    return ok_body({
        "period": period,
        "date_from": d_from.isoformat(),
        "date_to": d_to.isoformat(),
        "range_label": (
            f"{dash._date_label(admin, d_from)} – "
            f"{dash._date_label(admin, d_to)}"),
        "report_range_note": report_range_note,
        "closed_dates": dash._booking_settings(biz)["closed_dates"],
        "closed_weekdays": dash._closed_weekdays(biz),
        "tpl": dash._tpl(biz),
        "stats": {
            "total": total_bookings,
            "completed": total_completed,
            "remaining": total_confirmed,
            "cancelled": total_cancelled,
            "collection": f"₹{dash._money(total_revenue)}",
            "collection_inr": float(total_revenue),
            "leads": int(total_leads),
            "hot": int(total_hot),
            "delta": delta_n,
            "delta_label": delta_label,
            "delta_class": delta_class(delta_n),
            "best_day_label": best_day_label,
        },
        "upcoming_expected_count": up_count,
        "upcoming_expected_amount": f"₹{dash._money(up_amount)}",
        "upcoming_expected_amount_inr": float(up_amount),
        "week_chart": _jsonable(week_chart),
        "week_total": f"₹{dash._money(week_total)}",
        "week_total_inr": float(week_total),
        "cost_chart": cost_chart,
        "cost_week": dash._money(cost_week),
        "cost_week_inr": float(cost_week),
        "daily": daily,
        "daily_grid": daily_grid,
        "top_services": top_services,
        "ai_cost": dash._money(cost_total),
        "ai_cost_inr": float(cost_total),
        "ai_conversations": len(conv_ids),
        "per_conversation": (
            dash._money(cost_total / len(conv_ids)) if conv_ids else "—"),
        "avg_ms": f"{avg_ms} ms" if avg_ms is not None else "—",
        "p95_ms": f"{p95_ms} ms" if p95_ms is not None else "—",
        "avg_s": (
            f"{avg_ms / 1000:.1f}s"
            if avg_ms is not None and avg_ms >= 1000
            else (f"{avg_ms} ms" if avg_ms is not None else "—")),
        "p95_s": (
            f"{p95_ms / 1000:.1f}s"
            if p95_ms is not None and p95_ms >= 1000
            else (f"{p95_ms} ms" if p95_ms is not None else "—")),
    })


# ---------------------------------------------------------------- Evals

@router.get("/evals")
async def mobile_evals(
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Web Evals page ka asal data (dashboard evals_page:
    aakhri eval run file se, pass/fail, failed cases)."""
    dash = _dash()
    tz = ZoneInfo(ctx.biz.timezone or "Asia/Kolkata")
    # Audit-fix: eval business-scoped — jis business ke eval case
    # hi nahi, use doosre ka result nahi dikhega.
    _eval_cases = int((
        await db.execute(
            select(func.count(EvalCase.id)).where(
                EvalCase.business_id == ctx.biz.id)
        )
    ).scalar_one())
    eval_data = (
        dash._load_latest_eval(business_id=ctx.biz.id)
        if _eval_cases else None
    )
    if eval_data and eval_data.get("total"):
        eval_data["pct"] = round(
            int(eval_data.get("passed") or 0) * 100
            / int(eval_data["total"]))
        eval_data["last_run_label"] = dash._msg(
            ctx.admin, "evals.last_run",
            when=dash._eval_when_label(ctx.admin, tz))
        shown = []
        for f in (eval_data.get("failed") or [])[:10]:
            reason = str(f.get("reason") or "").strip()
            inp = str(f.get("input") or "").strip()
            shown.append({
                "id": f.get("id") or "—",
                "title": reason[:70] or inp[:70] or "—",
                "line": dash._msg(
                    ctx.admin, "evals.case_line",
                    id=f.get("id") or "—",
                    reason=(inp[:60] if reason else "") or reason[:60]
                    or "—"),
            })
        eval_data["failed_shown"] = shown
    return ok_body({
        "eval": _jsonable(eval_data),
        "eval_running": dash._eval_run_state["running"],
        "eval_run_error": dash._eval_run_state.get("error"),
    })


# ---------------------------------------------------------------- Security

@router.get("/security")
async def mobile_security(
    sev: str | None = None,
    limit: int | None = None,
    offset: int | None = None,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Web Security jaanch page (dashboard security_page:
    security_events, severity filter, masked customer, detail
    sirf whitelist keys — hash/ip/token kabhi nahi)."""
    dash = _dash()
    from app.api.dashboard_step7 import (
        customer_label,
        normalize_severity_filter,
        security_detail_line,
        security_event_label_key,
        security_event_meaning_key,
        severity_badge_class,
        severity_label_key,
    )

    tz = ZoneInfo(ctx.biz.timezone or "Asia/Kolkata")
    sev_filter = normalize_severity_filter(sev)
    query = (
        select(SecurityEvent, Customer)
        .outerjoin(
            Customer,
            (Customer.id == SecurityEvent.customer_id)
            & (Customer.business_id == ctx.biz.id),
        )
        .where(SecurityEvent.business_id == ctx.biz.id)
    )
    if sev_filter != "all":
        query = query.where(SecurityEvent.severity == sev_filter)
    lim, off = clamp_pagination(limit, offset, default_limit=50,
                                max_limit=100)
    total = int((
        await db.execute(
            select(func.count()).select_from(query.subquery()))
    ).scalar_one())
    rows = (
        await db.execute(
            query.order_by(
                SecurityEvent.created_at.desc(), SecurityEvent.id.desc()
            ).limit(lim).offset(off)
        )
    ).all()
    lang = dash._admin_lang(ctx.admin)
    events = [
        {
            "id": ev.id,
            "event_type": ev.event_type,
            "label": dash._msg(ctx.admin, security_event_label_key(
                ev.event_type)),
            "meaning": dash._msg(ctx.admin, security_event_meaning_key(
                ev.event_type)),
            "severity": (ev.severity or "").strip().lower(),
            "severity_label": dash._msg(
                ctx.admin, severity_label_key(ev.severity)),
            "badge_class": severity_badge_class(ev.severity),
            "when": dash._fmt_dt(ev.created_at, tz, ctx.admin),
            "when_rel": dash._rel_time(ev.created_at, tz, ctx.admin),
            "created_at": _iso(ev.created_at),
            "customer": (
                customer_label(cust.name, cust.wa_id)
                if cust is not None else ""
            ),
            "detail": security_detail_line(ev.details, lang),
        }
        for ev, cust in rows
    ]
    return ok_body({
        "items": events,
        "total": total,
        "limit": lim,
        "offset": off,
        "has_more": off + len(events) < total,
        "sev_filter": sev_filter,
    })


# ---------------------------------------------------------------- Test Chat

class TestChatSendBody(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    conversation_id: int | None = Field(default=None, gt=0)


class TestChatResendBody(BaseModel):
    message_id: int | None = Field(default=None, gt=0)


async def _failed_messages_count(db: AsyncSession, biz_id: int) -> int:
    """Failed outbound message ka asal count — Home strip, Test
    Chat aur Settings teeno ka ek hi sach. _failed_messages_payload
    wali hi shartein (asal customer, test chat bahar), bina limit
    ke taaki 20 se zyada par bhi count list se alag na ho."""
    return int((
        await db.execute(
            select(func.count(Message.id))
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(Customer, Customer.id == Conversation.customer_id)
            .where(
                Customer.business_id == biz_id,
                Message.direction == "out",
                Message.status == "failed",
                Conversation.is_test.is_not(True),
            )
        )
    ).scalar_one() or 0)


async def _failed_messages_payload(
    db: AsyncSession, ctx: MobileContext
) -> list[dict[str, Any]]:
    """Web chat page ke failed outbound messages (asal customer,
    test chat bahar — dashboard chat_page wala hi data)."""
    dash = _dash()
    await db.refresh(ctx.biz)
    await db.refresh(ctx.admin)
    tz = ZoneInfo(ctx.biz.timezone or "Asia/Kolkata")
    rows = (
        await db.execute(
            select(Message, Customer)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(Customer, Customer.id == Conversation.customer_id)
            .where(
                Customer.business_id == ctx.biz.id,
                Message.direction == "out",
                Message.status == "failed",
                Conversation.is_test.is_not(True),
            )
            .order_by(Message.created_at.desc(), Message.id.desc())
            .limit(20)
        )
    ).all()
    return [
        {
            "id": m.id,
            "customer_name": dash._title_name(c.name or c.wa_id),
            "customer_phone": c.wa_id,
            "body": (m.body or f"[{m.type}]")[:300],
            "when": dash._fmt_dt(m.created_at, tz),
            "created_at": _iso(m.created_at),
            "status": m.status,
        }
        for m, c in rows
    ]


async def _delivery_messages_payload(
    db: AsyncSession, ctx: MobileContext
) -> list[dict[str, Any]]:
    """Web chat page ke delivery tick (dashboard chat_page:
    aakhri 20 outgoing, naam na ho to masked phone)."""
    dash = _dash()
    from app.api.dashboard_step7 import customer_label, delivery_status_view

    await db.refresh(ctx.biz)
    await db.refresh(ctx.admin)
    tz = ZoneInfo(ctx.biz.timezone or "Asia/Kolkata")
    rows = (
        await db.execute(
            select(Message, Customer)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(Customer, Customer.id == Conversation.customer_id)
            .where(
                Customer.business_id == ctx.biz.id,
                Message.direction == "out",
                Conversation.is_test.is_not(True),
            )
            .order_by(Message.created_at.desc(), Message.id.desc())
            .limit(20)
        )
    ).all()
    items = []
    for m, c in rows:
        label_key, badge, ticks = delivery_status_view(m.status)
        items.append({
            "id": m.id,
            "customer_name": (
                dash._title_name(c.name) if c.name
                else customer_label(None, c.wa_id)),
            "body": (m.body or f"[{m.type}]")[:300],
            "when": dash._fmt_dt(m.created_at, tz),
            "created_at": _iso(m.created_at),
            "status": (m.status or "").strip().lower(),
            "status_label": dash._msg(ctx.admin, label_key),
            "badge_class": badge,
            "ticks": ticks,
        })
    return items


async def _test_chat_history(
    db: AsyncSession, ctx: MobileContext
) -> dict[str, Any]:
    """Is admin ki test chat history DB se (web par ye
    sessionStorage me rehti thi; mobile ko asal history chahiye,
    isliye wahi test conversation ke messages)."""
    from app.services.testchat import test_wa_id

    cust = (
        await db.execute(
            select(Customer).where(
                Customer.business_id == ctx.biz.id,
                Customer.wa_id == test_wa_id(ctx.admin.id),
            )
        )
    ).scalar_one_or_none()
    if cust is None:
        return {"conversation_id": None, "messages": []}
    conv = (
        await db.execute(
            select(Conversation)
            .where(Conversation.customer_id == cust.id,
                   Conversation.is_test.is_(True))
            .order_by(Conversation.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if conv is None:
        return {"conversation_id": None, "messages": []}
    rows = (
        await db.execute(
            select(Message)
            .where(Message.conversation_id == conv.id)
            .order_by(Message.created_at.desc(), Message.id.desc())
            .limit(50)
        )
    ).scalars().all()
    messages = [
        {
            "id": m.id,
            "direction": m.direction,
            "role": "user" if m.direction == "in" else "bot",
            "body": m.body or f"[{m.type}]",
            "status": m.status,
            "created_at": _iso(m.created_at),
        }
        for m in reversed(rows)
    ]
    return {"conversation_id": conv.id, "messages": messages}


@router.get("/test-chat")
async def mobile_test_chat(
    ctx: MobileContext = Depends(require_mobile_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Web Test Chat page: history + failed messages (retry ke
    saath) + delivery tick list."""
    history = await _test_chat_history(db, ctx)
    failed = await _failed_messages_payload(db, ctx)
    delivery = await _delivery_messages_payload(db, ctx)
    return ok_body({
        "conversation_id": history["conversation_id"],
        "messages": history["messages"],
        "failed_messages": failed,
        "failed_count": await _failed_messages_count(db, ctx.biz.id),
        "delivery_messages": delivery,
        "delivery_count": len(delivery),
    })


@router.post("/test-chat/clear")
async def mobile_test_chat_clear(
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Test Chat Clear — sirf apni test history server se saaf.

    Owner-only; business_id token se (ctx.biz), admin bhi token
    se — client koi id nahi bhejta. Scope teen taale ek saath:
    Customer.business_id == apna business, Customer.wa_id ==
    test_wa_id(apna admin id), Conversation.is_test IS True.
    Isliye asal customer conversation, doosre business ki test
    chat, aur doosre admin ki test chat kabhi nahi udti.

    Sirf messages nahi, poori test conversation delete hoti
    hai (messages/tool-calls/pending approvals/handoffs ke
    saath) — warna LangGraph checkpoint (thread conv:<id>) me
    pending state reh jata aur "clear" ke baad bhi bot purani
    baat yaad rakhta, jo jhootha clear hota. Agla send nayi
    test conversation banayega. Booking/appointment rows
    customer se bandhi hain, conversation se nahi — wo nahi
    udti; usage/cost audit bhi barkarar rehta hai.
    """
    from app.db.models import ToolCall
    from app.services.testchat import test_wa_id

    scoped_conv_ids = (
        select(Conversation.id)
        .join(Customer, Customer.id == Conversation.customer_id)
        .where(
            Customer.business_id == ctx.biz.id,
            Customer.wa_id == test_wa_id(ctx.admin.id),
            Conversation.is_test.is_(True),
        )
    )
    deleted_messages = int((
        await db.execute(
            select(func.count(Message.id)).where(
                Message.conversation_id.in_(scoped_conv_ids)))
    ).scalar_one() or 0)
    for model in (Message, ToolCall, Approval, Handoff):
        await db.execute(
            delete(model).where(
                model.conversation_id.in_(scoped_conv_ids)))
    result = await db.execute(
        delete(Conversation).where(
            Conversation.id.in_(scoped_conv_ids)))
    await db.commit()
    return ok_body({
        "cleared": True,
        "deleted_messages": deleted_messages,
        "deleted_conversations": int(result.rowcount or 0),
        "conversation_id": None,
        "messages": [],
    })


def get_mobile_chat_llm() -> Any:
    """Test hook: chat.py get_chat_llm wala hi pattern — test me
    FakeLLM override hoga, asal LLM test me nahi chalega."""
    from app.api.chat import get_chat_llm

    return get_chat_llm()


@router.post("/test-chat/send")
async def mobile_test_chat_send(
    body: TestChatSendBody,
    ctx: MobileContext = Depends(require_mobile_admin),
    db: AsyncSession = Depends(get_db),
    llm: Any = Depends(get_mobile_chat_llm),
) -> Any:
    """Test message bhejo — web wala hi engine raasta
    (chat.py chat_stream: rate limit, test customer/conversation,
    run_agent_turn). Jawab JSON me (SSE nahi, mobile ke liye)."""
    from app.agents.graph import run_agent_turn
    from app.api.chat import _check_chat_rate_limit
    from app.services.testchat import test_wa_id

    message = body.message.strip()
    if not message:
        raise MobileError(422, "validation_error", "Message likho.")
    if not await _check_chat_rate_limit(db, ctx.admin.id):
        raise MobileError(
            429, "rate_limited",
            "Test chat rate limit exceeded (30/hour)")
    tw = test_wa_id(ctx.admin.id)
    if body.conversation_id is not None:
        conv = await db.get(Conversation, body.conversation_id)
        if conv is None or not conv.is_test:
            raise MobileError(404, "not_found",
                              "Test conversation nahi mili.")
        cust = await db.get(Customer, conv.customer_id)
        # Audit-fix: doosre admin ki test conversation nahi khulegi
        # — sirf apni (test_wa_id me admin id bandha hai).
        if (cust is None or cust.business_id != ctx.biz.id
                or cust.wa_id != tw):
            raise MobileError(404, "not_found",
                              "Test conversation nahi mili.")
    else:
        cust = (
            await db.execute(
                select(Customer).where(
                    Customer.business_id == ctx.biz.id,
                    Customer.wa_id == tw,
                )
            )
        ).scalar_one_or_none()
        if cust is None:
            cust = Customer(
                business_id=ctx.biz.id, wa_id=tw, name="Admin Test Chat")
            db.add(cust)
            await db.flush()
        # Audit-fix: har send par nayi conversation nahi — apni
        # maujooda test conversation hi reuse hogi.
        conv = (
            await db.execute(
                select(Conversation)
                .where(Conversation.customer_id == cust.id,
                       Conversation.is_test.is_(True))
                .order_by(Conversation.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if conv is None:
            conv = Conversation(
                customer_id=cust.id, status="bot", is_test=True)
            db.add(conv)
            await db.commit()
            await db.refresh(conv)
    result = await run_agent_turn(
        db,
        business=ctx.biz,
        customer_id=cust.id,
        conversation_id=conv.id,
        user_message=message,
        llm=llm,
    )
    return ok_body({
        "conversation_id": conv.id,
        "reply": result.get("reply", ""),
        "handoff": bool(result.get("handoff", False)),
        "tool_events": _jsonable(result.get("tool_events", [])),
    })


async def _resend_one_failed(
    db: AsyncSession, ctx: MobileContext, message_id: int, sender: Any
) -> dict[str, Any]:
    """Ek failed message dobara bhejo — web chat_retry_message
    wala hi niyam (opt-out rok, 24h window rok + security event,
    purani row audit ke liye barkarar, nayi row sent/failed)."""
    from app.channels.whatsapp import MetaWhatsAppClient, extract_wa_message_id
    from app.channels.window import is_window_open

    row = (
        await db.execute(
            select(Message, Conversation, Customer)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(Customer, Customer.id == Conversation.customer_id)
            .where(
                Message.id == message_id,
                Customer.business_id == ctx.biz.id,
                Message.direction == "out",
                Message.status == "failed",
                Conversation.is_test.is_not(True),
            )
        )
    ).first()
    if row is None:
        raise MobileError(404, "not_found",
                          "Fail hua message nahi mila.")
    old_msg, conv, cust = row
    conv_id, cust_id, cust_wa_id = conv.id, cust.id, cust.wa_id
    cust_opted_out = bool(cust.opted_out)
    conv_last_inbound_at = conv.last_inbound_at
    body_text = (old_msg.body or "").strip()
    biz_wa_phone_number_id = ctx.biz.wa_phone_number_id
    if not body_text:
        raise MobileError(422, "validation_error",
                          "Message khali hai, dobara nahi bhej sakte.")
    if cust_opted_out:
        raise MobileError(
            422, "opted_out",
            "Customer ne opt-out kiya hai — message nahi bheja.")
    if not is_window_open(conv_last_inbound_at, _now()):
        db.add(SecurityEvent(
            business_id=ctx.biz.id,
            customer_id=cust_id,
            event_type="window_violation",
            severity="medium",
            details={"message_id": message_id, "stage": "chat_retry"},
        ))
        await db.commit()
        raise MobileError(
            422, "window_closed",
            "Customer ka 24h window band hai, message nahi gaya — "
            "customer ko WhatsApp par alag se bata dein.")
    # Audit-2: sender superseded claim se PEHLE pakka karo.
    # WhatsApp juda hi na ho to purani failed row waisi ki waisi
    # rahegi (superseded hokar kho nahi jayegi) aur saaf error
    # milega — connect karke wahi row phir resend hogi.
    from app.services.delivery import (
        WhatsAppNotConnectedError, resolve_sender_phone_id)
    wa_sender = (
        sender if (sender is not None and hasattr(sender, "send_text"))
        else None
    )
    if wa_sender is None:
        settings = get_settings()
        try:
            _phone_id = resolve_sender_phone_id(
                biz_wa_phone_number_id, settings)
        except WhatsAppNotConnectedError:
            raise MobileError(
                422, "whatsapp_not_connected",
                "WhatsApp number juda nahi hai — pehle Settings "
                "me WhatsApp connect karo, phir dobara bhejo."
            ) from None
        wa_sender = MetaWhatsAppClient(
            _phone_id, settings.wa_access_token)
    # Audit-fix (High 7): bhejne se PEHLE purani row conditional
    # UPDATE se superseded claim karo. Dobara "Resend all" ya
    # concurrent resend wahi message phir nahi bhejega; send fail
    # ho to nayi failed row banti hai, wahi dobara try hogi.
    claim = await db.execute(
        update(Message)
        .where(Message.id == message_id, Message.status == "failed")
        .values(status="superseded")
    )
    await db.commit()
    if not claim.rowcount:
        raise MobileError(
            409, "conflict",
            "Ye message pehle hi dobara bheja ja chuka hai.")
    try:
        retry_result = await wa_sender.send_text(cust_wa_id, body_text)
    except WhatsAppNotConnectedError:
        # Sender check ke baad bhi number hat gaya (race) — nayi
        # failed row banao taaki message khoye nahi, error saaf do.
        db.add(Message(
            conversation_id=conv_id, direction="out", type="text",
            body=body_text, status="failed"))
        await db.commit()
        raise MobileError(
            422, "whatsapp_not_connected",
            "WhatsApp number juda nahi hai — pehle Settings "
            "me WhatsApp connect karo, phir dobara bhejo.") from None
    except Exception:
        db.add(Message(
            conversation_id=conv_id, direction="out", type="text",
            body=body_text, status="failed"))
        db.add(SecurityEvent(
            business_id=ctx.biz.id,
            customer_id=cust_id,
            event_type="provider_fail",
            severity="medium",
            details={"message_id": message_id, "stage": "chat_retry"},
        ))
        await db.commit()
        raise MobileError(
            502, "send_failed",
            "Dobara bhejne par bhi message fail ho gaya.") from None
    new_msg = Message(
        conversation_id=conv_id,
        wa_message_id=extract_wa_message_id(retry_result),
        direction="out",
        type="text",
        body=body_text,
        status="sent",
    )
    db.add(new_msg)
    await db.commit()
    await db.refresh(new_msg)
    return {
        "message_id": message_id,
        "new_message_id": new_msg.id,
        "status": "sent",
        "body": body_text,
    }


@router.post("/test-chat/resend-failed")
async def mobile_test_chat_resend_failed(
    body: TestChatResendBody | None = None,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
    sender: Any = Depends(get_admin_wa_sender),
) -> Any:
    """Failed message dobara bhejo (web me owner-gated hai,
    wahi gate). message_id aaye to sirf wahi; na aaye to saare
    failed (web list wale 20 tak) ek-ek karke, asal result har
    ek ka alag — ek fail ho to baaki nahi rukte."""
    if body is not None and body.message_id is not None:
        result = await _resend_one_failed(db, ctx, body.message_id, sender)
        failed = await _failed_messages_payload(db, ctx)
        return ok_body({
            "results": [result],
            "sent_count": 1,
            "failed_count": await _failed_messages_count(db, ctx.biz.id),
            "failed_messages": failed,
        })
    failed_before = await _failed_messages_payload(db, ctx)
    results: list[dict[str, Any]] = []
    for item in failed_before:
        try:
            results.append(
                await _resend_one_failed(db, ctx, item["id"], sender))
        except MobileError as exc:
            results.append({
                "message_id": item["id"],
                "status": "failed",
                "error": {"code": exc.code, "message": exc.message},
            })
    failed_after = await _failed_messages_payload(db, ctx)
    return ok_body({
        "results": results,
        "sent_count": sum(1 for r in results if r["status"] == "sent"),
        "failed_count": await _failed_messages_count(db, ctx.biz.id),
        "failed_messages": failed_after,
    })


# ---------------------------------------------------------------- Settings
# Web Settings page ka poora data + har write ka alag saaf
# endpoint. Save wala bada form (dashboard settings_save) yahan
# tukdon me hai, par asal DB write wahi hai (admin.patch_business,
# set_business_type, booking settings merge, staff mapping,
# team login, password verify). Sound/volume/motion web par
# device-local hain (koi DB write nahi, sirf browser JS) —
# isliye GET me unke web default aate hain aur write endpoint
# settings JSON me device pasand save karta hai taaki app me
# wahi chale; koi schema badlav nahi.

async def _google_payload(db: AsyncSession, business_id: int) -> dict:
    from app.services.google_connect import google_settings_payload

    return await google_settings_payload(db, business_id)



def _discount_limit_percent(ai: dict) -> int:
    """Settings payload ke liye percent limit (default 10, hadd 50).

    Purani discount_limit_inr key ignore hai — ₹500 kabhi 500%
    bankar app screen par nahi aayega.
    """
    try:
        val = int(float(ai.get("discount_limit_percent", 10)))
    except (TypeError, ValueError):
        return 10
    return max(0, min(50, val))

async def _settings_payload(
    db: AsyncSession, ctx: MobileContext
) -> dict[str, Any]:
    """Web Settings page wala hi data (dashboard settings_page)."""
    dash = _dash()
    from app.api.dashboard_q60 import (
        effective_wa_number_id,
        mask_wa_number_id,
        mapping_state,
        wa_display_state,
    )
    from app.api.dashboard_step7 import memory_enabled_from_settings
    from app.channels.window import is_window_open
    from app.i18n import UI_LANGUAGES
    from app.services.audience_core import audience_from_settings

    await db.refresh(ctx.biz)
    await db.refresh(ctx.admin)
    admin, biz = ctx.admin, ctx.biz
    settings = biz.settings or {}
    ai = settings.get("ai") or {}
    notif = settings.get("notifications") or {}
    hours = biz.opening_hours or {}
    hours_rows = []
    for key in dash.DAY_KEYS:
        val = hours.get(key)
        if isinstance(val, (list, tuple)) and len(val) == 2:
            half = False
            try:
                open_min = (int(str(val[0]).split(":")[0]) * 60
                            + int(str(val[0]).split(":")[1]))
                close_min = (int(str(val[1]).split(":")[0]) * 60
                             + int(str(val[1]).split(":")[1]))
                half = 0 < (close_min - open_min) <= 300
            except (ValueError, IndexError):
                half = False
            hours_rows.append({
                "key": key, "label": dash.DAY_LABELS[key],
                "open": val[0], "close": val[1],
                "closed": False, "half": half,
            })
        else:
            hours_rows.append({
                "key": key, "label": dash.DAY_LABELS[key],
                "open": "10:00", "close": "19:00",
                "closed": True, "half": False,
            })

    staff_rows = (
        await db.execute(
            select(Staff).where(Staff.business_id == biz.id)
            .order_by(Staff.id)
        )
    ).scalars().all()
    service_rows = (
        await db.execute(
            select(Service)
            .where(Service.business_id == biz.id, Service.status == "live")
            .order_by(Service.id)
        )
    ).scalars().all()
    # Staff services picker me price dikhta hai (approved design
    # 1 Jan) — offer price ho to wahi, warna list price.
    services_all = [
        {
            "id": s.id,
            "name": s.name,
            "price_inr": int(
                s.offer_price_inr if s.offer_price_inr is not None
                else (s.price_inr or 0)
            ),
        }
        for s in service_rows
    ]
    mapping_rows = (
        await db.execute(
            select(StaffService).where(
                StaffService.staff_id.in_([s.id for s in staff_rows] or [0])
            )
        )
    ).scalars().all()
    services_by_staff: dict[int, list[int]] = {}
    for m in mapping_rows:
        services_by_staff.setdefault(m.staff_id, []).append(m.service_id)
    # Delete icon ka sach: booking history hai to asal delete
    # nahi, wajah ke saath deactivate (bot wala hi niyam).
    booking_counts: dict[int, int] = {}
    if staff_rows:
        count_rows = (await db.execute(
            select(Appointment.staff_id, func.count())
            .where(Appointment.staff_id.in_(
                [s.id for s in staff_rows]))
            .group_by(Appointment.staff_id))).all()
        booking_counts = {int(r[0]): int(r[1]) for r in count_rows}
    staff = []
    for s in staff_rows:
        wh = s.working_hours or {}
        breaks = wh.get("breaks") if isinstance(wh, dict) else None
        break_start = break_end = ""
        if isinstance(breaks, (list, tuple)) and breaks:
            first = breaks[0]
            if isinstance(first, (list, tuple)) and len(first) == 2:
                break_start, break_end = str(first[0]), str(first[1])
        staff.append({
            "id": s.id,
            "name": s.name,
            "ini": dash._ini(s.name)[0],
            "ini_class": dash._ini(s.name)[1],
            "state_label": dash._msg(admin, "settings.staff_active")
            if s.active else dash._msg(admin, "settings.staff_inactive"),
            "active": s.active,
            "break_start": break_start,
            "break_end": break_end,
            "service_ids": sorted(services_by_staff.get(s.id, [])),
            "booking_count": booking_counts.get(s.id, 0),
            "timing_label": dash._timing_label(wh),
            "working_hours": wh,
        })

    account_rows = (
        await db.execute(
            select(AdminUser)
            .where(or_(AdminUser.business_id == biz.id,
                       AdminUser.id == admin.id))
            .order_by(AdminUser.created_at.asc(), AdminUser.id.asc())
        )
    ).scalars().all()
    tz = ZoneInfo(biz.timezone or "Asia/Kolkata")
    team_logins = [
        {
            "id": a.id,
            "username": a.username,
            "role": a.role or "staff",
            "role_label": dash._msg(admin, "settings.role_admin")
            if a.role == "owner"
            else dash._msg(admin, "settings.role_dashboard_access"),
            "created_label": (
                dash._fmt_dt(a.created_at, tz, admin)
                if a.created_at else "—"),
            "created_at": _iso(a.created_at),
            "last_login_label": (
                dash._fmt_dt(a.last_login_at, tz, admin)
                if a.last_login_at
                else dash._msg(admin, "settings.never_logged_in")),
            "last_login_at": _iso(a.last_login_at),
            "is_self": a.id == admin.id,
        }
        for a in account_rows
    ]

    last_inbound_msg_at = await dash._last_inbound_message_at(db, biz.id)
    wa_effective_id = effective_wa_number_id(
        biz.wa_phone_number_id, get_settings().wa_phone_number_id)
    wa_masked = mask_wa_number_id(wa_effective_id)
    wa_connected = bool(wa_effective_id) and last_inbound_msg_at is not None
    wa_setup_pending = bool(wa_effective_id) and last_inbound_msg_at is None
    last_inbound = (
        await db.execute(
            select(func.max(Conversation.last_inbound_at))
            .join(Customer, Customer.id == Conversation.customer_id)
            .where(
                Customer.business_id == biz.id,
                Conversation.is_test.is_not(True),
            )
        )
    ).scalar_one()
    if last_inbound_msg_at is not None and (
        last_inbound is None or last_inbound_msg_at > last_inbound
    ):
        last_inbound = last_inbound_msg_at
    wa_window_open = is_window_open(last_inbound, _now())
    booking_cfg = dash._booking_settings(biz)
    closed_dates_rows = [
        {
            "date": d_iso,
            # label = holiday ka naam ho to wahi (Christmas), warna
            # date label. holiday_label/date_label alag bhi hain taaki
            # app dono dikha sake (morefix3).
            "label": booking_cfg["closed_date_labels"].get(d_iso)
            or dash._date_label(
                admin, date.fromisoformat(d_iso), year=True),
            "holiday_label": booking_cfg["closed_date_labels"].get(
                d_iso, ""),
            "date_label": dash._date_label(
                admin, date.fromisoformat(d_iso), year=True),
        }
        for d_iso in booking_cfg["closed_dates"]
    ]
    device = settings.get("device") or {}
    return {
        "business": {
            **_business_shape(biz),
            "phone": settings.get("phone") or "",
            "address": settings.get("address") or "",
            "audience": audience_from_settings(settings) or "",
            "has_logo": bool(getattr(biz, "logo_data", None)),
            "avatar": dash._tpl(biz)["avatar"],
        },
        "biz_type": biz.type or "salon",
        "tpl": dash._tpl(biz),
        "is_owner": True,
        "ui_language": admin.ui_language,
        "ui_languages": UI_LANGUAGES,
        "hours_rows": hours_rows,
        "opening_hours": hours,
        "weekly_closed_label": dash._weekly_closed_label(biz),
        "closed_weekdays": dash._closed_weekdays(biz),
        "closed_dates": booking_cfg["closed_dates"],
        "closed_dates_rows": closed_dates_rows,
        "booking": {
            "min_lead_minutes": booking_cfg["min_lead_minutes"],
            "buffer_min": booking_cfg["buffer_min"],
        },
        "ai": {
            "enabled": bool(ai.get("enabled", True)),
            "voice": bool(ai.get("voice", True)),
            "photo": bool(ai.get("photo", True)),
            "reminder": bool(ai.get("reminder", True)),
            "memory": memory_enabled_from_settings(settings),
            "discount_limit_percent": _discount_limit_percent(ai),
        },
        "notifications": {
            "approval_alert": bool(notif.get("approval_alert", True)),
            "lead_alert": bool(notif.get("lead_alert", True)),
            "handoff_alert": bool(notif.get("handoff_alert", True)),
            "morning_report": bool(notif.get("morning_report", True)),
        },
        # Web par sound/volume/motion device-local hain
        # (default: sound on, volume 70, motion full).
        "device": {
            "sound": bool(device.get("sound", True)),
            "volume": int(device.get("volume", 70)),
            "motion": device.get("motion") or "full",
        },
        "whatsapp": {
            "connected": wa_connected,
            "whatsapp_connected": _whatsapp_connected(biz),
            "ai_active": _ai_active(biz),
            "claim_status": getattr(biz, "wa_claim_status", None),
            "pending_number_masked": (
                "••••" + str(biz.wa_pending_phone_number_id)[-4:]
                if getattr(biz, "wa_pending_phone_number_id", None)
                else ""
            ),
            "setup_pending": wa_setup_pending,
            "state": wa_display_state(
                bool(wa_effective_id),
                last_inbound_msg_at is not None,
                wa_masked,
            ),
            "has_number_id": bool(wa_effective_id),
            "number_masked": wa_masked,
            "window_open": wa_window_open,
            "last_message_label": (
                dash._fmt_dt(last_inbound, tz, admin) if last_inbound
                else dash._msg(admin, "settings.wa_no_message")),
            "window_closes_label": (
                dash._fmt_dt(last_inbound + timedelta(hours=24), tz, admin)
                if last_inbound and wa_window_open else ""),
            "template_needed": not wa_window_open,
            "failed_jobs": await _failed_messages_count(db, biz.id),
            "failed_messages": await _failed_messages_count(db, biz.id),
        },
        "google": await _google_payload(db, biz.id),
        "staff": staff,
        "services_all": services_all,
        "unmapped_services": [
            s["name"] for s in services_all
            if mapping_state(
                [sid for sid, ids in services_by_staff.items()
                 if s["id"] in ids]
            ) == "all"
        ],
        "team_logins": team_logins,
    }


@router.get("/settings")
async def mobile_settings(
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Web Settings page ka poora data (owner-only, web gate)."""
    return ok_body(await _settings_payload(db, ctx))


class GoogleConnectBody(BaseModel):
    service: str = Field(default="sheet", max_length=20)


@router.post("/settings/google/connect-url")
async def mobile_google_connect_url(
    body: GoogleConnectBody,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """M7 Step 7: app Google ka Allow wala page kholega.

    Pehle se connected ho to doosri service bina OAuth chalu —
    jawab me connected sach jata hai, URL nahi. Setup na ho to
    saaf error, jhootha vaada nahi. business_id token se.
    """
    from app.services.google_connect import (
        GoogleClient,
        enable_existing_service,
        google_configured,
        make_oauth_state,
    )

    if body.service not in ("sheet", "calendar"):
        raise MobileError(422, "validation_error", "Galat Google service.")
    settings = get_settings()
    if not google_configured(settings):
        raise MobileError(
            503, "google_setup_pending",
            "Google connect ka setup abhi baki hai.")
    enabled = await enable_existing_service(
        db, biz=ctx.biz, service=body.service, settings=settings)
    if enabled is not None:
        return ok_body({"connected": True, "url": "", "google": enabled})
    # Audit-fix wiring — mobile par jaan-bujh kar session bind
    # NAHI: callback (app/api/google.py) phone ke browser me
    # khulta hai, wahan mobile Bearer session hota hi nahi;
    # verify sirf access_token cookie se fingerprint banata
    # hai. Mobile session id/hash yahan bandh dein to callback
    # par fingerprint kabhi match nahi hoga aur Google connect
    # hamesha "is session ke liye nahi hai" par tootega.
    # Mobile ki suraksha signed state + single-use nonce +
    # expiry hai; session-bind chahiye to pehle callback ko
    # mobile session pehchanna hoga (alag design), tabhi yahan
    # session_fingerprint dena hai. Web dashboard par cookie
    # bind laga hai kyunki wahan callback ko wahi cookie milti
    # hai. Token ki asal value yahan/log me kabhi nahi aati.
    state = make_oauth_state(
        business_id=ctx.biz.id, admin_id=ctx.admin.id,
        return_to="mobile", service=body.service, settings=settings,
        session_fingerprint=None)
    return ok_body({
        "connected": False,
        "url": GoogleClient(settings).auth_url(state),
        "google": await _google_payload(db, ctx.biz.id),
    })


@router.post("/settings/google/disconnect")
async def mobile_google_disconnect(
    body: GoogleConnectBody,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    from app.services.google_connect import disconnect_service

    if body.service not in ("sheet", "calendar"):
        raise MobileError(422, "validation_error", "Galat Google service.")
    payload = await disconnect_service(
        db, business_id=ctx.biz.id, service=body.service)
    return ok_body({"google": payload})


class SettingsProfileBody(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    phone: str | None = Field(default=None, max_length=30)
    address: str | None = Field(default=None, max_length=300)
    biz_type: str | None = Field(default=None, max_length=20)
    audience: str | None = Field(default=None, max_length=10)


@router.post("/settings/profile")
async def mobile_settings_profile(
    body: SettingsProfileBody,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Business profile (naam/phone/address/type/audience) —
    web settings_save ke profile hisse wala hi DB write."""
    from app.api.admin import BusinessPatch, BusinessTypeRequest, patch_business, set_business_type

    dash = _dash()
    if body.audience is not None and body.audience not in (
            "", "mens", "womens", "both"):
        raise MobileError(422, "validation_error",
                          "Audience sahi nahi hai.")
    if body.biz_type is not None:
        if body.biz_type not in dash.TYPE_TEMPLATES:
            raise MobileError(422, "validation_error",
                              "Business type sahi nahi hai.")
        if body.biz_type != (ctx.biz.type or "salon"):
            await set_business_type(
                payload=BusinessTypeRequest(type=body.biz_type),  # type: ignore[arg-type]
                admin=ctx.admin, db=db)
    await patch_business(
        payload=BusinessPatch(
            name=(body.name.strip() or ctx.biz.name)
            if body.name is not None else None,
            phone=body.phone.strip() if body.phone is not None else None,
            address=(body.address.strip()
                     if body.address is not None else None),
            audience=body.audience,
        ),
        admin=ctx.admin,
        db=db,
    )
    await db.refresh(ctx.biz)
    return ok_body(await _settings_payload(db, ctx))


class SettingsHoursBody(BaseModel):
    hours: dict[str, Any]
    # Weekday band karne par us din ki booking ho to pehle 409
    # warning; confirm_with_bookings=true ke saath dobara bhejo
    # tabhi save hoga (band din wala hi niyam).
    confirm_with_bookings: bool = False


@router.post("/settings/hours")
async def mobile_settings_hours(
    body: SettingsHoursBody,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Working hours — {mon:["10:00","19:00"]|null, ...}.
    patch_business staff hours bhi sync karta hai (C-10),
    web save wala hi raasta."""
    from app.api.admin import BusinessPatch, patch_business

    dash = _dash()
    if not isinstance(body.hours, dict) or len(body.hours) > 7:
        raise MobileError(422, "validation_error",
                          "Hours sahi nahi hain.")
    unknown = set(body.hours) - set(dash.DAY_KEYS)
    if unknown:
        raise MobileError(422, "validation_error",
                          "Hours me galat din hai.")
    if not body.hours:
        raise MobileError(422, "validation_error",
                          "Koi din nahi aaya.")
    # Audit-fix: partial update par baaki din band nahi honge —
    # sirf bheje hue din badlenge, baaki maujooda hours barkarar.
    hours: dict[str, Any] = dict(ctx.biz.opening_hours or {})
    for key in dash.DAY_KEYS:
        if key not in body.hours:
            continue
        val = body.hours.get(key)
        if val is None:
            hours[key] = None
            continue
        if isinstance(val, dict):
            open_t = val.get("open") or val.get("start")
            close_t = val.get("close") or val.get("end")
            val = [open_t, close_t] if open_t and close_t else None
            if val is None:
                hours[key] = None
                continue
        if not (isinstance(val, (list, tuple)) and len(val) == 2):
            raise MobileError(422, "validation_error",
                              "Hours sahi nahi hain.")
        try:
            open_h, open_m = str(val[0]).split(":")[:2]
            close_h, close_m = str(val[1]).split(":")[:2]
            open_t = time(int(open_h), int(open_m))
            close_t = time(int(close_h), int(close_m))
        except (ValueError, TypeError):
            raise MobileError(422, "validation_error",
                              "Hours ka time sahi chuno.") from None
        if close_t <= open_t:
            raise MobileError(
                422, "validation_error",
                "Band hone ka time khulne ke baad rakho.")
        hours[key] = [open_t.strftime("%H:%M"), close_t.strftime("%H:%M")]
    if not body.confirm_with_bookings:
        # Audit3-C: weekday band YA timing chhota karne par
        # phasne wali aane wali booking = warning, confirm
        # bina kuch save nahi (patch_business se pehle).
        from app.services.audit2_guards import (
            booking_list_text, hours_impact_bookings)

        _impact_days, _bk = await hours_impact_bookings(
            db, ctx.biz.id, ctx.biz.timezone,
            ctx.biz.opening_hours, hours)
        if _bk:
            _labels = ", ".join(
                dash.DAY_LABELS[d] for d in _impact_days
                if any(b["day"] == d for b in _bk))
            _closed = any(b.get("impact") == "closed" for b in _bk)
            _what = "band karne" if _closed else \
                "timing chhota karne"
            raise MobileError(
                409, "weekday_has_bookings",
                f"{_labels} {_what} par {len(_bk)} aane wali "
                f"booking nayi timing se bahar ho jayegi: "
                f"{booking_list_text(_bk)}. Pehle unhe "
                "cancel/reschedule karo, ya confirm karke phir "
                "save karo — confirm bina kuch save nahi hua, "
                "booking waisi ki waisi rahegi.")
    await patch_business(
        payload=BusinessPatch(opening_hours=hours),
        admin=ctx.admin, db=db)
    await db.refresh(ctx.biz)
    return ok_body(await _settings_payload(db, ctx))


class SettingsTogglesBody(BaseModel):
    ai_enabled: bool | None = None
    voice: bool | None = None
    photo: bool | None = None
    reminder: bool | None = None
    memory: bool | None = None
    approval_alert: bool | None = None
    lead_alert: bool | None = None
    handoff_alert: bool | None = None
    morning_report: bool | None = None


@router.post("/settings/toggles")
async def mobile_settings_toggles(
    body: SettingsTogglesBody,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """AI + notification toggles — jo field aaye wahi badle,
    baaki barkarar (patch_business merge). AI band se chalu ho
    to ruke message requeue bhi wahi karta hai."""
    from app.api.admin import BusinessPatch, patch_business

    ai_updates: dict[str, Any] = {}
    if body.ai_enabled is not None:
        ai_updates["enabled"] = bool(body.ai_enabled)
    for field in ("voice", "photo", "reminder", "memory"):
        val = getattr(body, field)
        if val is not None:
            ai_updates[field] = bool(val)
    notif_updates: dict[str, Any] = {}
    for field in ("approval_alert", "lead_alert",
                  "handoff_alert", "morning_report"):
        val = getattr(body, field)
        if val is not None:
            notif_updates[field] = bool(val)
    if not ai_updates and not notif_updates:
        raise MobileError(422, "validation_error",
                          "Koi toggle nahi aaya.")
    await patch_business(
        payload=BusinessPatch(
            ai=ai_updates or None,
            notifications=notif_updates or None,
        ),
        admin=ctx.admin, db=db)
    await db.refresh(ctx.biz)
    return ok_body(await _settings_payload(db, ctx))


class SettingsDiscountBody(BaseModel):
    discount_limit_percent: int = Field(ge=0, le=50)


@router.post("/settings/discount")
async def mobile_settings_discount(
    body: SettingsDiscountBody,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Discount limit (%) — web stepper wala hi DB write."""
    from app.api.admin import BusinessPatch, patch_business

    await patch_business(
        payload=BusinessPatch(
            ai={"discount_limit_percent": int(body.discount_limit_percent)}),
        admin=ctx.admin, db=db)
    await db.refresh(ctx.biz)
    return ok_body(await _settings_payload(db, ctx))


class SettingsBookingBody(BaseModel):
    min_lead_minutes: int | None = None
    buffer_min: int | None = None


@router.post("/settings/booking")
async def mobile_settings_booking(
    body: SettingsBookingBody,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Booking settings (min lead / buffer) — web wala hi
    merge-save, closed_dates barkarar rehte hain."""
    dash = _dash()
    updates: dict[str, Any] = {}
    if body.min_lead_minutes is not None:
        if not 0 <= body.min_lead_minutes <= 10080:
            raise MobileError(
                422, "validation_error",
                "Booking ka pehle samay 0 se 10080 minute ke beech rakho.")
        updates["min_lead_minutes"] = int(body.min_lead_minutes)
    if body.buffer_min is not None:
        if not 0 <= body.buffer_min <= 480:
            raise MobileError(
                422, "validation_error",
                "Do booking ke beech ka samay 0 se 480 minute ke "
                "beech rakho.")
        updates["buffer_min"] = int(body.buffer_min)
    if not updates:
        raise MobileError(422, "validation_error",
                          "Koi booking setting nahi aayi.")
    await dash._save_booking_settings(db, ctx.biz, **updates)
    return ok_body(await _settings_payload(db, ctx))


class SettingsDeviceBody(BaseModel):
    sound: bool | None = None
    volume: int | None = Field(default=None, ge=0, le=100)
    motion: str | None = Field(default=None, max_length=20)


@router.post("/settings/device")
async def mobile_settings_device(
    body: SettingsDeviceBody,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Sound/volume/motion pasand. Web par ye device-local hain;
    mobile ke liye settings JSON me save hoti hai (schema
    badlav nahi) taaki app dobara khulne par wahi chale."""
    if body.motion is not None and body.motion not in ("full", "kam"):
        raise MobileError(422, "validation_error",
                          "Motion sahi nahi hai.")
    settings = dict(ctx.biz.settings or {})
    device = dict(settings.get("device") or {})
    if body.sound is not None:
        device["sound"] = bool(body.sound)
    if body.volume is not None:
        device["volume"] = int(body.volume)
    if body.motion is not None:
        device["motion"] = body.motion
    settings["device"] = device
    ctx.biz.settings = settings
    await db.commit()
    return ok_body(await _settings_payload(db, ctx))


class SettingsUiLanguageBody(BaseModel):
    ui_language: str = Field(max_length=20)


@router.post("/settings/ui-language")
async def mobile_settings_ui_language(
    body: SettingsUiLanguageBody,
    ctx: MobileContext = Depends(require_mobile_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Dashboard/app bhasha — web me owner-gate nahi hai, har
    admin apni pasand badal sakta hai; wahi yahan."""
    lang = (body.ui_language or "").strip().lower()
    if lang not in ("hinglish", "english", "hindi"):
        raise MobileError(422, "validation_error",
                          "Bhasha sahi nahi hai.")
    ctx.admin.ui_language = lang
    await db.commit()
    return ok_body({
        **_contract_fields(ctx.admin, ctx.biz),
        "ui_language": lang,
        "user": _user_shape(ctx.admin),
        "business": _business_shape(ctx.biz),
    })


# ------------------------------------------------------- Settings: WhatsApp

class WhatsAppConnectBody(BaseModel):
    wa_phone_number_id: str = Field(min_length=8, max_length=20)


@router.post("/settings/whatsapp-connect")
async def mobile_settings_whatsapp_connect(
    body: WhatsAppConnectBody,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Meta Phone Number ID claim — audit-fix (High 8).

    Bina ownership proof ke naya claim live nahi hota: pending/
    manual-approval state me jata hai. Maujooda connected number
    waisa hi chalta rehta hai. Approval ka raasta faisla baki hai
    (report me likha hai) — tab tak koi doosre ka number pehle
    claim karke asal owner ko rok nahi sakta, kyunki live ID
    sirf approval par milegi.
    """
    number_id = body.wa_phone_number_id.strip()
    if not number_id.isdigit() or not (8 <= len(number_id) <= 20):
        raise MobileError(422, "validation_error",
                          "Number ID sahi daalo (sirf ank).")
    # Audit-3: platform/demo Number ID claim band — ye hamara
    # number hai, kisi tenant ka business number nahi banega.
    from app.services.wa_claim import is_platform_number_id

    if is_platform_number_id(number_id, get_settings()):
        raise MobileError(
            409, "conflict",
            "Ye platform/demo number hai. Apne business ki "
            "Number ID daalo.")
    if ctx.biz.wa_phone_number_id == number_id:
        from app.services.wa_claim import clear_claim

        clear_claim(ctx.biz)
        await db.commit()
        payload = await _settings_payload(db, ctx)
        payload["wa_claim_status"] = "already_connected"
        return ok_body(payload)
    clash = (
        await db.execute(
            select(Business.id).where(
                Business.wa_phone_number_id == number_id,
                Business.id != ctx.biz.id,
            )
        )
    ).scalars().first()
    if clash is not None:
        raise MobileError(
            409, "conflict",
            "Ye Number ID pehle se kisi aur business se judi hai.")
    # Audit-2 squatting band (web jaisa hi niyam): sirf taaza
    # (expiry baki) pending claim rokega, expired nahi.
    now = datetime.now(timezone.utc)
    pending_clash = (
        await db.execute(
            select(Business.id).where(
                Business.wa_pending_phone_number_id == number_id,
                Business.id != ctx.biz.id,
                Business.wa_claim_code_expires_at.is_not(None),
                Business.wa_claim_code_expires_at > now,
            )
        )
    ).scalars().first()
    if pending_clash is not None:
        raise MobileError(
            409, "conflict",
            "Ye Number ID pehle se approval ke intezaar me hai.")
    # Expired pending claim saaf karo, warna pending unique
    # index naya claim DB par rok dega.
    await db.execute(
        update(Business)
        .where(
            Business.wa_pending_phone_number_id == number_id,
            Business.id != ctx.biz.id,
            or_(
                Business.wa_claim_code_expires_at.is_(None),
                Business.wa_claim_code_expires_at <= now,
            ),
        )
        .values(
            wa_pending_phone_number_id=None,
            wa_claim_status=None,
            wa_claim_code_hash=None,
            wa_claim_code_expires_at=None,
        )
    )
    from app.services.wa_claim import fetch_display_number, set_claim

    # Audit-3 Meta-side proof: display number Graph se aayega,
    # owner ke bole number se kabhi nahi. Display na mile to
    # claim pending rahega aur approve nahi hoga.
    display_number = await fetch_display_number(
        number_id, get_settings())
    claim_code = set_claim(ctx.biz, number_id, display_number)
    db.add(_security_event(
        ctx.biz.id, "owner_alert",
        endpoint="/api/mobile/v1/settings/whatsapp-connect",
        action="wa_number_claim_pending",
        username=ctx.admin.username))
    try:
        await db.commit()
    except IntegrityError:
        # Parallel claim race: pending unique index ne roka.
        await db.rollback()
        raise MobileError(
            409, "conflict",
            "Ye Number ID pehle se approval ke intezaar me hai."
        ) from None
    payload = await _settings_payload(db, ctx)
    payload["wa_claim_status"] = "pending_approval"
    payload["wa_claim_code"] = claim_code
    send_to = str(getattr(
        get_settings(), "wa_platform_display_number", "") or "").strip()
    payload["wa_claim_send_to"] = send_to
    payload["wa_claim_meta_verified"] = bool(display_number)
    if display_number:
        payload["message"] = (
            f"Proof code {claim_code} hai. Apne business "
            f"WhatsApp number ({display_number}) se "
            + (f"{send_to} par " if send_to else
               "hamare diye hue WhatsApp number par ")
            + "ye code bhejo, tabhi WhatsApp judega. "
            "Code 30 minute chalega.")
    else:
        payload["message"] = (
            "Meta se ye Number ID verify nahi hua, isliye "
            "abhi WhatsApp nahi judega. Number ID aur Meta "
            "setup check karke dobara connect karo.")
    return ok_body(payload)


@router.post("/settings/whatsapp-disconnect")
async def mobile_settings_whatsapp_disconnect(
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    from app.services.wa_claim import clear_claim

    ctx.biz.wa_phone_number_id = None
    # Audit-2: disconnect par claim code (hash+expiry) bhi saaf.
    clear_claim(ctx.biz)
    await db.commit()
    return ok_body(await _settings_payload(db, ctx))


# ------------------------------------------------------- Settings: logo

@router.post("/settings/logo")
async def mobile_settings_logo_upload(
    file: UploadFile = File(...),
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Business logo — web wala hi niyam (1 MB cap, magic bytes
    se asal image type, DB me save)."""
    dash = _dash()
    data = await file.read(dash._LOGO_MAX_BYTES + 1)
    if len(data) > dash._LOGO_MAX_BYTES:
        raise MobileError(422, "validation_error",
                          "Logo 1 MB se bada hai, chhoti image dalo.")
    mime = dash._logo_mime(data)
    if mime is None:
        raise MobileError(422, "validation_error",
                          "Sirf PNG, JPG ya WebP image chalegi.")
    ctx.biz.logo_data = data
    ctx.biz.logo_mime = mime
    await db.commit()
    return ok_body(await _settings_payload(db, ctx))


@router.get("/logo")
async def mobile_business_logo(
    ctx: MobileContext = Depends(require_mobile_admin),
) -> Response:
    """Is business ka logo (topbar/profile avatar) — business_id
    token se server-injected, doosre business ka logo kabhi nahi."""
    if not ctx.biz.logo_data:
        raise MobileError(404, "not_found", "Logo nahi hai.")
    return Response(
        content=ctx.biz.logo_data,
        media_type=ctx.biz.logo_mime or "image/png",
        headers={"Cache-Control": "private, max-age=86400"},
    )


@router.post("/settings/logo/remove")
async def mobile_settings_logo_remove(
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    ctx.biz.logo_data = None
    ctx.biz.logo_mime = None
    await db.commit()
    return ok_body(await _settings_payload(db, ctx))


# ------------------------------------------------------- Settings: staff

class StaffAddBody(BaseModel):
    name: str = Field(min_length=1, max_length=80)


class StaffBreaksBody(BaseModel):
    break_start: str | None = Field(default=None, max_length=8)
    break_end: str | None = Field(default=None, max_length=8)
    # Audit3-C: break samay me booking ho to pehle 409 warning;
    # confirm_with_bookings=true ke saath dobara bhejo tabhi
    # save hoga (band din wala hi niyam).
    confirm_with_bookings: bool = False


class StaffServicesBody(BaseModel):
    service_ids: list[int] = Field(default_factory=list, max_length=200)


async def _own_staff(
    db: AsyncSession, business_id: int, staff_id: int
) -> Staff:
    member = (
        await db.execute(
            select(Staff).where(
                Staff.id == staff_id, Staff.business_id == business_id)
        )
    ).scalar_one_or_none()
    if member is None:
        raise MobileError(404, "not_found", "Staff nahi mila.")
    return member


@router.post("/settings/staff")
async def mobile_settings_staff_add(
    body: StaffAddBody,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Staff (stylist) jodo — web wala hi logic
    (admin.create_staff: trim + duplicate rok)."""
    from app.api.admin import StaffCreate, create_staff

    name_clean = " ".join(body.name.split())
    if not name_clean:
        raise MobileError(
            422, "validation_error",
            _dash()._msg(ctx.admin, "err.staff_name"))
    try:
        result = await create_staff(
            payload=StaffCreate(name=name_clean),
            admin=ctx.admin, db=db)
    except HTTPException as exc:
        raise _http_to_mobile(exc, "Staff nahi juda.") from None
    payload = await _settings_payload(db, ctx)
    payload["staff_member"] = _jsonable(result)
    payload["message"] = _dash()._msg(ctx.admin, "msg.staff_added")
    return ok_body(payload)


@router.post("/settings/staff/{staff_id}/breaks")
async def mobile_settings_staff_breaks(
    staff_id: int,
    body: StaffBreaksBody,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Staff ka roz ka break — web wala hi niyam (dono khali =
    break hatao, working_hours ke baaki hisse barkarar)."""
    member = await _own_staff(db, ctx.biz.id, staff_id)
    start_raw = (body.break_start or "").strip()
    end_raw = (body.break_end or "").strip()
    hours = dict(member.working_hours or {})
    if not start_raw and not end_raw:
        hours.pop("breaks", None)
        member.working_hours = hours
        await db.commit()
        payload = await _settings_payload(db, ctx)
        payload["message"] = "Break hat gaya"
        return ok_body(payload)
    try:
        s_hh, s_mm = start_raw.split(":")[:2]
        e_hh, e_mm = end_raw.split(":")[:2]
        start_t = time(int(s_hh), int(s_mm))
        end_t = time(int(e_hh), int(e_mm))
    except (ValueError, TypeError):
        raise MobileError(422, "validation_error",
                          "Break ka time sahi chuno.") from None
    if end_t <= start_t:
        raise MobileError(422, "validation_error",
                          "Break ka ant shuruaat se baad rakho.")
    if not body.confirm_with_bookings:
        # Audit3-C: naye break me phasne wali booking par
        # warning pehle — bina confirm break save nahi hoga.
        from app.services.audit2_guards import (
            booking_list_text, staff_break_impact_bookings,
            staff_break_window)

        _bk = await staff_break_impact_bookings(
            db, ctx.biz.id, ctx.biz.timezone, member.id,
            start_t.strftime("%H:%M"), end_t.strftime("%H:%M"),
            old_break=staff_break_window(member.working_hours))
        if _bk:
            raise MobileError(
                409, "break_has_bookings",
                f"{member.name} ke break "
                f"({start_t.strftime('%H:%M')} – "
                f"{end_t.strftime('%H:%M')}) me {len(_bk)} "
                f"aane wali booking hai: "
                f"{booking_list_text(_bk)}. Pehle unhe "
                "cancel/reschedule karo, ya confirm karke phir "
                "save karo — confirm bina break save nahi hua, "
                "booking waisi ki waisi rahegi.")
    hours["breaks"] = [[start_t.strftime("%H:%M"),
                        end_t.strftime("%H:%M")]]
    member.working_hours = hours
    await db.commit()
    payload = await _settings_payload(db, ctx)
    payload["message"] = "Break save ho gaya"
    return ok_body(payload)


@router.post("/settings/staff/{staff_id}/services")
async def mobile_settings_staff_services(
    staff_id: int,
    body: StaffServicesBody,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Staff ki services mapping — web wala hi niyam (sirf is
    business ki live services; khaali list = sab eligible)."""
    member = await _own_staff(db, ctx.biz.id, staff_id)
    valid_ids = set(
        (
            await db.execute(
                select(Service.id).where(
                    Service.business_id == ctx.biz.id,
                    Service.status == "live",
                )
            )
        ).scalars().all()
    )
    wanted = {int(i) for i in body.service_ids} & valid_ids
    await db.execute(
        delete(StaffService).where(StaffService.staff_id == member.id))
    await db.flush()
    for service_id in sorted(wanted):
        db.add(StaffService(staff_id=member.id, service_id=service_id))
    await db.commit()
    payload = await _settings_payload(db, ctx)
    payload["message"] = _dash()._msg(
        ctx.admin, "msg.staff_services_saved")
    return ok_body(payload)


class StaffDeactivateBody(BaseModel):
    confirm_with_bookings: bool = False
    reassign_to_staff_id: int | None = None


@router.post("/settings/staff/{staff_id}/deactivate")
async def mobile_settings_staff_deactivate(
    staff_id: int,
    body: StaffDeactivateBody | None = None,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Staff band karo — asal DB UPDATE active=false (web jaisa).
    Upcoming booking ho to confirm/reassign bina band nahi."""
    member = await _own_staff(db, ctx.biz.id, staff_id)
    member_name = member.name
    body = body or StaffDeactivateBody()
    from app.services.audit2_guards import (
        booking_list_text, upcoming_staff_bookings)
    _bk = await upcoming_staff_bookings(
        db, ctx.biz.id, member.id, ctx.biz.timezone)
    # Reassign chuna hai to alag confirm nahi chahiye (web wala
    # hi niyam); galat target/rukawat par saaf error, band nahi.
    if _bk and not body.confirm_with_bookings \
            and not body.reassign_to_staff_id:
        raise MobileError(
            409, "staff_has_bookings",
            f"{member_name} ki {len(_bk)} aane wali booking hai: "
            f"{booking_list_text(_bk)}. Pehle reassign karo ya "
            "confirm karke band karo.")
    _moved_ids: list[int] = []
    if _bk and body.reassign_to_staff_id:
        _target = (await db.execute(select(Staff).where(
            Staff.id == body.reassign_to_staff_id,
            Staff.business_id == ctx.biz.id,
            Staff.active.is_(True),
            Staff.id != member.id))).scalar_one_or_none()
        if _target is None:
            raise MobileError(422, "validation_error",
                              "Reassign wala staff sahi chuno.")
        # Jaanch pehle, move baad me (teeno raaste ek hi sach):
        # service mapping eligibility, target ke working
        # hours/weekly off/break us samay par, overlap.
        from app.services.help_bot import (
            is_booking_overlap_error,
            queue_google_sync_after_reassign,
            staff_reassign_problem,
            upcoming_reassign_bookings,
        )

        _bookings = await upcoming_reassign_bookings(
            db, ctx.biz, int(member.id))
        _problem = await staff_reassign_problem(
            db, ctx.biz, member, _target, _bookings)
        if _problem is not None:
            raise MobileError(
                409, _problem["code"], _problem["message"])
        _moved_ids = [b["id"] for b in _bookings]
        _target_name = _target.name
        try:
            if _moved_ids:
                await db.execute(update(Appointment).where(
                    Appointment.business_id == ctx.biz.id,
                    Appointment.id.in_(_moved_ids),
                    Appointment.staff_id == member.id,
                    Appointment.status == "confirmed",
                ).values(staff_id=_target.id))
            member.active = False
            await db.commit()
        except IntegrityError as exc:
            # Race overlap: DB constraint — 500 nahi, saaf 409;
            # rollback se deactivate aadha nahi hoga.
            await db.rollback()
            if not is_booking_overlap_error(exc):
                raise
            raise MobileError(
                409, "reassign_overlap",
                f"{_target_name} ke paas us samay pehle se "
                "booking hai — reassign nahi hua, kuch change "
                "nahi hua. Doosra staff chuno.") from None
        # Google sync commit ke baad, best-effort — sync fail
        # ho to deactivate/booking nahi rukega.
        await queue_google_sync_after_reassign(db, _moved_ids)
    else:
        member.active = False
        await db.commit()
    payload = await _settings_payload(db, ctx)
    payload["message"] = _dash()._msg(
        ctx.admin, "msg.staff_deactivated", name=member_name)
    return ok_body(payload)


@router.post("/settings/staff/{staff_id}/delete")
async def mobile_settings_staff_delete(
    staff_id: int,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Staff delete — bina booking history asal delete.

    History hai to purani booking ka record tootega, isliye
    deactivate hoga aur jawab me wajah saaf jayegi (chup-chaap
    nahi). business_id token se, doosre business ka staff 404.
    """
    member = await _own_staff(db, ctx.biz.id, staff_id)
    member_name = member.name
    history = int((await db.execute(
        select(func.count()).select_from(Appointment).where(
            Appointment.staff_id == member.id))).scalar() or 0)
    if history:
        member.active = False
        await db.commit()
        payload = await _settings_payload(db, ctx)
        payload["message"] = _dash()._msg(
            ctx.admin, "msg.staff_delete_history",
            name=member_name, count=history)
        payload["deleted"] = False
        payload["deactivated"] = True
        return ok_body(payload)
    await db.execute(delete(StaffService).where(
        StaffService.staff_id == member.id))
    await db.delete(member)
    await db.commit()
    payload = await _settings_payload(db, ctx)
    payload["message"] = _dash()._msg(
        ctx.admin, "msg.staff_deleted", name=member_name)
    payload["deleted"] = True
    payload["deactivated"] = False
    return ok_body(payload)


@router.post("/settings/staff/{staff_id}/activate")
async def mobile_settings_staff_activate(
    staff_id: int,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Band staff phir chalu karo — asal DB UPDATE active=true
    (web wala hi niyam). Doosre business ka staff 404
    (business_id token se). Usi naam ka doosra chalu staff ho to
    409 saaf err, unique index 500 nahi banega."""
    member = await _own_staff(db, ctx.biz.id, staff_id)
    member_name = member.name
    if not member.active:
        clash = (
            await db.execute(
                select(Staff).where(
                    Staff.business_id == ctx.biz.id,
                    Staff.active.is_(True),
                    Staff.id != member.id,
                    func.lower(Staff.name) == member.name.lower(),
                )
            )
        ).scalar_one_or_none()
        if clash is not None:
            raise MobileError(
                409, "staff_name_taken",
                f"{member_name} naam ka staff pehle se chalu hai.")
        member.active = True
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            raise MobileError(
                409, "staff_name_taken",
                f"{member_name} naam ka staff pehle se chalu hai.",
            ) from None
    payload = await _settings_payload(db, ctx)
    payload["message"] = f"{member_name} phir se chalu ho gaya"
    return ok_body(payload)


# ------------------------------------------------------- Settings: closed days

class ClosedDateBody(BaseModel):
    closed_date: str = Field(min_length=10, max_length=10)
    # Holiday ka naam (Christmas) — optional, settings JSON me
    # booking.closed_date_labels me rehta hai (morefix3).
    label: str | None = Field(default=None, max_length=80)
    confirm_with_bookings: bool = False


def _parse_closed_date(raw: str) -> date:
    try:
        return date.fromisoformat((raw or "").strip())
    except ValueError:
        raise MobileError(422, "validation_error",
                          "Band din ki date sahi chuno.") from None


@router.post("/settings/closed-dates")
async def mobile_settings_closed_date_add(
    body: ClosedDateBody,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    dash = _dash()
    parsed = _parse_closed_date(body.closed_date)
    # Audit-fix: beeta din band karna bekaar hai, list unlimited
    # bhi nahi — aaj se 2 saal ke andar, zyada se zyada 60 din.
    today = datetime.now(
        ZoneInfo(ctx.biz.timezone or "Asia/Kolkata")).date()
    if parsed < today:
        raise MobileError(
            422, "validation_error",
            "Beeta hua din band nahi kar sakte.")
    if parsed > today + timedelta(days=730):
        raise MobileError(
            422, "validation_error",
            "Band din 2 saal ke andar ka rakho.")
    cfg = dash._booking_settings(ctx.biz)
    if (parsed.isoformat() not in cfg["closed_dates"]
            and len(cfg["closed_dates"]) >= 60):
        raise MobileError(
            422, "validation_error",
            "Band din zyada se zyada 60 ho sakte hain.")
    if parsed.isoformat() not in cfg["closed_dates"] and \
            not body.confirm_with_bookings:
        from app.services.audit2_guards import (
            booking_list_text, bookings_on_date)
        _bk = await bookings_on_date(
            db, ctx.biz.id, parsed, ctx.biz.timezone)
        if _bk:
            raise MobileError(
                409, "closed_day_has_bookings",
                f"{parsed.isoformat()} ko {len(_bk)} booking hai: "
                f"{booking_list_text(_bk)}. Band karne se pehle "
                "unhe cancel/reschedule karo, ya confirm karke "
                "phir band karo.")
    closed = sorted(set(cfg["closed_dates"]) | {parsed.isoformat()})
    labels = dict(cfg["closed_date_labels"])
    clean_label = " ".join((body.label or "").split())[:80]
    if clean_label:
        labels[parsed.isoformat()] = clean_label
    await dash._save_booking_settings(
        db, ctx.biz, closed_dates=closed, closed_date_labels=labels)
    payload = await _settings_payload(db, ctx)
    payload["message"] = "Band din jud gaya"
    return ok_body(payload)


@router.post("/settings/closed-dates/remove")
async def mobile_settings_closed_date_remove(
    body: ClosedDateBody,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    dash = _dash()
    parsed = _parse_closed_date(body.closed_date)
    cfg = dash._booking_settings(ctx.biz)
    closed = [d for d in cfg["closed_dates"] if d != parsed.isoformat()]
    labels = {d: v for d, v in cfg["closed_date_labels"].items()
              if d != parsed.isoformat()}
    await dash._save_booking_settings(
        db, ctx.biz, closed_dates=closed, closed_date_labels=labels)
    payload = await _settings_payload(db, ctx)
    payload["message"] = "Band din hat gaya"
    return ok_body(payload)


# ------------------------------------------------------- Settings: team logins

class TeamLoginCreateBody(BaseModel):
    username: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=8, max_length=128)
    password2: str = Field(max_length=128)


class TeamLoginPasswordBody(BaseModel):
    password: str = Field(min_length=8, max_length=128)
    password2: str = Field(max_length=128)


async def _log_team_login(
    db: AsyncSession, request: Request, ctx: MobileContext,
    action: str, target_username: str,
) -> None:
    """Team-login security log — web wala hi pattern
    (dashboard _log_team_login_event)."""
    db.add(SecurityEvent(
        business_id=ctx.biz.id,
        event_type="owner_alert",
        severity="low",
        details={
            "endpoint": "/api/mobile/v1/settings/team-logins",
            "action": action,
            "username_hash": hashlib.sha256(
                target_username.encode("utf-8")).hexdigest()[:16],
            "actor_hash": hashlib.sha256(
                (ctx.admin.username or "").encode("utf-8")
            ).hexdigest()[:16],
            "ip": _client_ip(request),
        },
    ))
    await db.commit()


@router.post("/settings/team-logins")
async def mobile_settings_team_login_create(
    body: TeamLoginCreateBody,
    request: Request,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Dashboard access (team login) banao — web wala hi niyam
    (role='staff', password hash, security log)."""
    # Audit-fix (High 9): username hamesha lowercase store —
    # "Owner2" aur "owner2" ek hi login hai, duplicate banega hi
    # nahi, dono ka login 500 bhi nahi hoga.
    username = body.username.strip().lower()
    if not re.fullmatch(r"[A-Za-z0-9_.\-]{3,32}", username):
        raise MobileError(
            422, "validation_error",
            "Username 3-32 akshar ka rakho "
            "(sirf angrezi akshar, number, _ . -).")
    if len(body.password) < 8:
        raise MobileError(422, "validation_error",
                          "Password kam se kam 8 akshar ka rakho.")
    if body.password != body.password2:
        raise MobileError(422, "validation_error",
                          "Dono password ek jaise nahi hain.")
    existing = (
        await db.execute(
            select(AdminUser).where(
                func.lower(AdminUser.username) == username
            ).order_by(AdminUser.id.asc()))
    ).scalars().first()
    if existing is not None:
        raise MobileError(409, "conflict",
                          "Ye username pehle se hai, doosra chuno.")
    db.add(AdminUser(
        business_id=ctx.biz.id,
        username=username,
        password_hash=_password_hash.hash(body.password),
        role="staff",
    ))
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise MobileError(
            409, "conflict",
            "Ye username pehle se hai, doosra chuno.") from None
    await _log_team_login(db, request, ctx, "team_login_created", username)
    payload = await _settings_payload(db, ctx)
    payload["message"] = "Team login ban gaya"
    return ok_body(payload)


async def _own_team_login(
    db: AsyncSession, business_id: int, account_id: int
) -> AdminUser:
    target = (
        await db.execute(
            select(AdminUser).where(
                AdminUser.id == account_id,
                AdminUser.business_id == business_id,
            )
        )
    ).scalar_one_or_none()
    if target is None:
        raise MobileError(404, "not_found", "Team login nahi mila.")
    return target


@router.post("/settings/team-logins/{account_id}/password")
async def mobile_settings_team_login_password(
    account_id: int,
    body: TeamLoginPasswordBody,
    request: Request,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    if len(body.password) < 8:
        raise MobileError(422, "validation_error",
                          "Password kam se kam 8 akshar ka rakho.")
    if body.password != body.password2:
        raise MobileError(422, "validation_error",
                          "Dono password ek jaise nahi hain.")
    target = await _own_team_login(db, ctx.biz.id, account_id)
    # Audit-2 (web jaisa niyam): team reset sirf staff ke liye;
    # doosre owner ka password yahan se nahi badlega.
    if target.role != "staff":
        raise MobileError(
            422, "validation_error",
            "Owner ka password yahan se nahi badalta.")
    target_username = target.username
    target.password_hash = _password_hash.hash(body.password)
    target.token_version = int(
        getattr(target, "token_version", 0) or 0) + 1
    # Audit-fix: password badla to us account ke purane mobile
    # sessions revoke — chori token nahi chalega.
    await db.execute(
        update(MobileSession)
        .where(
            MobileSession.admin_user_id == target.id,
            MobileSession.revoked_at.is_(None),
        )
        .values(revoked_at=_now(), expo_push_token=None,
                push_platform=None, push_updated_at=None)
    )
    await db.commit()
    await _log_team_login(
        db, request, ctx, "team_login_password_reset", target_username)
    payload = await _settings_payload(db, ctx)
    payload["message"] = f"{target_username} ka password badal gaya"
    return ok_body(payload)


@router.post("/settings/team-logins/{account_id}/delete")
async def mobile_settings_team_login_delete(
    account_id: int,
    request: Request,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Dashboard access hatao — web wala hi niyam (khud ko ya
    owner ko delete nahi kar sakte)."""
    target = await _own_team_login(db, ctx.biz.id, account_id)
    if target.id == ctx.admin.id:
        raise MobileError(422, "validation_error",
                          "Apna hi access delete nahi kar sakte.")
    if (target.role or "owner") == "owner":
        raise MobileError(422, "validation_error",
                          "Owner ka access delete nahi hota.")
    target_username = target.username
    await db.delete(target)
    await db.commit()
    await _log_team_login(
        db, request, ctx, "team_login_deleted", target_username)
    payload = await _settings_payload(db, ctx)
    payload["message"] = "Dashboard access hata diya gaya"
    return ok_body(payload)


# ------------------------------------------------------- Settings: own password

class OwnPasswordBody(BaseModel):
    current_password: str = Field(max_length=512)
    new_password: str = Field(max_length=128)
    new_password2: str = Field(max_length=128)


@router.post("/settings/password")
async def mobile_settings_password(
    body: OwnPasswordBody,
    request: Request,
    ctx: MobileContext = Depends(require_mobile_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Apna password badlo — purana verify karke DB UPDATE
    (web settings_change_own_password jaisa; galat purana
    security_events me log hota hai)."""
    if not _password_hash.verify(
            body.current_password, ctx.admin.password_hash):
        db.add(_security_event(
            ctx.biz.id, "auth_failure",
            endpoint="/api/mobile/v1/settings/password",
            action="password_change_failed",
            username=ctx.admin.username,
            ip=_client_ip(request),
        ))
        await db.commit()
        raise MobileError(422, "validation_error",
                          "Purana password galat hai.")
    if len(body.new_password) < 8:
        raise MobileError(422, "validation_error",
                          "Naya password kam se kam 8 akshar ka rakho.")
    if body.new_password != body.new_password2:
        raise MobileError(422, "validation_error",
                          "Dono naye password ek jaise nahi hain.")
    ctx.admin.password_hash = _password_hash.hash(body.new_password)
    ctx.admin.token_version = int(
        getattr(ctx.admin, "token_version", 0) or 0) + 1
    # Audit-fix: baaki saare mobile sessions revoke (ye wala
    # session chalta rahega taaki owner bahar na ho jaye).
    await db.execute(
        update(MobileSession)
        .where(
            MobileSession.admin_user_id == ctx.admin.id,
            MobileSession.id != ctx.session.id,
            MobileSession.revoked_at.is_(None),
        )
        .values(revoked_at=_now(), expo_push_token=None,
                push_platform=None, push_updated_at=None)
    )
    await db.commit()
    return ok_body({
        "password_changed": True,
        "message": "Password badal gaya",
        # Ye device naya token lega, purane sab mar gaye.
        "access_token": create_access_token(
            ctx.admin.id, ctx.session.id,
            get_settings().jwt_secret,
            token_version=int(ctx.admin.token_version or 0)),
        "access_expires_in": ACCESS_TTL_SECONDS,
    })


# ---------------------------------------------------------------- Setup review
# Web onboarding wizard (dashboard onboarding_page): 4 step —
# type+audience, price list upload, draft review, WhatsApp.
# Mobile naam setup-review hai; data/action web wala hi hai.

class SetupTypeBody(BaseModel):
    biz_type: str = Field(max_length=20)
    audience: str | None = Field(default=None, max_length=10)


async def _setup_payload(
    db: AsyncSession, ctx: MobileContext
) -> dict[str, Any]:
    dash = _dash()
    from app.services.audience_core import audience_from_settings
    from app.services.price_draft import draft_panel_data

    await db.refresh(ctx.biz)
    await db.refresh(ctx.admin)
    admin, biz = ctx.admin, ctx.biz
    types = [
        {
            "key": k,
            "label": k.capitalize(),
            "demo_name": v["demo_name"],
            "item_label": v["item_label"],
            "action_label": v["action_label"],
            "detail": dash._TYPE_DETAILS.get(k, ""),
        }
        for k, v in dash.TYPE_TEMPLATES.items()
    ]
    has_docs = (
        await db.execute(
            select(func.count(Document.id)).where(
                Document.business_id == biz.id,
                Document.status != "deleted",
            )
        )
    ).scalar_one()
    status = biz.onboarding_status or "pending"
    if status == "completed" or biz.wa_phone_number_id:
        wizard_step = 4
    elif status in ("price_list_uploaded", "draft_confirmed") or has_docs:
        wizard_step = 3
    elif status == "type_chosen":
        wizard_step = 2
    else:
        wizard_step = 1
    first_inbound_at = await dash._last_inbound_message_at(db, biz.id)
    wa_connected = bool(biz.wa_phone_number_id) and first_inbound_at is not None
    # A-OB1: WhatsApp asal me jud gaya to wizard completed —
    # web page wala hi DB write yahan bhi hota hai.
    if wa_connected and status != "completed":
        biz.onboarding_status = "completed"
        await db.commit()
        await db.refresh(biz)
        status = "completed"
    go_live_checklist = [
        {
            "label": dash._msg(admin, "onboarding.check_wa_label"),
            "link": "/dashboard/settings#wa-connect",
            "link_label": dash._msg(admin, "onboarding.check_wa_link"),
            "done": bool(biz.wa_phone_number_id),
            "note": dash._msg(admin, "onboarding.check_wa_done")
            if biz.wa_phone_number_id
            else dash._msg(admin, "onboarding.check_wa_pending"),
        },
        {
            "label": dash._msg(admin, "onboarding.check_first_label"),
            "done": first_inbound_at is not None,
            "note": (
                dash._msg(
                    admin, "onboarding.check_first_done",
                    when=dash._fmt_dt(
                        first_inbound_at,
                        ZoneInfo(biz.timezone or "Asia/Kolkata"), admin))
                if first_inbound_at
                else dash._msg(admin, "onboarding.check_first_pending")
            ),
        },
        {
            "label": dash._msg(admin, "onboarding.check_price_label"),
            "link": "/dashboard/documents",
            "link_label": dash._msg(admin, "onboarding.check_price_link"),
            "done": status in (
                "price_list_uploaded", "draft_confirmed", "completed"),
            "note": (
                dash._msg(admin, "onboarding.check_price_done")
                if status in (
                    "price_list_uploaded", "draft_confirmed", "completed")
                else dash._msg(admin, "onboarding.check_price_pending")
            ),
        },
        {
            "label": dash._msg(admin, "onboarding.check_template_label"),
            "done": None,
            "note": dash._msg(admin, "onboarding.check_template_note"),
        },
        {
            "label": dash._msg(admin, "onboarding.check_prod_label"),
            "done": None,
            "note": dash._msg(admin, "onboarding.check_prod_note"),
        },
    ]
    latest_price_doc = await _latest_price_doc(db, biz.id)
    draft_panel = (
        await draft_panel_data(db, biz, latest_price_doc)
        if latest_price_doc is not None else None
    )
    return {
        "types": types,
        "biz_type": biz.type or "salon",
        "audience": audience_from_settings(biz.settings) or "",
        "onboarding_status": biz.onboarding_status,
        "wizard_step": wizard_step,
        "draft": _jsonable(draft_panel),
        "draft_doc_id": latest_price_doc.id if latest_price_doc else None,
        "wa_number_masked": (
            "••••" + str(biz.wa_phone_number_id)[-4:]
            if str(biz.wa_phone_number_id or "").isdigit()
            and len(str(biz.wa_phone_number_id)) >= 4
            else ""
        ),
        "wa_connected": wa_connected,
        "wa_setup_pending": (
            bool(biz.wa_phone_number_id) and first_inbound_at is None),
        "go_live_checklist": go_live_checklist,
        "tpl": dash._tpl(biz),
    }


@router.get("/setup-review")
async def mobile_setup_review(
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Web wizard review data (owner-only, web gate jaisa)."""
    return ok_body(await _setup_payload(db, ctx))


@router.post("/setup-review/type")
async def mobile_setup_review_type(
    body: SetupTypeBody,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Step 1: business type + audience save — web
    onboarding_type wala hi DB write."""
    from app.api.admin import (
        BusinessPatch,
        BusinessTypeRequest,
        patch_business,
        set_business_type,
    )

    dash = _dash()
    if body.biz_type not in dash.TYPE_TEMPLATES:
        raise MobileError(422, "validation_error",
                          "Business type sahi nahi hai.")
    if body.audience is not None and body.audience not in (
            "", "mens", "womens", "both"):
        raise MobileError(422, "validation_error",
                          "Audience sahi nahi hai.")
    await set_business_type(
        payload=BusinessTypeRequest(type=body.biz_type),  # type: ignore[arg-type]
        admin=ctx.admin, db=db)
    if body.audience is not None:
        await patch_business(
            payload=BusinessPatch(audience=body.audience),
            admin=ctx.admin, db=db)
    await db.refresh(ctx.biz)
    payload = await _setup_payload(db, ctx)
    payload["message"] = "Type save ho gaya. Labels badal gaye hain"
    return ok_body(payload)


@router.post("/setup-review/finish")
async def mobile_setup_review_finish(
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Step 4 exit: onboarding completed — web
    onboarding_finish wala hi DB write."""
    ctx.biz.onboarding_status = "completed"
    await db.commit()
    return ok_body(await _setup_payload(db, ctx))


# ------------------------------------------------------- Ek-PDF onboarding
# Web onboarding wala hi backend (app/services/business_pdf.py):
# ek PDF -> draft (sab editable) -> ek transaction me apply.
# business_id token se server-injected hai, client se kabhi nahi.

class BusinessPdfApplyBody(BaseModel):
    draft: dict[str, Any]


@router.post("/setup/business-pdf")
async def mobile_setup_business_pdf(
    request: Request,
    file: UploadFile = File(...),
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Ek PDF upload -> {draft:{business,services,staff,hours,
    closed_dates,faqs,warnings}} confirm screen ke liye."""
    from app.services.business_pdf import (
        BusinessPdfError, extract_business_draft,
    )

    # Audit3-D pdf_guard wiring (mobile raasta).
    from app.services.pdf_guard import (
        UploadTimeout,
        UploadTooLarge,
        body_too_large,
        read_upload_limited,
    )

    if body_too_large(request.headers.get("content-length")):
        raise MobileError(
            413, "validation_error",
            "File 10 MB se badi hai, chhoti file dalo.")
    try:
        raw = await read_upload_limited(file)
    except UploadTooLarge as exc:
        raise MobileError(422, "validation_error", str(exc)) from exc
    except UploadTimeout as exc:
        raise MobileError(408, "validation_error", str(exc)) from exc
    try:
        draft = await extract_business_draft(
            file.filename or "business.pdf", raw,
            biz_type=ctx.biz.type or "salon")
    except BusinessPdfError as exc:
        raise MobileError(422, "validation_error", str(exc)) from None
    return ok_body({"draft": draft})


@router.post("/setup/business-pdf/apply")
async def mobile_setup_business_pdf_apply(
    body: BusinessPdfApplyBody,
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Confirm draft ek transaction me apply — services (price
    truth), staff+timing+mapping, hours, closed dates, FAQ
    knowledge base. Galat data par 422 aur kuch apply nahi."""
    from app.services.business_pdf import (
        BusinessPdfError, apply_business_draft, index_faq_document,
    )

    if len(repr(body.draft)) > 500_000:
        raise MobileError(
            422, "validation_error", "Draft bahut bada hai.")
    try:
        summary = await apply_business_draft(
            db, ctx.biz, ctx.admin.id, body.draft)
        await db.commit()
    except BusinessPdfError as exc:
        await db.rollback()
        raise MobileError(422, "validation_error", str(exc)) from None
    except SQLAlchemyError:
        await db.rollback()
        raise MobileError(
            500, "apply_failed",
            "Save nahi hua, dobara try karo. Kuch aadha apply "
            "nahi hua hai.") from None
    faq_warning = await index_faq_document(
        db, ctx.biz, summary.get("faq_doc_id"))
    warnings = list(summary.get("warnings") or [])
    if faq_warning:
        warnings.append(faq_warning)
    return ok_body({
        "applied": True,
        "services": summary["services"],
        "staff": summary["staff"],
        "faqs": summary["faqs"],
        "closed_dates": summary["closed_dates"],
        "hours_set": summary["hours_set"],
        "warnings": warnings,
        "message": (
            f"Setup ho gaya: {summary['services']} price, "
            f"{summary['staff']} staff, {summary['faqs']} "
            "sawal-jawab save ho gaye."),
    })
