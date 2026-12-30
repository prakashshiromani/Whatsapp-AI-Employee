"""Admin JWT — uses PyJWT (python-jose is unmaintained and disallowed)."""
from datetime import datetime, timedelta, timezone

import jwt
from jwt.exceptions import InvalidTokenError

ALGORITHM = "HS256"


def create_token(
    subject: str, secret: str, ttl_minutes: int = 60,
    token_version: int = 0,
) -> str:
    if len(secret) < 32:
        raise ValueError("JWT secret must be at least 32 characters")
    now = datetime.now(timezone.utc)
    payload = {
        "sub": subject, "iat": now,
        "exp": now + timedelta(minutes=ttl_minutes),
        "tv": int(token_version or 0),
    }
    return jwt.encode(payload, secret, algorithm=ALGORITHM)


def verify_token_payload(token: str, secret: str) -> dict | None:
    try:
        payload = jwt.decode(token, secret, algorithms=[ALGORITHM])
    except InvalidTokenError:
        return None
    return payload if isinstance(payload, dict) else None


def verify_token(token: str, secret: str) -> str | None:
    """Return subject or None. Always pass explicit algorithms list."""
    payload = verify_token_payload(token, secret)
    return payload.get("sub") if payload else None
