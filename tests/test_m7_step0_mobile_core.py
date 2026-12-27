"""M7 Step 0 mobile core tests — bina DB/network (VM + PC dono).

    python -m pytest tests/test_m7_step0_mobile_core.py -q

Sirf app.security.mobile_tokens import hota hai (stdlib only),
isliye ye file kahin bhi chalti hai.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.security.mobile_tokens import (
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

SECRET = "test-secret-core-only"
NOW = datetime(2026, 12, 27, 10, 0, tzinfo=timezone.utc)


def test_access_token_roundtrip_claims():
    token = create_access_token(7, 42, SECRET, now=NOW)
    claims = decode_access_token(token, SECRET, now=NOW)
    assert claims["sub"] == "7"
    assert claims["sid"] == 42
    assert claims["typ"] == "mobile_access"
    assert claims["exp"] - claims["iat"] == 900


def test_access_token_expired_alag_kind():
    token = create_access_token(7, 42, SECRET, ttl_seconds=60, now=NOW)
    with pytest.raises(MobileTokenError) as exc:
        decode_access_token(token, SECRET, now=NOW + timedelta(seconds=61))
    assert exc.value.kind == "expired"


def test_access_token_tamper_invalid():
    token = create_access_token(7, 42, SECRET, now=NOW)
    head, payload, sig = token.split(".")
    bad = f"{head}.{payload[:-2]}aa.{sig}"
    with pytest.raises(MobileTokenError) as exc:
        decode_access_token(bad, SECRET, now=NOW)
    assert exc.value.kind == "invalid"


def test_access_token_galat_secret_invalid():
    # Website cookie wala raasta alag key se bandha hai — doosri key
    # se bana token yahan nahi chalega, aur ye token wahan nahi.
    token = create_access_token(7, 42, SECRET, now=NOW)
    with pytest.raises(MobileTokenError) as exc:
        decode_access_token(token, "doosra-secret", now=NOW)
    assert exc.value.kind == "invalid"


def test_access_token_kachra_invalid():
    for bad in ("", "abc", "a.b", "a.b.c.d", "...."):
        with pytest.raises(MobileTokenError) as exc:
            decode_access_token(bad, SECRET, now=NOW)
        assert exc.value.kind == "invalid"


def test_refresh_token_random_aur_hash_alag():
    one, two = new_refresh_token(), new_refresh_token()
    assert one != two
    assert len(one) >= 40
    digest = hash_refresh_token(one)
    assert digest != one
    assert len(digest) == 64
    assert hash_refresh_token(one) == digest


def test_classify_refresh_chaar_haal():
    current = hash_refresh_token("current-token")
    prev = hash_refresh_token("prev-token")
    grace_end = NOW + timedelta(seconds=30)
    assert classify_refresh(
        presented_hash=current, current_hash=current, prev_hash=prev,
        prev_valid_until=grace_end, now=NOW,
    ) == "current"
    assert classify_refresh(
        presented_hash=prev, current_hash=current, prev_hash=prev,
        prev_valid_until=grace_end, now=NOW + timedelta(seconds=10),
    ) == "prev_grace"
    assert classify_refresh(
        presented_hash=prev, current_hash=current, prev_hash=prev,
        prev_valid_until=grace_end, now=NOW + timedelta(seconds=31),
    ) == "prev_reuse"
    assert classify_refresh(
        presented_hash=hash_refresh_token("anjaan"), current_hash=current,
        prev_hash=prev, prev_valid_until=grace_end, now=NOW,
    ) == "unknown"


def test_pagination_clamp():
    assert clamp_pagination(None, None, default_limit=50, max_limit=100) == (50, 0)
    assert clamp_pagination(500, 0, default_limit=50, max_limit=100) == (100, 0)
    assert clamp_pagination(500, -5, default_limit=30, max_limit=50) == (50, 0)
    assert clamp_pagination(0, 3, default_limit=30, max_limit=50) == (1, 3)


def test_refresh_ttl_15_din_default(monkeypatch):
    # Faisla (Prakash, 27 Dec 2026): login 15 din bana rahega.
    monkeypatch.delenv("MOBILE_REFRESH_TTL_DAYS", raising=False)
    assert refresh_ttl_days() == 15
    monkeypatch.setenv("MOBILE_REFRESH_TTL_DAYS", "7")
    assert refresh_ttl_days() == 7
    # Galat env par default 15 hi chalega.
    monkeypatch.setenv("MOBILE_REFRESH_TTL_DAYS", "kachra")
    assert refresh_ttl_days() == 15
    monkeypatch.setenv("MOBILE_REFRESH_TTL_DAYS", "365")
    assert refresh_ttl_days() == 15


def test_jawab_shape():
    assert ok_body({"a": 1}) == {"ok": True, "data": {"a": 1}}
    assert error_body("token_invalid", "msg") == {
        "ok": False,
        "error": {"code": "token_invalid", "message": "msg"},
    }
