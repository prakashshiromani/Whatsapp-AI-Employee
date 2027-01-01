"""2027-01-01 push-token loop regression.

Live bug: app token listener loop me ~10 POST/second bhej raha
tha, global rate limit se Help Bot/notifications bhi 429 ho
rahe the. Server par push-token ka bucket alag hai — spam wahi
rukega, baaki API chalegi. App side guard mobile/src/push.ts me
(registerInFlight + 60 second guard + same-token dedupe).
"""
from __future__ import annotations

from app.api import mobile


def test_push_token_spam_baaki_api_nahi_rokta():
    mobile._read_rate_state.clear()
    admin_id = 990001
    # Push-token bucket bhar do — limit ke baad 429 wala jawab.
    for _ in range(mobile.PUSH_TOKEN_RATE_LIMIT):
        assert mobile._read_rate_hit(
            admin_id, limit=mobile.PUSH_TOKEN_RATE_LIMIT,
            bucket="push-token") is None
    assert mobile._read_rate_hit(
        admin_id, limit=mobile.PUSH_TOKEN_RATE_LIMIT,
        bucket="push-token") is not None
    # Baaki API bucket abhi bhi khula hai (Help Bot chalega).
    assert mobile._read_rate_hit(admin_id) is None


def test_api_spam_push_token_nahi_rokta():
    mobile._read_rate_state.clear()
    admin_id = 990002
    for _ in range(mobile.READ_RATE_LIMIT):
        assert mobile._read_rate_hit(admin_id) is None
    assert mobile._read_rate_hit(admin_id) is not None
    assert mobile._read_rate_hit(
        admin_id, limit=mobile.PUSH_TOKEN_RATE_LIMIT,
        bucket="push-token") is None


def test_push_ts_loop_guard_maujood_hai():
    from pathlib import Path

    src = Path("mobile/src/push.ts").read_text(encoding="utf-8")
    assert "registerInFlight" in src
    assert "REGISTER_GUARD_MS = 60_000" in src
    assert "token === lastRegisteredToken" in src
