"""Q57 (21 Dec 2026): Onboarding Step 1 me do type-card chune dikhte the.

Wajah: server current type par .selected class lagata tha aur CSS
.selected + :has(:checked) dono par selected look deti thi. Dusre
card par tap karte hi radio wahan checked ho jata, purana card
.selected ke kaaran chuna dikhta rehta — do card ek saath chune.
Fix: selected look sirf :has(input:checked) se; template se
.selected class hati. Radio ek hi checked rehta hai.
"""
import asyncio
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


def test_q57_single_type_card_selected(monkeypatch):
    engine, Session = _make_client(monkeypatch)
    try:
        with TestClient(app) as client:
            _login(client)
            page = client.get("/dashboard/onboarding")
            assert page.status_code == 200, page.text[:300]
            html = page.text
            # Chaar type card, radio sirf ek checked
            radios = re.findall(r'name="biz_type"[^>]*', html)
            assert len(radios) == 4, radios
            checked = [r for r in radios if "checked" in r]
            assert len(checked) == 1, checked
            # Server wali .selected class ab nahi aati
            assert "type-card selected" not in html

            css = client.get("/static/dashboard.css")
            assert css.status_code == 200, css.status_code
            body = css.text
            # Selected look sirf checked radio se banta hai
            assert ".type-card:has(input:checked)" in body
            assert ".type-card.selected," not in body
            assert ".type-card.selected .type-check" not in body
            assert ".type-card.on," not in body
    finally:
        _cleanup_client(engine)
