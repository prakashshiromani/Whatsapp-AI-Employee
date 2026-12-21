"""Q59 (21 Dec 2026): avatar par galat akshar (SK) + logo upload nahi tha.

Wajah: avatar ke akshar type-template se aate the (kirana = SK =
Sharma Kirana), business ke asal naam se nahi — "Mohan Kirana" par
bhi SK dikhta tha. Ab akshar naam se bante hain (Mohan Kirana -> MK)
aur Edit profile me logo upload hai: PNG/JPG/WebP, 1 MB cap, magic
bytes jaanch, logo DB me; header/profile me logo dikhta hai.
"""
import asyncio
import uuid
from types import SimpleNamespace

from fastapi.testclient import TestClient
from pwdlib import PasswordHash
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.api.admin import get_admin_wa_sender
from app.api.dashboard import _initials, _tpl
from app.config import get_settings
from app.db.connection import get_db
from app.db.models import AdminUser, Business, RateLimitCounter
from app.db.seed import seed_demo_salon
from app.main import app

OWNER_PASSWORD = "demo-admin-pass-change-me"
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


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


def _login(client: TestClient, username: str = "owner", password: str = OWNER_PASSWORD) -> None:
    client.cookies.clear()
    resp = client.post(
        "/dashboard/login",
        data={"username": username, "password": password},
        follow_redirects=True,
    )
    assert resp.status_code == 200, resp.text[:300]
    assert "Admin Login" not in resp.text


def test_q59_initials_from_business_name():
    assert _initials("Mohan Kirana") == "MK"
    assert _initials("Glow Studio Salon") == "GS"
    assert _initials("Kirana") == "KI"
    assert _initials("") == "AI"
    tpl = _tpl(SimpleNamespace(name="Mohan Kirana", type="kirana"))
    assert tpl["avatar"] == "MK", tpl["avatar"]


def test_q59_logo_upload_serve_remove(monkeypatch):
    engine, Session = _make_client(monkeypatch)
    try:
        with TestClient(app) as client:
            _login(client)
            page = client.get("/dashboard/settings")
            assert page.status_code == 200
            assert 'id="biz-logo"' in page.text
            assert 'form="logo-form"' in page.text

            # Sahi PNG upload
            resp = client.post(
                "/dashboard/settings/logo",
                files={"file": ("logo.png", PNG_BYTES, "image/png")},
                follow_redirects=False,
            )
            assert resp.status_code == 303, resp.text[:300]
            assert "err=" not in resp.headers["location"], resp.headers["location"]

            logo = client.get("/dashboard/logo")
            assert logo.status_code == 200, logo.status_code
            assert logo.headers["content-type"].startswith("image/png")
            assert logo.content == PNG_BYTES

            page = client.get("/dashboard/settings")
            assert 'class="avatar-img"' in page.text

            # Galat type: error, purana logo rehta hai
            resp = client.post(
                "/dashboard/settings/logo",
                files={"file": ("x.txt", b"not an image", "text/plain")},
                follow_redirects=False,
            )
            assert resp.status_code == 303
            assert "err=" in resp.headers["location"], resp.headers["location"]
            assert client.get("/dashboard/logo").content == PNG_BYTES

            # Badi file: error
            big = b"\x89PNG\r\n\x1a\n" + b"\x00" * (1024 * 1024)
            resp = client.post(
                "/dashboard/settings/logo",
                files={"file": ("big.png", big, "image/png")},
                follow_redirects=False,
            )
            assert resp.status_code == 303
            assert "err=" in resp.headers["location"], resp.headers["location"]

            # Hatao: logo gaya, avatar akshar par wapas
            resp = client.post("/dashboard/settings/logo/remove", follow_redirects=False)
            assert resp.status_code == 303
            assert client.get("/dashboard/logo").status_code == 404
    finally:
        _cleanup_client(engine)


def test_q59_staff_cannot_upload_logo(monkeypatch):
    engine, Session = _make_client(monkeypatch)
    tag = uuid.uuid4().hex[:8]
    staff_username = f"q59staff{tag}"
    staff_password = "q59-staff-password"
    staff_admin_id = None
    try:
        async def _make_staff():
            async with Session() as s:
                biz = (
                    await s.execute(select(Business).where(Business.wa_phone_number_id == "demo_salon_phone_id"))
                ).scalar_one()
                admin = AdminUser(
                    business_id=biz.id,
                    username=staff_username,
                    password_hash=PasswordHash.recommended().hash(staff_password),
                    role="staff",
                )
                s.add(admin)
                await s.commit()
                await s.refresh(admin)
                return int(admin.id)

        staff_admin_id = asyncio.run(_make_staff())
        with TestClient(app) as client:
            _login(client, username=staff_username, password=staff_password)
            resp = client.post(
                "/dashboard/settings/logo",
                files={"file": ("logo.png", PNG_BYTES, "image/png")},
                follow_redirects=False,
            )
            assert resp.status_code in (303, 403), resp.status_code
            if resp.status_code == 303:
                assert "saved=1" not in resp.headers["location"], resp.headers["location"]
    finally:
        if staff_admin_id is not None:
            async def _del_staff():
                async with Session() as s:
                    admin = await s.get(AdminUser, staff_admin_id)
                    if admin:
                        await s.delete(admin)
                        await s.commit()

            asyncio.run(_del_staff())
        _cleanup_client(engine)
