"""M7 Mobile API (/api/mobile/v1) — Step 0 read + Step 4 write + Step 5 push.

Niyam (spec step0-mobile-api-spec-v1.md, Prakash 27 Dec 2026):
- Website cookie login bilkul nahi chhuega: alag router, alag token.
  Dashboard ke routes/cookie waise ke waise hain.
- Demo sirf owner login par hai; staff login sabse last step me
  add hoga. Tab tak staff ko saaf 403 milega, session nahi banega.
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
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pwdlib import PasswordHash
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.admin import get_admin_wa_sender
from app.api.auth import (
    LOGIN_LIMIT,
    _client_ip,
    _login_failures,
    _record_login_failure,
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


def _business_shape(biz: Business) -> dict[str, Any]:
    return {
        "id": biz.id,
        "name": biz.name,
        "type": biz.type,
        "timezone": biz.timezone,
        "onboarding_status": biz.onboarding_status,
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
    now = _now()
    row = await db.get(RateLimitCounter, key)
    if row is None:
        row = RateLimitCounter(key=key, window_start=now, count=0, updated_at=now)
        db.add(row)
        await db.flush()
    if now - row.window_start >= timedelta(seconds=window_seconds):
        row.window_start = now
        row.count = 0
    row.count += 1
    row.updated_at = now
    await db.commit()
    if row.count > limit:
        elapsed = (now - row.window_start).total_seconds()
        return max(1, int(window_seconds - elapsed))
    return None


def _token_pair(
    admin: AdminUser, biz: Business, session: MobileSession, refresh_token: str
) -> dict[str, Any]:
    return ok_body(
        {
            "access_token": create_access_token(
                admin.id, session.id, get_settings().jwt_secret
            ),
            "refresh_token": refresh_token,
            "access_expires_in": ACCESS_TTL_SECONDS,
            "refresh_expires_at": _iso(session.expires_at),
            "user": _user_shape(admin),
            "business": _business_shape(biz),
        }
    )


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
            )
        )
    ).scalar_one_or_none()
    business_id = admin.business_id if admin is not None else None
    # Rate limit pehle, wahi shared counter jo website ka hai — app
    # alag darwaza bana kar limit bypass nahi hogi.
    failures, remaining_minutes = await _login_failures(db, ip)
    if failures >= LOGIN_LIMIT:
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
        await _record_login_failure(db, ip)
        db.add(_security_event(business_id, "auth_failure",
                               endpoint="/api/mobile/v1/auth/login",
                               action="mobile_login_failed",
                               username=username_clean, ip=ip))
        await db.commit()
        raise MobileError(401, "invalid_credentials",
                          "Username ya password galat hai.")
    await _reset_login_failures(db, ip)
    if (admin.role or "owner") != "owner":
        # Demo sirf owner login (Prakash, 27 Dec); staff last step me.
        db.add(_security_event(business_id, "auth_failure",
                               endpoint="/api/mobile/v1/auth/login",
                               action="role_reject",
                               username=username_clean, ip=ip))
        await db.commit()
        raise MobileError(
            403, "forbidden",
            "Demo app abhi sirf owner ke liye hai. Staff login baad me aayega.",
        )
    biz = await db.get(Business, admin.business_id)
    if biz is None:
        raise MobileError(401, "invalid_credentials",
                          "Username ya password galat hai.")
    refresh_token = new_refresh_token()
    session = MobileSession(
        admin_user_id=admin.id,
        business_id=admin.business_id,
        refresh_token_hash=hash_refresh_token(refresh_token),
        device_name=(body.device_name or "").strip()[:80] or None,
        expires_at=_now() + timedelta(days=refresh_ttl_days()),
        last_used_at=_now(),
    )
    admin.last_login_at = _now()
    db.add(session)
    await db.commit()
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
    session = (
        await db.execute(
            select(MobileSession).where(
                (MobileSession.refresh_token_hash == presented)
                | (MobileSession.prev_refresh_token_hash == presented)
            )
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
    if (admin.role or "owner") != "owner":
        session.revoked_at = now
        await db.commit()
        raise MobileError(403, "forbidden",
                          "Demo app abhi sirf owner ke liye hai.")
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

    Demo gate: sirf owner. Staff last step me add hoga, tab ye gate
    khulega — API shape nahi badlega.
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
    if (admin.role or "owner") != "owner":
        db.add(_security_event(biz.id, "auth_failure",
                               endpoint=request.url.path,
                               action="role_reject",
                               username=admin.username,
                               ip=_client_ip(request)))
        await db.commit()
        raise MobileError(403, "forbidden",
                          "Demo app abhi sirf owner ke liye hai.")
    retry_after = await _counter_hit(
        db, f"mobile_api:{admin.id}",
        limit=READ_RATE_LIMIT, window_seconds=60,
    )
    if retry_after:
        raise MobileError(429, "rate_limited",
                          "Bahut zyada request ho gayi. Thodi der baad try karo.",
                          retry_after=retry_after)
    return MobileContext(admin, biz, session)


async def require_mobile_owner(
    ctx: MobileContext = Depends(require_mobile_admin),
) -> MobileContext:
    """Step 4 write endpoints ke liye gate, Step 0 me hi taiyaar.

    Demo me require_mobile_admin hi owner-only hai, isliye ye usi
    par tika hai; staff aane par owner check yahan alag se lagega.
    """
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
        {"user": _user_shape(ctx.admin), "business": _business_shape(ctx.biz)}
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

    business_id token se server-injected hai; client ka bheja
    business id padha hi nahi jata. Wahi token kisi aur session
    (doosra business bhi) par ho to wahan se saaf ho jayega —
    ek device par ek hi account ka push jayega, leak nahi hoga.
    """
    token = body.expo_push_token.strip()
    if not _valid_expo_push_token(token):
        raise MobileError(422, "invalid_push_token",
                          "Push token sahi nahi hai.")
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
    ctx: MobileContext = Depends(require_mobile_owner),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Is session ka push token saaf karo (logout se pehle app bulata hai)."""
    ctx.session.expo_push_token = None
    ctx.session.push_platform = None
    ctx.session.push_updated_at = None
    await db.commit()
    return ok_body({"push_registered": False})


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
        # ye shape sirf authenticated owner ko jata hai aur query
        # business_id server se bandhi hai (_booking_query), isliye
        # doosre business ke customer ka number kabhi nahi jayega.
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
    for starts_at, snap_price, price, offer in week_rows:
        idx = (starts_at.astimezone(tz).date() - monday).days
        if 0 <= idx < 7:
            amt = snap_price if snap_price is not None else (
                offer if offer is not None else price or 0)
            week_totals[idx] += int(Decimal(str(amt)))
    week_chart = [
        {
            "date": (monday + timedelta(days=i)).isoformat(),
            "amount_inr": week_totals[i],
            "is_today": i == today.weekday(),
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
    failed_jobs = (
        await db.execute(
            select(func.count(Job.id))
            .join(Message, Message.id == Job.message_id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(Customer, Customer.id == Conversation.customer_id)
            .where(Customer.business_id == ctx.biz.id,
                   Job.status == "failed",
                   Conversation.is_test.is_not(True))
        )
    ).scalar_one()
    return ok_body(
        {
            "date": today.isoformat(),
            "timezone": ctx.biz.timezone,
            "today": {
                "bookings_count": len(active),
                "cancelled_today": sum(
                    1 for b in bookings if b["status"] == "cancelled"
                ),
                # Aaj ki active bookings ka snapshot jod — web week
                # collection wala hi basis (Q49). PC par verify: web
                # Home par ye number alag se dikhta hai ya week total.
                "collection_inr": sum(b["price_inr"] for b in active),
                "week_collection_inr": sum(week_totals),
                "bookings_delta_vs_yesterday":
                    len(active) - int(yesterday_count),
                "docs_ready": int(docs_ready),
                "docs_processing": int(docs_processing),
                "docs_stuck": docs_stuck,
                "failed_jobs": int(failed_jobs),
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
    limit_inr = int(
        ((ctx.biz.settings or {}).get("ai") or {}).get(
            "discount_limit_inr", 500
        )
        or 500
    )
    items = []
    for approval, customer in rows:
        action = approval.action or {}
        # Web card wala customer itihaas (AP-6): pehle kitni booking.
        visit_count = (
            await db.execute(
                select(func.count(Appointment.id)).where(
                    Appointment.business_id == ctx.biz.id,
                    Appointment.customer_id == customer.id,
                    Appointment.status.in_(["confirmed", "completed"]),
                )
            )
        ).scalar_one()
        last_visit = (
            await db.execute(
                select(func.max(Appointment.starts_at)).where(
                    Appointment.business_id == ctx.biz.id,
                    Appointment.customer_id == customer.id,
                    Appointment.status.in_(["confirmed", "completed"]),
                )
            )
        ).scalar_one()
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
                "limit_inr": limit_inr,
                "limit_over": (
                    int(action["discount_inr"]) - limit_inr
                    if action.get("type") == "discount"
                    and action.get("discount_inr") is not None
                    and int(action["discount_inr"]) > limit_inr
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
            # Poora number sirf authenticated owner ko (Prakash ka
            # faisla); query business_id se bandhi hai.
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
    orders = []
    for order, customer in order_rows:
        item_rows = (
            await db.execute(
                select(OrderItem, Service)
                .join(Service, Service.id == OrderItem.service_id)
                .where(OrderItem.order_id == order.id)
            )
        ).all()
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
            "hot_count": sum(1 for x in items if x["score"] == "hot"),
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
    status: str


class RescheduleRequest(BaseModel):
    new_date: str
    new_time: str


class ApprovalDecideRequest(BaseModel):
    decision: str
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
    ctx: MobileContext = Depends(require_mobile_owner),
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
    appt.status = status
    await db.commit()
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
    ctx: MobileContext = Depends(require_mobile_owner),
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
    appt.status = "confirmed"
    await db.commit()
    item = await _booking_item(db, ctx.biz.id, booking_id)
    return ok_body({"booking": item})


@router.post("/bookings/{booking_id}/reschedule")
async def mobile_booking_reschedule(
    booking_id: int,
    body: RescheduleRequest,
    ctx: MobileContext = Depends(require_mobile_owner),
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
    ctx: MobileContext = Depends(require_mobile_owner),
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
    ctx: MobileContext = Depends(require_mobile_owner),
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
