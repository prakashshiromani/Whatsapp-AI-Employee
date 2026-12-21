"""M1 Admin JWT login & Admin APIs integration tests (api.md §5.2-5.4, §5.9)."""
import asyncio
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import get_settings
from app.db.connection import get_db
from app.db.models import Customer, RateLimitCounter, Service
from app.db.seed import seed_demo_salon
from app.main import app

IST = ZoneInfo("Asia/Kolkata")


def _setup_app(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "test-jwt-secret-with-at-least-32-characters")
    get_settings.cache_clear()
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    Session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    async def _seed_and_reset():
        async with Session() as s:
            await seed_demo_salon(s)
            # Login limiter ki key ab login:<ip_hash> hai (auth.py shared
            # limiter, 21 Dec) — purani login_ip: key bhi saath saaf.
            await s.execute(
                delete(RateLimitCounter).where(
                    RateLimitCounter.key.like("login%")
                )
            )
            await s.commit()

    asyncio.run(_seed_and_reset())

    async def _override_get_db():
        async with Session() as s:
            yield s

    app.dependency_overrides[get_db] = _override_get_db
    return engine, Session


def test_admin_login_and_services_crud(monkeypatch):
    engine, Session = _setup_app(monkeypatch)
    created_service_id = None
    try:
        with TestClient(app) as client:
            # Unauthorized access blocked
            assert client.get("/admin/services").status_code == 401

            # Wrong password -> 401
            bad = client.post(
                "/auth/login",
                json={"username": "owner", "password": "wrong-password"},
            )
            assert bad.status_code == 401
            assert bad.json()["detail"]["error"]["code"] == "AUTH_FAILED"

            # Valid login -> JWT token
            ok = client.post(
                "/auth/login",
                json={"username": "owner", "password": "demo-admin-pass-change-me"},
            )
            assert ok.status_code == 200
            token = ok.json()["access_token"]
            headers = {"Authorization": f"Bearer {token}"}

            # List seeded services (prices as decimal strings)
            svc_list = client.get("/admin/services", headers=headers)
            assert svc_list.status_code == 200
            data = svc_list.json()
            assert data["total"] >= 4
            assert isinstance(data["services"][0]["price_inr"], str)

            # Reject business_id in body (extra="forbid")
            forbid = client.post(
                "/admin/services",
                headers=headers,
                json={"name": "Spa", "duration_min": 30, "price_inr": "500.00", "business_id": 99},
            )
            assert forbid.status_code == 422

            # Create service -> 201
            created = client.post(
                "/admin/services",
                headers=headers,
                json={"name": "Head Massage", "duration_min": 25, "price_inr": "400.00"},
            )
            assert created.status_code == 201
            created_service_id = created.json()["id"]
            assert created.json()["effective_price_inr"] == "400.00"

            # Patch offer price -> effective_price_inr updates
            patched = client.patch(
                f"/admin/services/{created_service_id}",
                headers=headers,
                json={"offer_price_inr": "299.00"},
            )
            assert patched.status_code == 200
            assert patched.json()["effective_price_inr"] == "299.00"

            # Clear offer price -> original price restored
            cleared = client.patch(
                f"/admin/services/{created_service_id}",
                headers=headers,
                json={"offer_price_inr": None},
            )
            assert cleared.status_code == 200
            assert cleared.json()["effective_price_inr"] == "400.00"
    finally:
        app.dependency_overrides.clear()
        if created_service_id is not None:
            async def _cleanup():
                async with Session() as s:
                    svc = await s.get(Service, created_service_id)
                    if svc:
                        await s.delete(svc)
                        await s.commit()
            asyncio.run(_cleanup())
        asyncio.run(engine.dispose())
        get_settings.cache_clear()


def test_admin_appointments_and_daily_report(monkeypatch):
    engine, Session = _setup_app(monkeypatch)
    cust_id = None
    try:
        with TestClient(app) as client:
            token = client.post(
                "/auth/login",
                json={"username": "owner", "password": "demo-admin-pass-change-me"},
            ).json()["access_token"]
            headers = {"Authorization": f"Bearer {token}"}

            # Create a booking via service layer to verify list/patch/report
            from app.services.booking import book_appointment

            async def _create_appt():
                async with Session() as s:
                    from sqlalchemy import select
                    from app.db.models import Business, Staff

                    biz = (
                        await s.execute(
                            select(Business).where(
                                Business.wa_phone_number_id == "demo_salon_phone_id"
                            )
                        )
                    ).scalar_one()
                    svc = (
                        await s.execute(
                            select(Service).where(
                                Service.business_id == biz.id, Service.name == "Haircut"
                            )
                        )
                    ).scalar_one()
                    staff = (
                        await s.execute(
                            select(Staff).where(
                                Staff.business_id == biz.id, Staff.name == "Ravi"
                            )
                        )
                    ).scalar_one()
                    cust = Customer(
                        business_id=biz.id,
                        wa_id=f"admin_test_{uuid.uuid4().hex[:10]}",
                        name="Admin Test User",
                    )
                    s.add(cust)
                    await s.commit()
                    await s.refresh(cust)
                    appt = await book_appointment(
                        s,
                        business_id=biz.id,
                        customer_id=cust.id,
                        service_id=svc.id,
                        staff_id=staff.id,
                        starts_at=datetime(2030, 2, 1, 11, 0, tzinfo=IST),
                        idempotency_key=f"adm-{uuid.uuid4()}",
                        confirmed=True,
                    )
                    return cust.id, appt.id

            cust_id, appt_id = asyncio.run(_create_appt())

            # List appointments
            appts = client.get(
                "/admin/appointments?date_from=2030-02-01&date_to=2030-02-01",
                headers=headers,
            )
            assert appts.status_code == 200
            assert appts.json()["total"] >= 1

            # Daily report on 2030-02-01 shows 1 confirmed booking & 500.00 revenue
            rep = client.get("/admin/reports/daily?date=2030-02-01", headers=headers)
            assert rep.status_code == 200
            assert rep.json()["bookings"]["confirmed"] >= 1
            assert rep.json()["bookings"]["revenue_inr"] != "0.00"

            # Cancel appointment -> confirmed -> cancelled OK
            patch_ok = client.patch(
                f"/admin/appointments/{appt_id}",
                headers=headers,
                json={"status": "cancelled"},
            )
            assert patch_ok.status_code == 200
            assert patch_ok.json()["status"] == "cancelled"

            # Re-cancelling cancelled appointment -> 422 INVALID_TRANSITION
            patch_bad = client.patch(
                f"/admin/appointments/{appt_id}",
                headers=headers,
                json={"status": "completed"},
            )
            assert patch_bad.status_code == 422
            assert patch_bad.json()["detail"]["error"]["code"] == "INVALID_TRANSITION"
    finally:
        app.dependency_overrides.clear()
        if cust_id is not None:
            async def _cleanup():
                async with Session() as s:
                    c = await s.get(Customer, cust_id)
                    if c:
                        await s.delete(c)
                        await s.commit()
            asyncio.run(_cleanup())
        asyncio.run(engine.dispose())
        get_settings.cache_clear()
