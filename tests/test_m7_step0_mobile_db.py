"""M7 Step 0 mobile DB tests — PC ke local DB par chalte hain.

    python -m pytest tests/test_m7_step0_mobile_core.py tests/test_m7_step0_mobile_db.py -q

Cloud/Neon URL dikhe to skip — tests sirf local DB par (locked niyam).
Pehle migration local par: alembic upgrade head
Spec ke 21 tests ka naksha har test ke upar number se likha hai.
Demo sirf owner login hai (Prakash, 27 Dec) — staff login 403.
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


def _db():
    """Har asyncio.run ke liye fresh NullPool engine.

    Repo ke maujooda DB tests (test_q52_service_edit.py jaisi) yahi
    pattern use karte hain. App ka shared engine pool purane band
    loop se bandhi connection rakhta hai; naye loop me wahi ping
    hote hi "got Future attached to a different loop" crash aata
    hai (27 Dec PC run: 14 DB tests cleanup par gire). NullPool me
    connection pool me rehti hi nahi, isliye loop badalne se koi
    purani connection aage nahi jaati.
    """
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


def _seed(*, notifications: int = 0, bookings: int = 1):
    """Do business, owner+staff, booking, approval, notifications."""
    tag = uuid.uuid4().hex[:8]
    ids: dict = {"tag": tag}

    async def _main():
        from pwdlib import PasswordHash
        from sqlalchemy import delete, select

        engine, AsyncSessionLocal = _db()
        from app.db.models import (
            AdminUser, Appointment, Approval, Business, Conversation,
            Customer, Lead, Notification, Order, OrderItem,
            RateLimitCounter, SecurityEvent, Service, Staff,
        )

        pw = PasswordHash.recommended().hash(PASSWORD)
        async with AsyncSessionLocal() as s:
            # Pichhle run ka counter agle test ko na roke.
            await s.execute(delete(RateLimitCounter).where(
                RateLimitCounter.key.like("login:%")
                | RateLimitCounter.key.like("mobile_%")
            ))
            # Pichhle fail run ka bacha M7 test data pehle saaf —
            # cleanup gira ho to bhi ye run saaf shuru ho.
            old_biz = (await s.execute(select(Business).where(
                Business.name.like("M7 Test A %")
                | Business.name.like("M7 Test B %")
            ))).scalars().all()
            for biz in old_biz:
                await s.execute(delete(SecurityEvent).where(
                    SecurityEvent.business_id == biz.id))
                await s.delete(biz)
            await s.flush()
            biz_a = Business(name=f"M7 Test A {tag}", type="salon",
                             timezone="Asia/Kolkata",
                             owner_wa_id="910000000091",
                             onboarding_status="completed")
            biz_b = Business(name=f"M7 Test B {tag}", type="salon",
                             timezone="Asia/Kolkata",
                             owner_wa_id="910000000092",
                             onboarding_status="completed")
            s.add_all([biz_a, biz_b])
            await s.flush()
            owner_a = AdminUser(business_id=biz_a.id,
                                username=f"m7owner{tag}",
                                password_hash=pw, role="owner")
            staff_a = AdminUser(business_id=biz_a.id,
                                username=f"m7staff{tag}",
                                password_hash=pw, role="staff")
            owner_b = AdminUser(business_id=biz_b.id,
                                username=f"m7ownerb{tag}",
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
                            wa_id=f"9198{int(tag, 16) % 10**8:08d}",
                            name="Rahul")
            cust_b = Customer(business_id=biz_b.id,
                              wa_id=f"9197{int(tag, 16) % 10**8:08d}",
                              name="Doosra")
            s.add_all([owner_a, staff_a, owner_b, svc, svc_b,
                        stylist, stylist_b, cust, cust_b])
            await s.flush()
            today_ist = datetime.now(IST).date()
            starts = datetime.combine(
                today_ist, datetime.min.time(), tzinfo=IST
            ) + timedelta(hours=17)
            appt_ids = []
            for i in range(bookings):
                appt = Appointment(
                    business_id=biz_a.id, customer_id=cust.id,
                    service_id=svc.id, staff_id=stylist.id,
                    starts_at=starts + timedelta(hours=i),
                    ends_at=starts + timedelta(hours=i, minutes=30),
                    status="confirmed", price_inr=500,
                    idempotency_key=f"m7-{tag}-{i}",
                )
                s.add(appt)
                await s.flush()
                appt_ids.append(appt.id)
            appt_b = Appointment(
                business_id=biz_b.id, customer_id=cust_b.id,
                service_id=svc_b.id, staff_id=stylist_b.id,
                starts_at=starts, ends_at=starts + timedelta(minutes=30),
                status="confirmed", price_inr=600,
                idempotency_key=f"m7b-{tag}",
            )
            conv = Conversation(customer_id=cust.id, status="bot")
            conv_b = Conversation(customer_id=cust_b.id, status="bot")
            s.add_all([appt_b, conv, conv_b])
            await s.flush()
            now = datetime.now(timezone.utc)
            approval = Approval(
                conversation_id=conv.id,
                action={"type": "discount", "discount_inr": 500,
                        "price_inr": 2500, "final_price_inr": 2000,
                        "service_name": "Keratin",
                        "customer_message": "2000 me kar do",
                        "starts_at": starts.astimezone(timezone.utc)
                        .strftime("%Y-%m-%dT%H:%M:%SZ")},
                status="pending", expires_at=now + timedelta(hours=6),
            )
            approval_b = Approval(
                conversation_id=conv_b.id,
                action={"type": "discount", "discount_inr": 100},
                status="pending", expires_at=now + timedelta(hours=6),
            )
            s.add_all([approval, approval_b])
            await s.flush()
            # Step 3: leads + order (web Leads page wala data).
            # Lead/Order insert par P10 auto notification banti hai;
            # notifications wala test seeded rows se pehle auto rows
            # hata deta hai, isliye uska count nahi badlega.
            lead_a = Lead(customer_id=cust.id, interest="Keratin",
                          score="hot", stage="new")
            lead_b = Lead(customer_id=cust_b.id, interest="Haircut B",
                          score="cold", stage="new")
            order_a = Order(business_id=biz_a.id, customer_id=cust.id,
                            total_inr=Decimal("500"), status="confirmed",
                            idempotency_key=f"m7-order-{tag}")
            s.add_all([lead_a, lead_b, order_a])
            await s.flush()
            s.add(OrderItem(order_id=order_a.id, service_id=svc.id,
                            qty=1, unit_price_inr=Decimal("500")))
            await s.flush()
            if notifications:
                # P10 producers Appointment aur Approval insert par
                # owner ke liye auto Notification banate hain. Is
                # seed me biz_a ki ek booking + ek approval se 2
                # auto notifications banti hain, isliye seeded 60
                # ke saath total 62 ho jata tha. Count wala test
                # deterministic rahe, isliye seeded rows jodne se
                # pehle sirf biz_a/owner_a ki auto rows hatao.
                # notifications=0 wale tests par ye delete nahi
                # chalega, taaki unka maujooda behaviour na badle.
                await s.execute(delete(Notification).where(
                    Notification.business_id == biz_a.id,
                    Notification.admin_user_id == owner_a.id,
                ))
            for i in range(notifications):
                s.add(Notification(
                    business_id=biz_a.id, admin_user_id=owner_a.id,
                    type="booking", title=f"Booking {i}", body="test",
                    link="/dashboard/bookings",
                    read_at=None if i < 5 else now,
                ))
            await s.commit()
            ids.update({
                "biz_a": biz_a.id, "biz_b": biz_b.id,
                "owner_a": owner_a.id, "appt_ids": appt_ids,
                "approval_a": approval.id, "approval_b": approval_b.id,
                "appt_b": appt_b.id, "today": today_ist.isoformat(),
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
    """TestClient, par get_db NullPool engine par override.

    Repo pattern (test_q52_service_edit.py): app ke shared pool ko
    test me chhuo hi mat, warna ek test ke band loop ki connection
    agle test me ping hokar crash karegi. Har test apna engine
    banata hai aur band hote hi dispose kar deta hai.
    """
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


def _login(client, ids, username=None, password=PASSWORD):
    return client.post("/api/mobile/v1/auth/login", json={
        "username": username or f"m7owner{ids['tag']}",
        "password": password,
        "device_name": "Test phone",
    })


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


# Spec test 1, 3, 5: sahi login, username variant, /me
def test_login_sahi_session_row_hash_only():
    ids = _seed()
    try:
        with _client() as client:
            resp = _login(client, ids,
                          username=f"  M7OWNER{ids['tag']}  ")
            assert resp.status_code == 200, resp.text[:300]
            data = resp.json()["data"]
            assert data["access_expires_in"] == 900
            assert data["user"]["role"] == "owner"
            me = client.get("/api/mobile/v1/me",
                            headers=_auth(data["access_token"]))
            assert me.status_code == 200, me.text[:300]
            assert me.json()["data"]["business"]["id"] == ids["biz_a"]

        async def _check():
            from sqlalchemy import select

            engine, AsyncSessionLocal = _db()
            from app.db.models import MobileSession
            from app.security.mobile_tokens import hash_refresh_token

            async with AsyncSessionLocal() as s:
                rows = (await s.execute(select(MobileSession).where(
                    MobileSession.business_id == ids["biz_a"]
                ))).scalars().all()
                assert len(rows) == 1
                assert rows[0].refresh_token_hash == hash_refresh_token(
                    data["refresh_token"])
                assert rows[0].refresh_token_hash != data["refresh_token"]
                # Faisla: login 15 din bana rahega (absolute expiry).
                bacha = rows[0].expires_at - datetime.now(timezone.utc)
                assert timedelta(days=14, hours=23) < bacha <= timedelta(days=15)
            await engine.dispose()

        asyncio.run(_check())
    finally:
        _cleanup(ids)


# Spec test 2: galat password / unknown username — ek hi jawab
def test_login_galat_generic_error():
    ids = _seed()
    try:
        with _client() as client:
            bad_pw = _login(client, ids, password="galat-password")
            unknown = _login(client, ids, username=f"anjaan{ids['tag']}")
            for resp in (bad_pw, unknown):
                assert resp.status_code == 401, resp.text[:300]
                err = resp.json()["error"]
                assert err["code"] == "invalid_credentials"
                assert err["message"] == "Username ya password galat hai."
    finally:
        _cleanup(ids)


# Spec test 4: 5 galat ke baad 429, website bhi ruka (shared counter)
def test_login_rate_limit_shared():
    ids = _seed()
    try:
        with _client() as client:
            for _ in range(5):
                assert _login(client, ids,
                              password="galat").status_code == 401
            sixth = _login(client, ids)  # sahi password par bhi 429
            assert sixth.status_code == 429, sixth.text[:300]
            assert sixth.json()["error"]["code"] == "rate_limited"
            web = client.post("/dashboard/login", data={
                "username": f"m7owner{ids['tag']}", "password": PASSWORD,
            })
            assert web.status_code == 429, web.status_code
    finally:
        _cleanup(ids)


# Spec test 6: bina/galat/cookie token 401; mobile token cookie me nahi
def test_token_cross_use_band():
    ids = _seed()
    try:
        with _client() as client:
            assert client.get("/api/mobile/v1/me").status_code == 401
            bad = client.get("/api/mobile/v1/me", headers=_auth("kachra"))
            assert bad.status_code == 401
            assert bad.json()["error"]["code"] == "token_invalid"
            data = _login(client, ids).json()["data"]
            client.cookies.set("access_token", data["access_token"])
            home = client.get("/dashboard", follow_redirects=False)
            assert home.status_code in (302, 303), home.status_code
            assert "/dashboard/login" in home.headers.get("location", "")
    finally:
        _cleanup(ids)


# Spec test 7: expired access = token_expired, invalid nahi
def test_access_expired_alag_code():
    ids = _seed()
    try:
        with _client() as client:
            data = _login(client, ids).json()["data"]

            async def _session_id():
                from sqlalchemy import select

                engine, AsyncSessionLocal = _db()
                from app.db.models import MobileSession

                async with AsyncSessionLocal() as s:
                    row = (await s.execute(select(MobileSession).where(
                        MobileSession.business_id == ids["biz_a"]
                    ))).scalar_one()
                    sid = row.id
                await engine.dispose()
                return sid

            from app.config import get_settings
            from app.security.mobile_tokens import create_access_token

            expired = create_access_token(
                ids["owner_a"], asyncio.run(_session_id()),
                get_settings().jwt_secret, ttl_seconds=-10,
            )
            resp = client.get("/api/mobile/v1/me", headers=_auth(expired))
            assert resp.status_code == 401
            assert resp.json()["error"]["code"] == "token_expired"
            # Refresh se naya pair mil jata hai.
            refreshed = client.post("/api/mobile/v1/auth/refresh", json={
                "refresh_token": data["refresh_token"]})
            assert refreshed.status_code == 200, refreshed.text[:300]
    finally:
        _cleanup(ids)


# Spec test 8, 9: rotation, grace retry, grace ke baad reuse revoke
def test_refresh_rotation_grace_reuse():
    ids = _seed()
    try:
        with _client() as client:
            first = _login(client, ids).json()["data"]
            second = client.post("/api/mobile/v1/auth/refresh", json={
                "refresh_token": first["refresh_token"]}).json()["data"]
            assert second["refresh_token"] != first["refresh_token"]
            # Purana access apni expiry tak chalta hai (spec test 9).
            assert client.get(
                "/api/mobile/v1/me",
                headers=_auth(first["access_token"])).status_code == 200
            # Grace ke andar purana refresh = retry, naya valid pair.
            retry = client.post("/api/mobile/v1/auth/refresh", json={
                "refresh_token": first["refresh_token"]})
            assert retry.status_code == 200, retry.text[:300]

            async def _expire_grace():
                from sqlalchemy import select, update

                engine, AsyncSessionLocal = _db()
                from app.db.models import MobileSession

                async with AsyncSessionLocal() as s:
                    await s.execute(update(MobileSession).where(
                        MobileSession.business_id == ids["biz_a"]
                    ).values(prev_valid_until=datetime.now(timezone.utc)
                             - timedelta(seconds=60)))
                    await s.commit()
                await engine.dispose()

            asyncio.run(_expire_grace())
            # Ab prev token (second wala) grace ke baad = reuse.
            reuse = client.post("/api/mobile/v1/auth/refresh", json={
                "refresh_token": second["refresh_token"]})
            assert reuse.status_code == 401, reuse.text[:300]
            # Session revoke: naya access bhi band.
            assert client.get(
                "/api/mobile/v1/me",
                headers=_auth(retry.json()["data"]["access_token"])
            ).status_code == 401
    finally:
        _cleanup(ids)


# Spec test 10: logout turant, idempotent, website alag
def test_logout_turant_idempotent():
    ids = _seed()
    try:
        with _client() as client:
            data = _login(client, ids).json()["data"]
            out = client.post("/api/mobile/v1/auth/logout",
                              headers=_auth(data["access_token"]), json={})
            assert out.status_code == 200, out.text[:300]
            assert client.get("/api/mobile/v1/me",
                              headers=_auth(data["access_token"])
                              ).status_code == 401
            assert client.post("/api/mobile/v1/auth/refresh", json={
                "refresh_token": data["refresh_token"]}
            ).status_code == 401
            again = client.post("/api/mobile/v1/auth/logout", json={
                "refresh_token": data["refresh_token"]})
            assert again.status_code == 200
            # Website login ab bhi chalta hai.
            web = client.post("/dashboard/login", data={
                "username": f"m7owner{ids['tag']}", "password": PASSWORD,
            }, follow_redirects=False)
            assert web.status_code in (302, 303), web.status_code
    finally:
        _cleanup(ids)


# Spec test 11: 15-din expiry paar = refresh + access 401
def test_session_expiry():
    ids = _seed()
    try:
        with _client() as client:
            data = _login(client, ids).json()["data"]

            async def _expire():
                from sqlalchemy import update

                engine, AsyncSessionLocal = _db()
                from app.db.models import MobileSession

                async with AsyncSessionLocal() as s:
                    await s.execute(update(MobileSession).where(
                        MobileSession.business_id == ids["biz_a"]
                    ).values(expires_at=datetime.now(timezone.utc)
                             - timedelta(days=1)))
                    await s.commit()
                await engine.dispose()

            asyncio.run(_expire())
            assert client.post("/api/mobile/v1/auth/refresh", json={
                "refresh_token": data["refresh_token"]}
            ).status_code == 401
            assert client.get("/api/mobile/v1/me",
                              headers=_auth(data["access_token"])
                              ).status_code == 401
    finally:
        _cleanup(ids)


# Spec test 12 (badla hua faisla): staff login demo me 403
def test_staff_login_demo_me_403():
    ids = _seed()
    try:
        with _client() as client:
            resp = _login(client, ids, username=f"m7staff{ids['tag']}")
            assert resp.status_code == 403, resp.text[:300]
            assert resp.json()["error"]["code"] == "forbidden"
    finally:
        _cleanup(ids)


# Spec test 13, 14, 15, 19: isolation, date, pagination, error shape
def test_bookings_isolation_pagination_error():
    ids = _seed(bookings=3)
    try:
        with _client() as client:
            token = _login(client, ids).json()["data"]["access_token"]
            resp = client.get(
                f"/api/mobile/v1/bookings?date={ids['today']}"
                f"&business_id={ids['biz_b']}&limit=500",
                headers=_auth(token),
            )
            assert resp.status_code == 200, resp.text[:300]
            data = resp.json()["data"]
            assert data["total"] == 3  # client ka business_id ignore
            # Chip count badge: aaj se 7 din, pichhli date nahi,
            # doosre business ki booking count me nahi aati.
            from datetime import date as _date, timedelta as _td
            dc = data["day_counts"]
            assert len(dc) == 7
            assert dc[0] == {"date": ids["today"], "count": 3}
            assert [d["count"] for d in dc[1:]] == [0] * 6
            assert dc[6]["date"] == (
                _date.fromisoformat(ids["today"]) + _td(days=6)
            ).isoformat()
            assert data["limit"] == 100  # 500 maanga, 100 par kata
            assert data["has_more"] is False
            # Faisla (Prakash, 27 Dec 2026): poora number dikhega.
            assert all(i["customer_phone"].startswith("9198")
                       and len(i["customer_phone"]) == 12
                       and "*" not in i["customer_phone"]
                       for i in data["items"])
            assert all("customer_phone_masked" not in i
                       for i in data["items"])
            page = client.get(
                f"/api/mobile/v1/bookings?date={ids['today']}"
                "&limit=2&offset=2", headers=_auth(token)).json()["data"]
            assert len(page["items"]) == 1 and page["has_more"] is False
            # Doosre business ki booking = 404.
            foreign = client.get(f"/api/mobile/v1/bookings/{ids['appt_b']}",
                                 headers=_auth(token))
            assert foreign.status_code == 404
            assert foreign.json()["error"]["code"] == "not_found"
            own = client.get(
                f"/api/mobile/v1/bookings/{ids['appt_ids'][0]}",
                headers=_auth(token))
            assert own.status_code == 200
            assert own.json()["data"]["price_inr"] == 500
            assert own.json()["data"]["customer_phone"].startswith("9198")
            assert len(own.json()["data"]["customer_phone"]) == 12
            for bad_url in ("/api/mobile/v1/bookings?date=27-12-2026",
                            "/api/mobile/v1/bookings?status=anjaan"):
                bad = client.get(bad_url, headers=_auth(token))
                assert bad.status_code == 422, bad.text[:300]
                assert bad.json()["error"]["code"] == "validation_error"
    finally:
        _cleanup(ids)


# Spec test 16, 17: approvals isolation + home counts
def test_approvals_aur_home():
    ids = _seed()
    try:
        with _client() as client:
            token = _login(client, ids).json()["data"]["access_token"]
            approvals = client.get("/api/mobile/v1/approvals",
                                   headers=_auth(token)).json()["data"]
            assert approvals["total"] == 1  # doosre business ka nahi
            item = approvals["items"][0]
            assert item["list_price_inr"] == 2500
            assert item["final_price_inr"] == 2000
            assert item["discount_inr"] == 500
            home = client.get("/api/mobile/v1/home",
                              headers=_auth(token)).json()["data"]
            assert home["today"]["bookings_count"] == 1
            assert home["today"]["pending_approvals"] == 1
            assert home["today"]["collection_inr"] == 500
            # Step 3 web-match: web Home week collection dikhata hai.
            assert home["today"]["week_collection_inr"] == 500
            assert len(home["week_chart"]) == 7
            assert sum(d["amount_inr"] for d in home["week_chart"]) == 500
            assert sum(1 for d in home["week_chart"] if d["is_today"]) == 1
            assert len(home["today_bookings"]) == 1
            assert home["today_bookings"][0]["customer_phone"].startswith("9198")
            assert len(home["today_bookings"][0]["customer_phone"]) == 12
    finally:
        _cleanup(ids)


# Spec test 18: notifications pagination lazmi, badge sach
def test_notifications_pagination_badge():
    ids = _seed(notifications=60)
    try:
        with _client() as client:
            token = _login(client, ids).json()["data"]["access_token"]
            data = client.get("/api/mobile/v1/notifications",
                              headers=_auth(token)).json()["data"]
            assert len(data["items"]) == 30  # bina limit sirf 30
            assert data["total"] == 60 and data["has_more"] is True
            assert data["unread_count"] == 5
            capped = client.get("/api/mobile/v1/notifications?limit=500",
                                headers=_auth(token)).json()["data"]
            assert capped["limit"] == 50 and len(capped["items"]) == 50
            badge = client.get("/api/mobile/v1/notifications/badge",
                               headers=_auth(token)).json()["data"]
            assert badge["unread_count"] == 5
            # List khulne se badge nahi ghatta (Q65).
            badge2 = client.get("/api/mobile/v1/notifications/badge",
                                headers=_auth(token)).json()["data"]
            assert badge2["unread_count"] == 5
    finally:
        _cleanup(ids)


# Spec test 20: read rate limit 120/minute paar = 429
def test_read_rate_limit():
    ids = _seed()
    try:
        with _client() as client:
            token = _login(client, ids).json()["data"]["access_token"]
            last = None
            for _ in range(125):
                last = client.get("/api/mobile/v1/notifications/badge",
                                  headers=_auth(token))
                if last.status_code == 429:
                    break
            assert last is not None and last.status_code == 429
            assert last.json()["error"]["code"] == "rate_limited"
    finally:
        _cleanup(ids)


# Spec test 21: website regression — login/home/logout zinda
def test_website_login_regression():
    ids = _seed()
    try:
        with _client() as client:
            bad = client.post("/dashboard/login", data={
                "username": f"m7owner{ids['tag']}",
                "password": "galat-password",
            })
            assert bad.status_code == 401, bad.status_code
            ok = client.post("/dashboard/login", data={
                "username": f"m7owner{ids['tag']}", "password": PASSWORD,
            }, follow_redirects=False)
            assert ok.status_code in (302, 303), ok.status_code
            home = client.get("/dashboard")
            assert home.status_code == 200, home.status_code
            out = client.post("/dashboard/logout", follow_redirects=False)
            assert out.status_code in (302, 303), out.status_code
    finally:
        _cleanup(ids)


# Step 3: leads endpoint — isolation, hot pehle, poora number, orders
def test_leads_isolation_hot_first_orders():
    ids = _seed()
    try:
        with _client() as client:
            token = _login(client, ids).json()["data"]["access_token"]
            res = client.get("/api/mobile/v1/leads", headers=_auth(token))
            assert res.status_code == 200, res.text
            data = res.json()["data"]
            assert data["total"] == 1
            assert data["hot_count"] == 1
            assert len(data["items"]) == 1
            lead = data["items"][0]
            assert lead["customer_name"] == "Rahul"
            assert lead["interest"] == "Keratin"
            assert lead["score"] == "hot"
            assert lead["stage"] == "new"
            assert lead["customer_phone"].startswith("9198")
            assert len(lead["customer_phone"]) == 12
            # Doosre business ki lead kabhi nahi aayegi.
            assert all(x["customer_name"] != "Doosra"
                       for x in data["items"])
            assert len(data["orders"]) == 1
            assert data["orders"][0]["total_inr"] == 500
            assert "Haircut" in data["orders"][0]["items_text"]
            # Bina login leads nahi milega.
            res2 = client.get("/api/mobile/v1/leads")
            assert res2.status_code == 401, res2.text
    finally:
        _cleanup(ids)


# ---------------------------------------------------------- Step 4 write
# Har action: safalta, doosre business ki isolation (404),
# galat haalat (409/422), bina login 401.

def _token(client, ids):
    resp = _login(client, ids)
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]["access_token"]


def test_step4_booking_status_complete_undo_idempotent():
    ids = _seed(bookings=2)
    try:
        with _client() as client:
            appt_id, appt2 = ids["appt_ids"]
            # Bina login 401
            r = client.post(f"/api/mobile/v1/bookings/{appt_id}/status",
                            json={"status": "completed"})
            assert r.status_code == 401
            token = _token(client, ids)
            # Doosre business ki booking 404, status nahi badla
            r = client.post(
                f"/api/mobile/v1/bookings/{ids['appt_b']}/status",
                json={"status": "completed"}, headers=_auth(token))
            assert r.status_code == 404
            assert r.json()["error"]["code"] == "not_found"
            # Galat status value 422
            r = client.post(f"/api/mobile/v1/bookings/{appt_id}/status",
                            json={"status": "confirmed"},
                            headers=_auth(token))
            assert r.status_code == 422
            # Complete safal
            r = client.post(f"/api/mobile/v1/bookings/{appt_id}/status",
                            json={"status": "completed"},
                            headers=_auth(token))
            assert r.status_code == 200, r.text
            assert r.json()["data"]["booking"]["status"] == "completed"
            assert r.json()["data"]["already"] is False
            # Double-tap: wahi status dobara idempotent safalta
            r = client.post(f"/api/mobile/v1/bookings/{appt_id}/status",
                            json={"status": "completed"},
                            headers=_auth(token))
            assert r.status_code == 200
            assert r.json()["data"]["already"] is True
            # Band booking par doosra action 409
            r = client.post(f"/api/mobile/v1/bookings/{appt_id}/status",
                            json={"status": "cancelled"},
                            headers=_auth(token))
            assert r.status_code == 409
            assert r.json()["error"]["code"] == "conflict"
            # Undo (15 minute ke andar) wapas confirmed
            r = client.post(
                f"/api/mobile/v1/bookings/{appt_id}/undo-complete",
                json={}, headers=_auth(token))
            assert r.status_code == 200, r.text
            assert r.json()["data"]["booking"]["status"] == "confirmed"
            # Confirmed par undo galat haalat 409
            r = client.post(
                f"/api/mobile/v1/bookings/{appt_id}/undo-complete",
                json={}, headers=_auth(token))
            assert r.status_code == 409
            # Cancel + no-show safal
            r = client.post(f"/api/mobile/v1/bookings/{appt_id}/status",
                            json={"status": "cancelled"},
                            headers=_auth(token))
            assert r.status_code == 200
            assert r.json()["data"]["booking"]["status"] == "cancelled"
            r = client.post(f"/api/mobile/v1/bookings/{appt2}/status",
                            json={"status": "no_show"},
                            headers=_auth(token))
            assert r.status_code == 200
            assert r.json()["data"]["booking"]["status"] == "no_show"
    finally:
        _cleanup(ids)


def test_step4_booking_reschedule():
    ids = _seed()
    try:
        with _client() as client:
            appt_id = ids["appt_ids"][0]
            r = client.post(
                f"/api/mobile/v1/bookings/{appt_id}/reschedule",
                json={"new_date": ids["today"], "new_time": "17:00"})
            assert r.status_code == 401
            token = _token(client, ids)
            # Doosre business ki booking 404
            r = client.post(
                f"/api/mobile/v1/bookings/{ids['appt_b']}/reschedule",
                json={"new_date": ids["today"], "new_time": "17:00"},
                headers=_auth(token))
            assert r.status_code == 404
            # Wahi slot dobara: asal engine ka noop safalta
            r = client.post(
                f"/api/mobile/v1/bookings/{appt_id}/reschedule",
                json={"new_date": ids["today"], "new_time": "17:00"},
                headers=_auth(token))
            assert r.status_code == 200, r.text
            assert r.json()["data"]["noop"] is True
            # Beet gaya samay saaf error, booking wahi rahi
            r = client.post(
                f"/api/mobile/v1/bookings/{appt_id}/reschedule",
                json={"new_date": "2020-01-01", "new_time": "10:00"},
                headers=_auth(token))
            assert r.status_code == 422
            assert r.json()["error"]["code"] == "past_date"
            # Galat date format 422
            r = client.post(
                f"/api/mobile/v1/bookings/{appt_id}/reschedule",
                json={"new_date": "kal", "new_time": "10:00"},
                headers=_auth(token))
            assert r.status_code == 422
            # Cancel ke baad reschedule galat haalat 409
            client.post(f"/api/mobile/v1/bookings/{appt_id}/status",
                        json={"status": "cancelled"},
                        headers=_auth(token))
            r = client.post(
                f"/api/mobile/v1/bookings/{appt_id}/reschedule",
                json={"new_date": ids["today"], "new_time": "18:00"},
                headers=_auth(token))
            assert r.status_code == 409
    finally:
        _cleanup(ids)


def test_step4_approval_decide():
    ids = _seed()
    try:
        with _client() as client:
            from app.api.admin import get_admin_wa_sender
            from app.main import app

            # Asal Meta kabhi nahi chhuega — sender band rakho.
            app.dependency_overrides[get_admin_wa_sender] = lambda: None
            try:
                appr_id = ids["approval_a"]
                r = client.post(
                    f"/api/mobile/v1/approvals/{appr_id}/decide",
                    json={"decision": "approved"})
                assert r.status_code == 401
                token = _token(client, ids)
                # Doosre business ki approval 404
                r = client.post(
                    f"/api/mobile/v1/approvals/{ids['approval_b']}/decide",
                    json={"decision": "approved"},
                    headers=_auth(token))
                assert r.status_code == 404
                # Galat faisla 422
                r = client.post(
                    f"/api/mobile/v1/approvals/{appr_id}/decide",
                    json={"decision": "maybe"}, headers=_auth(token))
                assert r.status_code == 422
                # Approve safal, pending count ghata
                r = client.post(
                    f"/api/mobile/v1/approvals/{appr_id}/decide",
                    json={"decision": "approved"},
                    headers=_auth(token))
                assert r.status_code == 200, r.text
                assert r.json()["data"]["decision"] == "approved"
                assert r.json()["data"]["pending_count"] == 0
                # Decided section ka asal data: faisla list me aaya,
                # doosre business ka faisla kabhi nahi.
                r = client.get("/api/mobile/v1/approvals",
                               headers=_auth(token))
                assert r.status_code == 200
                decided = r.json()["data"]["decided"]
                assert any(
                    d["id"] == appr_id and d["status"] == "approved"
                    for d in decided
                )
                assert all(
                    d["id"] != ids["approval_b"] for d in decided
                )
                # Dobara decide galat haalat 409
                r = client.post(
                    f"/api/mobile/v1/approvals/{appr_id}/decide",
                    json={"decision": "rejected"},
                    headers=_auth(token))
                assert r.status_code == 409
            finally:
                app.dependency_overrides.pop(get_admin_wa_sender, None)
    finally:
        _cleanup(ids)


def test_step4_notifications_read_clear():
    ids = _seed(notifications=3)
    try:
        with _client() as client:
            r = client.post("/api/mobile/v1/notifications/clear-all",
                            json={})
            assert r.status_code == 401
            token = _token(client, ids)
            r = client.get("/api/mobile/v1/notifications",
                           headers=_auth(token))
            assert r.status_code == 200
            items = r.json()["data"]["items"]
            assert len(items) == 3
            first_id = items[0]["id"]
            # Read safal + idempotent dobara
            r = client.post(
                f"/api/mobile/v1/notifications/{first_id}/read",
                json={}, headers=_auth(token))
            assert r.status_code == 200, r.text
            r = client.post(
                f"/api/mobile/v1/notifications/{first_id}/read",
                json={}, headers=_auth(token))
            assert r.status_code == 200
            # Na-mili id 404
            r = client.post(
                "/api/mobile/v1/notifications/999999999/read",
                json={}, headers=_auth(token))
            assert r.status_code == 404
            # Clear all: sirf apni rows, count saaf
            r = client.post("/api/mobile/v1/notifications/clear-all",
                            json={}, headers=_auth(token))
            assert r.status_code == 200, r.text
            assert r.json()["data"]["cleared"] >= 3
            assert r.json()["data"]["unread_count"] == 0
            r = client.get("/api/mobile/v1/notifications",
                           headers=_auth(token))
            assert r.json()["data"]["total"] == 0
    finally:
        _cleanup(ids)


# ---------------------------------------------------------- Step 5 push
# Tests kabhi asal Expo ko nahi chhuenge.
os.environ["EXPO_PUSH_ENABLED"] = "0"

PUSH_TOKEN_A = "ExponentPushToken[test-device-a-123456]"
PUSH_TOKEN_B = "ExponentPushToken[test-device-b-123456]"


def test_step5_push_token_register_isolation_unregister():
    ids = _seed()
    try:
        with _client() as client:
            # Bina login 401
            r = client.post("/api/mobile/v1/push-token", json={
                "expo_push_token": PUSH_TOKEN_A, "platform": "android"})
            assert r.status_code == 401
            r = client.delete("/api/mobile/v1/push-token")
            assert r.status_code == 401

            token_a = _login(client, ids).json()["data"]["access_token"]
            # Galat format 422
            r = client.post("/api/mobile/v1/push-token", json={
                "expo_push_token": "ye-token-nahi-hai-123456"},
                headers=_auth(token_a))
            assert r.status_code == 422, r.text
            # Register safal; client business_id bheje to ignore
            r = client.post("/api/mobile/v1/push-token", json={
                "expo_push_token": PUSH_TOKEN_A, "platform": "android",
                "business_id": ids["biz_b"]},
                headers=_auth(token_a))
            assert r.status_code == 200, r.text
            assert r.json()["data"]["push_registered"] is True

            # Doosra business wahi token register kare to pehle
            # session se token saaf — ek device, ek account.
            token_b = _login(
                client, ids, username=f"m7ownerb{ids['tag']}"
            ).json()["data"]["access_token"]
            r = client.post("/api/mobile/v1/push-token", json={
                "expo_push_token": PUSH_TOKEN_A, "platform": "android"},
                headers=_auth(token_b))
            assert r.status_code == 200, r.text

            async def _check():
                from sqlalchemy import select

                engine, AsyncSessionLocal = _db()
                from app.db.models import MobileSession

                async with AsyncSessionLocal() as s:
                    rows = (await s.execute(select(MobileSession).where(
                        MobileSession.expo_push_token == PUSH_TOKEN_A
                    ))).scalars().all()
                    assert len(rows) == 1
                    assert rows[0].business_id == ids["biz_b"]
                    assert rows[0].push_platform == "android"
                await engine.dispose()

            asyncio.run(_check())

            # Unregister sirf apna token saaf karta hai
            r = client.delete("/api/mobile/v1/push-token",
                              headers=_auth(token_b))
            assert r.status_code == 200, r.text
            assert r.json()["data"]["push_registered"] is False

            async def _check_gone():
                from sqlalchemy import select

                engine, AsyncSessionLocal = _db()
                from app.db.models import MobileSession

                async with AsyncSessionLocal() as s:
                    rows = (await s.execute(select(MobileSession).where(
                        MobileSession.expo_push_token == PUSH_TOKEN_A
                    ))).scalars().all()
                    assert rows == []
                await engine.dispose()

            asyncio.run(_check_gone())
    finally:
        _cleanup(ids)


def test_step5_notification_commit_par_push_queue(monkeypatch):
    """Notification bane + commit ho to push dispatch bulaaya jaye.

    Asal Expo call mock hai — _dispatch_push_async pakda gaya hai.
    Rollback par push nahi jana chahiye.
    """
    import app.db.models as models

    captured = []
    monkeypatch.setattr(
        models, "_dispatch_push_async",
        lambda engine, pending: captured.extend(pending),
    )
    ids = _seed()
    try:
        captured.clear()  # seed ke producers ka push ginna nahi hai

        async def _notify(commit=True):
            engine, AsyncSessionLocal = _db()
            async with AsyncSessionLocal() as s:
                await models.notify_owners(
                    s, business_id=ids["biz_a"], type="booking",
                    title="Nayi booking aayi hai", body="Test",
                )
                if commit:
                    await s.commit()
                else:
                    await s.rollback()
            await engine.dispose()

        asyncio.run(_notify(commit=False))
        assert captured == []
        asyncio.run(_notify(commit=True))
        assert len(captured) == 1
        assert captured[0]["business_id"] == ids["biz_a"]
        assert captured[0]["type"] == "booking"
        assert captured[0]["link"] == "/dashboard/bookings"
    finally:
        _cleanup(ids)


def test_step5_expo_send_invalid_token_safai():
    """DeviceNotRegistered ticket par token invalid list me aaye."""
    from app.services.push_notifications import build_messages, send_expo_push

    class _Resp:
        status_code = 200

        def json(self):
            return {"data": [
                {"status": "ok", "id": "ticket-1"},
                {"status": "error",
                 "details": {"error": "DeviceNotRegistered"}},
            ]}

    class _Client:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, json=None, headers=None):
            assert url.endswith("/push/send")
            assert len(json) == 2
            assert json[0]["channelId"] == "default"
            return _Resp()

    messages = build_messages(
        [PUSH_TOKEN_A, PUSH_TOKEN_B], title="T", body="B",
        data={"type": "booking"},
    )
    invalid = send_expo_push(messages, client_factory=lambda: _Client())
    assert invalid == [PUSH_TOKEN_B]


def test_decided_order_naya_faisla_sabse_upar():
    """Decided list: sabse naya faisla sabse upar (27 Dec bug).

    Expire/withdrawn row ka decided_at khaali rehta hai; purana
    order_by(decided_at.desc()) Postgres me khaali value ko sabse
    upar le aata tha, isliye 22 ghante purani Withdrawn row
    "just now" Reject ke upar dikhi. Sort ab
    coalesce(decided_at, created_at) desc hai.
    """
    ids = _seed()
    try:
        now = datetime.now(timezone.utc)

        async def _add_rows():
            from app.db.models import Approval

            engine, AsyncSessionLocal = _db()
            async with AsyncSessionLocal() as s:
                base = await s.get(Approval, ids["approval_a"])
                conv_id = base.conversation_id
                purani_withdrawn = Approval(
                    conversation_id=conv_id,
                    action={"type": "injection", "withdrawn": True},
                    status="expired",
                    expires_at=now - timedelta(hours=16),
                    decided_at=None,
                    created_at=now - timedelta(hours=22),
                )
                approve_16min = Approval(
                    conversation_id=conv_id,
                    action={"type": "discount", "discount_inr": 800,
                            "service_name": "Keratin"},
                    status="approved",
                    expires_at=now + timedelta(hours=6),
                    decided_at=now - timedelta(minutes=16),
                    created_at=now - timedelta(minutes=20),
                )
                reject_just_now = Approval(
                    conversation_id=conv_id,
                    action={"type": "discount", "discount_inr": 800,
                            "service_name": "Keratin"},
                    status="rejected",
                    expires_at=now + timedelta(hours=6),
                    decided_at=now,
                    created_at=now - timedelta(minutes=2),
                )
                s.add_all([purani_withdrawn, approve_16min,
                           reject_just_now])
                await s.commit()
                row_ids = [reject_just_now.id, approve_16min.id,
                           purani_withdrawn.id]
            await engine.dispose()
            return row_ids

        expected_order = asyncio.run(_add_rows())
        with _client() as client:
            token = _login(client, ids).json()["data"]["access_token"]
            r = client.get("/api/mobile/v1/approvals",
                           headers=_auth(token))
            assert r.status_code == 200, r.text[:300]
            decided = r.json()["data"]["decided"]
            got = [d["id"] for d in decided
                   if d["id"] in expected_order]
            assert got == expected_order, decided
            assert decided[0]["id"] == expected_order[0]
            withdrawn = [d for d in decided
                         if d["id"] == expected_order[2]][0]
            assert withdrawn["status"] == "withdrawn"
            assert withdrawn["decided_at"] is None
    finally:
        _cleanup(ids)
