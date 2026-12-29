"""Q58 (21 Dec 2026): WhatsApp connect karne ka raasta hi nahi tha.

Onboarding Step 4 ka "WhatsApp connect karo" Settings par le jata tha
jahan sirf "Abhi connected nahi hai" likha tha — Number ID daalne ki
jagah hi nahi thi. Ab Settings ke WhatsApp card me Number ID ka form
hai (owner-only). Audit-fix (High 8) ke baad naya Number ID
claim seedha live nahi hota — pending-approval me jata hai,
asal connected ID approval tak waisa hi chalta hai. Galat ID
par error aur koi write nahi, dusre business ki (live ya
pending) ID claim nahi hoti, Hatao se live+pending dono saaf.
Token server env me rehta hai.
"""
import asyncio
import uuid

from fastapi.testclient import TestClient
from pwdlib import PasswordHash
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.api.admin import get_admin_wa_sender
from app.config import get_settings
from app.db.connection import get_db
from app.db.models import AdminUser, Business, RateLimitCounter
from app.db.seed import seed_demo_salon
from app.main import app
from sqlalchemy import delete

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


async def _demo_biz(Session):
    async with Session() as s:
        return (
            await s.execute(select(Business).where(Business.wa_phone_number_id == "demo_salon_phone_id"))
        ).scalar_one_or_none() or (
            await s.execute(select(Business).order_by(Business.id))
        ).scalars().first()


async def _set_wa_state(Session, biz_id: int, live, pending, status) -> None:
    async with Session() as s:
        biz = await s.get(Business, biz_id)
        biz.wa_phone_number_id = live
        biz.wa_pending_phone_number_id = pending
        biz.wa_claim_status = status
        await s.commit()


async def _get_wa_state(Session, biz_id: int):
    """(live_id, pending_id, claim_status) — teeno ka sach."""
    async with Session() as s:
        biz = await s.get(Business, biz_id)
        return (biz.wa_phone_number_id,
                biz.wa_pending_phone_number_id,
                biz.wa_claim_status)


def test_q58_owner_connects_number_id(monkeypatch):
    engine, Session = _make_client(monkeypatch)
    biz = asyncio.run(_demo_biz(Session))
    orig = (biz.wa_phone_number_id, biz.wa_pending_phone_number_id,
            biz.wa_claim_status)
    try:
        asyncio.run(_set_wa_state(Session, biz.id, None, None, None))
        with TestClient(app) as client:
            _login(client)
            page = client.get("/dashboard/settings")
            assert page.status_code == 200
            assert 'id="wa-connect"' in page.text
            assert 'name="wa_phone_number_id"' in page.text
            assert 'form="wa-connect-form"' in page.text

            resp = client.post(
                "/dashboard/settings/whatsapp-connect",
                data={"wa_phone_number_id": "1521069944419846"},
                follow_redirects=False,
            )
            assert resp.status_code == 303, resp.text[:300]
            assert "err=" not in resp.headers["location"], resp.headers["location"]
            # Audit-fix: claim pending hai, live ID abhi nahi —
            # bina proof koi number live nahi hota.
            assert asyncio.run(_get_wa_state(Session, biz.id)) == (
                None, "1521069944419846", "pending_approval")

            # Galat ID: error, pending claim waisa hi rehta hai
            for bad in ("abc123", "123", "152106994441984612345"):
                resp = client.post(
                    "/dashboard/settings/whatsapp-connect",
                    data={"wa_phone_number_id": bad},
                    follow_redirects=False,
                )
                assert resp.status_code == 303, (bad, resp.status_code)
                assert "err=" in resp.headers["location"], (bad, resp.headers["location"])
                assert asyncio.run(_get_wa_state(Session, biz.id)) == (
                    None, "1521069944419846", "pending_approval")

            # Approval mil gaya (DB se simulate): ID live ho gaya.
            asyncio.run(_set_wa_state(
                Session, biz.id, "1521069944419846", None, None))
            # Naya claim: asal connected ID na toote, naya pending.
            resp = client.post(
                "/dashboard/settings/whatsapp-connect",
                data={"wa_phone_number_id": "222333444555666"},
                follow_redirects=False,
            )
            assert resp.status_code == 303, resp.text[:300]
            assert "err=" not in resp.headers["location"]
            assert asyncio.run(_get_wa_state(Session, biz.id)) == (
                "1521069944419846", "222333444555666",
                "pending_approval")
            # Wahi live ID dobara claim: pending saaf, live barkarar.
            resp = client.post(
                "/dashboard/settings/whatsapp-connect",
                data={"wa_phone_number_id": "1521069944419846"},
                follow_redirects=False,
            )
            assert resp.status_code == 303, resp.text[:300]
            assert asyncio.run(_get_wa_state(Session, biz.id)) == (
                "1521069944419846", None, None)

            # Hatao: live + pending dono saaf
            resp = client.post("/dashboard/settings/whatsapp-disconnect", follow_redirects=False)
            assert resp.status_code == 303, resp.text[:300]
            assert asyncio.run(_get_wa_state(Session, biz.id)) == (
                None, None, None)
    finally:
        asyncio.run(_set_wa_state(Session, biz.id, *orig))
        _cleanup_client(engine)


def test_q58_duplicate_id_and_staff_gate(monkeypatch):
    engine, Session = _make_client(monkeypatch)
    biz = asyncio.run(_demo_biz(Session))
    orig = (biz.wa_phone_number_id, biz.wa_pending_phone_number_id,
            biz.wa_claim_status)
    tag = uuid.uuid4().hex[:8]
    staff_username = f"q58staff{tag}"
    staff_password = "q58-staff-password"
    staff_admin_id = None
    other_biz_id = None
    try:
        async def _make_other():
            async with Session() as s:
                other = Business(
                    name=f"Q58 Other {tag}",
                    type="salon",
                    owner_wa_id=f"9199999{tag[:6]}",
                    wa_phone_number_id="999888777666555",
                    wa_pending_phone_number_id="888777666555444",
                    wa_claim_status="pending_approval",
                )
                s.add(other)
                await s.commit()
                await s.refresh(other)
                return int(other.id)

        other_biz_id = asyncio.run(_make_other())
        asyncio.run(_set_wa_state(Session, biz.id, None, None, None))
        with TestClient(app) as client:
            _login(client)
            # Dusre business ki ID: takraav error, write nahi
            resp = client.post(
                "/dashboard/settings/whatsapp-connect",
                data={"wa_phone_number_id": "999888777666555"},
                follow_redirects=False,
            )
            assert resp.status_code == 303
            assert "err=" in resp.headers["location"], resp.headers["location"]
            # Dusre ka live ID claim nahi hua — pending bhi nahi.
            assert asyncio.run(_get_wa_state(Session, biz.id)) == (
                None, None, None)
            # Dusre ka pending ID bhi claim nahi hota.
            resp = client.post(
                "/dashboard/settings/whatsapp-connect",
                data={"wa_phone_number_id": "888777666555444"},
                follow_redirects=False,
            )
            assert resp.status_code == 303
            assert "err=" in resp.headers["location"], resp.headers["location"]
            assert asyncio.run(_get_wa_state(Session, biz.id)) == (
                None, None, None)
            # Asal owner ka connected ID bhi waisa hi raha.
            assert asyncio.run(_get_wa_state(Session, other_biz_id)) == (
                "999888777666555", "888777666555444",
                "pending_approval")

            # Staff role connect nahi kar sakta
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
            _login(client, username=staff_username, password=staff_password)
            resp = client.post(
                "/dashboard/settings/whatsapp-connect",
                data={"wa_phone_number_id": "1521069944419846"},
                follow_redirects=False,
            )
            assert resp.status_code in (303, 403), resp.status_code
            if resp.status_code == 303:
                assert "saved=1" not in resp.headers["location"], resp.headers["location"]
            assert asyncio.run(_get_wa_state(Session, biz.id)) == (
                None, None, None)
    finally:
        if staff_admin_id is not None:
            async def _del_staff():
                async with Session() as s:
                    admin = await s.get(AdminUser, staff_admin_id)
                    if admin:
                        await s.delete(admin)
                        await s.commit()

            asyncio.run(_del_staff())
        if other_biz_id is not None:
            async def _del_other():
                async with Session() as s:
                    other = await s.get(Business, other_biz_id)
                    if other:
                        await s.delete(other)
                        await s.commit()

            asyncio.run(_del_other())
        asyncio.run(_set_wa_state(Session, biz.id, *orig))
        _cleanup_client(engine)
