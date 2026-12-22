"""Problems pack (21 Dec 2026) — dashboard/backend tests: P2, P7 (route),
G6, P11, P12/P13, P10, P9b.

Style test_m6_dashboard.py jaisa hai: TestClient + dependency
overrides (get_db, fake WhatsApp sender), seed_demo_salon, har test
apni rows saaf karke jata hai. Har test ke upar problem number hai.
"""
import asyncio
import uuid
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
from fastapi.testclient import TestClient
from pwdlib import PasswordHash
from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.agents.graph import run_agent_turn
from app.api.admin import get_admin_wa_sender
from app.config import get_settings
from app.db.connection import get_db
from app.db.models import (
    AdminUser,
    Appointment,
    Approval,
    Business,
    Conversation,
    Customer,
    Lead,
    Order,
    RateLimitCounter,
    Service,
    Staff,
)
from app.db.seed import seed_demo_salon
from app.main import app
from app.providers.llm import LLMResponse
from app.services.booking import check_slots

IST = ZoneInfo("Asia/Kolkata")
NOW_IST = datetime.now(IST)
OWNER_PASSWORD = "demo-admin-pass-change-me"


class _FakeSender:
    """Tests ka WhatsApp sender — asal Meta kabhi nahi chhuta."""

    def __init__(self):
        self.texts: list[tuple[str, str]] = []
        self.buttons: list[tuple[str, str, list]] = []
        self.lists: list[tuple[str, str]] = []

    async def send_text(self, wa_id, text):
        self.texts.append((wa_id, text))
        return {"ok": True}

    async def send_interactive_buttons(self, wa_id, text, buttons):
        self.buttons.append((wa_id, text, list(buttons)))
        return {"ok": True}

    async def send_list_message(self, wa_id, body, button, sections):
        self.lists.append((wa_id, body))
        return {"ok": True}


_FAKE_SENDER = _FakeSender()


class _FailingProvider:
    async def generate(self, **kwargs) -> LLMResponse:
        raise RuntimeError("Simulated provider outage")


def _make_client(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "test-jwt-secret-with-at-least-32-characters")
    get_settings.cache_clear()
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    Session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    async def _prep():
        async with Session() as s:
            await seed_demo_salon(s)
            await s.execute(delete(RateLimitCounter).where(RateLimitCounter.key.like("login%")))
            await s.execute(delete(RateLimitCounter).where(RateLimitCounter.key.like("signup%")))
            await s.commit()

    asyncio.run(_prep())

    async def _override_get_db():
        async with Session() as s:
            yield s

    app.dependency_overrides[get_db] = _override_get_db
    _FAKE_SENDER.texts.clear()
    _FAKE_SENDER.buttons.clear()
    _FAKE_SENDER.lists.clear()
    app.dependency_overrides[get_admin_wa_sender] = lambda: _FAKE_SENDER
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
        biz = (
            await s.execute(select(Business).where(Business.wa_phone_number_id == "demo_salon_phone_id"))
        ).scalar_one()
        return biz


async def _cleanup_customer(Session, cust_id: int) -> None:
    async with Session() as s:
        await s.execute(delete(Appointment).where(Appointment.customer_id == cust_id))
        await s.execute(delete(Lead).where(Lead.customer_id == cust_id))
        await s.execute(delete(Order).where(Order.customer_id == cust_id))
        c = await s.get(Customer, cust_id)
        if c:
            await s.delete(c)
        await s.commit()


# P2: "Mohan", "mohan ", "MOHAN" -> ek hi row; dusri baar saaf error.
def test_p2_duplicate_staff_case_space_variants(monkeypatch):
    engine, Session = _make_client(monkeypatch)

    async def _mohan_rows():
        async with Session() as s:
            biz = await _demo_biz(Session)
            rows = (
                await s.execute(
                    select(Staff).where(
                        Staff.business_id == biz.id,
                        func.lower(Staff.name) == "mohan",
                        Staff.active.is_(True),
                    )
                )
            ).scalars().all()
            return [(int(r.id), r.name) for r in rows]

    async def _preclean():
        # Local DB me purana test-Mohan bacha ho to hatao (appointments
        # wale ko band karo taaki unique index partial rahe).
        async with Session() as s:
            biz = await _demo_biz(Session)
            rows = (
                await s.execute(
                    select(Staff).where(Staff.business_id == biz.id, func.lower(Staff.name) == "mohan")
                )
            ).scalars().all()
            for row in rows:
                appts = (
                    await s.execute(select(func.count(Appointment.id)).where(Appointment.staff_id == row.id))
                ).scalar_one()
                if appts:
                    row.active = False
                else:
                    await s.delete(row)
            await s.commit()

    asyncio.run(_preclean())
    created_ids: list[int] = []
    try:
        with TestClient(app) as client:
            _login(client)

            first = client.post(
                "/dashboard/settings/staff", data={"name": "Mohan"}, follow_redirects=False
            )
            assert first.status_code == 303, first.text[:300]
            assert "err=" not in first.headers["location"], first.headers["location"]
            rows = asyncio.run(_mohan_rows())
            assert len(rows) == 1, rows
            created_ids = [r[0] for r in rows]

            for variant in ("mohan ", "MOHAN"):
                resp = client.post(
                    "/dashboard/settings/staff", data={"name": variant}, follow_redirects=False
                )
                # Duplicate error do roop me aa sakta hai: 303 err
                # redirect ya create_staff ka 409 ("pehle se hai").
                location = resp.headers.get("location", "")
                is_error = (
                    (resp.status_code == 303 and "err=" in location and "pehle" in location.lower())
                    or (resp.status_code == 409 and "pehle se hai" in resp.text)
                )
                assert is_error, f"{variant!r} par duplicate error nahi aaya: {resp.status_code} {location} {resp.text[:200]}"
                rows = asyncio.run(_mohan_rows())
                assert len(rows) == 1, f"{variant!r} ke baad duplicate row ban gayi: {rows}"
    finally:
        async def _cleanup():
            async with Session() as s:
                for staff_id in created_ids:
                    row = await s.get(Staff, staff_id)
                    if row is not None:
                        await s.delete(row)
                await s.commit()

        asyncio.run(_cleanup())
        _cleanup_client(engine)


# P2: do simultaneous POST (double-tap / slow Render) -> ek hi row.
def test_p2_duplicate_staff_simultaneous_posts(monkeypatch):
    engine, Session = _make_client(monkeypatch)

    async def _preclean_and_count():
        async with Session() as s:
            biz = await _demo_biz(Session)
            rows = (
                await s.execute(
                    select(Staff).where(Staff.business_id == biz.id, func.lower(Staff.name) == "mohan")
                )
            ).scalars().all()
            for row in rows:
                appts = (
                    await s.execute(select(func.count(Appointment.id)).where(Appointment.staff_id == row.id))
                ).scalar_one()
                if appts:
                    row.active = False
                else:
                    await s.delete(row)
            await s.commit()
            return int(biz.id)

    biz_id = asyncio.run(_preclean_and_count())
    try:
        async def _race():
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                login = await client.post(
                    "/dashboard/login",
                    data={"username": "owner", "password": OWNER_PASSWORD},
                    follow_redirects=False,
                )
                assert login.status_code == 303, login.text[:300]
                results = await asyncio.gather(
                    client.post("/dashboard/settings/staff", data={"name": "Mohan"}, follow_redirects=False),
                    client.post("/dashboard/settings/staff", data={"name": "MOHAN"}, follow_redirects=False),
                )
                return results

        results = asyncio.run(_race())
        # Ek safal (303 msg), dusra duplicate error (303 err ya 409)
        # — dono safal kabhi nahi.
        def _is_success(r) -> bool:
            return r.status_code == 303 and "err=" not in r.headers.get("location", "")

        def _is_dup_error(r) -> bool:
            location = r.headers.get("location", "")
            return (r.status_code == 303 and "err=" in location) or (
                r.status_code == 409 and "pehle se hai" in r.text
            )

        assert sum(_is_success(r) for r in results) == 1, [r.status_code for r in results]
        assert sum(_is_dup_error(r) for r in results) == 1, [r.status_code for r in results]

        async def _count():
            async with Session() as s:
                rows = (
                    await s.execute(
                        select(Staff).where(
                            Staff.business_id == biz_id,
                            func.lower(Staff.name) == "mohan",
                            Staff.active.is_(True),
                        )
                    )
                ).scalars().all()
                return [int(r.id) for r in rows]

        ids = asyncio.run(_count())
        assert len(ids) == 1, f"simultaneous POST se duplicate row bani: {ids}"

        async def _cleanup():
            async with Session() as s:
                for staff_id in ids:
                    row = await s.get(Staff, staff_id)
                    if row is not None:
                        await s.delete(row)
                await s.commit()

        asyncio.run(_cleanup())
    finally:
        _cleanup_client(engine)


# P7: staff services route mapping set kare; deactivate route asal
# UPDATE (active=false) kare — dono owner-gated POST.
def test_p7_staff_services_route_and_deactivate(monkeypatch):
    engine, Session = _make_client(monkeypatch)
    temp_staff_id: int | None = None
    try:
        async def _ids():
            async with Session() as s:
                biz = await _demo_biz(Session)
                staff = (
                    await s.execute(
                        select(Staff).where(Staff.business_id == biz.id, Staff.active.is_(True)).order_by(Staff.id)
                    )
                ).scalars().first()
                haircut = (
                    await s.execute(select(Service).where(Service.business_id == biz.id, Service.name == "Haircut"))
                ).scalar_one()
                keratin = (
                    await s.execute(select(Service).where(Service.business_id == biz.id, Service.name == "Keratin"))
                ).scalar_one()
                return int(staff.id), int(haircut.id), int(keratin.id)

        staff_id, haircut_id, keratin_id = asyncio.run(_ids())

        async def _mapping():
            async with Session() as s:
                rows = (
                    await s.execute(
                        text("SELECT service_id FROM staff_services WHERE staff_id = :sid ORDER BY service_id"),
                        {"sid": staff_id},
                    )
                ).scalars().all()
                return [int(r) for r in rows]

        with TestClient(app) as client:
            _login(client)

            resp = client.post(
                f"/dashboard/settings/staff/{staff_id}/services",
                data={"service_ids": [str(haircut_id)]},
                follow_redirects=False,
            )
            assert resp.status_code == 303, resp.text[:300]
            assert "err=" not in resp.headers["location"], resp.headers["location"]
            assert asyncio.run(_mapping()) == [haircut_id]

            resp = client.post(
                f"/dashboard/settings/staff/{staff_id}/services",
                data={"service_ids": [str(haircut_id), str(keratin_id)]},
                follow_redirects=False,
            )
            assert resp.status_code == 303, resp.text[:300]
            assert asyncio.run(_mapping()) == sorted([haircut_id, keratin_id])

            # Deactivate: naya temp staff banao, band karo, DB me
            # active=false pakka karo.
            tag = uuid.uuid4().hex[:6]
            client.post(
                "/dashboard/settings/staff", data={"name": f"TempBand{tag}"}, follow_redirects=False
            )

            async def _temp_id():
                async with Session() as s:
                    row = (
                        await s.execute(select(Staff).where(Staff.name == f"TempBand{tag}"))
                    ).scalars().first()
                    return int(row.id) if row else None

            temp_staff_id = asyncio.run(_temp_id())
            assert temp_staff_id is not None
            resp = client.post(
                f"/dashboard/settings/staff/{temp_staff_id}/deactivate",
                follow_redirects=False,
            )
            assert resp.status_code == 303, resp.text[:300]

            async def _active():
                async with Session() as s:
                    row = await s.get(Staff, temp_staff_id)
                    return bool(row.active) if row else None

            assert asyncio.run(_active()) is False
    finally:
        async def _cleanup():
            async with Session() as s:
                await s.execute(
                    text("DELETE FROM staff_services WHERE staff_id IN (SELECT id FROM staff WHERE business_id = (SELECT id FROM businesses WHERE wa_phone_number_id = 'demo_salon_phone_id'))")
                )
                if temp_staff_id is not None:
                    row = await s.get(Staff, temp_staff_id)
                    if row is not None:
                        await s.delete(row)
                await s.commit()

        asyncio.run(_cleanup())
        _cleanup_client(engine)


async def _seed_approval(Session, *, high_discount: bool) -> dict:
    """Ek pending discount approval (asal engine action shape)."""
    ids: dict = {}
    async with Session() as s:
        biz = await _demo_biz(Session)
        ids["business_id"] = int(biz.id)
        tag = uuid.uuid4().hex[:8]
        cust = Customer(business_id=biz.id, wa_id=f"pp_g6_{tag}", name=f"G6 Customer {tag}")
        s.add(cust)
        await s.flush()
        ids["customer_id"] = int(cust.id)
        now = datetime.now(timezone.utc)
        conv = Conversation(customer_id=cust.id, status="bot", is_test=False, last_inbound_at=now)
        s.add(conv)
        await s.flush()
        if high_discount:
            action = {
                "type": "discount",
                "service_name": "Keratin",
                "price_inr": "2500",
                "discount_inr": "2000",
                "final_price_inr": "500",
                "amount_inr": "2000",
                "high_discount": True,
                "detail": "G6 test high discount",
            }
        else:
            action = {
                "type": "discount",
                "service_name": "Keratin",
                "price_inr": "2500",
                "discount_inr": "600",
                "final_price_inr": "1900",
                "amount_inr": "600",
                "detail": "G6 test normal discount",
            }
        approval = Approval(
            conversation_id=conv.id, action=action, status="pending",
            expires_at=now + timedelta(hours=24),
        )
        s.add(approval)
        await s.flush()
        ids["approval_id"] = int(approval.id)
        await s.commit()
    return ids


async def _approval_status(Session, approval_id: int) -> str:
    async with Session() as s:
        a = await s.get(Approval, approval_id)
        return a.status if a else "missing"


# G6: high_discount approval bina confirm_high_discount ke approve na
# ho; confirm ke saath ho jaye. Normal approval bina confirm chale.
def test_g6_high_discount_approve_needs_confirm(monkeypatch):
    engine, Session = _make_client(monkeypatch)
    high_ids = asyncio.run(_seed_approval(Session, high_discount=True))
    normal_ids = asyncio.run(_seed_approval(Session, high_discount=False))
    reject_ids = asyncio.run(_seed_approval(Session, high_discount=True))
    try:
        with TestClient(app) as client:
            _login(client)
            fetch = {"X-Requested-With": "fetch"}

            # Bina confirm: approve fail, approval pending hi rahe.
            resp = client.post(
                f"/dashboard/approvals/{high_ids['approval_id']}/decide",
                data={"decision": "approved"},
                headers=fetch, follow_redirects=False,
            )
            failed = (
                resp.status_code in (400, 403, 409)
                or (resp.status_code == 303 and "err=" in resp.headers.get("location", ""))
                or (resp.status_code == 200 and resp.json().get("ok") is False)
            )
            assert failed, f"bina confirm high discount approve ho gaya: {resp.status_code} {resp.text[:300]}"
            assert asyncio.run(_approval_status(Session, high_ids["approval_id"])) == "pending"

            # Confirm ke saath: approve ho jaye.
            resp = client.post(
                f"/dashboard/approvals/{high_ids['approval_id']}/decide",
                data={"decision": "approved", "confirm_high_discount": "true"},
                headers=fetch, follow_redirects=False,
            )
            assert resp.status_code == 200, resp.text[:300]
            assert resp.json().get("ok") is True, resp.text[:300]
            assert asyncio.run(_approval_status(Session, high_ids["approval_id"])) == "approved"

            # Normal (50% se kam) approval bina confirm ke chale —
            # purana raasta toota nahi.
            resp = client.post(
                f"/dashboard/approvals/{normal_ids['approval_id']}/decide",
                data={"decision": "approved"},
                headers=fetch, follow_redirects=False,
            )
            assert resp.status_code == 200, resp.text[:300]
            assert asyncio.run(_approval_status(Session, normal_ids["approval_id"])) == "approved"

            # High discount REJECT karne par confirm nahi chahiye
            # (confirm sirf approve ki suraksha hai).
            resp = client.post(
                f"/dashboard/approvals/{reject_ids['approval_id']}/decide",
                data={"decision": "rejected"},
                headers=fetch, follow_redirects=False,
            )
            assert resp.status_code == 200, resp.text[:300]
            assert asyncio.run(_approval_status(Session, reject_ids["approval_id"])) == "rejected"
    finally:
        for ids in (high_ids, normal_ids, reject_ids):
            asyncio.run(_cleanup_customer(Session, ids["customer_id"]))
        _cleanup_client(engine)


# P11: "Owner ", "OWNER", " owner" se login chale; galat password par
# wahi generic error (username sahi/galat ka alag jawab kabhi nahi).
def test_p11_login_username_case_space_variants(monkeypatch):
    engine, Session = _make_client(monkeypatch)
    try:
        with TestClient(app) as client:
            for variant in ("Owner ", "OWNER", " owner"):
                client.cookies.clear()
                resp = client.post(
                    "/dashboard/login",
                    data={"username": variant, "password": OWNER_PASSWORD},
                    follow_redirects=False,
                )
                assert resp.status_code == 303, f"{variant!r}: {resp.status_code} {resp.text[:200]}"
                location = resp.headers["location"]
                assert location.startswith("/dashboard"), location
                assert "login" not in location, location
                assert "onboarding" not in location, location

            # Galat password (sahi username): wahi purana generic error.
            client.cookies.clear()
            resp = client.post(
                "/dashboard/login",
                data={"username": "owner", "password": "galat-password"},
                follow_redirects=False,
            )
            assert resp.status_code == 401, resp.status_code
            assert "Password galat hai" in resp.text

            # Galat username: bilkul wahi jawab — koi leak nahi ki
            # username galat tha ya password.
            client.cookies.clear()
            resp = client.post(
                "/dashboard/login",
                data={"username": "koi-nahi-hai", "password": "galat-password"},
                follow_redirects=False,
            )
            assert resp.status_code == 401, resp.status_code
            assert "Password galat hai" in resp.text
    finally:
        _cleanup_client(engine)


# P12/P13: GET / -> 303 /dashboard; signup -> business+owner bane,
# onboarding par jaye; pending login -> onboarding; completed login
# -> home; duplicate username signup fail.
def test_p12_p13_root_signup_onboarding_flow(monkeypatch):
    engine, Session = _make_client(monkeypatch)
    tag = uuid.uuid4().hex[:8]
    biz_name = f"PP Test Salon {tag}"
    username = f"ppowner{tag}"
    password = "test-pass-123"
    created_biz_id: int | None = None
    try:
        with TestClient(app) as client:
            # P13: root seedha dashboard (login nahi hai to login page).
            resp = client.get("/", follow_redirects=False)
            assert resp.status_code == 303, resp.status_code
            assert resp.headers["location"] == "/dashboard", resp.headers["location"]

            # Signup page: generic branding, business naam leak nahi.
            resp = client.get("/dashboard/signup")
            assert resp.status_code == 200, resp.status_code
            assert "WhatsApp AI Employee OS" in resp.text
            biz = asyncio.run(_demo_biz(Session))
            assert biz.name not in resp.text

            # Login page par "Naya setup shuru karo" link.
            resp = client.get("/dashboard/login")
            assert resp.status_code == 200
            assert "/dashboard/signup" in resp.text

            # Signup: username mixed-case bhejo — store lowercase ho.
            resp = client.post(
                "/dashboard/signup",
                data={
                    "business_name": biz_name,
                    "name": biz_name,
                    "username": username.upper(),
                    "password": password,
                    "confirm_password": password,
                    "password2": password,
                    "password_confirm": password,
                },
                follow_redirects=False,
            )
            assert resp.status_code == 303, f"{resp.status_code} {resp.text[:300]}"
            assert resp.headers["location"].startswith("/dashboard/onboarding"), resp.headers["location"]

            async def _created():
                async with Session() as s:
                    b = (
                        await s.execute(select(Business).where(Business.name == biz_name))
                    ).scalars().first()
                    assert b is not None, "signup se business nahi bana"
                    admin = (
                        await s.execute(select(AdminUser).where(AdminUser.business_id == b.id))
                    ).scalars().first()
                    assert admin is not None, "signup se owner nahi bana"
                    return int(b.id), b.onboarding_status, admin.username, admin.role

            created_biz_id, status, stored_username, role = asyncio.run(_created())
            assert status != "completed", status
            assert stored_username == username, stored_username
            assert role == "owner", role

            # Auto-login: onboarding page khule.
            resp = client.get("/dashboard/onboarding")
            assert resp.status_code == 200, resp.status_code

            # Pending onboarding: logout -> login -> wapas onboarding.
            client.post("/dashboard/logout", follow_redirects=False)
            client.cookies.clear()
            resp = client.post(
                "/dashboard/login",
                data={"username": username, "password": password},
                follow_redirects=False,
            )
            assert resp.status_code == 303, resp.status_code
            assert resp.headers["location"].startswith("/dashboard/onboarding"), resp.headers["location"]

            # Completed: login seedha home (/dashboard), onboarding nahi.
            async def _complete():
                async with Session() as s:
                    b = await s.get(Business, created_biz_id)
                    b.onboarding_status = "completed"
                    await s.commit()

            asyncio.run(_complete())
            client.post("/dashboard/logout", follow_redirects=False)
            client.cookies.clear()
            resp = client.post(
                "/dashboard/login",
                data={"username": username, "password": password},
                follow_redirects=False,
            )
            assert resp.status_code == 303, resp.status_code
            assert resp.headers["location"] == "/dashboard", resp.headers["location"]

            # Duplicate username: dusra signup fail, naya business na bane.
            async def _biz_count():
                async with Session() as s:
                    return (
                        await s.execute(select(func.count(Business.id)).where(Business.name.like(f"PP Test Salon {tag}%")))
                    ).scalar_one()

            before = asyncio.run(_biz_count())
            client.cookies.clear()
            resp = client.post(
                "/dashboard/signup",
                data={
                    "business_name": f"PP Test Salon {tag} Dusra",
                    "name": f"PP Test Salon {tag} Dusra",
                    "username": username,
                    "password": password,
                    "confirm_password": password,
                    "password2": password,
                    "password_confirm": password,
                },
                follow_redirects=False,
            )
            assert not (
                resp.status_code == 303
                and resp.headers.get("location", "").startswith("/dashboard/onboarding")
            ), f"duplicate username signup safal ho gaya: {resp.headers.get('location')}"
            assert asyncio.run(_biz_count()) == before
    finally:
        if created_biz_id is not None:
            async def _cleanup():
                async with Session() as s:
                    b = await s.get(Business, created_biz_id)
                    if b is not None:
                        await s.delete(b)
                    await s.commit()

            asyncio.run(_cleanup())
        _cleanup_client(engine)


# P10: approval bane -> notification row bane; notifications page
# khule -> seen_at set (badge 0); read-all -> read_at set.
def test_p10_notifications_badge_seen_read(monkeypatch):
    engine, Session = _make_client(monkeypatch)
    cust_id: int | None = None
    notif_ids: list[int] = []
    try:
        async def _make_approval_via_chat():
            """Asal raasta: customer discount maange -> approval bane."""
            async with Session() as s:
                biz = await _demo_biz(Session)
                keratin = (
                    await s.execute(select(Service).where(Service.business_id == biz.id, Service.name == "Keratin"))
                ).scalar_one()
                staff = (
                    await s.execute(
                        select(Staff).where(Staff.business_id == biz.id, Staff.active.is_(True)).order_by(Staff.id)
                    )
                ).scalars().first()
                base = NOW_IST.date()
                message = None
                for widx in range(6):
                    days_ahead = (widx - base.weekday()) % 7
                    if days_ahead == 0:
                        days_ahead = 7
                    if days_ahead < 7:
                        days_ahead += 7
                    candidate = base + timedelta(days=days_ahead)
                    slots = await check_slots(
                        s, business_id=biz.id, staff_id=int(staff.id),
                        service_id=int(keratin.id), target_date=candidate, now=NOW_IST,
                    )
                    for slot in slots:
                        slot_ist = slot.astimezone(IST)
                        if slot_ist.minute == 0 and 13 <= slot_ist.hour <= 18:
                            weekday = ("somwar", "mangalwar", "budhwar", "guruwar", "shukrawar", "shaniwar")[widx]
                            period = "dopahar" if slot_ist.hour < 16 else "shaam"
                            message = f"Agle hafte {weekday} {period} {slot_ist.hour - 12} baje Keratin par 600 discount do"
                            break
                    if message:
                        break
                assert message, "free Keratin slot nahi mila"

                tag = uuid.uuid4().hex[:8]
                cust = Customer(business_id=biz.id, wa_id=f"pp_p10_{tag}", name=f"P10 Customer {tag}")
                s.add(cust)
                await s.flush()
                conv = Conversation(
                    customer_id=cust.id, status="bot", is_test=False, last_inbound_at=NOW_IST
                )
                s.add(conv)
                await s.commit()
                await s.refresh(conv)
                await run_agent_turn(
                    s, business=biz, customer_id=cust.id, conversation_id=conv.id,
                    user_message=message, llm=_FailingProvider(), now=NOW_IST,
                )
                approval = (
                    await s.execute(
                        select(Approval).where(Approval.conversation_id == conv.id, Approval.status == "pending")
                    )
                ).scalars().first()
                assert approval is not None, "discount turn se approval nahi bana"
                owner = (
                    await s.execute(
                        select(AdminUser).where(AdminUser.business_id == biz.id, AdminUser.role == "owner")
                    )
                ).scalars().first()
                return int(cust.id), int(biz.id), int(owner.id)

        cust_id, biz_id, owner_id = asyncio.run(_make_approval_via_chat())

        async def _notif_rows():
            async with Session() as s:
                rows = (
                    await s.execute(
                        text(
                            "SELECT id, type, title, seen_at, read_at FROM notifications "
                            "WHERE business_id = :bid AND admin_user_id = :aid ORDER BY id"
                        ),
                        {"bid": biz_id, "aid": owner_id},
                    )
                ).mappings().all()
                return [dict(r) for r in rows]

        rows = asyncio.run(_notif_rows())
        assert rows, "approval banne par notification row nahi bani"
        notif_ids = [int(r["id"]) for r in rows]
        assert any(r["seen_at"] is None for r in rows), rows

        with TestClient(app) as client:
            _login(client)
            page = client.get("/dashboard/notifications")
            assert page.status_code == 200, page.status_code
            assert rows[-1]["title"] in page.text, "notification title page par nahi dikha"

            # Q65 (22 Dec, spec-q60 §17): page khulne se seen/read NAHI
            # hota — bell badge read_at ginati se hai, count sirf click
            # (padhna) ya Clear se ghatega. Purana "page khula = seen"
            # aur "Sab padha" (read-all) jaan-boojh kar gaya.
            unread = [r for r in rows if r["read_at"] is None]
            assert unread, rows
            target = unread[-1]
            after = asyncio.run(_notif_rows())
            t_after = next(r for r in after if int(r["id"]) == int(target["id"]))
            assert t_after["read_at"] is None, after
            unseen_before = sum(1 for r in after if r["read_at"] is None)

            # Click = wahi ek padhi: read_at+seen_at set, count ek kam.
            resp = client.post(
                f"/dashboard/notifications/{int(target['id'])}/read",
                headers={"x-requested-with": "fetch"},
                follow_redirects=False,
            )
            assert resp.status_code == 200, resp.text[:300]
            assert resp.json()["notif_unseen"] == unseen_before - 1, resp.text[:300]
            after = asyncio.run(_notif_rows())
            t_after = next(r for r in after if int(r["id"]) == int(target["id"]))
            assert t_after["read_at"] is not None, after
            assert t_after["seen_at"] is not None, after

            # Sab padha route Q65 me gaya — ab 404/405 hi aana chahiye.
            resp = client.post("/dashboard/notifications/read-all", follow_redirects=False)
            assert resp.status_code in (404, 405), resp.status_code
    finally:
        if notif_ids:
            async def _cleanup_notifs():
                async with Session() as s:
                    await s.execute(
                        text("DELETE FROM notifications WHERE id = ANY(:ids)"),
                        {"ids": notif_ids},
                    )
                    await s.commit()

            asyncio.run(_cleanup_notifs())
        if cust_id is not None:
            asyncio.run(_cleanup_customer(Session, cust_id))
        _cleanup_client(engine)


# P9b: staff role se owner-only GET pages (services/settings/report/
# documents/evals/onboarding) -> /dashboard par wapas; roz ka kaam
# (bookings) chalta rahe; owner ko sab khule.
def test_p9b_staff_role_get_gate(monkeypatch):
    engine, Session = _make_client(monkeypatch)
    tag = uuid.uuid4().hex[:8]
    staff_username = f"ppstaff{tag}"
    staff_password = "staff-pass-123"
    staff_admin_id: int | None = None
    try:
        async def _make_staff_admin():
            async with Session() as s:
                biz = await _demo_biz(Session)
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

        staff_admin_id = asyncio.run(_make_staff_admin())
        owner_only_paths = [
            "/dashboard/services",
            "/dashboard/settings",
            "/dashboard/report",
            "/dashboard/documents",
            "/dashboard/evals",
            "/dashboard/onboarding",
        ]
        with TestClient(app) as client:
            _login(client, username=staff_username, password=staff_password)
            for path in owner_only_paths:
                resp = client.get(path, follow_redirects=False)
                assert resp.status_code == 303, f"staff ko {path} khul gaya: {resp.status_code}"
                location = resp.headers["location"]
                assert location.startswith("/dashboard"), (path, location)
                assert location.split("?")[0] == "/dashboard", (path, location)

            # Roz ka kaam band nahi: bookings staff ko khule.
            resp = client.get("/dashboard/bookings")
            assert resp.status_code == 200, resp.status_code

            # Owner ko owner-only pages ab bhi khulen.
            _login(client)
            for path in owner_only_paths:
                resp = client.get(path)
                assert resp.status_code == 200, f"owner ko {path} nahi khula: {resp.status_code}"
    finally:
        if staff_admin_id is not None:
            async def _cleanup():
                async with Session() as s:
                    admin = await s.get(AdminUser, staff_admin_id)
                    if admin is not None:
                        await s.delete(admin)
                    await s.commit()

            asyncio.run(_cleanup())
        _cleanup_client(engine)


# P14: dashboard app ki apni bhasha (per-admin ui_language) —
# english par English label, hindi par Devanagari, default Hinglish.
# Bot ki bhasha (P4) se alag hai: ye sirf dashboard ka chehra hai.
def test_p14_ui_language_english_hindi_default(monkeypatch):
    import re

    engine, Session = _make_client(monkeypatch)
    devanagari = re.compile(r"[\u0900-\u097F]")

    async def _owner_language():
        async with Session() as s:
            biz = await _demo_biz(Session)
            owner = (
                await s.execute(
                    select(AdminUser).where(AdminUser.business_id == biz.id, AdminUser.role == "owner")
                )
            ).scalars().first()
            return int(owner.id), owner.ui_language

    async def _restore_language(owner_id: int):
        async with Session() as s:
            await s.execute(
                text("UPDATE admin_users SET ui_language = 'hinglish' WHERE id = :aid"),
                {"aid": owner_id},
            )
            await s.commit()

    owner_id, _lang = asyncio.run(_owner_language())
    try:
        with TestClient(app) as client:
            _login(client)

            # Default: Hinglish chehra ("Aaj ka Din").
            home = client.get("/dashboard")
            assert home.status_code == 200
            assert "Aaj ka Din" in home.text

            # English chuno -> dashboard English me.
            resp = client.post(
                "/dashboard/settings/ui-language",
                data={"ui_language": "english"},
                follow_redirects=False,
            )
            assert resp.status_code == 303, resp.text[:300]
            assert "err=" not in resp.headers["location"], resp.headers["location"]
            assert asyncio.run(_owner_language())[1] == "english"
            home = client.get("/dashboard")
            assert home.status_code == 200
            assert "Aaj ka Din" not in home.text, "english par bhi Hinglish heading aa raha hai"
            assert "Today" in home.text or 'lang="en"' in home.text, home.text[:500]
            assert not devanagari.search(home.text)

            # Hindi chuno -> Devanagari chehra.
            resp = client.post(
                "/dashboard/settings/ui-language",
                data={"ui_language": "hindi"},
                follow_redirects=False,
            )
            assert resp.status_code == 303, resp.text[:300]
            assert asyncio.run(_owner_language())[1] == "hindi"
            home = client.get("/dashboard")
            assert home.status_code == 200
            assert devanagari.search(home.text), "hindi par Devanagari text nahi aaya"
            assert "Aaj ka Din" not in home.text

            # Wapas Hinglish -> purana chehra.
            resp = client.post(
                "/dashboard/settings/ui-language",
                data={"ui_language": "hinglish"},
                follow_redirects=False,
            )
            assert resp.status_code == 303, resp.text[:300]
            home = client.get("/dashboard")
            assert "Aaj ka Din" in home.text
    finally:
        # Demo owner ki bhasha hamesha Hinglish par wapas — baaki
        # tests ("Aaj ka Din" assert wale) poison na hon.
        asyncio.run(_restore_language(owner_id))
        _cleanup_client(engine)


# P14: ui-language route staff role se bhi chale (personal pasand,
# owner-gate nahi); galat value ('fr') reject ho, DB na badle.
def test_p14_ui_language_staff_can_set_and_invalid_rejected(monkeypatch):
    engine, Session = _make_client(monkeypatch)
    tag = uuid.uuid4().hex[:8]
    staff_username = f"pplang{tag}"
    staff_password = "staff-pass-123"
    staff_admin_id: int | None = None
    try:
        async def _make_staff_admin():
            async with Session() as s:
                biz = await _demo_biz(Session)
                admin = AdminUser(
                    business_id=biz.id,
                    username=staff_username,
                    password_hash=PasswordHash.recommended().hash(staff_password),
                    role="staff",
                )
                s.add(admin)
                await s.commit()
                await s.refresh(admin)
                return int(admin.id), admin.ui_language

        staff_admin_id, default_lang = asyncio.run(_make_staff_admin())
        # Naya admin default Hinglish se shuru hota hai.
        assert default_lang in (None, "hinglish"), default_lang

        async def _lang():
            async with Session() as s:
                admin = await s.get(AdminUser, staff_admin_id)
                return admin.ui_language

        with TestClient(app) as client:
            _login(client, username=staff_username, password=staff_password)

            # Naye admin ko default Hinglish dashboard mile.
            home = client.get("/dashboard")
            assert home.status_code == 200
            assert "Aaj ka Din" in home.text

            # Staff apni bhasha badal sakta hai — owner-gate nahi lagega.
            resp = client.post(
                "/dashboard/settings/ui-language",
                data={"ui_language": "english"},
                follow_redirects=False,
            )
            assert resp.status_code == 303, f"staff ko ui-language route band hai: {resp.status_code}"
            assert "err=" not in resp.headers["location"], resp.headers["location"]
            assert asyncio.run(_lang()) == "english"
            home = client.get("/dashboard")
            assert "Aaj ka Din" not in home.text

            # Galat value reject: DB me 'fr' kabhi nahi, purani value rahe.
            resp = client.post(
                "/dashboard/settings/ui-language",
                data={"ui_language": "fr"},
                follow_redirects=False,
            )
            rejected = (
                resp.status_code in (400, 422)
                or (resp.status_code == 303 and "err=" in resp.headers.get("location", ""))
                or (resp.status_code == 200 and "err" in resp.text.lower())
            )
            assert rejected, f"galat ui_language 'fr' accept ho gaya: {resp.status_code}"
            assert asyncio.run(_lang()) == "english"
    finally:
        if staff_admin_id is not None:
            async def _cleanup():
                async with Session() as s:
                    admin = await s.get(AdminUser, staff_admin_id)
                    if admin is not None:
                        await s.delete(admin)
                    await s.commit()

            asyncio.run(_cleanup())
        _cleanup_client(engine)
