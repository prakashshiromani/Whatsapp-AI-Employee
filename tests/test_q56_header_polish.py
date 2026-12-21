"""Q56 (21 Dec 2026): upar wala header professional bane.

Pehle: business naam purane serif font me, header bilkul flat safed,
status saada text. Ab: naam UI font me bold, header halka blur +
naram shadow ke saath chipka (sticky), avatar par hara presence dot,
status hara pill, gear/bell button safed card jaise.
"""
import asyncio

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


def test_q56_header_polish(monkeypatch):
    engine, Session = _make_client(monkeypatch)
    try:
        with TestClient(app) as client:
            _login(client)
            page = client.get("/dashboard")
            assert page.status_code == 200, page.text[:300]
            html = page.text
            assert 'class="avatar-wrap"' in html
            assert 'class="presence' in html
            assert 'class="brand-sub"' in html or 'class="brand-sub off"' in html

            css = client.get("/static/dashboard.css")
            assert css.status_code == 200, css.status_code
            body = css.text
            assert "backdrop-filter: blur(14px)" in body
            assert ".avatar-wrap .presence" in body
            # Naam ab serif me nahi — .brand rule inherit font leti hai
            assert ".brand { font-family: inherit" in body
            # Status pill
            assert ".brand-sub { display: inline-flex" in body
    finally:
        _cleanup_client(engine)
