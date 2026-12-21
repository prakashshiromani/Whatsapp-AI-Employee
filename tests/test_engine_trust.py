"""WS-D bharosa tests (2026-12-21): webhook delivery status + auth timing.

Teen hisse:
(a) parse_webhook_events unit — sent/delivered/read/failed parse,
    "played" -> "read" mapping, unknown/missing-id filter.
(b) Webhook status DB — TestClient se signed status payloads:
    status sirf aage badhta hai (sent < delivered < read), "failed"
    terminal hai (read ke baad nahi lagta, failed ke baad kuch nahi
    lagta), aur failed transition par provider_fail SecurityEvent
    ek hi baar banta hai (Meta retry par duplicate nahi).
(c) Auth timing — unknown username par bhi dummy hash verify chalta
    hai. Samay naapne ki jagah verify call gin kar assert karte hain
    (pakka test, machine ki speed par nirbhar nahi).

DB wale tests golden harness (_setup/_new_customer/_cleanup) reuse
karte hain. SIRF local DB par chalao — Neon/Cloud URL dikhe to ruk
jao (project rule). Webhook test ko .env ka WA_APP_SECRET chahiye
(signature wahi secret se banta hai jo server verify karta hai).
"""
import asyncio
import hashlib
import hmac
import json
import uuid

import pytest
from fastapi.testclient import TestClient
from pwdlib import PasswordHash
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.api import auth as auth_module
from app.channels.whatsapp import WebhookPayload, parse_webhook_events
from app.config import get_settings
from app.db.connection import get_db
from app.db.models import AdminUser, Message, SecurityEvent
from app.main import app
from tests.test_golden_conversations import _cleanup, _new_customer, _setup


# ---------------------------------------------------------------------------
# (a) parse_webhook_events — pure unit, DB nahi chahiye
# ---------------------------------------------------------------------------

def _payload(statuses: list[dict]) -> WebhookPayload:
    return WebhookPayload.model_validate(
        {
            "object": "whatsapp_business_account",
            "entry": [
                {
                    "id": "1234567890",
                    "changes": [
                        {
                            "field": "messages",
                            "value": {
                                "messaging_product": "whatsapp",
                                "metadata": {
                                    "display_phone_number": "919999999999",
                                    "phone_number_id": "demo_salon_phone_id",
                                },
                                "statuses": statuses,
                            },
                        }
                    ],
                }
            ],
        }
    )


def test_parse_statuses_all_four():
    inbound, statuses = parse_webhook_events(
        _payload(
            [
                {"id": "wamid.t1", "status": "sent", "timestamp": "1766000000"},
                {"id": "wamid.t2", "status": "delivered", "timestamp": "1766000001"},
                {"id": "wamid.t3", "status": "read", "timestamp": "1766000002"},
                {"id": "wamid.t4", "status": "failed", "timestamp": "1766000003"},
            ]
        )
    )
    assert inbound == []
    assert [(s.wa_message_id, s.status) for s in statuses] == [
        ("wamid.t1", "sent"),
        ("wamid.t2", "delivered"),
        ("wamid.t3", "read"),
        ("wamid.t4", "failed"),
    ]


def test_parse_played_maps_to_read():
    # "played" DB ke ck_messages_status CHECK me nahi hai; parser use
    # "read" par map karta hai warna webhook transaction gir jaati.
    _inbound, statuses = parse_webhook_events(
        _payload([{"id": "wamid.voice1", "status": "played"}])
    )
    assert [(s.wa_message_id, s.status) for s in statuses] == [
        ("wamid.voice1", "read")
    ]


def test_parse_unknown_status_and_missing_id_filtered():
    _inbound, statuses = parse_webhook_events(
        _payload(
            [
                {"id": "wamid.x1", "status": "deleted"},
                {"status": "read"},
                {"id": "", "status": "read"},
                {"id": "wamid.x2"},
            ]
        )
    )
    assert statuses == []


# ---------------------------------------------------------------------------
# (b) Webhook status — signed payload, DB assert
# ---------------------------------------------------------------------------

def _sign(body: bytes, secret: str) -> str:
    """test_security_core.py wala hi signature pattern."""
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def _post_status(client: TestClient, mid: str, status: str) -> None:
    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "1234567890",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {"phone_number_id": "demo_salon_phone_id"},
                            "statuses": [
                                {
                                    "id": mid,
                                    "status": status,
                                    "timestamp": "1766000000",
                                    "recipient_id": "919999999999",
                                }
                            ],
                        },
                    }
                ],
            }
        ],
    }
    body = json.dumps(payload).encode("utf-8")
    resp = client.post(
        "/webhook",
        content=body,
        headers={
            "X-Hub-Signature-256": _sign(body, get_settings().wa_app_secret),
            "Content-Type": "application/json",
        },
    )
    assert resp.status_code == 200, resp.text


def _engine_session():
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    Session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    return engine, Session


def _override_db(Session) -> None:
    """App requests ko test ke NullPool engine par rakho.

    Override na ho to requests app ke pooled engine par jati hain;
    har TestClient apna event loop banata hai aur pooled asyncpg
    connections band loop par reuse hone se RuntimeError aata hai
    (dashboard tests wala hi pattern)."""
    async def _override_get_db():
        async with Session() as s:
            yield s

    app.dependency_overrides[get_db] = _override_get_db


async def _make_outbound(Session, cust_ids: list[int], tag: str) -> str:
    """Ek outbound message row wa_message_id ke saath (worker send path
    asal me yahi row banata hai; status callbacks isi par lagte hain)."""
    async with Session() as s:
        biz = await _setup(s)
        _cust, conv = await _new_customer(s, biz, tag)
        cust_ids.append(_cust.id)
        mid = f"wamid.trust{tag}{uuid.uuid4().hex[:8]}"
        s.add(
            Message(
                conversation_id=conv.id,
                wa_message_id=mid,
                direction="out",
                type="text",
                body="trust test",
                status="sent",
            )
        )
        await s.commit()
        return mid


async def _status_of(Session, mid: str) -> str | None:
    async with Session() as s:
        return (
            await s.execute(select(Message.status).where(Message.wa_message_id == mid))
        ).scalar_one()


async def _provider_fail_count(Session, mid: str) -> int:
    async with Session() as s:
        rows = (
            await s.execute(
                select(SecurityEvent).where(SecurityEvent.event_type == "provider_fail")
            )
        ).scalars().all()
        return sum(1 for r in rows if (r.details or {}).get("wa_message_id") == mid)


async def _delete_provider_fails(Session, mid: str) -> None:
    async with Session() as s:
        rows = (
            await s.execute(
                select(SecurityEvent).where(SecurityEvent.event_type == "provider_fail")
            )
        ).scalars().all()
        for r in rows:
            if (r.details or {}).get("wa_message_id") == mid:
                await s.delete(r)
        await s.commit()


def test_webhook_status_monotonic_and_failed_event():
    if not get_settings().wa_app_secret:
        pytest.skip("WA_APP_SECRET .env me nahi — signed webhook test nahi chal sakta")
    engine, Session = _engine_session()
    _override_db(Session)
    cust_ids: list[int] = []
    mid_ok = mid_fail = ""
    try:
        mid_ok = asyncio.run(_make_outbound(Session, cust_ids, "ok"))
        mid_fail = asyncio.run(_make_outbound(Session, cust_ids, "fail"))

        with TestClient(app) as client:
            # Aage badhna: sent -> delivered -> read.
            _post_status(client, mid_ok, "delivered")
            assert asyncio.run(_status_of(Session, mid_ok)) == "delivered"
            # Purana callback peeche nahi le ja sakta.
            _post_status(client, mid_ok, "sent")
            assert asyncio.run(_status_of(Session, mid_ok)) == "delivered"
            _post_status(client, mid_ok, "read")
            assert asyncio.run(_status_of(Session, mid_ok)) == "read"
            # Read ke baad failed nahi lagta, event bhi nahi banta.
            _post_status(client, mid_ok, "failed")
            assert asyncio.run(_status_of(Session, mid_ok)) == "read"
            assert asyncio.run(_provider_fail_count(Session, mid_ok)) == 0

            # Failed terminal hai + provider_fail event ek hi baar.
            _post_status(client, mid_fail, "failed")
            assert asyncio.run(_status_of(Session, mid_fail)) == "failed"
            assert asyncio.run(_provider_fail_count(Session, mid_fail)) == 1
            # Meta retry: wahi failed dobara — na status badle, na event dohraaye.
            _post_status(client, mid_fail, "failed")
            assert asyncio.run(_provider_fail_count(Session, mid_fail)) == 1
            # Failed ke baad delivered bhi nahi lagta.
            _post_status(client, mid_fail, "delivered")
            assert asyncio.run(_status_of(Session, mid_fail)) == "failed"
    finally:
        app.dependency_overrides.clear()
        for mid in (mid_ok, mid_fail):
            if mid:
                asyncio.run(_delete_provider_fails(Session, mid))
        asyncio.run(_cleanup(engine, Session, cust_ids))


# ---------------------------------------------------------------------------
# (c) Auth timing — dummy verify call-count
# ---------------------------------------------------------------------------

def test_auth_unknown_user_runs_dummy_verify(monkeypatch):
    engine, Session = _engine_session()
    _override_db(Session)
    username = f"trust_{uuid.uuid4().hex[:8]}"
    password = "sahi-password-123"
    admin_id = 0
    admin_hash = ""

    async def _prep() -> tuple[int, str]:
        async with Session() as s:
            biz = await _setup(s)
            admin = AdminUser(
                business_id=biz.id,
                username=username,
                password_hash=PasswordHash.recommended().hash(password),
                role="staff",
            )
            s.add(admin)
            await s.commit()
            await s.refresh(admin)
            # TestClient ka IP "testclient" hai — purani runs ka failure
            # counter saaf karo warna 429 aa sakta hai.
            await auth_module._reset_login_failures(s, "testclient")
            await s.commit()
            return admin.id, admin.password_hash

    async def _teardown() -> None:
        async with Session() as s:
            await s.execute(delete(AdminUser).where(AdminUser.id == admin_id))
            await auth_module._reset_login_failures(s, "testclient")
            await s.commit()

    calls: list[str] = []
    real_hasher = PasswordHash.recommended()

    class _CountingHash:
        """Asli verify chalata hai, bas har call ka hash gin leta hai."""

        def verify(self, pw: str, hash_value: str) -> bool:
            calls.append(hash_value)
            return real_hasher.verify(pw, hash_value)

    monkeypatch.setattr(auth_module, "_password_hash", _CountingHash())

    try:
        admin_id, admin_hash = asyncio.run(_prep())
        with TestClient(app) as client:
            # Unknown username: 401, aur verify DUMMY hash par ek baar chala.
            r = client.post(
                "/auth/login",
                json={"username": f"koi-nahi-{uuid.uuid4().hex[:8]}", "password": "galat"},
            )
            assert r.status_code == 401, r.text
            assert calls == [auth_module._DUMMY_PASSWORD_HASH], calls

            # Known username, galat password: verify asal hash par chala.
            calls.clear()
            r = client.post(
                "/auth/login", json={"username": username, "password": "galat"}
            )
            assert r.status_code == 401, r.text
            assert calls == [admin_hash], calls

            # Sahi password: 200 — dummy badlaav ne asal login nahi toda.
            calls.clear()
            r = client.post(
                "/auth/login", json={"username": username, "password": password}
            )
            assert r.status_code == 200, r.text
            assert calls == [admin_hash], calls
    finally:
        app.dependency_overrides.clear()
        if admin_id:
            asyncio.run(_teardown())
        asyncio.run(engine.dispose())
