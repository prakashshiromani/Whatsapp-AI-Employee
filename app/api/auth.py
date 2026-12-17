"""Admin authentication endpoint: POST /auth/login (api.md §5.2)."""
import hashlib
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pwdlib import PasswordHash
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.connection import get_db
from app.db.models import AdminUser, SecurityEvent
from app.security.jwt_auth import create_token

router = APIRouter(prefix="/auth", tags=["auth"])
_password_hash = PasswordHash.recommended()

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


async def _check_login_rate_limit(db: AsyncSession, client_ip: str) -> bool:
    now = datetime.now(timezone.utc)
    key = f"login_ip:{client_ip}"
    row = (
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
                RETURNING count
                """
            ),
            {"key": key, "now": now, "cutoff": now - LOGIN_WINDOW},
        )
    ).scalar_one()
    return row <= LOGIN_LIMIT


@router.post("/login", response_model=TokenResponse)
async def login(
    payload: LoginRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> TokenResponse:
    client_ip = request.client.host if request.client else "unknown"
    allowed = await _check_login_rate_limit(db, client_ip)
    if not allowed:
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

    admin = (
        await db.execute(select(AdminUser).where(AdminUser.username == payload.username))
    ).scalar_one_or_none()

    valid = admin is not None and _password_hash.verify(payload.password, admin.password_hash)
    if not valid:
        db.add(
            SecurityEvent(
                business_id=admin.business_id if admin else None,
                event_type="auth_failure",
                severity="medium",
                payload_hash=hashlib.sha256(payload.username.encode("utf-8")).hexdigest()[:16],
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
    token = create_token(str(admin.id), settings.jwt_secret, ttl_minutes=ttl_minutes)
    admin.last_login_at = datetime.now(timezone.utc)
    await db.commit()
    return TokenResponse(access_token=token, expires_in=ttl_minutes * 60)
