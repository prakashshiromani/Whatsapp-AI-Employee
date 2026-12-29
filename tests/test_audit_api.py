"""Audit-fix (Agent B) backend tests — 28 Dec 2026.

    python -m pytest tests/test_audit_api.py -q

PC ke local DB par chalte hain; cloud/Neon URL dikhe to skip
(locked niyam). Pattern test_mobile_signup.py wala hi hai:
NullPool engine, get_db override, har test apna data banata
aur saaf karta hai. Asal WhatsApp/LLM kabhi nahi chhuta —
sender fake override hai.
"""
from __future__ import annotations

import asyncio
import os
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

import pytest

pytestmark = pytest.mark.skipif(
    urlparse(os.environ.get("DATABASE_URL", "")).hostname
    not in (None, "localhost", "127.0.0.1"),
    reason="DB tests sirf local DB par",
)

PASSWORD = "test-password-123"
BIZ_PREFIX = "AuditFix Test "


def _db():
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
    async def _main():
        from sqlalchemy import delete, select

        from app.db.models import Business, RateLimitCounter, SecurityEvent

        engine, Session = _db()
        async with Session() as s:
            await s.execute(delete(RateLimitCounter).where(
                RateLimitCounter.key.like("login:%")
                | RateLimitCounter.key.like("mobile_%")
            ))
            old = (await s.execute(select(Business).where(
                Business.name.like(BIZ_PREFIX + "%")
            ))).scalars().all()
            for biz in old:
                await s.execute(delete(SecurityEvent).where(
                    SecurityEvent.business_id == biz.id))
                await s.delete(biz)
            await s.commit()
        await engine.dispose()

    asyncio.run(_main())


class _FakeSender:
    def __init__(self):
        self.calls = []

    async def send_text(self, to, body):
        self.calls.append((to, body))
        return {"messages": [{"id": f"wamid.fake{len(self.calls)}"}]}


def _client(sender=None):
    from contextlib import contextmanager

    from fastapi.testclient import TestClient

    from app.api.admin import get_admin_wa_sender
    from app.db.connection import get_db
    from app.main import app

    engine, Session = _db()

    async def _override_get_db():
        async with Session() as s:
            yield s

    @contextmanager
    def _ctx():
        app.dependency_overrides[get_db] = _override_get_db
        if sender is not None:
            app.dependency_overrides[get_admin_wa_sender] = (
                lambda: sender)
        try:
            with TestClient(app) as client:
                yield client
        finally:
            app.dependency_overrides.pop(get_db, None)
            app.dependency_overrides.pop(get_admin_wa_sender, None)
            asyncio.run(engine.dispose())

    return _ctx()


def _tag():
    return uuid.uuid4().hex[:8]


def _signup(client, tag):
    resp = client.post("/api/mobile/v1/auth/signup", json={
        "business_name": f"{BIZ_PREFIX}{tag}",
        "username": f"audit{tag}",
        "password": PASSWORD,
        "password2": PASSWORD,
    })
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    return data, {"Authorization": f"Bearer {data['access_token']}"}


def _run(coro_fn):
    async def _main():
        engine, Session = _db()
        try:
            async with Session() as s:
                return await coro_fn(s)
        finally:
            await engine.dispose()

    return asyncio.run(_main())


@pytest.fixture(autouse=True)
def _clean():
    _reset_state()
    yield
    _reset_state()


def test_me_contract_and_ui_language():
    with _client() as client:
        data, headers = _signup(client, _tag())
        me = client.get("/api/mobile/v1/me", headers=headers)
        assert me.status_code == 200
        body = me.json()["data"]
        for field in ("business_type", "timezone", "ui_language",
                      "whatsapp_connected", "ai_active"):
            assert field in body, field
            assert field in body["business"] or field == "ui_language"
        assert body["whatsapp_connected"] is False
        assert body["ai_active"] is True
        resp = client.post(
            "/api/mobile/v1/settings/ui-language",
            json={"ui_language": "english"}, headers=headers)
        assert resp.status_code == 200
        assert resp.json()["data"]["ui_language"] == "english"
        me2 = client.get("/api/mobile/v1/me", headers=headers)
        assert me2.json()["data"]["ui_language"] == "english"
        home = client.get("/api/mobile/v1/home", headers=headers)
        assert home.status_code == 200
        for field in ("business_type", "timezone", "ui_language",
                      "whatsapp_connected", "ai_active"):
            assert field in home.json()["data"], field


def test_resend_duplicate_roka():
    sender = _FakeSender()
    with _client(sender) as client:
        data, headers = _signup(client, _tag())
        biz_id = data["business"]["id"]

        async def _seed(s):
            from app.db.models import Conversation, Customer, Message

            cust = Customer(
                business_id=biz_id, wa_id="919999900001", name="Cust")
            s.add(cust)
            await s.flush()
            conv = Conversation(
                customer_id=cust.id, status="bot", is_test=False,
                last_inbound_at=datetime.now(timezone.utc))
            s.add(conv)
            await s.flush()
            msg = Message(
                conversation_id=conv.id, direction="out", type="text",
                body="Namaste, booking pakki hai", status="failed")
            s.add(msg)
            await s.commit()
            return msg.id

        msg_id = _run(_seed)
        first = client.post(
            "/api/mobile/v1/test-chat/resend-failed",
            json={"message_id": msg_id}, headers=headers)
        assert first.status_code == 200, first.text
        assert first.json()["data"]["sent_count"] == 1
        assert len(sender.calls) == 1
        # Dobara wahi resend — purani row superseded hai, send nahi.
        second = client.post(
            "/api/mobile/v1/test-chat/resend-failed",
            json={"message_id": msg_id}, headers=headers)
        assert second.status_code in (404, 409)
        assert len(sender.calls) == 1
        # Resend-all bhi wahi message phir nahi bhejega.
        third = client.post(
            "/api/mobile/v1/test-chat/resend-failed",
            json={}, headers=headers)
        assert third.status_code == 200
        assert len(sender.calls) == 1

        async def _status(s):
            from app.db.models import Message

            row = await s.get(Message, msg_id)
            return row.status

        assert _run(_status) == "superseded"


def test_team_login_username_case():
    with _client() as client:
        _data, headers = _signup(client, _tag())
        tag = _tag()
        resp = client.post(
            "/api/mobile/v1/settings/team-logins",
            json={"username": f"Case{tag}", "password": PASSWORD,
                  "password2": PASSWORD},
            headers=headers)
        assert resp.status_code == 200, resp.text
        usernames = [
            t["username"]
            for t in resp.json()["data"]["team_logins"]]
        assert f"case{tag}" in usernames
        # Wahi username doosre case me — 409, duplicate nahi.
        again = client.post(
            "/api/mobile/v1/settings/team-logins",
            json={"username": f"CASE{tag}", "password": PASSWORD,
                  "password2": PASSWORD},
            headers=headers)
        assert again.status_code == 409
        # Staff login 500 nahi, saaf 403 (demo owner-only).
        login = client.post("/api/mobile/v1/auth/login", json={
            "username": f"Case{tag}", "password": PASSWORD})
        assert login.status_code == 403


def test_approval_race_doosra_decide_409():
    sender = _FakeSender()
    with _client(sender) as client:
        data, headers = _signup(client, _tag())
        biz_id = data["business"]["id"]

        async def _seed(s):
            from app.db.models import Approval, Conversation, Customer

            cust = Customer(
                business_id=biz_id, wa_id="919999900002", name="Cust2")
            s.add(cust)
            await s.flush()
            conv = Conversation(
                customer_id=cust.id, status="bot", is_test=False,
                last_inbound_at=datetime.now(timezone.utc))
            s.add(conv)
            await s.flush()
            appr = Approval(
                conversation_id=conv.id,
                action={"type": "discount", "discount_inr": 10,
                        "price_inr": 100, "service_name": "Haircut"},
                status="pending",
                expires_at=datetime.now(timezone.utc)
                + timedelta(hours=2))
            s.add(appr)
            await s.commit()
            return appr.id

        appr_id = _run(_seed)
        first = client.post(
            f"/api/mobile/v1/approvals/{appr_id}/decide",
            json={"decision": "rejected"}, headers=headers)
        assert first.status_code == 200, first.text
        second = client.post(
            f"/api/mobile/v1/approvals/{appr_id}/decide",
            json={"decision": "approved"}, headers=headers)
        assert second.status_code == 409


def test_report_range_cap_aur_galat_date():
    with _client() as client:
        _data, headers = _signup(client, _tag())
        bad = client.get(
            "/api/mobile/v1/report?date_from=galat&date_to=2026-12-28",
            headers=headers)
        assert bad.status_code == 422
        huge = client.get(
            "/api/mobile/v1/report?date_from=2000-01-01"
            "&date_to=2026-12-28",
            headers=headers)
        assert huge.status_code == 422
        ancient = client.get(
            "/api/mobile/v1/report?date_from=0001-01-01"
            "&date_to=0001-01-07",
            headers=headers)
        assert ancient.status_code == 422
        ok = client.get("/api/mobile/v1/report?period=week",
                        headers=headers)
        assert ok.status_code == 200


def test_validation_bounds():
    with _client() as client:
        _data, headers = _signup(client, _tag())
        big_price = client.post(
            "/api/mobile/v1/services",
            json={"name": "X", "price_inr": "999999999",
                  "duration_min": 30},
            headers=headers)
        assert big_price.status_code == 422
        big_duration = client.post(
            "/api/mobile/v1/services",
            json={"name": "X", "price_inr": "100",
                  "duration_min": 99999},
            headers=headers)
        assert big_duration.status_code == 422
        big_discount = client.post(
            "/api/mobile/v1/settings/discount",
            json={"discount_limit_inr": 99999999}, headers=headers)
        assert big_discount.status_code == 422
        past_closed = client.post(
            "/api/mobile/v1/settings/closed-dates",
            json={"closed_date": "2020-01-01"}, headers=headers)
        assert past_closed.status_code == 422
        bad_audience = client.post(
            "/api/mobile/v1/settings/profile",
            json={"audience": "galat"}, headers=headers)
        assert bad_audience.status_code == 422
        long_password = client.post(
            "/api/mobile/v1/settings/password",
            json={"current_password": PASSWORD,
                  "new_password": "x" * 200,
                  "new_password2": "x" * 200},
            headers=headers)
        assert long_password.status_code == 422


def test_evals_business_scoped():
    with _client() as client:
        _data, headers = _signup(client, _tag())
        resp = client.get("/api/mobile/v1/evals", headers=headers)
        assert resp.status_code == 200
        # Naye business ke eval case nahi — doosre ka result nahi.
        assert resp.json()["data"]["eval"] is None


def test_push_token_doosra_business_saaf_nahi():
    with _client() as client:
        data1, headers1 = _signup(client, _tag())
        _data2, headers2 = _signup(client, _tag())
        token = "ExponentPushToken[auditfix-test-token]"
        r1 = client.post(
            "/api/mobile/v1/push-token",
            json={"expo_push_token": token, "platform": "android"},
            headers=headers1)
        assert r1.status_code == 200, r1.text
        r2 = client.post(
            "/api/mobile/v1/push-token",
            json={"expo_push_token": token, "platform": "android"},
            headers=headers2)
        assert r2.status_code == 200, r2.text

        async def _tokens(s):
            from sqlalchemy import select

            from app.db.models import MobileSession

            rows = (await s.execute(select(MobileSession).where(
                MobileSession.expo_push_token == token
            ))).scalars().all()
            return sorted(r.business_id for r in rows)

        biz_ids = _run(_tokens)
        # Dono business ke session par token hai — doosre ne
        # pehle ka saaf nahi kiya.
        assert data1["business"]["id"] in biz_ids
        assert len(biz_ids) == 2


def test_whatsapp_claim_pending_approval():
    with _client() as client:
        data, headers = _signup(client, _tag())
        number_id = "1234567890" + _tag()[:4].translate(
            str.maketrans("abcdef", "123456"))
        resp = client.post(
            "/api/mobile/v1/settings/whatsapp-connect",
            json={"wa_phone_number_id": number_id}, headers=headers)
        assert resp.status_code == 200, resp.text
        body = resp.json()["data"]
        assert body["wa_claim_status"] == "pending_approval"
        assert body["whatsapp"]["whatsapp_connected"] is False
        me = client.get("/api/mobile/v1/me", headers=headers)
        assert me.json()["data"]["whatsapp_connected"] is False
        # Doosra business wahi claim nahi le sakta.
        _data2, headers2 = _signup(client, _tag())
        clash = client.post(
            "/api/mobile/v1/settings/whatsapp-connect",
            json={"wa_phone_number_id": number_id}, headers=headers2)
        assert clash.status_code == 409
