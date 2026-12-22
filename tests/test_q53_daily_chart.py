"""Q53 (21 Dec 2026): Report ka Daily bookings chart professional bane.

Purana chart: 30 din ke bars panel se bahar nikal jate the, zero wale
din par bhi chhoti cap dikhti thi, har din ka label ghana tha, scale
padhne ka koi tareeka nahi tha. Naya chart: y-gridlines (max/beech/0),
bar ke upar count, sparse x-labels, aaj ka bar gehra, zero din khaali.
Style test_problems_pack_dashboard.py jaisa hai.
"""
import asyncio
import re
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.api.admin import get_admin_wa_sender
from app.config import get_settings
from app.db.connection import get_db
from app.db.models import Appointment, Business, Customer, RateLimitCounter, Service, Staff
from app.db.seed import seed_demo_salon
from app.main import app
from app.services.testchat import test_customer_ids

IST = ZoneInfo("Asia/Kolkata")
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


def test_q53_daily_chart_scale_labels_today(monkeypatch):
    engine, Session = _make_client(monkeypatch)
    today = datetime.now(IST).date()
    created_ids: list[int] = []
    cust_id = None
    try:
        async def _seed_bookings():
            async with Session() as s:
                biz = (
                    await s.execute(select(Business).where(Business.wa_phone_number_id == "demo_salon_phone_id"))
                ).scalar_one()
                svc = (
                    await s.execute(select(Service).where(Service.business_id == biz.id, Service.name == "Haircut"))
                ).scalar_one()
                staff = (
                    await s.execute(select(Staff).where(Staff.business_id == biz.id, Staff.active.is_(True)))
                ).scalars().first()
                cust = Customer(business_id=biz.id, wa_id="919999900053", name="Q53 Tester")
                s.add(cust)
                await s.flush()
                ids = []
                # Aaj 3 bookings, 6 din pehle 1 — scale max 3 banna chahiye.
                for day_offset, hour in ((0, 10), (0, 12), (0, 14), (6, 11)):
                    start = datetime.combine(today - timedelta(days=day_offset), time(hour, 0), tzinfo=IST)
                    appt = Appointment(
                        business_id=biz.id,
                        customer_id=cust.id,
                        service_id=svc.id,
                        staff_id=staff.id,
                        starts_at=start,
                        ends_at=start + timedelta(minutes=30),
                        status="completed",
                        idempotency_key=f"q53-{day_offset}-{hour}",
                    )
                    s.add(appt)
                    await s.flush()
                    ids.append(int(appt.id))
                await s.commit()
                return int(cust.id), ids

        cust_id, created_ids = asyncio.run(_seed_bookings())

        # Daily chart poore business ki bookings ginata hai (test
        # customer chhod kar, saare status) — local DB me purani
        # bookings hon to exact 3/1 ka andaza galat padta hai. Isliye
        # DB se asal per-day count nikalo (route wali hi query) aur
        # page ko usi se exact milao — test kamzor nahi, pakka hai.
        async def _db_daily_counts():
            async with Session() as s:
                biz = (
                    await s.execute(select(Business).where(Business.wa_phone_number_id == "demo_salon_phone_id"))
                ).scalar_one()
                d_from = today - timedelta(days=29)
                range_start = datetime.combine(d_from, time.min, tzinfo=IST)
                range_end = datetime.combine(today + timedelta(days=1), time.min, tzinfo=IST)
                starts = (
                    await s.execute(
                        select(Appointment.starts_at).where(
                            Appointment.business_id == biz.id,
                            Appointment.starts_at >= range_start,
                            Appointment.starts_at < range_end,
                            Appointment.customer_id.notin_(test_customer_ids()),
                        )
                    )
                ).scalars().all()
                per_day: dict = {}
                for st in starts:
                    k = st.astimezone(IST).date()
                    per_day[k] = per_day.get(k, 0) + 1
                return per_day

        per_day = asyncio.run(_db_daily_counts())
        today_count = per_day.get(today, 0)
        assert today_count >= 3, per_day  # seeded 3 aaj ki hain
        max_daily = max(per_day.values(), default=0)

        with TestClient(app) as client:
            _login(client)
            page = client.get("/dashboard/report?period=month")
            assert page.status_code == 200, page.text[:300]
            html = page.text
            # Naya chart structure
            assert "daily-chart" in html
            assert "gridlines" in html
            # Aaj ka column today class ke saath, upar DB wala exact count
            m = re.search(r'class="col today">\s*<span class="val">(\d*)</span>', html)
            assert m, "today column nahi mila"
            assert int(m.group(1) or 0) == today_count, (m.group(1), today_count)
            # Y-gridline max = range ka asal max
            assert f'<div class="gridline"><span>{max_daily}</span></div>' in html
            # Sparse labels: 30 din ke range me har din ka label nahi —
            # xlab text wale columns dinon se kam hon.
            labelled = html.count('class="xlab">') - html.count('class="xlab"></span>')
            assert 0 < labelled < 15, labelled
            # Zero din par val khaali (koi jhootha number nahi)
            assert '<span class="val"></span>' in html
    finally:
        async def _cleanup():
            async with Session() as s:
                for appt_id in created_ids:
                    row = await s.get(Appointment, appt_id)
                    if row:
                        await s.delete(row)
                if cust_id is not None:
                    cust = await s.get(Customer, cust_id)
                    if cust:
                        await s.delete(cust)
                await s.commit()

        asyncio.run(_cleanup())
        _cleanup_client(engine)
