"""Q54 (21 Dec 2026): Test Chat ka dusra message send nahi hota tha.

Wajah: P2 submit-guard har form par button disable + "Sending..." laga
deta tha; Test Chat ka form fetch se chalta hai (page reload nahi
hota), isliye button pehle message ke baad hamesha band reh jata tha.
Fix: form par data-no-guard + inline script khud send-state sambhalta
hai (finally me button wapas chalu, fail par message input me wapas).
Server taraf do lagatar turn bhi chalein — ye bhi check hota hai.
"""
import asyncio
import json
import re

from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.api.admin import get_admin_wa_sender
from app.config import get_settings
from app.db.connection import get_db
from app.db.models import RateLimitCounter
from app.db.seed import seed_demo_salon
from app.main import app

OWNER_PASSWORD = "demo-admin-pass-change-me"


class _FakeSender:
    async def send_text(self, wa_id, text):
        return {"ok": True}

    async def send_interactive_buttons(self, wa_id, text, buttons):
        return {"ok": True}

    async def send_list_message(self, wa_id, body, button, sections):
        return {"ok": True}


def _make_client(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "test-jwt-secret-with-at-least-32-characters")
    get_settings.cache_clear()
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    Session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    async def _prep():
        async with Session() as s:
            await seed_demo_salon(s)
            await s.execute(delete(RateLimitCounter).where(RateLimitCounter.key.like("login%")))
            await s.commit()

    asyncio.run(_prep())

    async def _override_get_db():
        async with Session() as s:
            yield s

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_admin_wa_sender] = lambda: _FakeSender()
    return engine, Session


def _cleanup_client(engine):
    app.dependency_overrides.clear()
    asyncio.run(engine.dispose())
    get_settings.cache_clear()


def _login(client: TestClient) -> None:
    client.cookies.clear()
    resp = client.post(
        "/dashboard/login",
        data={"username": "owner", "password": OWNER_PASSWORD},
        follow_redirects=True,
    )
    assert resp.status_code == 200, resp.text[:300]
    assert "Admin Login" not in resp.text


def _parse_stream(text: str):
    conv_id, replies = None, []
    for line in text.splitlines():
        if line.startswith("data: "):
            try:
                data = json.loads(line[6:])
            except json.JSONDecodeError:
                continue
            if data.get("conversation_id"):
                conv_id = data["conversation_id"]
            if data.get("reply"):
                replies.append(data["reply"])
    return conv_id, replies


def test_q54_test_chat_two_messages_and_guard_optout(monkeypatch):
    engine, Session = _make_client(monkeypatch)
    try:
        with TestClient(app) as client:
            _login(client)
            page = client.get("/dashboard/chat")
            assert page.status_code == 200, page.text[:300]
            html = page.text
            # Guard opt-out + send-state finally me reset hota hai
            assert 'id="chat-form"' in html and "data-no-guard" in html
            assert "finally" in html and "btn.disabled = false" in html
            m = re.search(r"Bearer ([A-Za-z0-9._\-]+)", html)
            assert m, "chat page par stream token nahi mila"
            headers = {"Authorization": f"Bearer {m.group(1)}"}

            # Pehla message
            r1 = client.post("/chat/stream", json={"message": "Hello", "conversation_id": None}, headers=headers)
            assert r1.status_code == 200, r1.text[:300]
            conv_id, replies1 = _parse_stream(r1.text)
            assert replies1, r1.text[:300]

            # Dusra message usi conversation me — yahi atka tha
            r2 = client.post(
                "/chat/stream",
                json={"message": "Appointment", "conversation_id": conv_id},
                headers=headers,
            )
            assert r2.status_code == 200, r2.text[:300]
            conv2, replies2 = _parse_stream(r2.text)
            assert replies2, r2.text[:300]
            if conv_id:
                assert conv2 in (conv_id, None) or str(conv2) == str(conv_id)
    finally:
        _cleanup_client(engine)
