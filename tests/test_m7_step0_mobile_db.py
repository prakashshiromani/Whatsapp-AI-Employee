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


# Spec test 12 (2027-01-02 faisla): team (staff) login app me chalta hai
def test_staff_login_app_me_chalta_hai():
    ids = _seed()
    try:
        with _client() as client:
            resp = _login(client, ids, username=f"m7staff{ids['tag']}")
            assert resp.status_code == 200, resp.text[:300]
            data = resp.json()["data"]
            assert data["role"] == "staff"
            me = client.get("/api/mobile/v1/me",
                            headers=_auth(data["access_token"]))
            assert me.status_code == 200, me.text[:300]
            assert me.json()["data"]["role"] == "staff"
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
            # Collection sirf beeti booking ka hai (audit3-C):
            # seed booking aaj 17:00 IST hai, isliye raat/subah
            # ke run me wo future hoti thi aur collection 0
            # aata tha — test ghadi par nirbhar tha (2 Jan
            # 00:04 run). Samay khud pakka karo: booking ko
            # aaj ke din ki shuruaat par rakho, jo hamesha beet
            # chuki hoti hai, taaki collection ki jaanch har
            # ghadi par wahi rahe.
            async def _past_today():
                from sqlalchemy import update

                from app.db.models import Appointment

                engine, Session = _db()
                day_start = datetime.combine(
                    datetime.now(IST).date(),
                    datetime.min.time(), tzinfo=IST)
                async with Session() as s:
                    await s.execute(
                        update(Appointment)
                        .where(Appointment.id == ids["appt_ids"][0])
                        .values(
                            starts_at=day_start,
                            ends_at=day_start + timedelta(minutes=30),
                        ))
                    await s.commit()
                await engine.dispose()

            asyncio.run(_past_today())
            home = client.get("/api/mobile/v1/home",
                              headers=_auth(token)).json()["data"]
            assert home["today"]["bookings_count"] == 1
            assert home["today"]["pending_approvals"] == 1
            assert home["today"]["collection_inr"] == 500
            assert home["today"]["expected_today_inr"] == 0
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
            # Audit-2 future-Done guard (30 Dec): seed booking
            # aaj 17:00 IST hai, isliye subah ke run me complete
            # sahi 409 future_booking deta tha aur test ghadi par
            # nirbhar tha. Samay khud pakka karo: pehle future
            # rakhkar guard sabit karo, phir beet gaya samay
            # rakhkar asal complete/undo/cancel/no-show chalao.
            def _shift(appt, hours):
                async def _main():
                    from sqlalchemy import update

                    from app.db.models import Appointment

                    engine, Session = _db()
                    now_utc = datetime.now(timezone.utc)
                    async with Session() as s:
                        await s.execute(
                            update(Appointment)
                            .where(Appointment.id == appt)
                            .values(
                                starts_at=now_utc
                                + timedelta(hours=hours),
                                ends_at=now_utc
                                + timedelta(hours=hours, minutes=30),
                            ))
                        await s.commit()
                    await engine.dispose()

                asyncio.run(_main())

            _shift(appt_id, 2)
            r = client.post(f"/api/mobile/v1/bookings/{appt_id}/status",
                            json={"status": "completed"},
                            headers=_auth(token))
            assert r.status_code == 409, r.text
            assert r.json()["error"]["code"] == "future_booking"
            _shift(appt_id, -2)
            _shift(appt2, -1)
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


# ---------------------------------------------------------- More screens pack
# Handoffs/Services/Documents+draft/Report/Evals/Security/
# Test Chat/Settings/Setup-review. Har test: bina login 401,
# doosre business ki row 404, asal DB write. WhatsApp bhejne
# wale raaste par sender hamesha mock override — asal Meta
# test me kabhi nahi chhuega.


class _FakeWaSender:
    """Handoff reply / failed resend ka mock sender."""

    def __init__(self):
        self.sent = []

    async def send_text(self, to, body):
        self.sent.append((to, body))
        return {"messages": [{"id": f"wamid.test{len(self.sent)}"}]}


def _more_seed(ids):
    """Handoff, failed message, price draft, security, usage seed."""
    out = {}

    async def _main():
        from sqlalchemy import select

        engine, AsyncSessionLocal = _db()
        from app.db.models import (
            Conversation, Customer, Document, Handoff, Message,
            SecurityEvent, Service, UsageLog,
        )

        now = datetime.now(timezone.utc)
        async with AsyncSessionLocal() as s:
            cust_a = (await s.execute(select(Customer).where(
                Customer.business_id == ids["biz_a"]))).scalars().first()
            cust_b = (await s.execute(select(Customer).where(
                Customer.business_id == ids["biz_b"]))).scalars().first()
            # Audit-2 (30 Dec) uq_conversations_open_customer:
            # ek customer ki ek hi khuli asal conversation.
            # _seed pehle hi bot conversation bana chuka hai,
            # isliye nayi human row nahi — wahi khuli row human
            # karo (migration ke keeper/merge wala hi sach).
            # Har business ka customer alag hai, isolation wahi.
            async def _open_conv(cust):
                conv = (await s.execute(select(Conversation).where(
                    Conversation.customer_id == cust.id,
                    Conversation.is_test.is_not(True),
                    Conversation.status != "closed",
                ).order_by(Conversation.id.desc()))).scalars().first()
                if conv is None:
                    conv = Conversation(customer_id=cust.id,
                                        status="human",
                                        last_inbound_at=now)
                    s.add(conv)
                else:
                    conv.status = "human"
                    conv.last_inbound_at = now
                return conv

            conv_a = await _open_conv(cust_a)
            conv_b = await _open_conv(cust_b)
            await s.flush()
            hand_a = Handoff(conversation_id=conv_a.id,
                             reason="unknown_price",
                             summary="Customer ko khaas price chahiye",
                             status="open")
            hand_b = Handoff(conversation_id=conv_b.id,
                             reason="unclear", status="open")
            s.add_all([hand_a, hand_b])
            s.add_all([
                Message(conversation_id=conv_a.id, direction="in",
                        type="text", body="Haircut ka price?",
                        status="delivered"),
                Message(conversation_id=conv_a.id, direction="out",
                        type="text", body="Purana fail jawab",
                        status="failed"),
                Message(conversation_id=conv_b.id, direction="out",
                        type="text", body="Doosre ka fail",
                        status="failed"),
            ])
            doc_a = Document(
                business_id=ids["biz_a"], filename="price-list.pdf",
                kind="price_list", content="Haircut 600",
                sha256=f"m7more-a-{ids['tag']}", size_bytes=100,
                chunk_count=0, status="pending_index",
                embedding_model="test-embed")
            doc_b = Document(
                business_id=ids["biz_b"], filename="price-b.pdf",
                kind="price_list", content="Haircut B 700",
                sha256=f"m7more-b-{ids['tag']}", size_bytes=100,
                chunk_count=0, status="pending_index",
                embedding_model="test-embed")
            s.add_all([doc_a, doc_b])
            await s.flush()
            draft_row = Service(
                business_id=ids["biz_a"], name="Haircut",
                price_inr=Decimal("600"), duration_min=30,
                status="draft", source_document_id=doc_a.id,
                active=True)
            draft_row2 = Service(
                business_id=ids["biz_a"], name="Beard Trim",
                price_inr=Decimal("300"), duration_min=15,
                status="draft", source_document_id=doc_a.id,
                active=True)
            s.add_all([draft_row, draft_row2])
            s.add_all([
                SecurityEvent(
                    business_id=ids["biz_a"], customer_id=cust_a.id,
                    event_type="injection_attempt", severity="high",
                    details={"endpoint": "/webhook",
                             "username_hash": "kabhi-nahi-dikhna"}),
                SecurityEvent(
                    business_id=ids["biz_b"],
                    event_type="auth_failure", severity="low",
                    details={}),
                UsageLog(
                    business_id=ids["biz_a"], provider="test",
                    operation="llm", model="test",
                    est_cost_inr=Decimal("2.50"), latency_ms=1200),
            ])
            await s.flush()
            failed_a = (await s.execute(select(Message).where(
                Message.conversation_id == conv_a.id,
                Message.status == "failed"))).scalars().first()
            failed_b = (await s.execute(select(Message).where(
                Message.conversation_id == conv_b.id,
                Message.status == "failed"))).scalars().first()
            await s.commit()
            out.update({
                "handoff_a": hand_a.id, "handoff_b": hand_b.id,
                "failed_a": failed_a.id, "failed_b": failed_b.id,
                "doc_a": doc_a.id, "doc_b": doc_b.id,
                "draft_row": draft_row.id, "draft_row2": draft_row2.id,
            })
        await engine.dispose()

    asyncio.run(_main())
    return out


def test_more_handoffs_reply_resolve_isolation():
    ids = _seed()
    try:
        more = _more_seed(ids)
        with _client() as client:
            from app.api.admin import get_admin_wa_sender
            from app.main import app

            fake = _FakeWaSender()
            app.dependency_overrides[get_admin_wa_sender] = lambda: fake
            try:
                r = client.get("/api/mobile/v1/handoffs")
                assert r.status_code == 401
                token = _token(client, ids)
                r = client.get("/api/mobile/v1/handoffs",
                               headers=_auth(token))
                assert r.status_code == 200, r.text
                items = r.json()["data"]["items"]
                assert [i["id"] for i in items] == [more["handoff_a"]]
                assert items[0]["customer_name"] == "Rahul"
                assert items[0]["messages"]
                # Detail + isolation
                r = client.get(
                    f"/api/mobile/v1/handoffs/{more['handoff_a']}",
                    headers=_auth(token))
                assert r.status_code == 200, r.text
                assert r.json()["data"]["handoff"]["summary"]
                r = client.get(
                    f"/api/mobile/v1/handoffs/{more['handoff_b']}",
                    headers=_auth(token))
                assert r.status_code == 404
                # Reply asal me mock sender se gaya, DB me row bani
                r = client.post(
                    f"/api/mobile/v1/handoffs/{more['handoff_b']}/reply",
                    json={"message": "chori"}, headers=_auth(token))
                assert r.status_code == 404
                assert fake.sent == []
                r = client.post(
                    f"/api/mobile/v1/handoffs/{more['handoff_a']}/reply",
                    json={"message": "Sir, 600 me ho jayega"},
                    headers=_auth(token))
                assert r.status_code == 200, r.text
                assert len(fake.sent) == 1
                assert fake.sent[0][1] == "Sir, 600 me ho jayega"
                # Resolve: open list khaali
                r = client.post(
                    f"/api/mobile/v1/handoffs/{more['handoff_a']}/resolve",
                    json={}, headers=_auth(token))
                assert r.status_code == 200, r.text
                assert r.json()["data"]["status"] == "resolved"
                assert r.json()["data"]["open_count"] == 0
            finally:
                app.dependency_overrides.pop(get_admin_wa_sender, None)
    finally:
        _cleanup(ids)


def test_more_services_create_update_toggle_isolation():
    ids = _seed()
    try:
        with _client() as client:
            r = client.get("/api/mobile/v1/services")
            assert r.status_code == 401
            token = _token(client, ids)
            r = client.get("/api/mobile/v1/services",
                           headers=_auth(token))
            assert r.status_code == 200, r.text
            items = r.json()["data"]["items"]
            assert [i["name"] for i in items] == ["Haircut"]
            svc_id = items[0]["id"]
            # Nayi service asal DB write
            r = client.post("/api/mobile/v1/services", json={
                "name": "Facial", "price_inr": 999, "duration_min": 45},
                headers=_auth(token))
            assert r.status_code == 200, r.text
            assert r.json()["data"]["service"]["name"] == "Facial"
            assert r.json()["data"]["total"] == 2
            # Update price/naam/duration
            r = client.post(
                f"/api/mobile/v1/services/{svc_id}/update", json={
                    "name": "Haircut Deluxe", "price_inr": 650,
                    "duration_min": 40},
                headers=_auth(token))
            assert r.status_code == 200, r.text
            svc = r.json()["data"]["service"]
            assert svc["name"] == "Haircut Deluxe"
            assert svc["price_inr"] == "650.00"
            assert svc["duration_min"] == 40
            # Galat duration 422
            r = client.post(
                f"/api/mobile/v1/services/{svc_id}/update",
                json={"duration_min": 2}, headers=_auth(token))
            assert r.status_code == 422
            # Toggle: audit-fix ke baad active explicit lazmi —
            # khaali body 422, haalat nahi badalti (retry par
            # ulta flip wala khatra band).
            r = client.post(f"/api/mobile/v1/services/{svc_id}/toggle",
                            json={}, headers=_auth(token))
            assert r.status_code == 422, r.text
            r = client.post(f"/api/mobile/v1/services/{svc_id}/toggle",
                            json={"active": False}, headers=_auth(token))
            assert r.status_code == 200, r.text
            assert r.json()["data"]["service"]["active"] is False
            # Wahi desired state dobara: wahi result (idempotent)
            r = client.post(f"/api/mobile/v1/services/{svc_id}/toggle",
                            json={"active": False}, headers=_auth(token))
            assert r.json()["data"]["service"]["active"] is False
            r = client.post(f"/api/mobile/v1/services/{svc_id}/toggle",
                            json={"active": True}, headers=_auth(token))
            assert r.json()["data"]["service"]["active"] is True
            # Doosre business ki service 404 (id andaza: svc_b alag hai)
            r = client.post("/api/mobile/v1/services/999999999/update",
                            json={"price_inr": 1}, headers=_auth(token))
            assert r.status_code == 404
            # Web me delete nahi hai — mobile me bhi nahi
            r = client.post(f"/api/mobile/v1/services/{svc_id}/delete",
                            json={}, headers=_auth(token))
            assert r.status_code == 404
    finally:
        _cleanup(ids)


def test_more_documents_draft_flow_isolation():
    ids = _seed()
    try:
        more = _more_seed(ids)
        with _client() as client:
            r = client.get("/api/mobile/v1/documents")
            assert r.status_code == 401
            token = _token(client, ids)
            r = client.get("/api/mobile/v1/documents",
                           headers=_auth(token))
            assert r.status_code == 200, r.text
            items = r.json()["data"]["items"]
            assert [i["id"] for i in items] == [more["doc_a"]]
            assert items[0]["draft"]["rows"]
            # Draft GET (latest) + isolation
            r = client.get("/api/mobile/v1/documents/draft",
                           headers=_auth(token))
            assert r.status_code == 200, r.text
            assert r.json()["data"]["doc_id"] == more["doc_a"]
            r = client.get(
                f"/api/mobile/v1/documents/draft?doc_id={more['doc_b']}",
                headers=_auth(token))
            assert r.status_code == 404
            # Row edit asal write, live price abhi purana
            r = client.post(
                f"/api/mobile/v1/documents/{more['doc_a']}"
                f"/draft/row/{more['draft_row']}/edit",
                json={"name": "Haircut", "price_inr": 620,
                      "duration_min": 30},
                headers=_auth(token))
            assert r.status_code == 200, r.text
            r = client.get("/api/mobile/v1/services",
                           headers=_auth(token))
            live = {i["name"]: i for i in r.json()["data"]["items"]}
            assert live["Haircut"]["price_inr"] == "500.00"
            # Row delete
            r = client.post(
                f"/api/mobile/v1/documents/{more['doc_a']}"
                f"/draft/row/{more['draft_row2']}/delete",
                json={}, headers=_auth(token))
            assert r.status_code == 200, r.text
            # Confirm: price live ho gaya
            r = client.post(
                f"/api/mobile/v1/documents/{more['doc_a']}/draft/confirm",
                json={}, headers=_auth(token))
            assert r.status_code == 200, r.text
            r = client.get("/api/mobile/v1/services",
                           headers=_auth(token))
            live = {i["name"]: i for i in r.json()["data"]["items"]}
            assert live["Haircut"]["price_inr"] == "620.00"
            # Rollback: purana price wapas
            r = client.post(
                f"/api/mobile/v1/documents/{more['doc_a']}/draft/rollback",
                json={}, headers=_auth(token))
            assert r.status_code == 200, r.text
            r = client.get("/api/mobile/v1/services",
                           headers=_auth(token))
            live = {i["name"]: i for i in r.json()["data"]["items"]}
            assert live["Haircut"]["price_inr"] == "500.00"
            # Doosre business ka doc delete/confirm 404
            r = client.post(
                f"/api/mobile/v1/documents/{more['doc_b']}/delete",
                json={}, headers=_auth(token))
            assert r.status_code == 404
            r = client.post(
                f"/api/mobile/v1/documents/{more['doc_b']}/draft/confirm",
                json={}, headers=_auth(token))
            assert r.status_code == 404
            # Apna doc delete asal write
            r = client.post(
                f"/api/mobile/v1/documents/{more['doc_a']}/delete",
                json={}, headers=_auth(token))
            assert r.status_code == 200, r.text
            assert r.json()["data"]["deleted"] is True
            r = client.get("/api/mobile/v1/documents",
                           headers=_auth(token))
            assert r.json()["data"]["total"] == 0
    finally:
        _cleanup(ids)


def test_more_document_upload_price_list_draft():
    ids = _seed()
    try:
        with _client() as client:
            from types import SimpleNamespace

            from app.api.admin import get_doc_embedder, get_doc_qdrant
            from app.main import app

            app.dependency_overrides[get_doc_qdrant] = lambda: object()
            app.dependency_overrides[get_doc_embedder] = lambda: (
                SimpleNamespace(model_name="test-embed"))
            try:
                r = client.post("/api/mobile/v1/documents/upload",
                                files={"file": ("price-list.txt",
                                                b"Haircut 600\n",
                                                "text/plain")},
                                data={"kind": "price_list"})
                assert r.status_code == 401
                token = _token(client, ids)
                r = client.post(
                    "/api/mobile/v1/documents/upload",
                    files={"file": ("price-list.txt",
                                    b"Haircut 600\nBeard 300\n",
                                    "text/plain")},
                    data={"kind": "price_list"},
                    headers=_auth(token))
                assert r.status_code == 200, r.text
                doc = r.json()["data"]["document"]
                assert doc["kind"] == "price_list"
                assert doc["status"] == "pending_index"
                # Draft panel saath aaya, price abhi live nahi badla
                r = client.get("/api/mobile/v1/documents",
                               headers=_auth(token))
                assert r.json()["data"]["total"] == 1
            finally:
                app.dependency_overrides.pop(get_doc_qdrant, None)
                app.dependency_overrides.pop(get_doc_embedder, None)
    finally:
        _cleanup(ids)


def test_more_report_evals_security_read():
    ids = _seed()
    try:
        _more_seed(ids)
        with _client() as client:
            for path in ("/api/mobile/v1/report",
                         "/api/mobile/v1/evals",
                         "/api/mobile/v1/security"):
                assert client.get(path).status_code == 401
            token = _token(client, ids)
            r = client.get("/api/mobile/v1/report?period=week",
                           headers=_auth(token))
            assert r.status_code == 200, r.text
            data = r.json()["data"]
            assert data["period"] == "week"
            assert data["stats"]["total"] >= 1
            assert len(data["week_chart"]) == 7
            assert len(data["cost_chart"]) == 7
            assert data["ai_cost_inr"] == 2.5
            r = client.get(
                "/api/mobile/v1/report?period=today",
                headers=_auth(token))
            assert r.json()["data"]["period"] == "today"
            r = client.get("/api/mobile/v1/evals",
                           headers=_auth(token))
            assert r.status_code == 200, r.text
            assert "eval" in r.json()["data"]
            r = client.get("/api/mobile/v1/security",
                           headers=_auth(token))
            assert r.status_code == 200, r.text
            items = r.json()["data"]["items"]
            assert items and items[0]["event_type"] == "injection_attempt"
            # Hash/ip kabhi nahi dikhega
            assert "kabhi-nahi-dikhna" not in r.text
            r = client.get("/api/mobile/v1/security?sev=low",
                           headers=_auth(token))
            assert all(i["severity"] == "low"
                       for i in r.json()["data"]["items"])
    finally:
        _cleanup(ids)


def test_more_test_chat_send_and_resend_failed(monkeypatch):
    ids = _seed()
    try:
        more = _more_seed(ids)

        async def _fake_turn(db, *, business, customer_id,
                             conversation_id, user_message, llm=None):
            return {"reply": "Haircut ₹500 hai",
                    "handoff": False, "tool_events": []}

        import app.agents.graph as graph

        monkeypatch.setattr(graph, "run_agent_turn", _fake_turn)
        with _client() as client:
            from app.api.admin import get_admin_wa_sender
            from app.main import app

            fake = _FakeWaSender()
            app.dependency_overrides[get_admin_wa_sender] = lambda: fake
            try:
                assert client.get(
                    "/api/mobile/v1/test-chat").status_code == 401
                token = _token(client, ids)
                r = client.get("/api/mobile/v1/test-chat",
                               headers=_auth(token))
                assert r.status_code == 200, r.text
                data = r.json()["data"]
                assert data["failed_count"] == 1
                assert data["failed_messages"][0]["id"] == more["failed_a"]
                # Send: asal engine raasta mock turn se
                r = client.post("/api/mobile/v1/test-chat/send",
                                json={"message": "Haircut price?"},
                                headers=_auth(token))
                assert r.status_code == 200, r.text
                assert r.json()["data"]["reply"] == "Haircut ₹500 hai"
                assert r.json()["data"]["conversation_id"]
                # Doosre business ka failed resend 404, kuch nahi gaya
                r = client.post(
                    "/api/mobile/v1/test-chat/resend-failed",
                    json={"message_id": more["failed_b"]},
                    headers=_auth(token))
                assert r.status_code == 404
                assert fake.sent == []
                # Apna failed dobara gaya, nayi sent row bani
                r = client.post(
                    "/api/mobile/v1/test-chat/resend-failed",
                    json={"message_id": more["failed_a"]},
                    headers=_auth(token))
                assert r.status_code == 200, r.text
                assert r.json()["data"]["sent_count"] == 1
                assert len(fake.sent) == 1
                assert fake.sent[0][1] == "Purana fail jawab"
            finally:
                app.dependency_overrides.pop(get_admin_wa_sender, None)
    finally:
        _cleanup(ids)


def test_more_settings_read_and_writes():
    ids = _seed()
    try:
        with _client() as client:
            assert client.get(
                "/api/mobile/v1/settings").status_code == 401
            token = _token(client, ids)
            r = client.get("/api/mobile/v1/settings",
                           headers=_auth(token))
            assert r.status_code == 200, r.text
            data = r.json()["data"]
            assert data["business"]["id"] == ids["biz_a"]
            assert len(data["hours_rows"]) == 7
            assert data["ai"]["discount_limit_percent"] == 10
            assert "discount_limit_inr" not in data["ai"]
            assert data["device"] == {
                "sound": True, "volume": 70, "motion": "full"}
            assert any(a["is_self"] for a in data["team_logins"])
            # Profile write
            r = client.post("/api/mobile/v1/settings/profile", json={
                "name": "Glow Test Salon", "phone": "9876543210",
                "address": "Kanpur", "audience": "mens"},
                headers=_auth(token))
            assert r.status_code == 200, r.text
            assert r.json()["data"]["business"]["name"] == "Glow Test Salon"
            assert r.json()["data"]["business"]["audience"] == "mens"
            # Hours write (Sunday band)
            hours = {k: ["10:00", "19:00"] for k in
                     ("mon", "tue", "wed", "thu", "fri", "sat")}
            hours["sun"] = None
            r = client.post("/api/mobile/v1/settings/hours",
                            json={"hours": hours},
                            headers=_auth(token))
            assert r.status_code == 200, r.text
            sun = [h for h in r.json()["data"]["hours_rows"]
                   if h["key"] == "sun"][0]
            assert sun["closed"] is True
            # Toggles + discount + booking + device
            r = client.post("/api/mobile/v1/settings/toggles", json={
                "memory": True, "lead_alert": False},
                headers=_auth(token))
            assert r.json()["data"]["ai"]["memory"] is True
            assert r.json()["data"]["notifications"]["lead_alert"] is False
            # AI enabled barkarar raha (merge, reset nahi)
            assert r.json()["data"]["ai"]["enabled"] is True
            r = client.post("/api/mobile/v1/settings/discount",
                            json={"discount_limit_percent": 15},
                            headers=_auth(token))
            assert r.json()["data"]["ai"]["discount_limit_percent"] == 15
            r = client.post("/api/mobile/v1/settings/booking", json={
                "min_lead_minutes": 60, "buffer_min": 10},
                headers=_auth(token))
            assert r.json()["data"]["booking"] == {
                "min_lead_minutes": 60, "buffer_min": 10}
            r = client.post("/api/mobile/v1/settings/device", json={
                "sound": False, "volume": 40, "motion": "kam"},
                headers=_auth(token))
            assert r.json()["data"]["device"] == {
                "sound": False, "volume": 40, "motion": "kam"}
            # Closed date jodo/hatao
            r = client.post("/api/mobile/v1/settings/closed-dates",
                            json={"closed_date": "2027-01-26"},
                            headers=_auth(token))
            assert "2027-01-26" in r.json()["data"]["closed_dates"]
            r = client.post(
                "/api/mobile/v1/settings/closed-dates/remove",
                json={"closed_date": "2027-01-26"},
                headers=_auth(token))
            assert "2027-01-26" not in r.json()["data"]["closed_dates"]
            # Staff jodo, services mapping, break, deactivate
            r = client.post("/api/mobile/v1/settings/staff",
                            json={"name": "Sana"},
                            headers=_auth(token))
            assert r.status_code == 200, r.text
            sana = [s for s in r.json()["data"]["staff"]
                    if s["name"] == "Sana"][0]
            svc_id = r.json()["data"]["services_all"][0]["id"]
            r = client.post(
                f"/api/mobile/v1/settings/staff/{sana['id']}/services",
                json={"service_ids": [svc_id, 999999999]},
                headers=_auth(token))
            sana2 = [s for s in r.json()["data"]["staff"]
                     if s["id"] == sana["id"]][0]
            assert sana2["service_ids"] == [svc_id]
            r = client.post(
                f"/api/mobile/v1/settings/staff/{sana['id']}/breaks",
                json={"break_start": "13:00", "break_end": "14:00"},
                headers=_auth(token))
            sana3 = [s for s in r.json()["data"]["staff"]
                     if s["id"] == sana["id"]][0]
            assert sana3["break_start"] == "13:00"
            r = client.post(
                f"/api/mobile/v1/settings/staff/{sana['id']}/deactivate",
                json={}, headers=_auth(token))
            sana4 = [s for s in r.json()["data"]["staff"]
                     if s["id"] == sana["id"]][0]
            assert sana4["active"] is False
            # Doosre business ka staff 404
            r = client.post(
                "/api/mobile/v1/settings/staff/999999999/deactivate",
                json={}, headers=_auth(token))
            assert r.status_code == 404
            # Team login banao, password badlo, hatao
            username = f"team{ids['tag']}"
            r = client.post("/api/mobile/v1/settings/team-logins", json={
                "username": username, "password": "password123",
                "password2": "password123"},
                headers=_auth(token))
            assert r.status_code == 200, r.text
            acc = [a for a in r.json()["data"]["team_logins"]
                   if a["username"] == username][0]
            assert acc["role"] == "staff"
            r = client.post(
                f"/api/mobile/v1/settings/team-logins/{acc['id']}/password",
                json={"password": "newpassword1",
                      "password2": "newpassword1"},
                headers=_auth(token))
            assert r.status_code == 200, r.text
            r = client.post(
                f"/api/mobile/v1/settings/team-logins/{acc['id']}/delete",
                json={}, headers=_auth(token))
            assert r.status_code == 200, r.text
            assert all(a["username"] != username
                       for a in r.json()["data"]["team_logins"])
            # WhatsApp connect/disconnect (Number ID hi, token nahi)
            r = client.post(
                "/api/mobile/v1/settings/whatsapp-connect",
                json={"wa_phone_number_id": "12345678901"},
                headers=_auth(token))
            assert r.status_code == 200, r.text
            assert r.json()["data"]["whatsapp"]["has_number_id"] is True
            assert "12345678901" not in r.text  # poora ID kabhi nahi
            r = client.post(
                "/api/mobile/v1/settings/whatsapp-disconnect",
                json={}, headers=_auth(token))
            assert r.json()["data"]["whatsapp"]["has_number_id"] in (
                True, False)  # env ID ho to effective reh sakta hai
            # Logo upload/remove
            png = b"\x89PNG\r\n\x1a\n" + b"0" * 32
            r = client.post(
                "/api/mobile/v1/settings/logo",
                files={"file": ("logo.png", png, "image/png")},
                headers=_auth(token))
            assert r.status_code == 200, r.text
            assert r.json()["data"]["business"]["has_logo"] is True
            # Logo har jagah dikhe: logo_url hash ke saath, /me me bhi,
            # aur /logo asal image deta hai (bina login 401)
            logo_url = r.json()["data"]["business"]["logo_url"]
            assert logo_url.startswith("/logo?v="), logo_url
            r = client.get("/api/mobile/v1/me", headers=_auth(token))
            assert r.json()["data"]["business"]["logo_url"] == logo_url
            r = client.get("/api/mobile/v1" + logo_url,
                           headers=_auth(token))
            assert r.status_code == 200, r.text
            assert r.content == png
            assert client.get("/api/mobile/v1/logo").status_code == 401
            r = client.post("/api/mobile/v1/settings/logo/remove",
                            json={}, headers=_auth(token))
            assert r.json()["data"]["business"]["has_logo"] is False
            assert r.json()["data"]["business"]["logo_url"] == ""
            r = client.get("/api/mobile/v1/logo", headers=_auth(token))
            assert r.status_code == 404
            # Apna password: galat purana 422, sahi par badla
            r = client.post("/api/mobile/v1/settings/password", json={
                "current_password": "galat-hai",
                "new_password": "newpassword9",
                "new_password2": "newpassword9"},
                headers=_auth(token))
            assert r.status_code == 422
            r = client.post("/api/mobile/v1/settings/password", json={
                "current_password": PASSWORD,
                "new_password": "newpassword9",
                "new_password2": "newpassword9"},
                headers=_auth(token))
            assert r.status_code == 200, r.text
            # Naye password se login chalta hai
            r = _login(client, ids, password="newpassword9")
            assert r.status_code == 200, r.text
    finally:
        _cleanup(ids)


def test_more_setup_review_type_finish():
    ids = _seed()
    try:
        _more_seed(ids)
        with _client() as client:
            assert client.get(
                "/api/mobile/v1/setup-review").status_code == 401
            token = _token(client, ids)
            r = client.get("/api/mobile/v1/setup-review",
                           headers=_auth(token))
            assert r.status_code == 200, r.text
            data = r.json()["data"]
            assert len(data["types"]) == 4
            assert len(data["go_live_checklist"]) == 5
            assert data["draft"] is not None
            # Type + audience save asal write
            r = client.post("/api/mobile/v1/setup-review/type", json={
                "biz_type": "clinic", "audience": "both"},
                headers=_auth(token))
            assert r.status_code == 200, r.text
            assert r.json()["data"]["biz_type"] == "clinic"
            assert r.json()["data"]["audience"] == "both"
            r = client.post("/api/mobile/v1/setup-review/type", json={
                "biz_type": "salon", "audience": "mens"},
                headers=_auth(token))
            assert r.json()["data"]["biz_type"] == "salon"
            # Galat type 422
            r = client.post("/api/mobile/v1/setup-review/type",
                            json={"biz_type": "dhaba"},
                            headers=_auth(token))
            assert r.status_code == 422
            # Finish: onboarding completed
            r = client.post("/api/mobile/v1/setup-review/finish",
                            json={}, headers=_auth(token))
            assert r.status_code == 200, r.text
            assert r.json()["data"]["onboarding_status"] == "completed"
            assert r.json()["data"]["wizard_step"] == 4
    finally:
        _cleanup(ids)
