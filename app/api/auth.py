"""Admin authentication endpoint: POST /auth/login (api.md §5.2).

Audit3 hissa D: password self-reset (forgot/reset), recovery email
set karna, aur do-device session warning ke liye GET /auth/sessions
jode gaye. Login wala hissa waisa hi hai.
"""
import hashlib
import ipaddress
import math
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pwdlib import PasswordHash
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.connection import get_db
from app.db.models import AdminUser, SecurityEvent
from app.security.jwt_auth import create_token, verify_token_payload
from app.services.password_reset import (
    consume_password_reset,
    email_provider_status,
    request_password_reset,
    valid_email,
)

router = APIRouter(prefix="/auth", tags=["auth"])
_password_hash = PasswordHash.recommended()

# Username enumeration (timing) rokne ke liye: unknown username par bhi
# ek dummy hash verify chalta hai, taaki jawab ka samay dono haal me
# ek jaisa rahe (dashboard login wala hi pattern, dashboard.py). Error
# message pehle se hi dono ka ek hai; ye sirf samay ka farak mitata hai.
_DUMMY_PASSWORD_HASH = _password_hash.hash("dummy-password-timing-equalizer")

LOGIN_LIMIT = 5
LOGIN_WINDOW = timedelta(minutes=15)


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=200)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int


def _error_detail(code: str, message: str) -> dict[str, dict[str, str]]:
    return {
        "error": {
            "code": code,
            "message": message,
            "request_id": f"req_{uuid.uuid4().hex[:10]}",
        }
    }


# Login rate limit — ek hi jagah, dono darwazon ke liye (api.md §5:
# 5 galat koshish / 15 min / IP, phir 429). POST /auth/login aur
# dashboard ka POST /dashboard/login yahi helpers use karte hain, isliye
# brute-force dono jagah ek hi rate_limit_counters counter me ginta hai.
# Sirf GALAT koshishein ginti hain; sahi login par counter reset ho jata
# hai. (21 Dec: pehle ye helper har attempt ginta tha aur dashboard ka
# apna alag helper tha — ab ek hi sach hai.)
def _client_ip(request: Request, trusted_hops: int | None = None) -> str:
    """Asli client IP — X-Forwarded-For sirf trusted proxy par mano.

    Audit-fix (28 Dec, High 4): pehle XFF ka PEHLA entry bina jaanch
    client IP ban jata tha — har login attempt me alag nakli XFF
    bhejo, 5/15min rate limit kabhi trigger hi nahi hota tha
    (unlimited brute-force). Ab niyam:
    - trusted_hops=0 (local/direct): XFF poori tarah ignore, socket
      peer hi IP hai.
    - trusted_hops>=1 (Render): hamara proxy asal client ko XFF ke
      AAKHRI hisse me jodta hai; client ke bheje nakli entry usse
      pehle rehte hain. Isliye entry number (kul - hops) lo — nakli
      prefix badalne se IP nahi badlega, limit bypass band.
    - Entry sahi IP na ho ya XFF chhota ho to socket peer par giro.
    """
    peer = ""
    if request.client and request.client.host:
        peer = str(request.client.host).strip()
    if trusted_hops is None:
        try:
            trusted_hops = int(get_settings().trusted_proxy_hops)
        except Exception:
            trusted_hops = 0
    hops = max(0, min(int(trusted_hops), 5))
    if hops:
        forwarded = request.headers.get("x-forwarded-for") or ""
        parts = [p.strip() for p in forwarded.split(",") if p.strip()]
        if len(parts) >= hops:
            candidate = parts[len(parts) - hops]
            try:
                return str(ipaddress.ip_address(candidate))
            except ValueError:
                pass
    if peer:
        try:
            return str(ipaddress.ip_address(peer))
        except ValueError:
            return peer
    return "unknown"


def _login_key(ip: str) -> str:
    """rate_limit_counters key — database.md §3.18 jaisa (login:ip_hash:...),
    IP seedha key me nahi jata."""
    return "login:" + hashlib.sha256(ip.encode("utf-8")).hexdigest()[:16]


async def _login_failures(db: AsyncSession, ip: str) -> tuple[int, int]:
    """(galat koshishein, bacha hua lockout minute) — DB counter se."""
    now = datetime.now(timezone.utc)
    row = (
        await db.execute(
            text(
                "SELECT count, window_start FROM rate_limit_counters WHERE key = :key"
            ),
            {"key": _login_key(ip)},
        )
    ).first()
    if row is None:
        return 0, 0
    count, window_start = row
    if window_start is not None:
        unlock_at = window_start + LOGIN_WINDOW
        if unlock_at <= now:
            return 0, 0
        remaining = max(1, math.ceil((unlock_at - now).total_seconds() / 60))
        return int(count or 0), remaining
    return int(count or 0), 0


async def _record_login_failure(db: AsyncSession, ip: str) -> None:
    """Ek galat koshish counter me jodo. security_events log aur commit
    caller karta hai (har endpoint apna endpoint naam likhta hai)."""
    now = datetime.now(timezone.utc)
    await db.execute(
        text(
            """
            INSERT INTO rate_limit_counters (key, window_start, count, updated_at)
            VALUES (:key, :now, 1, :now)
            ON CONFLICT (key) DO UPDATE SET
                count = CASE
                    WHEN rate_limit_counters.window_start < :cutoff THEN 1
                    ELSE rate_limit_counters.count + 1
                END,
                window_start = CASE
                    WHEN rate_limit_counters.window_start < :cutoff THEN :now
                    ELSE rate_limit_counters.window_start
                END,
                updated_at = :now
            """
        ),
        {"key": _login_key(ip), "now": now, "cutoff": now - LOGIN_WINDOW},
    )


async def _reserve_login_attempt(
    db: AsyncSession, ip: str
) -> tuple[int, int]:
    """Password verify se PEHLE atomic ginti badhao (Audit-2).

    Pehle count padha jata tha, galat password ke baad badhta tha —
    30 parallel request me 13 password check ho gaye jabki limit 5
    hai. Ab ek hi INSERT..ON CONFLICT..RETURNING statement pehle
    slot reserve karta hai aur commit ho jata hai; count limit se
    upar gaya to caller password check kiye bina 429 dega. Sahi
    login par _reset_login_failures counter saaf kar deta hai,
    isliye sahi owner kabhi lock nahi hota. Wapas: (count,
    bacha lockout minute)."""
    now = datetime.now(timezone.utc)
    row = (
        await db.execute(
            text(
                """
                INSERT INTO rate_limit_counters
                    (key, window_start, count, updated_at)
                VALUES (:key, :now, 1, :now)
                ON CONFLICT (key) DO UPDATE SET
                    count = CASE
                        WHEN rate_limit_counters.window_start < :cutoff
                        THEN 1
                        ELSE rate_limit_counters.count + 1
                    END,
                    window_start = CASE
                        WHEN rate_limit_counters.window_start < :cutoff
                        THEN :now
                        ELSE rate_limit_counters.window_start
                    END,
                    updated_at = :now
                RETURNING count, window_start
                """
            ),
            {"key": _login_key(ip), "now": now,
             "cutoff": now - LOGIN_WINDOW},
        )
    ).first()
    await db.commit()
    count = int(row[0]) if row else 1
    window_start = row[1] if row else now
    remaining = 0
    if window_start is not None:
        unlock_at = window_start + LOGIN_WINDOW
        if unlock_at > now:
            remaining = max(
                1, math.ceil((unlock_at - now).total_seconds() / 60))
    return count, remaining


async def _reset_login_failures(db: AsyncSession, ip: str) -> None:
    """Sahi login par counter saaf. Commit caller karta hai."""
    await db.execute(
        text("DELETE FROM rate_limit_counters WHERE key = :key"),
        {"key": _login_key(ip)},
    )


async def _check_login_rate_limit(db: AsyncSession, client_ip: str) -> bool:
    """True = login try kar sakte ho (limit ke neeche). Sirf padhta hai —
    ginti _record_login_failure se badhti hai, sahi login par reset."""
    failures, _remaining = await _login_failures(db, client_ip)
    return failures < LOGIN_LIMIT


@router.post("/login", response_model=TokenResponse)
async def login(
    payload: LoginRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> TokenResponse:
    client_ip = _client_ip(request)
    attempts, _remaining = await _reserve_login_attempt(db, client_ip)
    if attempts > LOGIN_LIMIT:
        db.add(
            SecurityEvent(
                event_type="rate_limit",
                severity="medium",
                payload_hash=hashlib.sha256(client_ip.encode("utf-8")).hexdigest()[:16],
                details={"endpoint": "/auth/login"},
            )
        )
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=_error_detail("RATE_LIMITED", "Too many login attempts. Try again later."),
        )

    # P11 (21 Dec): username strip + case-insensitive — phone
    # keyboard ka capital akshar ya suggestion wala space sahi
    # password par bhi login fail kar deta tha. Jawab phir bhi wahi
    # generic hai (username sahi/galat alag kabhi nahi).
    username_clean = payload.username.strip()
    admin = (
        await db.execute(
            select(AdminUser).where(
                func.lower(AdminUser.username) == username_clean.lower()
            )
        )
    ).scalar_one_or_none()

    if admin is None:
        # Timing barabar rakhne ke liye dummy verify (result fenk do).
        # Short-circuit ("admin is not None and verify(...)") unknown
        # username par verify skip kar deta tha — jawab tez aata tha aur
        # username ka hona/na-hona samay se pata chal sakta tha.
        _password_hash.verify(payload.password, _DUMMY_PASSWORD_HASH)
        valid = False
    else:
        valid = _password_hash.verify(payload.password, admin.password_hash)
    if not valid:
        # Ginti reserve me pehle hi badh chuki hai (Audit-2).
        db.add(
            SecurityEvent(
                business_id=admin.business_id if admin else None,
                event_type="auth_failure",
                severity="medium",
                payload_hash=hashlib.sha256(username_clean.lower().encode("utf-8")).hexdigest()[:16],
                details={"endpoint": "/auth/login"},
            )
        )
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=_error_detail("AUTH_FAILED", "Invalid username or password"),
        )

    settings = get_settings()
    ttl_minutes = 60
    token = create_token(
        str(admin.id), settings.jwt_secret, ttl_minutes=ttl_minutes,
        token_version=int(getattr(admin, "token_version", 0) or 0))
    await _reset_login_failures(db, client_ip)
    admin.last_login_at = datetime.now(timezone.utc)
    await db.commit()
    return TokenResponse(access_token=token, expires_in=ttl_minutes * 60)


# ------------------------------------------------ Audit3 D: self-reset
class ForgotPasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    identifier: str = Field(min_length=1, max_length=254)


class ResetPasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=10, max_length=200)
    new_password: str = Field(min_length=8, max_length=200)


class RecoveryEmailRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=254)


async def _bearer_admin(request: Request, db: AsyncSession) -> AdminUser:
    """Bearer JWT + token_version jaanch (purana token reset ke baad
    yahan bhi marega)."""
    header = request.headers.get("authorization") or ""
    token = header[7:].strip() if header.lower().startswith("bearer ") else ""
    payload = verify_token_payload(token, get_settings().jwt_secret) if token else None
    if not payload or not payload.get("sub"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=_error_detail("AUTH_FAILED", "Login phir se karo"))
    admin = await db.get(AdminUser, int(payload["sub"]))
    if admin is None or int(payload.get("tv") or 0) != int(
            getattr(admin, "token_version", 0) or 0):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=_error_detail("AUTH_FAILED", "Login phir se karo"))
    return admin


@router.post("/forgot-password")
async def forgot_password(
    payload: ForgotPasswordRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Jawab hamesha ek jaisa — account hai ya nahi, email set hai ya
    nahi, provider taiyaar hai ya nahi, bahar se pata nahi chalega.
    Asal wajah server log me hai (password_reset.py)."""
    client_ip = _client_ip(request)
    attempts, _remaining = await _reserve_login_attempt(db, client_ip)
    if attempts <= LOGIN_LIMIT:
        await request_password_reset(db, payload.identifier)
    return {
        "ok": True,
        "message": (
            "Agar is account par email set hai to reset link bhej "
            "diya gaya hai. 30 minute ke andar use karo."),
    }


@router.post("/reset-password")
async def reset_password(
    payload: ResetPasswordRequest,
    db: AsyncSession = Depends(get_db),
) -> dict:
    ok = await consume_password_reset(
        db, payload.token, _password_hash.hash(payload.new_password))
    if not ok:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=_error_detail(
                "RESET_INVALID",
                "Reset link galat hai ya 30 minute beet gaye. "
                "Naya link maango."))
    return {
        "ok": True,
        "message": "Password badal gaya. Purane sab session band "
                   "ho gaye hain, naye password se login karo.",
    }


@router.post("/recovery-email")
async def set_recovery_email(
    payload: RecoveryEmailRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Login haalat me recovery email set karo — bina iske forgot
    wala raasta kaam nahi karega (saaf message, jhootha vaada nahi)."""
    admin = await _bearer_admin(request, db)
    email = valid_email(payload.email)
    if not email:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=_error_detail("VALIDATION", "Sahi email dalo"))
    try:
        await db.execute(
            text("UPDATE admin_users SET email = :email WHERE id = :aid"),
            {"email": email, "aid": admin.id},
        )
        await db.commit()
    except Exception:
        # Doosre account par wahi email (unique index) — 500
        # nahi, saaf wajah. Email kiski hai ye nahi batayenge.
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=_error_detail(
                "EMAIL_TAKEN",
                "Ye email kisi aur account par set hai, "
                "doosra email dalo")) from None
    ready, detail = email_provider_status()
    return {
        "ok": True,
        "email": email,
        "email_ready": ready,
        "message": (
            "Recovery email save ho gaya."
            if ready else
            "Recovery email save ho gaya, par email bhejne ka setup "
            f"abhi baki hai ({detail}). Setup hone tak reset link "
            "nahi jayega."),
    }


@router.get("/sessions")
async def list_sessions(
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Do-device conflict warning ka data: ek se zyada zinda mobile
    session ho to app saaf chetaavni dikhaye (khud band nahi kare —
    owner ka dusra phone bhi ho sakta hai)."""
    admin = await _bearer_admin(request, db)
    rows = (
        await db.execute(
            text(
                "SELECT id, device_name, push_platform, created_at, "
                "last_used_at, expires_at FROM mobile_sessions "
                "WHERE admin_user_id = :aid AND revoked_at IS NULL "
                "AND expires_at > now() ORDER BY last_used_at DESC NULLS LAST"
            ),
            {"aid": admin.id},
        )
    ).all()
    sessions = [
        {
            "id": int(r[0]),
            "device_name": r[1],
            "platform": r[2],
            "created_at": r[3].isoformat() if r[3] else None,
            "last_used_at": r[4].isoformat() if r[4] else None,
            "expires_at": r[5].isoformat() if r[5] else None,
        }
        for r in rows
    ]
    return {
        "sessions": sessions,
        "active_count": len(sessions),
        "conflict_warning": len(sessions) > 1,
        "message": (
            "Ye account ek se zyada phone par login hai. Agar dusra "
            "phone aapka nahi hai to password badal do — saare "
            "session band ho jayenge."
            if len(sessions) > 1 else None),
    }
