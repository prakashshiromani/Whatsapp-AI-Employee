"""Q55 (21 Dec 2026): Working hours ka time picker ghadi (clock) bane.

Pehle time par tap karne se 48 buttonon ka grid khulta tha. Prakash ko
ghadi wala picker chahiye jaisa pehle tha: ghanta ghadi par, phir
minute ghadi par, AM/PM saath. Value wahi HH:MM rehti hai — form ke
field naam aur save route nahi badle.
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


def test_q55_clock_picker_replaces_grid(monkeypatch):
    engine, Session = _make_client(monkeypatch)
    try:
        with TestClient(app) as client:
            _login(client)
            page = client.get("/dashboard/settings")
            assert page.status_code == 200, page.text[:300]
            # Ghadi ke shabd body par (i18n data-txt)
            assert "data-txt-done" in page.text
            assert "data-txt-pick-hour" in page.text
            assert "data-txt-pick-minute" in page.text
            # Hours fields wahi hain (picker unhi ko lapet-ta hai)
            assert 'name="open_mon"' in page.text
            assert 'name="close_mon"' in page.text

            # JS wahi URL se maango jo page asal me use karta hai
            # (base.html: /dashboard/static/dashboard.js?v=...). Pehle
            # test /static/dashboard.js maangta tha — wo purani static
            # file thi; ab JS dashboard-js.txt se route par serve hota
            # hai (PC .js write rokta hai). Page wala URL 200 hai to
            # asal browser me JS load hoga.
            m = re.search(r'<script src="([^"]*dashboard\.js[^"]*)"', page.text)
            assert m, "page me dashboard.js script tag nahi mila"
            js = client.get(m.group(1))
            assert js.status_code == 200, (m.group(1), js.status_code)
            body = js.text
            # Ghadi wala picker maujood
            assert "dt-clock" in body
            assert "data-dt-num" in body
            assert "data-dt-ampm" in body
            assert "data-dt-done" in body
            # Purana grid builder gaya
            assert 'class="dt-times"' not in body
            assert "data-dt-times" not in body
    finally:
        _cleanup_client(engine)
