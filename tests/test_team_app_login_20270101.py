"""Team app login tests — role='staff' mobile app me aa sakta hai,
roz ka kaam (bookings) chalta hai, owner-only kaam 403 par rukta hai.

    python -m pytest tests/test_team_app_login_20270101.py -q

PC ke local DB par chalte hain. Cloud/Neon URL dikhe to skip —
tests sirf local DB par (locked niyam).
Pattern test_m7_step0_mobile_db.py wala hi hai: NullPool engine,
get_db override, do business (A/B) seed, har test apna data
banata aur saaf karta hai. Koi sys.modules stub nahi — asal app,
asal DB, asal HTTP jawab.

Faisla jo ye file pakadti hai (team-app-login pack):
- Team (staff) login safal, role 'staff', refresh bhi chalta hai.
- Galat password par wahi generic 401 jo owner ko milta hai.
- Roz ka kaam: bookings list/detail/complete team kar sakta hai.
- Owner-only: approval decide, price/service badalna, settings
  badalna, naya team login banana, push token register — sab 403,
  aur DB me kuch badla bhi nahi.
- Doosre business ki booking team ko 404 (hai hi nahi jaisa).
Golden dirty-state: ek hi customer/booking par pehle roz ka kaam
safal, phir usi session se owner-only koshish — taaki "login hi
nahi hua tha" wala jhootha pass na mile.
"""
from __future__ import annotations

import asyncio
import os
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import pytest

pytestmark = pytest.mark.skipif(
    urlparse(os.environ.get("DATABASE_URL", "")).hostname
    not in (None, "localhost", "127.0.0.1"),
    reason="DB tests sirf local DB par",
)

IST = ZoneInfo("Asia/Kolkata")
PASSWORD = "test-password-123"
PUSH_TOKEN = "ExponentPushToken[team-test-device-123456]"


def _db():
    """Har asyncio.run ke liye fresh NullPool engine (repo pattern)."""
    from sqlalchemy.ext.asyncio import (
        AsyncSession, async_sessionmaker, create_async_engine,
    )
    from sqlalchemy.pool import NullPool

    from app.config import get_settings

    engine = create_async_engine(
        get_settings().database_url, poolclass=NullPool)
    Session = async_sessionmaker(
        bind=engine, class_=AsyncSession, expire_on_commit=False)
    return engine, Session


def _seed():
    """Do business; A me owner+team, ek booking, ek approval.

    Booking aur approval ek hi customer ke hain (golden dirty-state:
    wahi conversation/booking pehle roz ke kaam me, phir owner-only
    koshish me). Booking aaj 17:00 IST — list me aaye; complete se
    pehle test samay peeche karta hai (future-Done guard, m7 pattern).
    """
    tag = uuid.uuid4().hex[:8]
    ids: dict = {"tag": tag}

    async def _main():
        from pwdlib import PasswordHash
        from sqlalchemy import delete, select

        engine, AsyncSessionLocal = _db()
        from app.db.models import (
            AdminUser, Appointment, Approval, Business, Conversation,
            Customer, RateLimitCounter, SecurityEvent, Service, Staff,
        )

        pw = PasswordHash.recommended().hash(PASSWORD)
        async with AsyncSessionLocal() as s:
            await s.execute(delete(RateLimitCounter).where(
                RateLimitCounter.key.like("login:%")
                | RateLimitCounter.key.like("mobile_%")
            ))
            old_biz = (await s.execute(select(Business).where(
                Business.name.like("TeamApp Test A %")
                | Business.name.like("TeamApp Test B %")
            ))).scalars().all()
            for biz in old_biz:
                await s.execute(delete(SecurityEvent).where(
                    SecurityEvent.business_id == biz.id))
                await s.delete(biz)
            await s.flush()
            biz_a = Business(name=f"TeamApp Test A {tag}", type="salon",
                             timezone="Asia/Kolkata",
                             owner_wa_id="910000000093",
                             onboarding_status="completed")
            biz_b = Business(name=f"TeamApp Test B {tag}", type="salon",
                             timezone="Asia/Kolkata",
                             owner_wa_id="910000000094",
                             onboarding_status="completed")
            s.add_all([biz_a, biz_b])
            await s.flush()
            owner_a = AdminUser(business_id=biz_a.id,
                                username=f"teamowner{tag}",
                                password_hash=pw, role="owner")
            staff_a = AdminUser(business_id=biz_a.id,
                                username=f"teamstaff{tag}",
                                password_hash=pw, role="staff")
            owner_b = AdminUser(business_id=biz_b.id,
                                username=f"teamownerb{tag}",
                                password_hash=pw, role="owner")
            svc = Service(business_id=biz_a.id, name="Haircut",
                          price_inr=Decimal("500"), duration_min=30,
                          status="live")
            svc_b = Service(business_id=biz_b.id, name="Haircut B",
                            price_inr=Decimal("600"), duration_min=30,
                            status="live")
            stylist = Staff(business_id=biz_a.id, name="Ravi",
                            working_hours={})
            stylist_b = Staff(business_id=biz_b.id, name="Mohan",
                              working_hours={})
            cust = Customer(business_id=biz_a.id,
                            wa_id=f"9196{int(tag, 16) % 10**8:08d}",
                            name="Rahul")
            cust_b = Customer(business_id=biz_b.id,
                              wa_id=f"9195{int(tag, 16) % 10**8:08d}",
                              name="Doosra")
            s.add_all([owner_a, staff_a, owner_b, svc, svc_b,
                        stylist, stylist_b, cust, cust_b])
            await s.flush()
            today_ist = datetime.now(IST).date()
            starts = datetime.combine(
                today_ist, datetime.min.time(), tzinfo=IST
            ) + timedelta(hours=17)
            appt = Appointment(
                business_id=biz_a.id, customer_id=cust.id,
                service_id=svc.id, staff_id=stylist.id,
                starts_at=starts, ends_at=starts + timedelta(minutes=30),
                status="confirmed", price_inr=500,
                idempotency_key=f"team-{tag}",
            )
            appt_b = Appointment(
                business_id=biz_b.id, customer_id=cust_b.id,
                service_id=svc_b.id, staff_id=stylist_b.id,
                starts_at=starts, ends_at=starts + timedelta(minutes=30),
                status="confirmed", price_inr=600,
                idempotency_key=f"teamb-{tag}",
            )
            conv = Conversation(customer_id=cust.id, status="bot")
            s.add_all([appt, appt_b, conv])
            await s.flush()
            approval = Approval(
                conversation_id=conv.id,
                action={"type": "discount", "discount_inr": 100,
                        "price_inr": 500, "final_price_inr": 400,
                        "service_name": "Haircut",
                        "customer_message": "400 me kar do"},
                status="pending",
                expires_at=datetime.now(timezone.utc)
                + timedelta(hours=6),
            )
            s.add(approval)
            await s.commit()
            ids.update({
                "biz_a": biz_a.id, "biz_b": biz_b.id,
                "staff_a": staff_a.id, "svc_a": svc.id,
                "appt_a": appt.id, "appt_b": appt_b.id,
                "approval_a": approval.id,
                "today": today_ist.isoformat(),
            })
        await engine.dispose()

    asyncio.run(_main())
    return ids


def _cleanup(ids: dict):
    async def _main():
        from sqlalchemy import delete

        engine, AsyncSessionLocal = _db()
        from app.db.models import Business, RateLimitCounter, SecurityEvent

        async with AsyncSessionLocal() as s:
            await s.execute(delete(RateLimitCounter).where(
                RateLimitCounter.key.like("login:%")
                | RateLimitCounter.key.like("mobile_%")
            ))
            for biz_id in (ids.get("biz_a"), ids.get("biz_b")):
                if biz_id:
                    await s.execute(delete(SecurityEvent).where(
                        SecurityEvent.business_id == biz_id))
                    biz = await s.get(Business, biz_id)
                    if biz is not None:
                        await s.delete(biz)
            await s.commit()
        await engine.dispose()

    asyncio.run(_main())


def _client():
    """TestClient, par get_db NullPool engine par override."""
    from contextlib import contextmanager

    from fastapi.testclient import TestClient

    from app.db.connection import get_db
    from app.main import app

    engine, Session = _db()

    async def _override_get_db():
        async with Session() as s:
            yield s

    @contextmanager
    def _ctx():
        app.dependency_overrides[get_db] = _override_get_db
        try:
            with TestClient(app) as client:
                yield client
        finally:
            app.dependency_overrides.pop(get_db, None)
            asyncio.run(engine.dispose())

    return _ctx()


def _login(client, ids, who="teamstaff", password=PASSWORD):
    return client.post("/api/mobile/v1/auth/login", json={
        "username": f"{who}{ids['tag']}",
        "password": password,
        "device_name": "Test phone",
    })


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _team_token(client, ids):
    resp = _login(client, ids)
    assert resp.status_code == 200, resp.text[:300]
    return resp.json()["data"]["access_token"]


def _shift_booking_past(appt_id):
    """Complete ke liye booking ka samay beet gaya karo (m7 pattern:
    future booking Done karne par sahi 409 aata hai)."""

    async def _main():
        from sqlalchemy import update

        from app.db.models import Appointment

        engine, Session = _db()
        now_utc = datetime.now(timezone.utc)
        async with Session() as s:
            await s.execute(
                update(Appointment)
                .where(Appointment.id == appt_id)
                .values(starts_at=now_utc - timedelta(hours=2),
                        ends_at=now_utc - timedelta(hours=1, minutes=30)))
            await s.commit()
        await engine.dispose()

    asyncio.run(_main())


def _db_check(ids):
    """Owner-only koshish ke baad DB sach: kuch badla to nahi."""

    async def _main():
        from sqlalchemy import func, select

        engine, Session = _db()
        from app.db.models import (
            AdminUser, Approval, MobileSession, Service,
        )

        async with Session() as s:
            approval = await s.get(Approval, ids["approval_a"])
            svc = await s.get(Service, ids["svc_a"])
            admins = (await s.execute(
                select(func.count()).select_from(AdminUser).where(
                    AdminUser.business_id == ids["biz_a"])
            )).scalar_one()
            push_rows = (await s.execute(
                select(func.count()).select_from(MobileSession).where(
                    MobileSession.admin_user_id == ids["staff_a"],
                    MobileSession.expo_push_token.is_not(None))
            )).scalar_one()
            result = {
                "approval_status": approval.status,
                "price": str(svc.price_inr),
                "admins": admins,
                "team_push_rows": push_rows,
            }
        await engine.dispose()
        return result

    return asyncio.run(_main())


# Team login safal: role staff, token pair, /me aur refresh chale.
# Owner login waisa hi (regression: team khulne se owner na toote).
def test_team_login_safal_role_staff_me_refresh():
    ids = _seed()
    try:
        with _client() as client:
            resp = _login(client, ids)
            assert resp.status_code == 200, resp.text[:300]
            data = resp.json()["data"]
            assert data["access_token"] and data["refresh_token"]
            assert data["user"]["username"] == f"teamstaff{ids['tag']}"
            assert data["user"]["role"] == "staff"
            assert data["business"]["id"] == ids["biz_a"]

            me = client.get("/api/mobile/v1/me",
                            headers=_auth(data["access_token"]))
            assert me.status_code == 200, me.text[:300]
            assert me.json()["data"]["user"]["role"] == "staff"
            assert me.json()["data"]["business"]["id"] == ids["biz_a"]

            # Refresh bhi team ka chale — warna 15 minute me app band.
            refreshed = client.post("/api/mobile/v1/auth/refresh", json={
                "refresh_token": data["refresh_token"]})
            assert refreshed.status_code == 200, refreshed.text[:300]
            rdata = refreshed.json()["data"]
            assert rdata["user"]["role"] == "staff"
            me2 = client.get("/api/mobile/v1/me",
                             headers=_auth(rdata["access_token"]))
            assert me2.status_code == 200, me2.text[:300]

            owner = _login(client, ids, who="teamowner")
            assert owner.status_code == 200, owner.text[:300]
            assert owner.json()["data"]["user"]["role"] == "owner"
    finally:
        _cleanup(ids)


# Galat password: generic 401, token nahi. Anjaan username par bhi
# wahi jawab (kaun sa username hai, ye leak nahi hota).
def test_team_login_galat_password_generic_401():
    ids = _seed()
    try:
        with _client() as client:
            bad = _login(client, ids, password="galat-password-999")
            assert bad.status_code == 401, bad.text[:300]
            assert bad.json()["ok"] is False
            assert bad.json()["error"]["code"] == "invalid_credentials"
            assert "access_token" not in bad.text

            unknown = client.post("/api/mobile/v1/auth/login", json={
                "username": f"koinahi{ids['tag']}",
                "password": PASSWORD,
                "device_name": "Test phone",
            })
            assert unknown.status_code == 401, unknown.text[:300]
            assert unknown.json()["error"]["code"] == \
                bad.json()["error"]["code"]
            assert unknown.json()["error"]["message"] == \
                bad.json()["error"]["message"]
    finally:
        _cleanup(ids)


# GOLDEN: ek hi booking/customer par pehle roz ka kaam safal
# (list, detail, complete), phir usi team session se har
# owner-only koshish 403 — aur DB me kuch badla nahi.
def test_team_roz_ka_kaam_phir_owner_only_403():
    ids = _seed()
    try:
        with _client() as client:
            from app.api.admin import get_admin_wa_sender
            from app.main import app

            # Asal Meta kabhi nahi chhuega — sender band rakho
            # (approval decide galti se aage badhe tab bhi).
            app.dependency_overrides[get_admin_wa_sender] = lambda: None
            try:
                token = _team_token(client, ids)
                headers = _auth(token)

                # --- Roz ka kaam chalta hai ---
                listing = client.get(
                    f"/api/mobile/v1/bookings?date={ids['today']}",
                    headers=headers)
                assert listing.status_code == 200, listing.text[:300]
                items = listing.json()["data"]["items"]
                assert [i["id"] for i in items] == [ids["appt_a"]]

                detail = client.get(
                    f"/api/mobile/v1/bookings/{ids['appt_a']}",
                    headers=headers)
                assert detail.status_code == 200, detail.text[:300]
                assert detail.json()["data"]["price_inr"] == 500

                _shift_booking_past(ids["appt_a"])
                done = client.post(
                    f"/api/mobile/v1/bookings/{ids['appt_a']}/status",
                    json={"status": "completed"}, headers=headers)
                assert done.status_code == 200, done.text[:300]
                assert done.json()["data"]["booking"]["status"] == \
                    "completed"

                # Pending approval team ko dikhe (web jaisa), faisla nahi.
                approvals = client.get("/api/mobile/v1/approvals",
                                       headers=headers)
                assert approvals.status_code == 200, approvals.text[:300]
                assert approvals.json()["data"]["total"] == 1

                # Price list team sirf padh sakta hai (read-only).
                services = client.get("/api/mobile/v1/services",
                                      headers=headers)
                assert services.status_code == 200, services.text[:300]

                # --- Owner-only sab 403 ---
                attempts = [
                    ("approval decide", client.post(
                        f"/api/mobile/v1/approvals/{ids['approval_a']}"
                        "/decide",
                        json={"decision": "approved"}, headers=headers)),
                    ("price badalna", client.post(
                        f"/api/mobile/v1/services/{ids['svc_a']}/update",
                        json={"price_inr": 1}, headers=headers)),
                    ("settings dekhna", client.get(
                        "/api/mobile/v1/settings", headers=headers)),
                    ("settings profile", client.post(
                        "/api/mobile/v1/settings/profile",
                        json={"name": "Team Ne Badla", "phone": "",
                              "address": "", "audience": "mens"},
                        headers=headers)),
                    ("settings toggles", client.post(
                        "/api/mobile/v1/settings/toggles",
                        json={"memory": True}, headers=headers)),
                    ("team login banana", client.post(
                        "/api/mobile/v1/settings/team-logins",
                        json={"username": f"naya{ids['tag']}",
                              "password": "password123",
                              "password2": "password123"},
                        headers=headers)),
                    ("push token register", client.post(
                        "/api/mobile/v1/push-token",
                        json={"expo_push_token": PUSH_TOKEN,
                              "platform": "android"}, headers=headers)),
                ]
                for name, resp in attempts:
                    assert resp.status_code == 403, \
                        f"{name}: {resp.status_code} {resp.text[:200]}"
                    assert resp.json()["error"]["code"] == "forbidden", name

                # DB sach: approval pending, price 500, naya admin
                # nahi bana (owner+team = 2), team push token nahi.
                check = _db_check(ids)
                assert check["approval_status"] == "pending"
                assert check["price"] in ("500", "500.00")
                assert check["admins"] == 2
                assert check["team_push_rows"] == 0
            finally:
                app.dependency_overrides.pop(get_admin_wa_sender, None)
    finally:
        _cleanup(ids)


# Doosra business team ko hai hi nahi: list me nahi, detail/status
# 404, client business_id bheje to bhi apna hi business mile.
def test_team_dusra_business_404():
    ids = _seed()
    try:
        with _client() as client:
            token = _team_token(client, ids)
            headers = _auth(token)

            listing = client.get(
                f"/api/mobile/v1/bookings?date={ids['today']}"
                f"&business_id={ids['biz_b']}",
                headers=headers)
            assert listing.status_code == 200, listing.text[:300]
            assert listing.json()["data"]["total"] == 1
            assert listing.json()["data"]["items"][0]["id"] == \
                ids["appt_a"]

            foreign = client.get(
                f"/api/mobile/v1/bookings/{ids['appt_b']}",
                headers=headers)
            assert foreign.status_code == 404, foreign.text[:300]
            assert foreign.json()["error"]["code"] == "not_found"

            _shift_booking_past(ids["appt_b"])
            foreign_done = client.post(
                f"/api/mobile/v1/bookings/{ids['appt_b']}/status",
                json={"status": "completed"}, headers=headers)
            assert foreign_done.status_code == 404, \
                foreign_done.text[:300]
            assert foreign_done.json()["error"]["code"] == "not_found"
    finally:
        _cleanup(ids)


# Push token team par band, owner par chalta hai — endpoint zinda
# hai, rok sirf role ki hai (band-app push owner ke phone par hi).
def test_team_push_token_band_owner_chalta():
    ids = _seed()
    try:
        with _client() as client:
            team = _team_token(client, ids)
            blocked = client.post(
                "/api/mobile/v1/push-token",
                json={"expo_push_token": PUSH_TOKEN,
                      "platform": "android"},
                headers=_auth(team))
            assert blocked.status_code == 403, blocked.text[:300]
            assert blocked.json()["error"]["code"] == "forbidden"
            assert _db_check(ids)["team_push_rows"] == 0

            owner_resp = _login(client, ids, who="teamowner")
            assert owner_resp.status_code == 200, owner_resp.text[:300]
            owner = owner_resp.json()["data"]["access_token"]
            ok = client.post(
                "/api/mobile/v1/push-token",
                json={"expo_push_token": PUSH_TOKEN,
                      "platform": "android"},
                headers=_auth(owner))
            assert ok.status_code == 200, ok.text[:300]
            assert ok.json()["data"]["push_registered"] is True
    finally:
        _cleanup(ids)
