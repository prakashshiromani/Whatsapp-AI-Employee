"""Mobile signup tests — POST /api/mobile/v1/auth/signup.

    python -m pytest tests/test_mobile_signup.py -q

PC ke local DB par chalte hain. Cloud/Neon URL dikhe to skip —
tests sirf local DB par (locked niyam).
Pattern test_m7_step0_mobile_db.py wala hi hai: NullPool engine,
get_db override, har test apna data banata aur saaf karta hai.
Signup logic web wali hai (dashboard.py signup_submit), jawab
mobile login jaisa token pair hai.
"""
from __future__ import annotations

import asyncio
import os
import uuid
from urllib.parse import urlparse

import pytest

pytestmark = pytest.mark.skipif(
    urlparse(os.environ.get("DATABASE_URL", "")).hostname
    not in (None, "localhost", "127.0.0.1"),
    reason="DB tests sirf local DB par",
)

PASSWORD = "test-password-123"
BIZ_PREFIX = "Signup Test "


def _db():
    """Har asyncio.run ke liye fresh NullPool engine (repo pattern)."""
    from sqlalchemy.ext.asyncio import (
        AsyncSession, async_sessionmaker, create_async_engine,
    )
    from sqlalchemy.pool import NullPool

    from app.config import get_settings

    engine = create_async_engine(
        get_settings().database_url, poolclass=NullPool)
    Session = async_sessionmaker(
        bind=engine, class_=AsyncSession, expire_on_commit=False)
    return engine, Session


def _reset_state():
    """Counters + pichhle signup test ka bacha data saaf.

    Har test se pehle aur baad me chalta hai: rate-limit counter
    pichhle test ka bacha ho to agla test bina wajah 429 khayega.
    """

    async def _main():
        from sqlalchemy import delete, select

        engine, AsyncSessionLocal = _db()
        from app.db.models import Business, RateLimitCounter, SecurityEvent

        async with AsyncSessionLocal() as s:
            await s.execute(delete(RateLimitCounter).where(
                RateLimitCounter.key.like("login:%")
                | RateLimitCounter.key.like("mobile_%")
            ))
            old_biz = (await s.execute(select(Business).where(
                Business.name.like(BIZ_PREFIX + "%")
            ))).scalars().all()
            for biz in old_biz:
                await s.execute(delete(SecurityEvent).where(
                    SecurityEvent.business_id == biz.id))
                await s.delete(biz)
            await s.commit()
        await engine.dispose()

    asyncio.run(_main())


def _client():
    """TestClient, par get_db NullPool engine par override."""
    from contextlib import contextmanager

    from fastapi.testclient import TestClient

    from app.db.connection import get_db
    from app.main import app

    engine, Session = _db()

    async def _override_get_db():
        async with Session() as s:
            yield s

    @contextmanager
    def _ctx():
        app.dependency_overrides[get_db] = _override_get_db
        try:
            with TestClient(app) as client:
                yield client
        finally:
            app.dependency_overrides.pop(get_db, None)
            asyncio.run(engine.dispose())

    return _ctx()


def _signup(client, tag, **overrides):
    body = {
        "business_name": f"{BIZ_PREFIX}{tag}",
        "username": f"signup{tag}",
        "password": PASSWORD,
        "password2": PASSWORD,
        "device_name": "Test phone",
    }
    body.update(overrides)
    return client.post("/api/mobile/v1/auth/signup", json=body)


def _tag():
    return uuid.uuid4().hex[:8]


# Success: business + owner + token pair, onboarding pending,
# token se /me chalta hai (auto-login, website redirect nahi).
def test_signup_success_token_pair_pending():
    _reset_state()
    tag = _tag()
    try:
        with _client() as client:
            resp = _signup(
                client, tag,
                business_name=f"  {BIZ_PREFIX}  {tag}  ",
                username=f"SignUp{tag}",
            )
            assert resp.status_code == 200, resp.text[:300]
            payload = resp.json()
            assert payload["ok"] is True
            data = payload["data"]
            assert data["access_token"]
            assert data["refresh_token"]
            assert data["access_expires_in"] == 900
            # Username lowercase store hota hai (web jaisa).
            assert data["user"]["username"] == f"signup{tag}"
            assert data["user"]["role"] == "owner"
            # Business naam whitespace normalize hokar aata hai.
            assert data["business"]["name"] == f"{BIZ_PREFIX}{tag}"
            assert data["business"]["type"] == "salon"
            assert data["business"]["timezone"] == "Asia/Kolkata"
            assert data["business"]["onboarding_status"] == "pending"

            me = client.get(
                "/api/mobile/v1/me",
                headers={"Authorization": f"Bearer {data['access_token']}"},
            )
            assert me.status_code == 200, me.text[:300]
            assert me.json()["data"]["business"]["id"] == \
                data["business"]["id"]

        async def _check():
            from sqlalchemy import select

            engine, AsyncSessionLocal = _db()
            from app.db.models import (
                AdminUser, Business, MobileSession, SecurityEvent,
            )
            from app.security.mobile_tokens import hash_refresh_token

            async with AsyncSessionLocal() as s:
                biz = await s.get(Business, data["business"]["id"])
                assert biz is not None
                assert biz.onboarding_status == "pending"
                assert biz.owner_wa_id == ""
                assert biz.opening_hours == {}
                assert biz.settings == {}
                admin = (await s.execute(select(AdminUser).where(
                    AdminUser.business_id == biz.id
                ))).scalar_one()
                assert admin.username == f"signup{tag}"
                assert admin.role == "owner"
                assert admin.password_hash != PASSWORD
                sessions = (await s.execute(select(MobileSession).where(
                    MobileSession.business_id == biz.id
                ))).scalars().all()
                assert len(sessions) == 1
                assert sessions[0].refresh_token_hash == \
                    hash_refresh_token(data["refresh_token"])
                events = (await s.execute(select(SecurityEvent).where(
                    SecurityEvent.business_id == biz.id,
                    SecurityEvent.event_type == "owner_alert",
                ))).scalars().all()
                assert len(events) == 1
                assert events[0].details["action"] == "business_signup"
                assert events[0].details["endpoint"] == \
                    "/api/mobile/v1/auth/signup"
            await engine.dispose()

        asyncio.run(_check())
    finally:
        _reset_state()


# Duplicate username (case alag ho tab bhi) = 409 username_taken.
def test_signup_duplicate_username_409():
    _reset_state()
    tag = _tag()
    try:
        with _client() as client:
            first = _signup(client, tag)
            assert first.status_code == 200, first.text[:300]
            second = _signup(
                client, tag,
                business_name=f"{BIZ_PREFIX}doosra {tag}",
                username=f"SIGNUP{tag}",
            )
            assert second.status_code == 409, second.text[:300]
            payload = second.json()
            assert payload["ok"] is False
            assert payload["error"]["code"] == "username_taken"
            assert payload["error"]["message"] == \
                "Ye username pehle se hai"
    finally:
        _reset_state()


# Validation: web wale hi message, 400 code "validation".
@pytest.mark.parametrize("overrides,message", [
    ({"business_name": "   "}, "Business ka naam likho"),
    ({"business_name": BIZ_PREFIX + "x" * 130},
     "Business ka naam likho"),
    ({"username": "ab"},
     "Username 3-32 akshar ka rakho "
     "(sirf angrezi akshar, number, _ . -)"),
    ({"username": "galat naam!"},
     "Username 3-32 akshar ka rakho "
     "(sirf angrezi akshar, number, _ . -)"),
    ({"password": "chhota", "password2": "chhota"},
     "Password kam se kam 8 akshar ka rakho"),
])
def test_signup_validation(overrides, message):
    _reset_state()
    tag = _tag()
    try:
        with _client() as client:
            resp = _signup(client, tag, **overrides)
            assert resp.status_code == 400, resp.text[:300]
            payload = resp.json()
            assert payload["ok"] is False
            assert payload["error"]["code"] == "validation"
            assert payload["error"]["message"] == message
    finally:
        _reset_state()


# Dono password alag = 400 validation, web wala message.
def test_signup_password_mismatch():
    _reset_state()
    tag = _tag()
    try:
        with _client() as client:
            resp = _signup(client, tag, password2=PASSWORD + "x")
            assert resp.status_code == 400, resp.text[:300]
            payload = resp.json()
            assert payload["ok"] is False
            assert payload["error"]["code"] == "validation"
            assert payload["error"]["message"] == \
                "Dono password ek jaise nahi hain"
    finally:
        _reset_state()


# 5 galat koshish ke baad sahi signup par bhi 429 rate_limited
# (wahi shared login counter jo website ka hai).
def test_signup_rate_limit_429():
    _reset_state()
    tag = _tag()
    try:
        with _client() as client:
            for _ in range(5):
                bad = _signup(client, tag, password2=PASSWORD + "x")
                assert bad.status_code == 400, bad.text[:300]
            sixth = _signup(client, tag)  # sahi data par bhi 429
            assert sixth.status_code == 429, sixth.text[:300]
            payload = sixth.json()
            assert payload["ok"] is False
            assert payload["error"]["code"] == "rate_limited"
            assert "Bahut zyada koshish ho gayi" in \
                payload["error"]["message"]
    finally:
        _reset_state()
