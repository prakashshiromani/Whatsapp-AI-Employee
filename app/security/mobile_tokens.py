"""M7 Step 0 — mobile token core (pure logic, koi DB/network nahi).

Do token, do kaam (spec hissa 2):
- Access token: HS256 JWT, 15 minute, claims sub/typ/sid/iat/exp/jti.
- Refresh token: opaque 256-bit random string; DB me sirf sha256 hash.

Website cookie se alag rakhne ka tareeka: signing key env wale
jwt_secret se derive hoti hai (HMAC "mobile-access-v1"). Isse mobile
token website cookie ki jagah nahi chalega aur website cookie token
Bearer ki jagah nahi chalega — signature hi alag padega. Naya env
secret nahi chahiye, aur app/api/dashboard.py / jwt_auth.py bilkul
chhua nahi gaya.

JWT yahan stdlib (hmac/hashlib/base64) se banta hai taaki ye file
bina kisi nayi dependency ke VM par bhi test ho sake. Sirf HS256
manzoor hai; alg claim kuch aur ho to token invalid.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

ACCESS_TTL_SECONDS = 15 * 60
# Faisla (Prakash, 27 Dec 2026): login 15 din bana rahega.
# Env MOBILE_REFRESH_TTL_DAYS se badal sakta hai, default 15.
REFRESH_TTL_DAYS = 15
REFRESH_GRACE_SECONDS = 30


def refresh_ttl_days() -> int:
    """Refresh absolute expiry din me (default 15, env se badle).

    Galat env value (number nahi / 1 se kam / 90 se zyada) par
    default 15 hi chalega — env ki galti login ko lamba ya
    turant-expire nahi karegi.
    """
    try:
        days = int(os.environ.get("MOBILE_REFRESH_TTL_DAYS", ""))
    except ValueError:
        return REFRESH_TTL_DAYS
    return days if 1 <= days <= 90 else REFRESH_TTL_DAYS


MOBILE_TOKEN_TYPE = "mobile_access"
_DERIVE_LABEL = b"mobile-access-v1"


class MobileTokenError(Exception):
    """kind: 'expired' (app refresh kare) ya 'invalid' (login screen)."""

    def __init__(self, kind: str):
        super().__init__(kind)
        self.kind = kind


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def _signing_key(jwt_secret: str) -> bytes:
    # Website wala secret seedha istemal nahi hota — derived key se
    # dono darwaze (cookie / Bearer) ek dusre ka token nahi kholte.
    return hmac.new(
        (jwt_secret or "").encode("utf-8"), _DERIVE_LABEL, hashlib.sha256
    ).digest()


def create_access_token(
    admin_id: int,
    session_id: int,
    jwt_secret: str,
    *,
    token_version: int = 0,
    ttl_seconds: int = ACCESS_TTL_SECONDS,
    now: datetime | None = None,
) -> str:
    issued = now or datetime.now(timezone.utc)
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "sub": str(admin_id),
        "typ": MOBILE_TOKEN_TYPE,
        "sid": int(session_id),
        "tv": int(token_version or 0),
        "iat": int(issued.timestamp()),
        "exp": int((issued + timedelta(seconds=ttl_seconds)).timestamp()),
        "jti": secrets.token_hex(8),
    }
    signing_input = ".".join(
        [
            _b64url_encode(json.dumps(header, separators=(",", ":")).encode()),
            _b64url_encode(json.dumps(payload, separators=(",", ":")).encode()),
        ]
    )
    signature = hmac.new(
        _signing_key(jwt_secret), signing_input.encode("ascii"), hashlib.sha256
    ).digest()
    return f"{signing_input}.{_b64url_encode(signature)}"


def decode_access_token(
    token: str,
    jwt_secret: str,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Sahi token par claims; warna MobileTokenError(expired|invalid)."""
    try:
        header_b64, payload_b64, signature_b64 = (token or "").split(".")
        header = json.loads(_b64url_decode(header_b64))
        payload = json.loads(_b64url_decode(payload_b64))
        signature = _b64url_decode(signature_b64)
    except Exception:
        raise MobileTokenError("invalid") from None
    if not isinstance(header, dict) or header.get("alg") != "HS256":
        raise MobileTokenError("invalid")
    expected = hmac.new(
        _signing_key(jwt_secret),
        f"{header_b64}.{payload_b64}".encode("ascii"),
        hashlib.sha256,
    ).digest()
    if not hmac.compare_digest(signature, expected):
        raise MobileTokenError("invalid")
    if not isinstance(payload, dict) or payload.get("typ") != MOBILE_TOKEN_TYPE:
        raise MobileTokenError("invalid")
    sub = str(payload.get("sub") or "")
    sid = payload.get("sid")
    exp = payload.get("exp")
    if not sub.isdigit() or not isinstance(sid, int) or not isinstance(exp, int):
        raise MobileTokenError("invalid")
    current = now or datetime.now(timezone.utc)
    if int(current.timestamp()) >= exp:
        raise MobileTokenError("expired")
    return payload


def new_refresh_token() -> str:
    """256-bit opaque token. Asal token sirf phone par rehta hai."""
    return secrets.token_urlsafe(32)


def hash_refresh_token(token: str) -> str:
    """DB me yahi jayega — asal token kabhi nahi (MCP token pattern)."""
    return hashlib.sha256((token or "").encode("utf-8")).hexdigest()


def classify_refresh(
    *,
    presented_hash: str,
    current_hash: str,
    prev_hash: str | None,
    prev_valid_until: datetime | None,
    now: datetime,
) -> str:
    """Refresh token ka haal: current | prev_grace | prev_reuse | unknown.

    prev_grace = rotation ke 30s ke andar purana token (net glitch par
    retry) — wahi naya pair dobara do. prev_reuse = grace ke baad
    purana token — copy/chori ka sanket, session revoke karo.
    """
    if presented_hash and hmac.compare_digest(presented_hash, current_hash or ""):
        return "current"
    if prev_hash and presented_hash and hmac.compare_digest(presented_hash, prev_hash):
        if prev_valid_until is not None and now <= prev_valid_until:
            return "prev_grace"
        return "prev_reuse"
    return "unknown"


def clamp_pagination(
    limit: int | None,
    offset: int | None,
    *,
    default_limit: int,
    max_limit: int,
) -> tuple[int, int]:
    """Limit zyada maango to max par kaat do, error mat do (spec)."""
    try:
        lim = int(limit) if limit is not None else default_limit
    except (TypeError, ValueError):
        lim = default_limit
    try:
        off = int(offset) if offset is not None else 0
    except (TypeError, ValueError):
        off = 0
    return max(1, min(lim, max_limit)), max(0, off)


def error_body(code: str, message: str) -> dict[str, Any]:
    """Har mobile error ka ek hi shape: {ok:false, error:{code,message}}."""
    return {"ok": False, "error": {"code": code, "message": message}}


def ok_body(data: Any) -> dict[str, Any]:
    return {"ok": True, "data": data}
