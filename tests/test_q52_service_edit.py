"""Q52 (21 Dec 2026): Services & Price pencil editor — naam + time edit.

Pehle pencil sirf price badalta tha; duration/name badalne ka raasta hi
nahi tha. Ab editor naam, price aur duration (kirana: unit) teeno
badalta hai. Style test_problems_pack_dashboard.py jaisa hai:
TestClient + dependency overrides, seed_demo_salon, har test apni
rows wapas purani haalat me karke jata hai.
"""
import asyncio
import uuid

from fastapi.testclient import TestClient
from pwdlib import PasswordHash
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.api.admin import get_admin_wa_sender
from app.config import get_settings
from app.db.connection import get_db
from app.db.models import AdminUser, Business, RateLimitCounter, Service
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


def _login(client: TestClient, username: str = "owner", password: str = OWNER_PASSWORD) -> None:
    client.cookies.clear()
    resp = client.post(
        "/dashboard/login",
        data={"username": username, "password": password},
        follow_redirects=True,
    )
    assert resp.status_code == 200, resp.text[:300]
    assert "Admin Login" not in resp.text


async def _haircut(Session):
    async with Session() as s:
        biz = (
            await s.execute(select(Business).where(Business.wa_phone_number_id == "demo_salon_phone_id"))
        ).scalar_one()
        svc = (
            await s.execute(
                select(Service).where(Service.business_id == biz.id, Service.name == "Haircut")
            )
        ).scalar_one()
        return biz, svc


async def _restore(Session, svc_id: int, name: str, duration_min, price_inr) -> None:
    async with Session() as s:
        svc = await s.get(Service, svc_id)
        svc.name = name
        svc.duration_min = duration_min
        svc.price_inr = price_inr
        await s.commit()


# Q52: owner naam + duration + price teeno badle; page par naya time dikhe.
def test_q52_owner_edits_name_duration_price(monkeypatch):
    engine, Session = _make_client(monkeypatch)
    biz, svc = asyncio.run(_haircut(Session))
    orig = (svc.name, svc.duration_min, svc.price_inr)
    try:
        with TestClient(app) as client:
            _login(client)
            resp = client.post(
                f"/dashboard/services/{svc.id}/price",
                data={"name": "Haircut Deluxe", "price_inr": "550", "duration_min": "45"},
                follow_redirects=False,
            )
            assert resp.status_code == 303, resp.text[:300]
            assert "err=" not in resp.headers["location"], resp.headers["location"]

            async def _read():
                async with Session() as s:
                    row = await s.get(Service, svc.id)
                    return row.name, row.duration_min, str(row.price_inr)

            name, dur, price = asyncio.run(_read())
            assert name == "Haircut Deluxe", name
            assert dur == 45, dur
            assert price in ("550", "550.00"), price

            page = client.get("/dashboard/services")
            assert page.status_code == 200
            assert "Haircut Deluxe" in page.text
            assert "45 min" in page.text
            assert 'name="duration_min"' in page.text
    finally:
        asyncio.run(_restore(Session, svc.id, *orig))
        _cleanup_client(engine)


# Q52: galat duration (0 / 601 / text) par err redirect, DB nahi badalta.
def test_q52_invalid_duration_no_write(monkeypatch):
    engine, Session = _make_client(monkeypatch)
    biz, svc = asyncio.run(_haircut(Session))
    orig = (svc.name, svc.duration_min, svc.price_inr)
    try:
        with TestClient(app) as client:
            _login(client)
            for bad in ("0", "601", "abc"):
                resp = client.post(
                    f"/dashboard/services/{svc.id}/price",
                    data={"name": "Haircut", "price_inr": "500", "duration_min": bad},
                    follow_redirects=False,
                )
                assert resp.status_code == 303, (bad, resp.status_code)
                assert "err=" in resp.headers["location"], (bad, resp.headers["location"])

                async def _read():
                    async with Session() as s:
                        row = await s.get(Service, svc.id)
                        return row.name, row.duration_min, str(row.price_inr)

                name, dur, price = asyncio.run(_read())
                assert (name, dur) == (orig[0], orig[1]), (bad, name, dur)
    finally:
        asyncio.run(_restore(Session, svc.id, *orig))
        _cleanup_client(engine)


# Q52: purana price-only form (name/duration khaali) — sirf price badle.
def test_q52_price_only_compat(monkeypatch):
    engine, Session = _make_client(monkeypatch)
    biz, svc = asyncio.run(_haircut(Session))
    orig = (svc.name, svc.duration_min, svc.price_inr)
    try:
        with TestClient(app) as client:
            _login(client)
            resp = client.post(
                f"/dashboard/services/{svc.id}/price",
                data={"price_inr": "525"},
                follow_redirects=False,
            )
            assert resp.status_code == 303, resp.text[:300]
            assert "err=" not in resp.headers["location"], resp.headers["location"]

            async def _read():
                async with Session() as s:
                    row = await s.get(Service, svc.id)
                    return row.name, row.duration_min, str(row.price_inr)

            name, dur, price = asyncio.run(_read())
            assert (name, dur) == (orig[0], orig[1]), (name, dur)
            assert price in ("525", "525.00"), price
    finally:
        asyncio.run(_restore(Session, svc.id, *orig))
        _cleanup_client(engine)


# Q52: staff (dashboard access) role edit nahi kar sakta — owner gate.
def test_q52_staff_cannot_edit_service(monkeypatch):
    engine, Session = _make_client(monkeypatch)
    biz, svc = asyncio.run(_haircut(Session))
    orig = (svc.name, svc.duration_min, svc.price_inr)
    tag = uuid.uuid4().hex[:8]
    staff_username = f"q52staff{tag}"
    staff_password = "q52-staff-password"
    staff_admin_id = None
    try:
        async def _make_staff():
            async with Session() as s:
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
                f"/dashboard/services/{svc.id}/price",
                data={"name": "Hack", "price_inr": "1", "duration_min": "5"},
                follow_redirects=False,
            )
            assert resp.status_code in (303, 403), resp.status_code
            if resp.status_code == 303:
                assert "/dashboard/services?saved" not in resp.headers["location"], resp.headers["location"]

            async def _read():
                async with Session() as s:
                    row = await s.get(Service, svc.id)
                    return row.name, row.duration_min, str(row.price_inr)

            name, dur, price = asyncio.run(_read())
            assert (name, dur) == (orig[0], orig[1]), (name, dur)
            assert price == str(orig[2]) or price == f"{orig[2]:.2f}", price
    finally:
        if staff_admin_id is not None:
            async def _del_staff():
                async with Session() as s:
                    admin = await s.get(AdminUser, staff_admin_id)
                    if admin:
                        await s.delete(admin)
                        await s.commit()

            asyncio.run(_del_staff())
        asyncio.run(_restore(Session, svc.id, *orig))
        _cleanup_client(engine)
