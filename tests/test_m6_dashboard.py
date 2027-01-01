"""M6 Step 2 tests: Admin Dashboard S-1…S-11 real DB data par (ui.md §3, §5.1).

Bina login koi data nahi; login ke baad har screen 200; S-2 ke number list
se match; price badlav services table me; handoff resolve par bot resume;
approval decide par pending count ghatta hai.
"""
import asyncio
import re
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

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
    Handoff,
    Job,
    Lead,
    Message,
    Order,
    OrderItem,
    RateLimitCounter,
    SecurityEvent,
    Service,
    Staff,
)
from app.db.seed import seed_demo_salon
from app.main import app

DASHBOARD_PATHS = [
    "/dashboard",
    "/dashboard/bookings",
    "/dashboard/approvals",
    "/dashboard/leads",
    "/dashboard/handoffs",
    "/dashboard/report",
    "/dashboard/documents",
    "/dashboard/evals",
    "/dashboard/services",
    "/dashboard/settings",
    "/dashboard/more",
    "/dashboard/onboarding",
    "/dashboard/chat",
]


class _FakeSender:
    """Tests ka WhatsApp sender — asal Meta kabhi nahi chhuta.

    Step 3 Fix 3: decide ka customer message isi fake se jata hai
    (get_admin_wa_sender dependency override). Pehle dashboard
    decide Depends object ko sender bana deta tha aur admin decide
    asal Meta ko 400 par crash hota tha.
    """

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

    def all_texts(self) -> list[str]:
        return [t for _, t in self.texts] + [t for _, t, _ in self.buttons]


_FAKE_SENDER = _FakeSender()


class _FailingSender:
    async def send_text(self, wa_id, text):
        raise RuntimeError("Simulated Meta send failure")

    async def send_interactive_buttons(self, wa_id, text, buttons):
        raise RuntimeError("Simulated Meta send failure")

    async def send_list_message(self, wa_id, body, button, sections):
        raise RuntimeError("Simulated Meta send failure")


def _make_client(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "test-jwt-secret-with-at-least-32-characters")
    get_settings.cache_clear()
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    Session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    async def _prep():
        async with Session() as s:
            await seed_demo_salon(s)
            await s.execute(delete(RateLimitCounter).where(RateLimitCounter.key.like("login_ip:%")))
            # Dashboard login ka apna counter (login:<ip_hash>) bhi saaf —
            # warna ek test ki galat koshishein doosre test ko 429 de dein.
            await s.execute(delete(RateLimitCounter).where(RateLimitCounter.key.like("login:%")))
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


def _login(client: TestClient) -> None:
    # Purani cookies saaf — test ke beech dobara login par jar me
    # nakli/purana token bhi pada ho to server kaunsi cookie dekhega
    # ye header order par nirbhar ho jata hai (21 Dec testfix4).
    client.cookies.clear()
    resp = client.post(
        "/dashboard/login",
        data={"username": "owner", "password": "demo-admin-pass-change-me"},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert "Aaj ka Din" in resp.text
    # Login page ke hint me bhi "Aaj ka Din" hai — sirf wahi assert
    # redirect-to-login ko false-pass de deta tha (21 Dec pakad).
    assert "Admin Login" not in resp.text


async def _seed_dashboard_rows(Session) -> dict:
    """Aaj ki booking + hot lead + order + open handoff + pending approval."""
    ids: dict = {}
    async with Session() as s:
        biz = (
            await s.execute(select(Business).where(Business.wa_phone_number_id == "demo_salon_phone_id"))
        ).scalar_one()
        ids["business_id"] = biz.id
        svc = (
            await s.execute(select(Service).where(Service.business_id == biz.id, Service.name == "Haircut"))
        ).scalar_one()
        staff = (
            await s.execute(select(Staff).where(Staff.business_id == biz.id).order_by(Staff.id))
        ).scalars().first()
        tag = uuid.uuid4().hex[:8]
        # Naam ka tag digit se shuru rakho: dashboard naam Title
        # Case me dikhata hai (_title_name har word ka pehla akshar
        # capital karta hai), isliye letter se shuru hex tag wala
        # naam page par badal jata tha aur exact-naam assert flaky
        # fail hota tha (28 Dec retest).
        cust = Customer(business_id=biz.id, wa_id=f"m6d_{tag}", name=f"M6 Dash Customer 9{tag}")
        s.add(cust)
        await s.flush()
        ids["customer_id"] = cust.id
        ids["customer_name"] = cust.name

        now = datetime.now(timezone.utc)
        start = now + timedelta(hours=2)
        # Local DB me purani confirmed bookings ho sakti hain — exclusion
        # constraint se takrao na ho, isliye khaali slot tak aage badho.
        for _ in range(72):
            clash = (
                await s.execute(
                    select(Appointment.id).where(
                        Appointment.staff_id == staff.id,
                        Appointment.status == "confirmed",
                        Appointment.starts_at < start + timedelta(minutes=30),
                        Appointment.ends_at > start,
                    )
                )
            ).scalars().first()
            if clash is None:
                break
            start += timedelta(hours=1)
        appt = Appointment(
            business_id=biz.id,
            customer_id=cust.id,
            service_id=svc.id,
            staff_id=staff.id,
            starts_at=start,
            ends_at=start + timedelta(minutes=30),
            status="confirmed",
            idempotency_key=f"m6dash_{tag}",
        )
        s.add(appt)
        await s.flush()
        ids["appointment_id"] = appt.id
        ids["appointment_start"] = start

        lead = Lead(customer_id=cust.id, interest="Keratin", score="hot", stage="new")
        s.add(lead)

        order = Order(
            business_id=biz.id,
            customer_id=cust.id,
            total_inr=Decimal("500.00"),
            status="confirmed",
            idempotency_key=f"m6order_{tag}",
        )
        s.add(order)
        await s.flush()
        s.add(OrderItem(order_id=order.id, service_id=svc.id, qty=1, unit_price_inr=Decimal("500.00")))
        ids["order_id"] = order.id

        conv = Conversation(customer_id=cust.id, status="human", is_test=False, last_inbound_at=now)
        s.add(conv)
        await s.flush()
        ids["conversation_id"] = conv.id
        handoff = Handoff(conversation_id=conv.id, reason="complaint", summary="M6 test handoff", status="open")
        s.add(handoff)
        await s.flush()
        ids["handoff_id"] = handoff.id

        approval = Approval(
            conversation_id=conv.id,
            # Asal engine action shape (nodes discount approval) — card
            # title/price-row inhi fields se banta hai.
            action={
                "type": "discount",
                "service_name": "Keratin",
                "price_inr": "2500",
                "discount_inr": "800",
                "final_price_inr": "1700",
                "amount_inr": "800",
                "detail": "M6 test discount",
            },
            status="pending",
            expires_at=now + timedelta(hours=24),
        )
        s.add(approval)
        await s.flush()
        ids["approval_id"] = approval.id
        await s.commit()
    return ids


async def _move_appointment_to_past(Session, appt_id: int):
    """Booking ko beet chuke khaali slot par le jao, naya start return.

    Audit2-18 niyam: future booking samay se pehle Done/No-show nahi
    hoti (app/services/audit2_core.py future_done_blocked). Seed
    booking future hai (now+2h, clash par aur aage), isliye Done/
    No-show ka asal raasta test karne se pehle use past me le jana
    padta hai. Clash check seed wala hi hai (usi staff ki confirmed
    booking se takrao na ho — exclusion constraint)."""
    async with Session() as s:
        appt = await s.get(Appointment, appt_id)
        duration = appt.ends_at - appt.starts_at
        start = datetime.now(timezone.utc) - timedelta(hours=2)
        for _ in range(72):
            clash = (
                await s.execute(
                    select(Appointment.id).where(
                        Appointment.staff_id == appt.staff_id,
                        Appointment.id != appt_id,
                        Appointment.status == "confirmed",
                        Appointment.starts_at < start + duration,
                        Appointment.ends_at > start,
                    )
                )
            ).scalars().first()
            if clash is None:
                break
            start -= timedelta(hours=1)
        appt.starts_at = start
        appt.ends_at = start + duration
        await s.commit()
        return start


async def _cleanup_rows(Session, ids: dict) -> None:
    async with Session() as s:
        cust_id = ids.get("customer_id")
        if cust_id:
            c = await s.get(Customer, cust_id)
            if c:
                await s.delete(c)  # cascade: appointments/orders/leads/conversations…
        await s.commit()


def test_dashboard_requires_login_no_data_leak(monkeypatch):
    engine, Session = _make_client(monkeypatch)
    ids = asyncio.run(_seed_dashboard_rows(Session))
    try:
        with TestClient(app) as client:
            for path in DASHBOARD_PATHS:
                resp = client.get(path, follow_redirects=False)
                assert resp.status_code == 303, f"{path} bina login khul gaya"
                # Login pack: redirect me next= bhi aata hai (wahi page
                # login ke baad khulega) — par next sirf /dashboard ke
                # andar ka hona chahiye (open-redirect nahi).
                loc = resp.headers["location"]
                assert loc.startswith("/dashboard/login"), loc
                if "next=" in loc:
                    from urllib.parse import unquote

                    assert unquote(loc.split("next=", 1)[1]).startswith("/dashboard"), loc
                # Seeded customer ka naam bina login kabhi nahi dikhna chahiye
                assert ids["customer_name"] not in resp.text
            lp = client.get("/dashboard/login")
            assert lp.status_code == 200
            assert "Admin Login" in lp.text
            assert ids["customer_name"] not in lp.text
    finally:
        asyncio.run(_cleanup_rows(Session, ids))
        _cleanup_client(engine)


def test_dashboard_all_screens_render_with_real_data(monkeypatch):
    engine, Session = _make_client(monkeypatch)
    ids = asyncio.run(_seed_dashboard_rows(Session))
    try:
        with TestClient(app) as client:
            _login(client)

            home = client.get("/dashboard")
            assert home.status_code == 200
            assert "Aaj ka Din" in home.text
            # S-2 number aur list match: heading me (N) aur stat-num ek hi N
            m = re.search(r"Aaj ki Bookings \((\d+)\)", home.text)
            assert m, "S-2 heading me count nahi mila"
            count = int(m.group(1))
            assert f'data-count="{count}"' in home.text
            # Seeded aaj-ki booking list me dikhe (2 ghante baad ki hai; din badal
            # jaye to S-3 par pakka dikhegi — neeche wahi check hai)
            assert "Documents:" in home.text
            assert "Price badlo" in home.text

            bookings = client.get("/dashboard/bookings")
            assert bookings.status_code == 200
            assert "Bookings" in bookings.text
            # Seeded appointment apni asal date par dikhni chahiye. Seed
            # takraav se bachne ke liye slot aage khiska sakta hai (local DB
            # me purani bookings), isliye aaj/kal maan kar nahi — appointment
            # ki apni IST date ka page kholo (fix61 v3, 22 Dec).
            from zoneinfo import ZoneInfo

            appt_date = ids["appointment_start"].astimezone(
                ZoneInfo("Asia/Kolkata")
            ).date().isoformat()
            bookings_day = client.get(f"/dashboard/bookings?date_q={appt_date}")
            assert bookings_day.status_code == 200
            assert ids["customer_name"] in bookings_day.text, (
                "Seeded appointment S-3 par nahi dikhi"
            )

            approvals = client.get("/dashboard/approvals")
            assert approvals.status_code == 200
            assert ids["customer_name"] in approvals.text
            assert "800" in approvals.text

            leads = client.get("/dashboard/leads")
            assert leads.status_code == 200
            assert ids["customer_name"] in leads.text
            assert "hot" in leads.text
            assert "Orders" in leads.text
            assert "Haircut" in leads.text  # order item

            handoffs = client.get("/dashboard/handoffs")
            assert handoffs.status_code == 200
            assert ids["customer_name"] in handoffs.text

            report = client.get("/dashboard/report")
            assert report.status_code == 200
            assert "AI Cost" in report.text

            docs = client.get("/dashboard/documents")
            assert docs.status_code == 200
            assert "Documents" in docs.text
            assert "chunk" not in docs.text.lower().replace("chunks", "")

            evals = client.get("/dashboard/evals")
            assert evals.status_code == 200
            assert "Evals" in evals.text

            services = client.get("/dashboard/services")
            assert services.status_code == 200
            # Jinja HTML me & ko &amp; bana deta hai, isliye raw HTML se milao.
            assert "Services &amp; Price" in services.text
            assert "Haircut" in services.text
            assert "500" in services.text

            settings_page = client.get("/dashboard/settings")
            assert settings_page.status_code == 200
            assert "Sound" in settings_page.text
            assert "Working Hours" in settings_page.text

            more = client.get("/dashboard/more")
            assert more.status_code == 200
            # More menu order sirf menu hisse ke andar check karo — header ke
            # gear icon ka title bhi "Settings" hai, wo jaanch se bahar rahe.
            # Design order: Services -> Documents -> Report -> Evals -> Handoff
            # -> Test Chat -> Settings (aakhri).
            # Template ka class "more-sheet menu-list" hai — poora
            # '<div class="menu-list">' dhoondhna ValueError deta tha.
            menu_start = more.text.index("menu-list")
            menu_html = more.text[menu_start:]
            # P9 grouped menu order (href se jaancho — shabd header me
            # bhi aa sakte hain): Handoff -> Services -> Documents ->
            # Report -> Evals -> Test Chat -> Settings -> Setup dobara.
            order_idx = [
                menu_html.index(f'href="{x}"')
                for x in ["/dashboard/handoffs", "/dashboard/services", "/dashboard/documents", "/dashboard/report", "/dashboard/evals", "/dashboard/chat", "/dashboard/settings", "/dashboard/onboarding"]
            ]
            assert order_idx == sorted(order_idx)

            onboarding = client.get("/dashboard/onboarding")
            assert onboarding.status_code == 200
            assert "Business type chuno" in onboarding.text
    finally:
        asyncio.run(_cleanup_rows(Session, ids))
        _cleanup_client(engine)


def test_dashboard_price_change_live_and_restored(monkeypatch):
    engine, Session = _make_client(monkeypatch)
    try:
        with TestClient(app) as client:
            _login(client)

            async def _haircut():
                async with Session() as s:
                    biz = (
                        await s.execute(select(Business).where(Business.wa_phone_number_id == "demo_salon_phone_id"))
                    ).scalar_one()
                    svc = (
                        await s.execute(select(Service).where(Service.business_id == biz.id, Service.name == "Haircut"))
                    ).scalar_one()
                    return svc.id, svc.price_inr

            svc_id, original = asyncio.run(_haircut())
            try:
                resp = client.post(
                    f"/dashboard/services/{svc_id}/price",
                    data={"price_inr": "550"},
                    follow_redirects=True,
                )
                assert resp.status_code == 200
                assert "Naya price live ho gaya" in resp.text
                _, new_price = asyncio.run(_haircut())
                assert new_price == Decimal("550.00")
            finally:
                # Safai: seed price wapas (500) — original DB me
                # pehle se badla ho sakta hai, seed value pakki rakho
                client.post(
                    f"/dashboard/services/{svc_id}/price",
                    data={"price_inr": "500"},
                    follow_redirects=True,
                )
                _, restored = asyncio.run(_haircut())
                assert restored == Decimal("500.00")
    finally:
        _cleanup_client(engine)


def test_dashboard_handoff_resolve_resumes_bot(monkeypatch):
    engine, Session = _make_client(monkeypatch)
    ids = asyncio.run(_seed_dashboard_rows(Session))
    try:
        with TestClient(app) as client:
            _login(client)
            resp = client.post(
                f"/dashboard/handoffs/{ids['handoff_id']}/resolve",
                data={"resolution_note": "M6 test resolve"},
                follow_redirects=True,
            )
            assert resp.status_code == 200

            async def _check():
                async with Session() as s:
                    h = await s.get(Handoff, ids["handoff_id"])
                    conv = await s.get(Conversation, ids["conversation_id"])
                    return h.status, conv.status

            h_status, conv_status = asyncio.run(_check())
            assert h_status == "resolved"
            assert conv_status == "bot"
    finally:
        asyncio.run(_cleanup_rows(Session, ids))
        _cleanup_client(engine)


def test_dashboard_approval_decide_reduces_pending(monkeypatch):
    engine, Session = _make_client(monkeypatch)
    ids = asyncio.run(_seed_dashboard_rows(Session))
    try:
        with TestClient(app) as client:
            _login(client)

            # Dashboard count stale approvals expire karke ginta hai —
            # pehle ek page khol kar wahi haalat lao, phir wahi
            # definition (is_test filter samet) se before gino.
            client.get("/dashboard")

            async def _pending():
                async with Session() as s:
                    from sqlalchemy import func as _f

                    return (
                        await s.execute(
                            select(_f.count(Approval.id))
                            .join(Conversation, Conversation.id == Approval.conversation_id)
                            .join(Customer, Customer.id == Conversation.customer_id)
                            .where(
                                Customer.business_id == ids["business_id"],
                                Approval.status == "pending",
                                Conversation.is_test.is_not(True),
                            )
                        )
                    ).scalar_one()

            before = asyncio.run(_pending())
            assert before >= 1
            resp = client.post(
                f"/dashboard/approvals/{ids['approval_id']}/decide",
                data={"decision": "approved"},
                follow_redirects=True,
            )
            assert resp.status_code == 200
            after = asyncio.run(_pending())
            assert after == before - 1

            async def _status():
                async with Session() as s:
                    a = await s.get(Approval, ids["approval_id"])
                    return a.status

            assert asyncio.run(_status()) == "approved"
            # Customer ko khabar fake sender se gayi (asal Meta nahi),
            # aur seeded approval me price/final na hone par bhi jawab
            # me ₹0 jaisa invented number nahi aaya.
            sent = _FAKE_SENDER.all_texts()
            assert sent, "decide ke baad customer message fake sender se jana chahiye"
            assert all("₹0" not in t for t in sent), sent
            assert any("800" in t for t in sent), sent
    finally:
        asyncio.run(_cleanup_rows(Session, ids))
        _cleanup_client(engine)


def test_admin_api_new_endpoints_auth_and_scope(monkeypatch):
    engine, Session = _make_client(monkeypatch)
    ids = asyncio.run(_seed_dashboard_rows(Session))
    try:
        with TestClient(app) as client:
            # Bina token -> 401
            for path in ["/admin/approvals", "/admin/orders", "/admin/leads", "/admin/business"]:
                assert client.get(path).status_code == 401, path

            login = client.post(
                "/auth/login",
                json={"username": "owner", "password": "demo-admin-pass-change-me"},
            )
            assert login.status_code == 200
            token = login.json()["access_token"]
            headers = {"Authorization": f"Bearer {token}"}

            approvals = client.get("/admin/approvals", headers=headers)
            assert approvals.status_code == 200
            assert approvals.json()["total"] >= 1

            orders = client.get("/admin/orders", headers=headers)
            assert orders.status_code == 200
            assert any(o["id"] == ids["order_id"] for o in orders.json()["orders"])

            leads = client.get("/admin/leads", headers=headers)
            assert leads.status_code == 200
            assert any(lead["score"] == "hot" for lead in leads.json()["leads"])

            business = client.get("/admin/business", headers=headers)
            assert business.status_code == 200
            assert business.json()["type"] == "salon"

            decide = client.post(
                f"/admin/approvals/{ids['approval_id']}",
                json={"decision": "rejected"},
                headers=headers,
            )
            assert decide.status_code == 200
            body = decide.json()
            assert body["status"] == "rejected"
            # Customer message fake sender se gaya; price record me
            # nahi hai to jawab number-free hai (₹0 kabhi nahi).
            assert body["customer_message_sent"] is True, body
            assert "₹0" not in body["customer_reply"], body
            assert _FAKE_SENDER.all_texts(), "fake sender par message jana chahiye"
    finally:
        asyncio.run(_cleanup_rows(Session, ids))
        _cleanup_client(engine)


def test_admin_decide_send_failure_keeps_decision_and_records_event(monkeypatch):
    """Meta send fail ho to decide crash nahi hota (Step 3 Fix 3).

    Faisla DB me rehta hai, customer_message_sent=False aata hai aur
    failure ka SecurityEvent record banta hai.
    """
    engine, Session = _make_client(monkeypatch)
    ids = asyncio.run(_seed_dashboard_rows(Session))
    try:
        app.dependency_overrides[get_admin_wa_sender] = lambda: _FailingSender()
        with TestClient(app) as client:
            login = client.post(
                "/auth/login",
                json={"username": "owner", "password": "demo-admin-pass-change-me"},
            )
            assert login.status_code == 200
            headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
            decide = client.post(
                f"/admin/approvals/{ids['approval_id']}",
                json={"decision": "approved"},
                headers=headers,
            )
            assert decide.status_code == 200, decide.text
            body = decide.json()
            assert body["status"] == "approved"
            assert body["customer_message_sent"] is False, body
            assert "fail" in body["note"], body

            async def _check():
                async with Session() as s:
                    a = await s.get(Approval, ids["approval_id"])
                    events = (
                        await s.execute(
                            select(SecurityEvent).where(
                                SecurityEvent.event_type == "provider_fail",
                                SecurityEvent.customer_id == ids["customer_id"],
                            )
                        )
                    ).scalars().all()
                    return a.status, events

            status, events = asyncio.run(_check())
            assert status == "approved"
            assert events, "send failure ka SecurityEvent record banna chahiye"
            assert any(
                (e.details or {}).get("stage") == "approval_customer_message" for e in events
            ), [e.details for e in events]
    finally:
        asyncio.run(_cleanup_rows(Session, ids))
        _cleanup_client(engine)


# ------------------------------------------------- Design-fix + PWA pack tests
# Audit fix list 1/3/4/5/7/14 ke markup + PWA routes. Markup wale assert
# final templates (Area A) ke class hooks par hain: price-display,
# price-form, amount-big, inline <svg> nav icons, "Score <number>".


def test_pwa_manifest_sw_and_icons_public(monkeypatch):
    """Manifest/SW/icons bina login milte hain (browser install ke liye).

    In files me customer data nahi hota; page routes ab bhi login ke
    peeche hain (upar wala no-data-leak test wahi pakadta hai).
    """
    engine, Session = _make_client(monkeypatch)
    try:
        with TestClient(app) as client:
            m = client.get("/dashboard/manifest.webmanifest")
            assert m.status_code == 200
            assert "application/manifest+json" in m.headers["content-type"]
            data = m.json()
            assert data["name"] == "WhatsApp AI Employee OS — Admin"
            assert data["short_name"] == "AI Employee"
            assert data["display"] == "standalone"
            assert data["start_url"] == "/dashboard"
            assert data["scope"] == "/dashboard/"
            assert data["background_color"] == "#F5FAFF"
            assert data["theme_color"] == "#1D7FE0"
            icon_srcs = {i["src"] for i in data["icons"]}
            assert "/dashboard/static/icons/icon-192.png" in icon_srcs
            assert "/dashboard/static/icons/icon-512.png" in icon_srcs
            assert any(i.get("purpose") == "maskable" for i in data["icons"])

            sw = client.get("/dashboard/sw.js")
            assert sw.status_code == 200
            assert "javascript" in sw.headers["content-type"]
            assert "no-cache" in sw.headers.get("cache-control", "")
            # Cache name + caches API maujood (SW asal me cache karta hai)
            assert "caches" in sw.text
            assert "cache" in sw.text.lower()

            for name in [
                "icon-192.png",
                "icon-512.png",
                "icon-maskable-512.png",
                "icon-180.png",
            ]:
                r = client.get(f"/dashboard/static/icons/{name}")
                assert r.status_code == 200, name
                assert "image/png" in r.headers["content-type"]
                assert r.content[:8] == b"\x89PNG\r\n\x1a\n", name

            # Whitelist ke bahar ka naam 404 — koi aur file nahi khulti
            assert client.get("/dashboard/static/icons/evil.png").status_code == 404
            assert client.get("/dashboard/static/fonts/evil.woff2").status_code == 404

            # Self-hosted fonts (CDN ke bina PWA offline chale)
            for name in [
                "inter-400.woff2",
                "inter-500.woff2",
                "inter-600.woff2",
                "inter-700.woff2",
                "playfair-display-600.woff2",
                "playfair-display-700.woff2",
            ]:
                r = client.get(f"/dashboard/static/fonts/{name}")
                assert r.status_code == 200, name
                assert "font/woff2" in r.headers["content-type"]
                assert r.content[:4] == b"wOF2", name
    finally:
        _cleanup_client(engine)


def test_login_page_shows_business_branding(monkeypatch):
    """S-1 login branding (#10, 2026-12-21): session se pehle generic
    product naam hi dikhega — pehli business ka asal naam login page
    par NAHI aayega (bina login business pehchan leak nahi hogi).
    """
    engine, Session = _make_client(monkeypatch)
    try:
        with TestClient(app) as client:

            async def _biz_name():
                async with Session() as s:
                    biz = (
                        await s.execute(
                            select(Business).order_by(Business.id.asc()).limit(1)
                        )
                    ).scalar_one()
                    return biz.name

            biz_name = asyncio.run(_biz_name())
            lp = client.get("/dashboard/login")
            assert lp.status_code == 200
            main_start = lp.text.index("<main") if "<main" in lp.text else lp.text.index("Admin Login")
            card = lp.text[main_start:]
            assert "Admin Login" in card
            # Generic naam card par, business ka asal naam kahin nahi
            assert "WhatsApp AI Employee OS" in card
            assert biz_name not in lp.text
            # 2026-12-22 update: Q8 login redesign (ui-fix spec-v1.md
            # Q8) me generic avatar ki jagah 56px gradient "AI" badge
            # (login-mark) hai — generic branding ka saboot wahi hai.
            assert "login-mark" in card
            assert ">AI<" in card  # generic initials
    finally:
        _cleanup_client(engine)


def test_dashboard_design_fix_markup(monkeypatch):
    """Fix list ke dikhne wale badlav: numeric score, tap-to-edit price,
    amount emphasis, emoji ki jagah SVG icons."""
    engine, Session = _make_client(monkeypatch)
    ids = asyncio.run(_seed_dashboard_rows(Session))
    try:
        with TestClient(app) as client:
            _login(client)

            leads = client.get("/dashboard/leads")
            assert leads.status_code == 200
            # Numeric score q60 me jaan-boojh kar hataya gaya (spec-q60
            # Leads A-LD2: DB me sirf hot/warm/cold band hai, number
            # dikhana List A tha). Ab band hi sach hai: hot badge dikhe,
            # bana hua numeric score na dikhe (fix61 v3, 22 Dec).
            assert "hot" in leads.text
            assert not re.search(r"Score\D{0,40}80", leads.text), (
                "Leads par bana hua numeric score dikha — band hi sach hai"
            )

            services = client.get("/dashboard/services")
            assert services.status_code == 200
            assert "price-display" in services.text
            assert "price-form" in services.text

            approvals = client.get("/dashboard/approvals")
            assert approvals.status_code == 200
            assert "amount-big" in approvals.text

            home = client.get("/dashboard")
            assert home.status_code == 200
            header = home.text[home.text.index("<header"):home.text.index("</header>")]
            nav = home.text[home.text.index("<nav"):home.text.index("</nav>")]
            chrome = header + nav
            assert "<svg" in chrome
            for emoji in ["🔔", "⚙", "🏠", "📅", "✅", "🎯", "☰", "↪"]:
                assert emoji not in chrome, f"Topbar/nav me emoji icon bacha: {emoji}"
    finally:
        asyncio.run(_cleanup_rows(Session, ids))
        _cleanup_client(engine)


def test_dashboard_approval_decide_json_for_fetch(monkeypatch):
    """Fetch decide: bina reload JSON {ok, pending_count, message}.

    Faisla DB me waisa hi save hota hai; sirf jawab ka roop badla hai.
    Bina fetch header ke purana redirect raasta upar wala test pakadta hai.
    """
    engine, Session = _make_client(monkeypatch)
    ids = asyncio.run(_seed_dashboard_rows(Session))
    try:
        with TestClient(app) as client:
            _login(client)

            # Dashboard count stale approvals expire karke ginta hai —
            # pehle ek page khol kar wahi haalat lao, phir wahi
            # definition (is_test filter samet) se before gino.
            client.get("/dashboard")

            async def _pending():
                async with Session() as s:
                    from sqlalchemy import func as _f

                    return (
                        await s.execute(
                            select(_f.count(Approval.id))
                            .join(Conversation, Conversation.id == Approval.conversation_id)
                            .join(Customer, Customer.id == Conversation.customer_id)
                            .where(
                                Customer.business_id == ids["business_id"],
                                Approval.status == "pending",
                                Conversation.is_test.is_not(True),
                            )
                        )
                    ).scalar_one()

            before = asyncio.run(_pending())
            assert before >= 1
            resp = client.post(
                f"/dashboard/approvals/{ids['approval_id']}/decide",
                data={"decision": "approved"},
                headers={"X-Requested-With": "fetch"},
                follow_redirects=False,
            )
            assert resp.status_code == 200
            body = resp.json()
            assert body["ok"] is True
            assert body["pending_count"] == before - 1
            assert "Approve ho gaya" in body["message"]

            async def _status():
                async with Session() as s:
                    a = await s.get(Approval, ids["approval_id"])
                    return a.status

            assert asyncio.run(_status()) == "approved"

            # Galat faisla fetch par JSON 4xx, redirect nahi
            bad = client.post(
                f"/dashboard/approvals/{ids['approval_id']}/decide",
                data={"decision": "maybe"},
                headers={"X-Requested-With": "fetch"},
                follow_redirects=False,
            )
            assert bad.status_code == 400
            assert bad.json()["ok"] is False
    finally:
        asyncio.run(_cleanup_rows(Session, ids))
        _cleanup_client(engine)


def test_dashboard_desktop_layout_css_and_markup():
    """Desktop fix (2026-12-21): ≥1024px par sidebar + 1200px content +
    2-column grids; mobile bottom-nav aur layout pehle jaisa barkarar."""
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    css = (root / "app" / "static" / "dashboard.css").read_text(encoding="utf-8")
    base = (root / "app" / "templates" / "base.html").read_text(encoding="utf-8")

    # Desktop breakpoint, sidebar, chauda content, grids
    assert "@media (min-width: 1024px)" in css
    assert ".sidebar" in css
    assert "max-width: 1200px" in css
    assert ".list-grid" in css
    assert "grid-template-columns: repeat(2, minmax(0, 1fr))" in css
    assert "form#settings-form" in css
    assert 'class="sidebar"' in base
    assert "has-sidebar" in base
    assert "side-link" in base

    # Mobile: bottom-nav markup + fixed positioning barkarar (regression guard)
    assert 'class="bottom-nav"' in base
    assert "nav.bottom-nav {" in css
    assert "position: fixed" in css
    assert "max-width: 720px" in css  # mobile container pehle jaisa

    # Naam display capitalize — sirf CSS, DB value nahi badalta
    assert "text-transform: capitalize" in css

    # Font niyam (preview): h1 Playfair (screen title), h2/h3 Inter (section heading)
    assert "h1 { font-family: 'Playfair Display'" in css
    assert "h2, h3 { font-family: 'Inter'" in css


def test_dashboard_sidebar_renders_only_when_logged_in(monkeypatch):
    """Sidebar sirf login ke baad render ho; login page par nahi.
    Mobile bottom-nav DOM me rehta hai (desktop par CSS chhupata hai)."""
    engine, Session = _make_client(monkeypatch)
    try:
        with TestClient(app) as client:
            lp = client.get("/dashboard/login")
            assert lp.status_code == 200
            assert 'class="sidebar"' not in lp.text
            assert "has-sidebar" not in lp.text

            _login(client)
            home = client.get("/dashboard")
            assert home.status_code == 200
            assert 'class="sidebar"' in home.text
            assert "has-sidebar" in home.text
            assert 'class="bottom-nav"' in home.text
    finally:
        _cleanup_client(engine)


def test_dashboard_sound_recipes_demo_exact():
    """Sound fix (2026-12-21): JS recipes animation-sound-demo.html se
    demo-exact — frequency/wave/demo labels; live polling wiring maujud."""
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    js = (root / "app" / "static" / "dashboard-js.txt").read_text(encoding="utf-8")
    css = (root / "app" / "static" / "dashboard.css").read_text(encoding="utf-8")
    settings_html = (root / "app" / "templates" / "settings.html").read_text(encoding="utf-8")
    base = (root / "app" / "templates" / "base.html").read_text(encoding="utf-8")

    # Demo recipes: booking ding, pop, success 4-note, square approval,
    # handoff do-tone do baar, 164 error buzz, order coin, report chime
    assert "tone(1318, 0, 0.16, 'sine')" in js
    assert "tone(1760, 0.09, 0.22, 'sine')" in js
    assert "tone(620, 0, 0.09, 'sine', 0.16)" in js
    assert "tone(920, 0.05, 0.1, 'sine', 0.14)" in js
    assert "tone(1046, 0.27, 0.26, 'triangle')" in js
    assert "tone(880, 0, 0.13, 'square', 0.1)" in js
    assert "tone(1174, 0.34, 0.24, 'square', 0.1)" in js
    assert "tone(659, 0.55, 0.18, 'triangle')" in js
    assert "tone(164, 0, 0.28, 'sawtooth', 0.12)" in js
    assert "tone(987, 0, 0.1, 'sine')" in js
    assert "tone(1046, 0.16, 0.3, 'sine', 0.15)" in js
    assert "SOUNDS.message = SOUNDS.pop" in js  # purane call sites alias
    assert "t0 + 0.015" in js  # demo attack ramp

    # Live polling: 15s, hidden tab par rukta hai, baseline par chup
    assert "/dashboard/api/live-counts" in js
    assert "setInterval(livePoll, 15000)" in js
    assert "document.hidden" in js
    assert "latest_booking_id" in js and "latest_handoff_id" in js

    # Spec-conflict fix (2026-12-21): click tick ui.md §5.1 ke khilaf
    # tha ("har tap/click par nahi") — JS me click sound bilkul nahi
    assert "initClickSounds" not in js
    assert "playSound('click')" not in js
    assert "click: function" not in js

    # Do missing live events (ui.md §5.1 table): naya customer message
    # → pop, subah report → din me ek baar chime
    assert "latest_message_id" in js
    assert "latest_message_customer" in js
    assert "Naya message aaya" in js
    assert "wa-report-chime-date" in js
    assert "Subah ki report taiyaar hai" in js
    assert "report_date" in js

    # Demo animations: badge bounce, popIn, check-draw, shake
    assert "@keyframes bounceB" in css
    assert "@keyframes popIn" in css
    assert ".checksvg circle" in css
    assert "animation: shakeX var(--dur) ease 2" in css

    # S-11: demo ke 8 sound, demo wale naam (click tick spec ke
    # khilaf tha — 2026-12-21 ko hataya gaya, ui.md §5.1)
    # 2026-12-22 update: sound labels i18n keys se aate hain
    # (settings.snd_*, delta-q60 spec §9 P14 pattern) — template me
    # key, Hinglish label i18n.py me; demo naam dono jagah pakke.
    _i18n_snd = (root / "app" / "i18n.py").read_text(encoding="utf-8")
    for key, label in (
        ("settings.snd_booking", "Nayi Booking"),
        ("settings.snd_message", "Naya Message"),
        ("settings.snd_success", "Success"),
        ("settings.snd_approval", "Approval Alert"),
        ("settings.snd_handoff", "Handoff Alert"),
        ("settings.snd_error", "Error"),
        ("settings.snd_order", "Order / Payment"),
        ("settings.snd_report", "Subah Report"),
    ):
        assert key in settings_html, key
        assert label in _i18n_snd, label
    assert 'data-sound-test="pop"' in settings_html
    assert settings_html.count("data-sound-test=") == 8
    assert "Click Tick" not in settings_html
    assert 'data-sound-test="click"' not in settings_html

    # Server data-sound wiring base me barkarar
    assert 'data-sound="{{ toast_sound' in base


def test_dashboard_live_counts_auth_and_shape(monkeypatch):
    """Live-counts: bina login 401 (koi data nahi); login par sahi shape
    aur seeded rows ke counts/latest ids sach."""
    engine, Session = _make_client(monkeypatch)
    ids: dict = {}
    try:
        with TestClient(app) as client:
            unauth = client.get("/dashboard/api/live-counts")
            assert unauth.status_code == 401
            assert "bookings_today" not in unauth.text

            ids = asyncio.run(_seed_dashboard_rows(Session))
            _login(client)
            resp = client.get("/dashboard/api/live-counts")
            assert resp.status_code == 200
            data = resp.json()
            assert data["ok"] is True
            for key in (
                "bookings_today", "orders_today", "pending_approvals",
                "open_handoffs", "latest_booking_id", "latest_order_id",
                "latest_approval_id", "latest_handoff_id", "action_singular",
                "latest_message_id", "latest_message_customer", "report_date",
                "latest_lead_id", "latest_lead_hot", "failed_jobs",
            ):
                assert key in data
            assert isinstance(data["failed_jobs"], int) and data["failed_jobs"] >= 0
            # Naya customer message (pop) + subah report (chime) fields
            assert isinstance(data["latest_message_id"], int)
            assert data["latest_message_id"] >= 0
            assert isinstance(data["latest_message_customer"], str)
            assert isinstance(data["report_date"], str)
            assert len(data["report_date"]) == 10  # YYYY-MM-DD
            assert data["report_date"][4] == "-" and data["report_date"][7] == "-"
            assert data["bookings_today"] >= 1
            assert data["orders_today"] >= 1
            assert data["pending_approvals"] >= 1
            assert data["open_handoffs"] >= 1
            assert data["latest_booking_id"] >= ids["appointment_id"]
            assert data["latest_order_id"] >= ids["order_id"]
            assert data["latest_approval_id"] >= ids["approval_id"]
            assert data["latest_handoff_id"] >= ids["handoff_id"]
            assert data["action_singular"] == "booking"
    finally:
        if ids:
            asyncio.run(_cleanup_rows(Session, ids))
        _cleanup_client(engine)


def test_dashboard_preview_match_visual_values():
    """Preview-match exhaustive (2026-12-21): ui-preview.html ke exact
    design values CSS me maujud hon aur preview ke icons templates me
    gayab na hon. Prakash ki shikayat: "bahut saare icons gayab hain" —
    ye test har screen ke icon ki maujudgi pakadta hai."""
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    css = (root / "app" / "static" / "dashboard.css").read_text(encoding="utf-8")
    tpl_dir = root / "app" / "templates"

    def tpl(name: str) -> str:
        return (tpl_dir / name).read_text(encoding="utf-8")

    # Preview final-cascade tokens (ui-preview.html se exact)
    for token in (
        "--bg: #f5faff", "--surface-2: #eff6ff", "--surface-3: #e0f2fe",
        "--ink: #14509e", "--ink-2: #334155",
        # 2026-12-22 update: --muted/--faint preview se gehre hain —
        # jaan-boojh kar, Contrast AA ke liye (delta-q60 spec-q60.md
        # §1 "Contrast AA" + review-v1.md faint lagbhag #4d6f8f).
        # Preview ke halke rang (#5b7a99/#6d8cab) AA fail the.
        "--muted: #45698c", "--faint: #4d6f8f",
        "--line: #dbeafe", "--line-strong: #bfdbfe",
        "--brand: #1d7fe0", "--brand-deep: #1668c4", "--azure: #38bdf8",
        "--accent-deep: #0369a1", "--ok: #15803d", "--ok-bg: #e7f6ec",
        "--warn: #b45309", "--warn-bg: #fef3d8", "--bad: #dc2626",
        "--bad-bg: #fdecec", "--hot: #c2410c", "--hot-bg: #fdeadd",
        "--r-card: 16px", "--r-ctrl: 12px",
        "--shadow-card: 0 1px 2px rgba(17,17,20,.04), 0 1px 3px rgba(17,17,20,.05)",
        "--shadow-lift: 0 4px 12px rgba(17,17,20,.07), 0 20px 44px rgba(17,17,20,.09)",
        "--ease: cubic-bezier(.22,.8,.32,1)",
    ):
        assert token in css, f"Preview token gayab: {token}"

    # Screen background preview ki surface-2 hai (purani #F5FAFF body nahi)
    assert "background: var(--surface-2)" in css
    # Primary button preview gradient + shadow
    assert "linear-gradient(135deg, #1d7fe0, #1668c4)" in css
    assert "box-shadow: 0 4px 14px rgba(29,127,224,.30)" in css
    # Approve button preview hara + shadow
    assert "box-shadow: 0 4px 14px rgba(21,128,61,.28)" in css
    # Switch preview size/track
    assert "width: 51px; height: 31px" in css
    assert "background: #d4d4d8" in css
    # Bottom nav preview bg + badge jagah
    assert "background: rgba(255,255,255,.96)" in css
    assert "left: calc(50% + 4px)" in css
    # Chart bar preview rang
    assert "background: #7dd3fc" in css
    assert "linear-gradient(180deg, #38bdf8, #1d7fe0)" in css
    # 2026-12-22 update: toast Q21 redesign — compact floating
    # white card, hara check-ghera (dashboard.css "#toast — Q21"
    # comment); preview ka poora-hara toast superseded hai.
    assert "#toast { position: fixed" in css
    assert "background: var(--surface); color: var(--ink)" in css
    assert "background-color: #dcfce7" in css  # hara check ghera
    # Stat icon ghare preview rang
    assert ".stat.g .ic { background: var(--ok-bg); }" in css
    assert ".stat.y .ic { background: var(--warn-bg); }" in css
    assert ".stat.r .ic { background: var(--hot-bg); }" in css

    # Icon inventory: preview ke exact SVG path har screen par
    home = tpl("home.html")
    assert "M8.5 14.5A2.5 2.5 0 0 0 11 12" in home  # flame (garam lead)
    assert '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>' in home  # clock
    assert "delta_bookings" in home  # "+2 kal se" asal data se
    assert "doc-dot ok" in home and "doc-dot pend" in home  # Documents bindu
    assert "M20.4 18.1A5 5 0 0 0 18 9" in home  # cloud upload
    assert "M12.6 2.6 21.4 11.4" in home  # tag (Price badlo)

    base = tpl("base.html")
    assert "M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9" in base  # bell
    assert "M12.22 2h-.44a2 2 0 0 0-2 2v.18" in base  # gear (preview exact path)
    assert base.index("gear-btn") < base.index('class="bell"')  # gear pehle, bell baad me
    # P14: shabd i18n.py me hain, base.html key use karta hai.
    assert "t('base.ai_on')" in base
    _i18n = (root / "app" / "i18n.py").read_text(encoding="utf-8")
    assert "AI employee active hai" in _i18n

    approvals = tpl("approvals.html")
    assert "M20 6 9 17l-5-5" in approvals  # approve check
    assert "M18 6 6 18M6 6l12 12" in approvals  # reject x
    assert "M5 12h14M13 6l6 6-6 6" in approvals  # price arrow
    # 2026-12-22 update: live countdown data-expires-epoch se
    # chalta hai (delta-q60 spec §9 approvals countdown).
    assert "data-expires-epoch" in approvals

    services = tpl("services.html")
    assert "data-price-toggle" in services and "price-form" in services
    assert "offer-chip" in services
    py = (root / "app" / "api" / "dashboard.py").read_text(encoding="utf-8")
    # Preview service icons ke exact path server icon map me
    assert "M20 4 8.12 15.88M14.47 14.48 20 20M8.12 8.12 12 12" in py  # scissors
    assert "M12 3l1.9 4.6L18.5 9l-4.6 1.4L12 15" in py  # sparkle
    assert "M14.5 12.5 5 22M16 16l2-6 6-2-6.5 6.5" in py  # razor
    assert "M12 22a7 7 0 0 0 7-7" in py  # drop
    assert "m3.5 11 1.6 7.4" in py  # basket

    settings_html = tpl("settings.html")
    assert "data-discount-minus" in settings_html and "data-discount-plus" in settings_html
    assert "conn-dot" in settings_html
    assert 'data-motion="full"' in settings_html and 'data-motion="kam"' in settings_html
    assert "half-chip" in settings_html

    onboarding = tpl("onboarding.html")
    assert "ob-steps" in onboarding and "type-check" in onboarding
    assert "data-goto" in onboarding

    documents = tpl("documents.html")
    assert "dropzone" in documents and "progress indet" in documents

    report = tpl("report.html")
    assert "week_chart" in report and "cost_chart" in report and "svc-bar" in report

    chat = tpl("chat.html")
    assert "browser-bar" in chat and "tc-msg" in chat

    # Emoji icon kahin nahi (preview SVG-only hai)
    for name in ("base.html", "home.html", "settings.html", "more.html"):
        text = tpl(name)
        for emoji in ("🔔", "⚙", "🏠", "📅", "✅", "🎯", "☰"):
            assert emoji not in text, f"{name} me emoji icon: {emoji}"


def test_dashboard_db_change_test_list_a_fixes():
    """DB-change test (Prakash, 2026-12-21): har button/line ka DB jawab.

    List A fixes ke asserts:
    - Nakli toggles (voice/photo/reminder/memory/language) disabled +
      sach line; asal toggles (AI enabled, notifications, discount)
      chalu rahen.
    - Documents row par dead chevron nahi; dropzone click/drag-drop
      asal file input se juda hai.
    - Report stats seedha appointments se (status group count), beech
      ka report-jod nahi; completed asal completed count hai.
    - Onboarding wizard DB sthiti se shuru hota hai (data-initial-step).
    - Test Chat ka browser-bar asal path dikhata hai.
    """
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    tpl_dir = root / "app" / "templates"
    settings = (tpl_dir / "settings.html").read_text(encoding="utf-8")
    documents = (tpl_dir / "documents.html").read_text(encoding="utf-8")
    onboarding = (tpl_dir / "onboarding.html").read_text(encoding="utf-8")
    chat = (tpl_dir / "chat.html").read_text(encoding="utf-8")
    js = (root / "app" / "static" / "dashboard-js.txt").read_text(encoding="utf-8")
    py = (root / "app" / "api" / "dashboard.py").read_text(encoding="utf-8")

    # Audit-fix (28 Dec) asal haalat: chaaro asal live toggle hain
    # — reminder (Step 6 queue), memory (Step 7), voice (engine
    # gate: band ho to text jawab), photo (caption se jawab, AI
    # photo padhta nahi — sach line neeche bandhi hai). Chaaro
    # checkbox hone chahiye, hidden preserve nahi.
    for key in ("voice", "photo", "reminder", "memory"):
        assert f'<input type="checkbox" name="{key}" value="1"' in settings, key
        assert f'<input type="hidden" name="{key}"' not in settings, key
    # 2026-12-22 update: sach lines i18n keys se aati hain
    # (settings.voice_sub/photo_sub/memory_sub/reminder_sub,
    # delta-q60 spec §7 "Jald aa raha hai" group) — template me
    # key, Hinglish sach line i18n.py me.
    _i18n_db = (root / "app" / "i18n.py").read_text(encoding="utf-8")
    for _k in ("settings.voice_sub", "settings.photo_sub",
               "settings.memory_sub", "settings.reminder_sub"):
        assert _k in settings, _k
    # Voice/photo sach line: voice sun kar jawab; photo AI padh
    # nahi sakta, caption se jawab — jhootha daava nahi.
    assert "voice message sun kar" in _i18n_db
    assert "Photo AI padh nahi sakta" in _i18n_db
    assert "ye feature abhi chalu nahi hai" not in _i18n_db
    # Reminder/memory purani "aayega" wali jhoothi line gayab —
    # dono live hain, sub line asal kaam batati hai.
    assert "reminder Step 6 me aayega" not in _i18n_db
    assert "yaad dilana" in _i18n_db
    assert "yaad rakhna" in _i18n_db
    # P4 (21 Dec): "Jawab ki bhasha" setting gayi — bot customer ki
    # bhasha mirror karta hai; settings me sirf sach wali note hai.
    assert 'name="language"' not in settings
    assert "settings.reply_language_note" in settings
    # Asal toggles chalu rahen (AI master + notifications + discount)
    assert 'name="ai_enabled"' in settings
    assert 'name="approval_alert"' in settings
    assert "data-discount-input" in settings
    # Voice toggle asal hai (upar checkbox assert), backend save
    # bhi karta hai — nakli toggle nahi.
    assert '"voice": bool(voice)' in py
    assert '"photo": bool(photo)' in py

    # Documents: dead chevron gaya, dropzone asal input se juda
    assert 'class="chev"' not in documents
    assert "data-dropzone" in documents
    assert "data-dropzone" in js and "dragover" in js and "fileInput.click()" in js

    # Report: stats seedha appointments status-group se
    assert "group_by(Appointment.status)" in py
    assert '"completed": total_completed' in py
    assert '"remaining": total_confirmed' in py
    assert "get_daily_report" not in py

    # Onboarding: wizard DB sthiti se; upload status aage badhata hai
    assert "data-initial-step" in onboarding
    assert "data-initial-step" in js
    assert "wizard_step" in py
    assert '"price_list_uploaded"' in py

    # Test Chat: asal path, unverified daava gaya
    assert "/dashboard/chat" in chat
    assert "Test booking asal list me nahi jati" not in chat


def test_dashboard_3bucket_audit_v2_text_claims():
    """3-bucket audit v2 (2026-12-21, Prakash ka niyam): har item DB
    write / DB read / Pure UI; jo teeno me nahi wo List A. Text daave
    code se sach hon — jhootha vaada template me nahi bachega."""
    root = Path(__file__).resolve().parents[1]
    tpl_dir = root / "app" / "templates"
    templates = {
        p.name: p.read_text(encoding="utf-8")
        for p in tpl_dir.glob("*.html")
    }
    all_tpl = "\n".join(templates.values())
    settings = templates["settings.html"]
    chat = templates["chat.html"]
    base = templates["base.html"]
    js = (root / "app" / "static" / "dashboard-js.txt").read_text(encoding="utf-8")
    py = (root / "app" / "api" / "dashboard.py").read_text(encoding="utf-8")

    # Jhoothe daave gayab (general rule: backend jo nahi karta wo mat likho)
    assert "(9 AM)" not in settings  # 9 AM schedule hai hi nahi
    assert "Subah ki report taiyaar mile" not in settings
    assert "asal customer par asar nahi padta" not in chat  # unverified daava
    assert "Langfuse" not in all_tpl
    assert "OTP" not in all_tpl
    assert "auto-message" not in all_tpl

    # Sach lines maujud (saboot audit-table-v2.md me)
    # 2026-12-22 update: price sach line i18n key se aati hai
    # (documents.price_note_bold, delta-q60 spec §9 Documents) —
    # template me key, "Price hamesha" i18n.py me.
    assert "documents.price_note_bold" in templates["documents.html"]
    assert "Price hamesha" in (root / "app" / "i18n.py").read_text(encoding="utf-8")
    # 2026-12-22 update: login hint i18n key se (login.hint).
    # 2027-01-01 update: password reset ab asal hai (forgot UI +
    # /auth/forgot-password + reset link) — purana "abhi password
    # reset nahi hai" daava ab jhootha hai, wapas nahi aayega.
    # login.hint ka sach: reset link tabhi jab recovery email set ho.
    assert "login.hint" in templates["login.html"]
    assert "login.forgot" in templates["login.html"]
    assert "login.forgot_send" in templates["login.html"]
    assert "Reset link tabhi, jab recovery email set ho" in (root / "app" / "i18n.py").read_text(encoding="utf-8")
    assert "Forgot password" in (root / "app" / "i18n.py").read_text(encoding="utf-8")
    assert "Send reset link" in (root / "app" / "i18n.py").read_text(encoding="utf-8")
    assert "abhi password reset nahi hai" not in (root / "app" / "i18n.py").read_text(encoding="utf-8")
    assert "bookings.cancel_note" in templates["bookings.html"]
    assert "customer ko WhatsApp par alag se bata dein" in (root / "app" / "i18n.py").read_text(encoding="utf-8")
    # #16: window band par template-queue ka jhootha vaada gaya —
    # sach ye hai ki message gaya hi nahi (queue hai hi nahi).
    assert "Customer ka 24h window band hai, message nahi gaya" in py
    assert "message template ka intezaar karega" not in py
    assert "report.cost_measured" in templates["report.html"]
    assert "usage_log" in (root / "app" / "i18n.py").read_text(encoding="utf-8")
    # Purana "Step 6 me aayegi" stale vaada gaya; subah report
    # ki sach line chime wali hai (9 AM schedule ka daava nahi).
    assert "Step 6 me aayegi" not in settings
    assert "settings.morning_report_sub" in settings
    assert "subah ki report ka chime" in (
        root / "app" / "i18n.py").read_text(encoding="utf-8")

    # Notification toggles ab JS sound/toast bhi gate karte hain (F-1)
    for attr in ("data-notif-approval", "data-notif-lead",
                 "data-notif-handoff", "data-notif-report"):
        assert attr in base, attr
    assert "notifOn('approval')" in js
    assert "notifOn('handoff')" in js
    assert "notifOn('report')" in js
    assert "notifOn('lead')" in js
    assert "latest_lead_id" in js and "latest_lead_hot" in js
    assert '"latest_lead_id"' in py and '"latest_lead_hot"' in py
    assert '"notif_approval"' in py

    # 10 MB daava ab code se sach (F-3). Audit3-D me cap
    # pdf_guard me gaya — dashboard upload admin.upload_document
    # se wahi read_upload_limited raasta leta hai.
    assert "MAX_FILE_BYTES = 10 * 1024 * 1024" in (
        root / "app" / "services" / "pdf_guard.py"
    ).read_text(encoding="utf-8")
    assert "read_upload_limited" in (
        root / "app" / "api" / "admin.py"
    ).read_text(encoding="utf-8")

    # A-framework: Step 4+ features active fake button ke roop me nahi
    assert "Dobara run" not in all_tpl
    assert "sync" not in templates["bookings.html"].lower()
    assert "download" not in settings.lower()
    assert "Price draft" not in templates["documents.html"]

    # C-framework: click sound nahi bacha (spec-fix ke baad dobara pakka)
    assert "click:" not in js.split("var SOUNDS")[1].split("};")[0]
    assert "initClickSounds" not in js


def test_dashboard_login_ui_and_security_markup():
    """Login suraksha pack (2026-12-21): S-1 UI + rate limit + staff
    account ke markup/code saboot — file-level, DB nahi chahiye."""
    root = Path(__file__).resolve().parents[1]
    tpl_dir = root / "app" / "templates"
    templates = {p.name: p.read_text(encoding="utf-8") for p in tpl_dir.glob("*.html")}
    all_tpl = "\n".join(templates.values())
    login = templates["login.html"]
    settings = templates["settings.html"]
    js = (root / "app" / "static" / "dashboard-js.txt").read_text(encoding="utf-8")
    py = (root / "app" / "api" / "dashboard.py").read_text(encoding="utf-8")
    css = (root / "app" / "static" / "dashboard.css").read_text(encoding="utf-8")

    # S-1 UI: icons, eye (aria-pressed), remember, loading, autofocus
    assert "login.username_ph" in login
    assert "Username likho" in (root / "app" / "i18n.py").read_text(encoding="utf-8")
    assert 'placeholder="owner"' not in login
    # 2026-12-22 update: Q8 login redesign (ui-fix spec-v1.md Q8)
    # me fields par leading user/lock SVG icons jaan-boojh kar hain
    # — purana plain-input assert loginfix ka tha, Q8 ne supersede
    # kiya.
    # 2027-01-01 update: teesra icon forgot-password view ke
    # username/email field ka hai (login.html forgot-view) — kul 3.
    assert login.count('class="field-icon"') == 3
    assert 'id="forgot-view"' in login and "login.forgot_send" in login
    assert "/auth/forgot-password" in login
    assert "data-eye-toggle" in login and 'aria-pressed="false"' in login
    assert 'name="remember"' in login and "login.remember" in login
    assert "Signed in rakho" in (root / "app" / "i18n.py").read_text(encoding="utf-8")
    assert "data-login-btn" in login and "data-login-form" in login
    assert "autofocus" in login
    assert 'autocomplete="username"' in login and 'autocomplete="current-password"' in login
    assert 'name="next"' in login
    assert "login.session_expired" in login
    assert "Session khatam, dobara login karo" in (root / "app" / "i18n.py").read_text(encoding="utf-8")
    assert "field-error shake" in login
    assert "initLogin" in js and "Login ho raha hai" in js and "aria-busy" in js
    assert ".field-icon-wrap" in css and ".remember-row" in css
    # Login page par dashboard topbar nahi (preview S-1 standalone; 21 Dec loginfix)
    base_tpl = templates["base.html"]
    assert '{% if admin %}<header class="topbar">' in base_tpl
    assert "no-nav" in base_tpl and "body.no-nav" in css
    assert "dashboard.css?v=" in base_tpl  # cache-bust version
    # 21 Dec discountfix: approval card par % off, bada-discount warning
    # aur customer ke asal shabd (galat parse owner turant pakde)
    approvals_tpl = templates["approvals.html"]
    assert "appr-warn" in approvals_tpl and "appr-quote" in approvals_tpl
    assert "pct_off" in approvals_tpl and "high_discount" in py
    assert "customer_message" in approvals_tpl

    # List A login items nahi hain (fake button nahi banega)
    assert "Google" not in login and "Apple" not in login
    assert "Or continue" not in login
    assert "Email or phone" not in login
    # P13: "Naya setup shuru karo" signup link asal route hai
    # (Prakash ka demo exception) — fake nahi.
    assert "/dashboard/signup" in login
    assert "OTP" not in login

    # Rate limit + security log + timing dummy verify (code saboot)
    # Limiter ek hi jagah hai (app/api/auth.py) — dashboard wahi reuse
    # karta hai, apna alag counter nahi rakhta (21 Dec PC write).
    assert "from app.api.auth import" in py and "_login_failures" in py
    assert "LOGIN_LIMIT" in py and "_record_login_failure" in py
    assert "_reset_login_failures" in py and "rate_limit_counters" in py
    assert "_login_window_failures" not in py and "_LOGIN_MAX_FAILURES" not in py
    assert '"auth_failure"' in py and '"rate_limit"' in py
    assert "_DUMMY_PASSWORD_HASH" in py
    assert "minute baad dobara try karo" in py
    assert "last_login_at = datetime.now" in py
    assert "_cookie_secure" in py and "secure=_cookie_secure(request)" in py
    assert "ttl_minutes = 7 * 24 * 60 if remember else 60" in py
    assert "_safe_next" in py
    assert '@router.post("/logout")' in py and '@router.get("/logout")' not in py
    assert 'href="/dashboard/logout"' not in all_tpl
    assert 'action="/dashboard/logout"' in settings
    assert 'action="/dashboard/logout"' in templates["more.html"]

    # Dashboard access / Team login (Option B): form + routes + owner gate
    assert 'action="/dashboard/settings/team-logins"' in settings
    assert "/settings/team-logins/{account_id}/password" in py
    assert "/settings/team-logins/{account_id}/delete" in py
    assert "staff-account" not in py and "staff-account" not in settings
    assert 'role="staff"' in py
    assert "Dashboard access sirf owner sambhal sakta hai" in py
    assert "Approvals sirf owner kar sakta hai" in py
    # 2026-12-22 update: "Aakhri login" i18n key se aata hai
    # (settings.team_last_login) — template me key, shabd i18n me.
    assert "settings.team_last_login" in settings
    assert "Aakhri login" in (root / "app" / "i18n.py").read_text(encoding="utf-8")
    assert "Aakhri login" not in login
    assert "Apna hi access delete nahi kar sakte" in py
    assert "_TeamLoginCreate" in py and "IntegrityError" in py
    assert "team_login_created" in py and "team_login_deleted" in py
    assert "role_reject" in py
    # Role matrix: common server-side gate saare owner-only POSTs par
    assert py.count("_owner_gate(") >= 10
    for endpoint in (
        "/dashboard/settings/save",
        "/dashboard/settings/staff",
        "/dashboard/services/price",
        "/dashboard/services/toggle",
        "/dashboard/services/create",
        "/dashboard/documents/upload",
        "/dashboard/onboarding/type",
        "/dashboard/approvals/decide",
    ):
        assert endpoint in py, endpoint
    # Staff ko owner buttons nahi dikhte (UI sach) — wording i18n me hai
    assert "settings.staff_note" in settings
    services = templates["services.html"]
    assert "services.sub_staff" in services
    assert "badlav sirf owner kar sakta hai" in (root / "app" / "i18n.py").read_text(encoding="utf-8")
    assert "documents.owner_only" in templates["documents.html"]

    # Password change (apna) + sach line
    assert 'action="/dashboard/settings/password"' in settings
    assert '"/settings/password"' in py
    assert "Purana password galat hai" in py
    assert "settings.password_note" in settings


def test_dashboard_login_rate_limit_cookie_and_next(monkeypatch):
    """5 galat try ke baad 429 + security_events; cookie flags;
    remember TTL; next redirect sirf /dashboard ke andar; logout POST."""
    monkeypatch.setenv("APP_ENV", "production")
    engine, Session = _make_client(monkeypatch)
    try:
        # Production me cookie Secure hoti hai — http testserver par
        # httpx use bhejta hi nahi, har page login par redirect ho
        # jata hai. https base_url asal production jaisa vyavhaar hai.
        with TestClient(app, base_url="https://testserver") as client:
            async def _event_counts():
                async with Session() as s:
                    rows = (
                        await s.execute(
                            select(SecurityEvent.event_type, SecurityEvent.details)
                        )
                    ).all()
                    mine = [
                        r for r in rows
                        if (r.details or {}).get("endpoint") == "/dashboard/login"
                    ]
                    return (
                        sum(1 for r in mine if r.event_type == "auth_failure"),
                        sum(1 for r in mine if r.event_type == "rate_limit"),
                    )

            fails_before, limits_before = asyncio.run(_event_counts())

            # 5 galat koshish → 401, ek hi message (unknown user par bhi)
            for i in range(5):
                r = client.post(
                    "/dashboard/login",
                    data={"username": "owner", "password": "galat-password"},
                    follow_redirects=False,
                )
                assert r.status_code == 401, (i, r.status_code)
                assert "Password galat hai" in r.text
            # 6th koshish → 429, sahi password par bhi (limit pehle)
            r6 = client.post(
                "/dashboard/login",
                data={"username": "owner", "password": "demo-admin-pass-change-me"},
                follow_redirects=False,
            )
            assert r6.status_code == 429
            assert "minute baad dobara try karo" in r6.text

            fails_after, limits_after = asyncio.run(_event_counts())
            assert fails_after - fails_before >= 5
            assert limits_after - limits_before >= 1

            # Counter saaf karke sahi login — cookie flags + TTL
            async def _clear_counter():
                async with Session() as s:
                    await s.execute(
                        delete(RateLimitCounter).where(
                            RateLimitCounter.key.like("login:%")
                        )
                    )
                    await s.commit()

            asyncio.run(_clear_counter())

            import jwt as _pyjwt

            def _cookie_and_ttl(resp):
                header = resp.headers.get("set-cookie", "")
                token = client.cookies.get("access_token")
                payload = _pyjwt.decode(
                    token, options={"verify_signature": False}
                )
                return header, int(payload["exp"]) - int(payload["iat"])

            r_ok = client.post(
                "/dashboard/login",
                data={"username": "owner", "password": "demo-admin-pass-change-me"},
                follow_redirects=False,
            )
            assert r_ok.status_code == 303
            header, ttl = _cookie_and_ttl(r_ok)
            assert "httponly" in header.lower()
            assert "secure" in header.lower()  # APP_ENV=production
            assert "samesite=lax" in header.lower()
            assert "max-age" not in header.lower()  # session cookie
            assert ttl == 3600

            r_rem = client.post(
                "/dashboard/login",
                data={
                    "username": "owner",
                    "password": "demo-admin-pass-change-me",
                    "remember": "1",
                    "next": "/dashboard/bookings",
                },
                follow_redirects=False,
            )
            assert r_rem.status_code == 303
            assert r_rem.headers["location"] == "/dashboard/bookings"
            header, ttl = _cookie_and_ttl(r_rem)
            assert "max-age=604800" in header.lower()
            assert ttl == 7 * 24 * 3600

            # Open-redirect band: bahari next reject
            for evil in ("https://evil.com", "//evil.com", "/dashboardx"):
                r_evil = client.post(
                    "/dashboard/login",
                    data={
                        "username": "owner",
                        "password": "demo-admin-pass-change-me",
                        "next": evil,
                    },
                    follow_redirects=False,
                )
                assert r_evil.headers["location"] == "/dashboard", evil

            # Session khatam: nakli cookie ke saath page kholo.
            # Sirf set() se jar me do cookie ban jati hain (asal
            # Secure wali testserver domain par, nakli khaali domain
            # par) aur server asal wali dekh le to 200 aa jata hai —
            # pehle clear, phir sirf nakli (21 Dec testfix4).
            client.cookies.clear()
            client.cookies.set("access_token", "nakli-token")
            r_exp = client.get("/dashboard/bookings", follow_redirects=False)
            assert r_exp.status_code == 303
            assert "expired=1" in r_exp.headers["location"]
            assert "next=" in r_exp.headers["location"]
            r_login = client.get("/dashboard/login?expired=1")
            assert "Session khatam, dobara login karo" in r_login.text

            # Logout: GET par nahi, POST par hota hai
            _login(client)
            assert client.get("/dashboard/logout").status_code == 405
            r_out = client.post("/dashboard/logout", follow_redirects=False)
            assert r_out.status_code == 303
            r_after = client.get("/dashboard", follow_redirects=False)
            assert r_after.status_code == 303
            assert "/dashboard/login" in r_after.headers["location"]

            # last_login_at badla + Settings me dikhta hai, login par nahi
            async def _last_login():
                async with Session() as s:
                    row = (
                        await s.execute(
                            select(AdminUser).where(AdminUser.username == "owner")
                        )
                    ).scalar_one()
                    return row.last_login_at

            assert asyncio.run(_last_login()) is not None
            _login(client)
            assert "Aakhri login" in client.get("/dashboard/settings").text
            assert "Aakhri login" not in client.get("/dashboard/login").text
    finally:
        _cleanup_client(engine)


def test_dashboard_staff_account_and_password_change(monkeypatch):
    """Signup Option B: owner staff banata hai; duplicate reject; bina
    login nahi banta; staff login karta hai par staff-account/approval
    nahi; owner password reset; apna password badalna."""
    engine, Session = _make_client(monkeypatch)
    staff_username = f"staff-{uuid.uuid4().hex[:8]}"
    staff_password = "staff-pass-123"
    try:
        ids = asyncio.run(_seed_dashboard_rows(Session))
        with TestClient(app) as client:
            # Bina login staff account nahi banta
            r_anon = client.post(
                "/dashboard/settings/team-logins",
                data={
                    "username": staff_username,
                    "password": staff_password,
                    "password2": staff_password,
                },
                follow_redirects=False,
            )
            assert r_anon.status_code == 303
            assert "/dashboard/login" in r_anon.headers["location"]

            async def _staff_row():
                async with Session() as s:
                    return (
                        await s.execute(
                            select(AdminUser).where(
                                AdminUser.username == staff_username
                            )
                        )
                    ).scalar_one_or_none()

            assert asyncio.run(_staff_row()) is None

            _login(client)
            # Owner staff banata hai
            r_create = client.post(
                "/dashboard/settings/team-logins",
                data={
                    "username": staff_username,
                    "password": staff_password,
                    "password2": staff_password,
                },
                follow_redirects=True,
            )
            assert "Team login ban gaya" in r_create.text
            row = asyncio.run(_staff_row())
            assert row is not None and row.role == "staff"
            assert row.password_hash != staff_password  # hash, plain nahi

            # Duplicate username reject
            r_dup = client.post(
                "/dashboard/settings/team-logins",
                data={
                    "username": staff_username,
                    "password": staff_password,
                    "password2": staff_password,
                },
                follow_redirects=True,
            )
            assert "Ye username pehle se hai" in r_dup.text

            # Staff login karta hai, par staff-account nahi bana sakta
            with TestClient(app) as staff_client:
                r_staff_login = staff_client.post(
                    "/dashboard/login",
                    data={"username": staff_username, "password": staff_password},
                    follow_redirects=True,
                )
                assert r_staff_login.status_code == 200
                assert "Aaj ka Din" in r_staff_login.text
                r_staff_create = staff_client.post(
                    "/dashboard/settings/team-logins",
                    data={
                        "username": f"doosra-{uuid.uuid4().hex[:6]}",
                        "password": "doosra-pass-123",
                        "password2": "doosra-pass-123",
                    },
                    follow_redirects=False,
                )
                assert r_staff_create.status_code == 403
                assert "sirf owner" in r_staff_create.text
                # Staff approval decide nahi kar sakta (database.md §3.17)
                r_decide = staff_client.post(
                    f"/dashboard/approvals/{ids['approval_id']}/decide",
                    data={"decision": "approved"},
                    follow_redirects=False,
                )
                assert r_decide.status_code == 403
                assert "sirf owner" in r_decide.text

            async def _approval_status():
                async with Session() as s:
                    row = await s.get(Approval, ids["approval_id"])
                    return row.status

            assert asyncio.run(_approval_status()) != "approved"

            # Owner staff ka password badle: purana band, naya chale
            staff_id = asyncio.run(_staff_row()).id
            r_reset = client.post(
                f"/dashboard/settings/team-logins/{staff_id}/password",
                data={"password": "naya-staff-pass-1", "password2": "naya-staff-pass-1"},
                follow_redirects=True,
            )
            assert "password badal gaya" in r_reset.text
            with TestClient(app) as staff_client:
                r_old = staff_client.post(
                    "/dashboard/login",
                    data={"username": staff_username, "password": staff_password},
                    follow_redirects=False,
                )
                assert r_old.status_code == 401
                r_new = staff_client.post(
                    "/dashboard/login",
                    data={
                        "username": staff_username,
                        "password": "naya-staff-pass-1",
                    },
                    follow_redirects=True,
                )
                assert r_new.status_code == 200

            # Apna password: galat purana reject, sahi par badle, phir wapas
            r_wrong = client.post(
                "/dashboard/settings/password",
                data={
                    "current_password": "galat-purana",
                    "new_password": "owner-naya-pass-1",
                    "new_password2": "owner-naya-pass-1",
                },
                follow_redirects=True,
            )
            assert "Purana password galat hai" in r_wrong.text
            r_change = client.post(
                "/dashboard/settings/password",
                data={
                    "current_password": "demo-admin-pass-change-me",
                    "new_password": "owner-naya-pass-1",
                    "new_password2": "owner-naya-pass-1",
                },
                follow_redirects=True,
            )
            assert "Password badal gaya" in r_change.text
            r_back = client.post(
                "/dashboard/settings/password",
                data={
                    "current_password": "owner-naya-pass-1",
                    "new_password": "demo-admin-pass-change-me",
                    "new_password2": "demo-admin-pass-change-me",
                },
                follow_redirects=True,
            )
            assert "Password badal gaya" in r_back.text
    finally:
        async def _cleanup_staff():
            async with Session() as s:
                await s.execute(
                    delete(AdminUser).where(AdminUser.username == staff_username)
                )
                await s.commit()

        asyncio.run(_cleanup_staff())
        _cleanup_client(engine)


def test_dashboard_role_matrix_and_team_login_delete(monkeypatch):
    """Role matrix (api.md): staff owner-only POST par 403 paata hai,
    roz ka kaam (booking complete) kar sakta hai; business_id form se
    bhejne par bhi session wala business hi lagta hai; team login
    delete ke baad purana token bhi band; owner khud ko delete nahi
    kar sakta."""
    engine, Session = _make_client(monkeypatch)
    staff_username = f"role-{uuid.uuid4().hex[:8]}"
    ids: dict = {}
    service_id = None
    original_price = None
    try:
        ids = asyncio.run(_seed_dashboard_rows(Session))
        with TestClient(app) as client:
            _login(client)
            r_create = client.post(
                "/dashboard/settings/team-logins",
                data={
                    "username": staff_username,
                    "password": "role-pass-123",
                    "password2": "role-pass-123",
                },
                follow_redirects=True,
            )
            assert "Team login ban gaya" in r_create.text

            async def _staff_id():
                async with Session() as s:
                    row = (
                        await s.execute(
                            select(AdminUser).where(
                                AdminUser.username == staff_username
                            )
                        )
                    ).scalar_one()
                    return row.id

            staff_id = asyncio.run(_staff_id())

            # Pakki service (naam se Haircut) — bina order ke
            # "pehli service" har run me badal sakti hai aur price
            # badlav kisi bhi service par lag sakta hai.
            async def _service():
                async with Session() as s:
                    row = (
                        await s.execute(
                            select(Service).where(
                                Service.business_id == ids["business_id"],
                                Service.name == "Haircut",
                            )
                        )
                    ).scalar_one()
                    return row.id, row.price_inr

            service_id, original_price = asyncio.run(_service())

            # business_id form se bhejo — kaam phir bhi apne business par
            r_price = client.post(
                f"/dashboard/services/{service_id}/price",
                data={"price_inr": "650", "business_id": "999999"},
                follow_redirects=False,
            )
            assert r_price.status_code == 303

            async def _price():
                async with Session() as s:
                    row = await s.get(Service, service_id)
                    return str(row.price_inr)

            assert asyncio.run(_price()).startswith("650")

            with TestClient(app) as staff_client:
                staff_client.post(
                    "/dashboard/login",
                    data={"username": staff_username, "password": "role-pass-123"},
                    follow_redirects=True,
                )
                # Owner-only POSTs par 403
                r_settings = staff_client.post(
                    "/dashboard/settings/save",
                    data={"name": "Badla Naam"},
                    follow_redirects=False,
                )
                assert r_settings.status_code == 403
                r_svc = staff_client.post(
                    f"/dashboard/services/{service_id}/price",
                    data={"price_inr": "1"},
                    follow_redirects=False,
                )
                assert r_svc.status_code == 403
                assert asyncio.run(_price()).startswith("650")  # price nahi badla
                r_new_svc = staff_client.post(
                    "/dashboard/services/create",
                    data={"name": "Chori Service", "price_inr": "10"},
                    follow_redirects=False,
                )
                assert r_new_svc.status_code == 403
                r_doc = staff_client.post(
                    "/dashboard/documents/upload",
                    data={"kind": "policy"},
                    files={"file": ("x.pdf", b"%PDF-1.4 test", "application/pdf")},
                    follow_redirects=False,
                )
                assert r_doc.status_code == 403
                r_onb = staff_client.post(
                    "/dashboard/onboarding/type",
                    data={"biz_type": "kirana"},
                    follow_redirects=False,
                )
                assert r_onb.status_code == 403
                r_stylist = staff_client.post(
                    "/dashboard/settings/staff",
                    data={"name": "Chori Staff"},
                    follow_redirects=False,
                )
                assert r_stylist.status_code == 403
                # Role-reject security_events me log hua
                async def _rejects():
                    async with Session() as s:
                        rows = (
                            await s.execute(select(SecurityEvent.details))
                        ).scalars().all()
                        return sum(
                            1
                            for d in rows
                            if (d or {}).get("action") == "role_reject"
                        )

                assert asyncio.run(_rejects()) >= 5
                # Roz ka kaam: booking complete staff kar sakta hai.
                # Seed booking future hai — Audit2-18 niyam se samay
                # se pehle Done block hoga (status confirmed rahega),
                # beet chuki booking par staff ka Done asal me lagega.
                async def _appt_status():
                    async with Session() as s:
                        row = await s.get(Appointment, ids["appointment_id"])
                        return row.status

                r_future = staff_client.post(
                    f"/dashboard/bookings/{ids["appointment_id"]}/status",
                    data={"status": "completed"},
                    follow_redirects=False,
                )
                assert r_future.status_code == 303
                assert "samay+se+pehle" in r_future.headers["location"]
                assert asyncio.run(_appt_status()) == "confirmed"

                asyncio.run(
                    _move_appointment_to_past(Session, ids["appointment_id"])
                )
                r_book = staff_client.post(
                    f"/dashboard/bookings/{ids["appointment_id"]}/status",
                    data={"status": "completed"},
                    follow_redirects=False,
                )
                assert r_book.status_code == 303
                assert asyncio.run(_appt_status()) == "completed"
                # Staff ko owner buttons nahi dikhte — P9b gate use
                # home par owner-only err ke saath wapas bhejta hai.
                settings_text = staff_client.get("/dashboard/settings").text
                assert "Badlav save karo" not in settings_text
                assert "Ye page sirf owner ke liye hai" in settings_text
                services_text = staff_client.get("/dashboard/services").text
                assert "data-price-toggle" not in services_text

                # Owner staff ka access hataye — purana token turant band
                r_del = client.post(
                    f"/dashboard/settings/team-logins/{staff_id}/delete",
                    follow_redirects=True,
                )
                assert "Dashboard access hata diya gaya" in r_del.text
                r_after = staff_client.get("/dashboard", follow_redirects=False)
                assert r_after.status_code == 303
                assert "/dashboard/login" in r_after.headers["location"]

            # Owner khud ko delete nahi kar sakta
            async def _owner_id():
                async with Session() as s:
                    row = (
                        await s.execute(
                            select(AdminUser).where(AdminUser.username == "owner")
                        )
                    ).scalar_one()
                    return row.id

            r_self = client.post(
                f"/dashboard/settings/team-logins/{asyncio.run(_owner_id())}/delete",
                follow_redirects=True,
            )
            assert "Apna hi access delete nahi kar sakte" in r_self.text
            assert asyncio.run(_owner_id()) is not None

            # Delete ka security event log hua
            async def _deleted_events():
                async with Session() as s:
                    rows = (
                        await s.execute(select(SecurityEvent.details))
                    ).scalars().all()
                    return sum(
                        1
                        for d in rows
                        if (d or {}).get("action") == "team_login_deleted"
                    )

            assert asyncio.run(_deleted_events()) >= 1
    finally:
        # Price wapas: is test ne Haircut ka price 650 kiya tha —
        # restore na ho to aage ke saare tests galat price par
        # chalte hain (21 Dec ke 33 fails ki jad yahi thi).
        if service_id is not None and original_price is not None:
            async def _restore_price():
                async with Session() as s:
                    row = await s.get(Service, service_id)
                    if row is not None:
                        row.price_inr = original_price
                        await s.commit()

            asyncio.run(_restore_price())
        if ids:
            asyncio.run(_cleanup_rows(Session, ids))

        async def _cleanup_staff():
            async with Session() as s:
                await s.execute(
                    delete(AdminUser).where(AdminUser.username == staff_username)
                )
                await s.commit()

        asyncio.run(_cleanup_staff())
        _cleanup_client(engine)


# ------------------------------------------------ F-5 Test-chat isolation


def test_dashboard_f5_testchat_isolation_file_asserts():
    """F-5 (audit C-23): test chat ki booking/order/lead dashboard ke
    numbers/lists/sounds me nahi ginni chahiye.

    File asserts: testchat.py marker ek hi jagah defined hai;
    dashboard.py har business query par F-5 filter lagata hai
    (real_customer 10, Conversation.is_test 13, notin_ 15;
    WS-C me inbound-sach, failed-jobs aur chat-fail queries bhi F-5
    scope me aayi; 2026-12-22 delta-q60 ki nayi queries — unread
    booking dates, approvals history, Report top-services/upcoming
    — bhi F-5 filter ke saath aayi, isliye ginati badhi, isolation
    kamzor nahi hua);
    usage_log (kharcha) jaan-bujh kar filter nahi hota — test chat ka
    LLM kharcha asli kharcha hai.
    """
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    testchat = (root / "app" / "services" / "testchat.py").read_text(encoding="utf-8")
    py = (root / "app" / "api" / "dashboard.py").read_text(encoding="utf-8")

    # Marker ek hi jagah, teeno helpers maujud
    assert 'TEST_WA_PREFIX = "test_admin_"' in testchat
    assert "def test_wa_id(" in testchat
    assert "def real_customer(" in testchat
    assert "def test_customer_ids(" in testchat
    assert "Customer.wa_id.notlike" in testchat
    assert "Customer.wa_id.like" in testchat

    # Dashboard shared marker use karta hai (drift nahi)
    assert "from app.services.testchat import real_customer, test_customer_ids" in py

    # Har group ka filter sahi ginati me. Audit-fix (28 Dec):
    # is_test ginati 12 se 13 aur real_customer 9 se 10 hui —
    # nayi queries (leads total count samet) bhi F-5 filter ke
    # saath aayi hain, isolation kamzor nahi hua. Ginati ghate to
    # test laal hoga (filter hata = pakda jayega).
    assert py.count("real_customer()") == 10
    assert py.count("Conversation.is_test.is_not(True)") == 13
    assert py.count("notin_(test_customer_ids())") == 15
    assert py.count("# F-5") == 37

    # Sound wale raaste bhi band hain: test booking se ding nahi,
    # test message se pop nahi, test lead se alert nahi
    assert "Appointment.customer_id.notin_(test_customer_ids())" in py
    assert "Order.customer_id.notin_(test_customer_ids())" in py
    assert "test chat par pop nahi" in py

    # Kharcha (usage_log) filter NAHI hota — koi UsageLog line F-5 nahi
    for line in py.splitlines():
        if "UsageLog" in line:
            assert "test_customer_ids" not in line
            assert "real_customer" not in line


def test_dashboard_f5_test_customer_numbers_me_nahi_ginta(monkeypatch):
    """F-5 DB proof: test_admin_* customer ki booking/order/lead/
    approval/handoff dashboard numbers me nahi ginti; asal customer
    ki ginti hai. Test booking DB me banti hai (engine wahi hai),
    sirf dashboard use nahi dikhata.
    """
    from zoneinfo import ZoneInfo

    engine, Session = _make_client(monkeypatch)
    ids: dict = {}
    extra_customer_ids: list[int] = []
    try:
        with TestClient(app) as client:
            ids = asyncio.run(_seed_dashboard_rows(Session))
            _login(client)
            before = client.get("/dashboard/api/live-counts").json()
            assert before["ok"] is True

            async def _seed_test_rows() -> dict:
                async with Session() as s:
                    biz = await s.get(Business, ids["business_id"])
                    svc = (
                        await s.execute(
                            select(Service).where(
                                Service.business_id == biz.id, Service.name == "Haircut"
                            )
                        )
                    ).scalar_one()
                    staff = (
                        await s.execute(
                            select(Staff).where(Staff.business_id == biz.id).order_by(Staff.id)
                        )
                    ).scalars().first()
                    tag = uuid.uuid4().hex[:8]
                    tcust = Customer(
                        business_id=biz.id,
                        wa_id="test_admin_424242",
                        name="Admin Test Chat",
                    )
                    s.add(tcust)
                    await s.flush()
                    now = datetime.now(timezone.utc)
                    start = now + timedelta(hours=3)
                    # Seed booking/purani bookings se takrao na ho.
                    for _ in range(72):
                        clash = (
                            await s.execute(
                                select(Appointment.id).where(
                                    Appointment.staff_id == staff.id,
                                    Appointment.status == "confirmed",
                                    Appointment.starts_at < start + timedelta(minutes=30),
                                    Appointment.ends_at > start,
                                )
                            )
                        ).scalars().first()
                        if clash is None:
                            break
                        start += timedelta(hours=1)
                    tappt = Appointment(
                        business_id=biz.id,
                        customer_id=tcust.id,
                        service_id=svc.id,
                        staff_id=staff.id,
                        starts_at=start,
                        ends_at=start + timedelta(minutes=30),
                        status="confirmed",
                        idempotency_key=f"f5test_{tag}",
                    )
                    s.add(tappt)
                    torder = Order(
                        business_id=biz.id,
                        customer_id=tcust.id,
                        total_inr=Decimal("500.00"),
                        status="confirmed",
                        idempotency_key=f"f5order_{tag}",
                    )
                    s.add(torder)
                    s.add(Lead(customer_id=tcust.id, interest="Keratin", score="hot", stage="new"))
                    tconv = Conversation(
                        customer_id=tcust.id, status="human", is_test=True, last_inbound_at=now
                    )
                    s.add(tconv)
                    await s.flush()
                    s.add(
                        Approval(
                            conversation_id=tconv.id,
                            action={"type": "discount", "amount_inr": "100"},
                            status="pending",
                            expires_at=now + timedelta(hours=24),
                        )
                    )
                    s.add(
                        Handoff(
                            conversation_id=tconv.id,
                            reason="complaint",
                            summary="F5 test handoff",
                            status="open",
                        )
                    )
                    await s.commit()
                    return {
                        "customer_id": tcust.id,
                        "appointment_id": tappt.id,
                        "starts_at": start,
                    }

            tinfo = asyncio.run(_seed_test_rows())
            extra_customer_ids.append(tinfo["customer_id"])

            after = client.get("/dashboard/api/live-counts").json()
            for key in (
                "bookings_today",
                "orders_today",
                "pending_approvals",
                "open_handoffs",
                "latest_booking_id",
                "latest_order_id",
                "latest_approval_id",
                "latest_handoff_id",
                "latest_lead_id",
            ):
                assert after[key] == before[key], f"F-5 leak: {key} badal gaya"

            # Bookings page par test row nahi, asal row hai
            sel = tinfo["starts_at"].astimezone(ZoneInfo("Asia/Kolkata")).date().isoformat()
            page = client.get(f"/dashboard/bookings?date_q={sel}")
            assert page.status_code == 200
            assert "Admin Test Chat" not in page.text

            # Asal customer ki nayi booking ginni chahiye
            async def _seed_real_appt() -> int:
                async with Session() as s:
                    biz = await s.get(Business, ids["business_id"])
                    svc = (
                        await s.execute(
                            select(Service).where(
                                Service.business_id == biz.id, Service.name == "Haircut"
                            )
                        )
                    ).scalar_one()
                    staff = (
                        await s.execute(
                            select(Staff).where(Staff.business_id == biz.id).order_by(Staff.id)
                        )
                    ).scalars().first()
                    tag = uuid.uuid4().hex[:8]
                    rcust = Customer(
                        business_id=biz.id, wa_id=f"f5real_{tag}", name=f"F5 Real {tag}"
                    )
                    s.add(rcust)
                    await s.flush()
                    start = datetime.now(timezone.utc) + timedelta(hours=4)
                    # Baaki do seed inserts jaisa hi clash-loop — bina
                    # iske purani confirmed booking se ExclusionViolation.
                    for _ in range(72):
                        clash = (
                            await s.execute(
                                select(Appointment.id).where(
                                    Appointment.staff_id == staff.id,
                                    Appointment.status == "confirmed",
                                    Appointment.starts_at < start + timedelta(minutes=30),
                                    Appointment.ends_at > start,
                                )
                            )
                        ).scalars().first()
                        if clash is None:
                            break
                        start += timedelta(hours=1)
                    rappt = Appointment(
                        business_id=biz.id,
                        customer_id=rcust.id,
                        service_id=svc.id,
                        staff_id=staff.id,
                        starts_at=start,
                        ends_at=start + timedelta(minutes=30),
                        status="confirmed",
                        idempotency_key=f"f5real_{tag}",
                    )
                    s.add(rappt)
                    await s.commit()
                    extra_customer_ids.append(rcust.id)
                    return rappt.id

            real_appt_id = asyncio.run(_seed_real_appt())
            final = client.get("/dashboard/api/live-counts").json()
            assert final["latest_booking_id"] == real_appt_id
            assert final["bookings_today"] >= before["bookings_today"]
    finally:
        async def _cleanup_extra():
            async with Session() as s:
                for cid in extra_customer_ids:
                    c = await s.get(Customer, cid)
                    if c:
                        await s.delete(c)
                await s.commit()

        if extra_customer_ids:
            asyncio.run(_cleanup_extra())
        if ids:
            asyncio.run(_cleanup_rows(Session, ids))
        _cleanup_client(engine)


# ------------------------------------------------ WS-C (2026-12-21): dashboard-sach + surfaces
# #9 report note, #10 login generic, #16 template text sach,
# #4 Connected health, #15 failed jobs, #5 delivery badge + retry,
# #18 Free display, #19 surfaces (no-show, band din, breaks,
# reschedule, go-live checklist, booking settings).


async def _make_second_business(Session) -> dict:
    """Alag business + owner login — inbound/failed jaisi sthiti demo
    business ke purane data se alag saaf test hoti hai."""
    from pwdlib import PasswordHash

    tag = uuid.uuid4().hex[:8]
    info = {
        "username": f"wsc-owner-{tag}",
        "password": "wsc-pass-12345",
        "name": f"WSC Test Biz {tag}",
        # 2026-12-22: asal Number ID ank hota hai; Q63 effective-ID
        # rule (delta-q60 spec §15) non-digit ID ko env par gira
        # deta hai — test env par nirbhar na ho isliye digit ID.
        "wa_phone_number_id": f"91{int(tag, 16) % 10**10:010d}",
    }
    async with Session() as s:
        biz = Business(
            name=info["name"],
            type="salon",
            timezone="Asia/Kolkata",
            wa_phone_number_id=info["wa_phone_number_id"],
            owner_wa_id=f"wsc_owner_{tag}",
            opening_hours={},
            settings={},
            onboarding_status="pending",
        )
        s.add(biz)
        await s.flush()
        s.add(
            AdminUser(
                business_id=biz.id,
                username=info["username"],
                password_hash=PasswordHash.recommended().hash(info["password"]),
                role="owner",
            )
        )
        await s.commit()
        info["business_id"] = biz.id
    return info


async def _delete_business(Session, business_id: int) -> None:
    async with Session() as s:
        biz = await s.get(Business, business_id)
        if biz:
            await s.delete(biz)  # cascade: admin_users/customers/…
        await s.commit()


def _login_as(client: TestClient, username: str, password: str) -> None:
    # User badalte samay purani cookie saaf — warna jar me do token
    # pad jate hain aur server kaunsa dekhega ye order par nirbhar
    # ho jata hai (21 Dec testfix4, _login wala hi kaaran).
    client.cookies.clear()
    resp = client.post(
        "/dashboard/login",
        data={"username": username, "password": password},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert "Aaj ka Din" in resp.text
    assert "Admin Login" not in resp.text


async def _add_inbound_message(Session, business_id: int) -> int:
    async with Session() as s:
        tag = uuid.uuid4().hex[:8]
        cust = Customer(business_id=business_id, wa_id=f"wsc_cust_{tag}", name=f"WSC Cust {tag}")
        s.add(cust)
        await s.flush()
        now = datetime.now(timezone.utc)
        conv = Conversation(customer_id=cust.id, status="bot", is_test=False, last_inbound_at=now)
        s.add(conv)
        await s.flush()
        msg = Message(conversation_id=conv.id, direction="in", type="text", body="Namaste")
        s.add(msg)
        await s.commit()
        return cust.id


def test_dashboard_report_range_note_62din(monkeypatch):
    """#9: 62 din se bada range ho to note dikhe (chart pehle 62 din
    dikhata hai — code ka asal clamp); chhote range par note nahi."""
    from zoneinfo import ZoneInfo

    engine, Session = _make_client(monkeypatch)
    try:
        with TestClient(app) as client:
            _login(client)
            today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
            big = client.get(
                f"/dashboard/report?date_from={(today - timedelta(days=89)).isoformat()}&date_to={today.isoformat()}"
            )
            assert big.status_code == 200
            assert "max 62 din" in big.text
            assert "pehle 62 din dikh rahe hain" in big.text

            small = client.get(
                f"/dashboard/report?date_from={(today - timedelta(days=29)).isoformat()}&date_to={today.isoformat()}"
            )
            assert small.status_code == 200
            assert "max 62 din" not in small.text
    finally:
        _cleanup_client(engine)


def test_dashboard_approval_window_tail_sach(monkeypatch):
    """#16: 24h window band ho to decide ka jawab sach bole —
    message gaya hi nahi, template-queue ka jhootha vaada nahi."""
    engine, Session = _make_client(monkeypatch)
    ids = asyncio.run(_seed_dashboard_rows(Session))
    try:
        async def _close_window():
            async with Session() as s:
                conv = await s.get(Conversation, ids["conversation_id"])
                conv.last_inbound_at = datetime.now(timezone.utc) - timedelta(hours=48)
                await s.commit()

        asyncio.run(_close_window())
        with TestClient(app) as client:
            _login(client)
            resp = client.post(
                f"/dashboard/approvals/{ids['approval_id']}/decide",
                data={"decision": "approved"},
                headers={"X-Requested-With": "fetch"},
                follow_redirects=False,
            )
            assert resp.status_code == 200
            message = resp.json()["message"]
            assert "message nahi gaya" in message
            assert "customer ko WhatsApp par alag se bata dein" in message
            assert "template ka intezaar" not in message
    finally:
        asyncio.run(_cleanup_rows(Session, ids))
        _cleanup_client(engine)


def test_dashboard_wa_connected_setup_pending_to_connected(monkeypatch):
    """#4: number ID set + inbound nahi → Setup pending; pehla asal
    inbound aate hi Connected + aakhri message ka samay."""
    engine, Session = _make_client(monkeypatch)
    info = asyncio.run(_make_second_business(Session))
    try:
        with TestClient(app) as client:
            _login_as(client, info["username"], info["password"])
            before = client.get("/dashboard/settings")
            assert before.status_code == 200
            # 2026-12-22 update: teen sach states (delta-q60 spec
            # §7 + Q63 §15) — ID hai, inbound nahi to partial:
            # title "WhatsApp number", badge "Setup aadha hai",
            # sub me pehla message baki hone ka sach.
            assert "Setup aadha hai" in before.text
            assert "pehla customer message baki hai" in before.text
            assert "Connected</b>" not in before.text

            asyncio.run(_add_inbound_message(Session, info["business_id"]))
            after = client.get("/dashboard/settings")
            assert "Connected</b>" in after.text
            assert "Live</span>" in after.text
            assert "Aakhri customer message:" in after.text
            assert "Setup aadha hai" not in after.text
            assert "pehla customer message baki hai" not in after.text
    finally:
        asyncio.run(_delete_business(Session, info["business_id"]))
        _cleanup_client(engine)


def test_dashboard_failed_jobs_live_counts_home_settings(monkeypatch):
    """#15: failed job live-counts me gine, Home par strip, S-11
    (Settings) par count. Test customer ke failed jobs F-5 se bahar."""
    engine, Session = _make_client(monkeypatch)
    ids = asyncio.run(_seed_dashboard_rows(Session))
    extra_customer_ids: list[int] = []
    try:
        with TestClient(app) as client:
            _login(client)
            before = client.get("/dashboard/api/live-counts").json()["failed_jobs"]

            async def _add_failed_job(test_customer: bool) -> None:
                async with Session() as s:
                    tag = uuid.uuid4().hex[:8]
                    if test_customer:
                        cust = Customer(
                            business_id=ids["business_id"],
                            wa_id=f"test_admin_{tag}",
                            name="WSC Test Chat",
                        )
                        s.add(cust)
                        await s.flush()
                        extra_customer_ids.append(cust.id)
                        conv = Conversation(
                            customer_id=cust.id,
                            status="bot",
                            is_test=True,
                            last_inbound_at=datetime.now(timezone.utc),
                        )
                        s.add(conv)
                        await s.flush()
                        conv_id = conv.id
                    else:
                        conv_id = ids["conversation_id"]
                    msg = Message(
                        conversation_id=conv_id, direction="in", type="text", body="WSC fail test"
                    )
                    s.add(msg)
                    await s.flush()
                    s.add(Job(message_id=msg.id, status="failed", attempts=3, last_error="wsc test"))
                    await s.commit()

            asyncio.run(_add_failed_job(test_customer=False))
            after = client.get("/dashboard/api/live-counts").json()["failed_jobs"]
            assert after == before + 1

            home = client.get("/dashboard")
            assert "message fail hue hain — Settings dekhein" in home.text
            assert f'data-live="failed_jobs">{after}<' in home.text

            settings_page = client.get("/dashboard/settings")
            assert f"{after} message fail hue hain" in settings_page.text

            # F-5: test customer ka failed job owner ke number me nahi
            asyncio.run(_add_failed_job(test_customer=True))
            final = client.get("/dashboard/api/live-counts").json()["failed_jobs"]
            assert final == after
    finally:
        async def _cleanup_extra():
            async with Session() as s:
                for cid in extra_customer_ids:
                    c = await s.get(Customer, cid)
                    if c:
                        await s.delete(c)
                await s.commit()

        if extra_customer_ids:
            asyncio.run(_cleanup_extra())
        asyncio.run(_cleanup_rows(Session, ids))
        _cleanup_client(engine)


def test_dashboard_chat_failed_badge_and_retry(monkeypatch):
    """#5: failed outbound par badge (Chat + Handoff thread); retry
    POST nayi sent row banaye, purani row superseded ho (audit ke
    liye barkarar, dobara retry duplicate nahi bhejega), sender
    ko wahi body jaye."""
    engine, Session = _make_client(monkeypatch)
    ids = asyncio.run(_seed_dashboard_rows(Session))
    try:
        tag = uuid.uuid4().hex[:8]
        body = f"Retry wala message {tag}"

        async def _add_failed_out() -> int:
            async with Session() as s:
                msg = Message(
                    conversation_id=ids["conversation_id"],
                    direction="out",
                    type="text",
                    body=body,
                    status="failed",
                )
                s.add(msg)
                await s.commit()
                return msg.id

        failed_id = asyncio.run(_add_failed_out())
        with TestClient(app) as client:
            _login(client)
            chat = client.get("/dashboard/chat")
            assert chat.status_code == 200
            assert "Fail — customer ko nahi gaya" in chat.text
            assert f"/dashboard/chat/retry/{failed_id}" in chat.text

            handoffs = client.get("/dashboard/handoffs")
            assert "Fail — customer ko nahi gaya" in handoffs.text

            _FAKE_SENDER.texts.clear()
            resp = client.post(
                f"/dashboard/chat/retry/{failed_id}",
                data={"back": "chat"},
                follow_redirects=True,
            )
            assert resp.status_code == 200
            assert "Message dobara bhej diya" in resp.text
            assert any(t == body for _wa, t in _FAKE_SENDER.texts), _FAKE_SENDER.texts

            async def _rows():
                async with Session() as s:
                    rows = (
                        await s.execute(
                            select(Message).where(
                                Message.conversation_id == ids["conversation_id"],
                                Message.body == body,
                            )
                        )
                    ).scalars().all()
                    return {m.id: m.status for m in rows}

            rows = asyncio.run(_rows())
            # Purani row superseded: audit ke liye barkarar, par
            # dobara retry ka raasta band (duplicate rok).
            assert rows[failed_id] == "superseded"
            assert "sent" in rows.values()  # nayi row bani

            # Wahi retry dobara: customer ko duplicate nahi jayega.
            sent_before_dup = len(_FAKE_SENDER.texts)
            dup = client.post(
                f"/dashboard/chat/retry/{failed_id}",
                data={"back": "chat"},
                follow_redirects=True,
            )
            assert "Fail hua message nahi mila" in dup.text
            assert len(_FAKE_SENDER.texts) == sent_before_dup

            # Galat id: sender ko kuch nahi jata
            sent_before = len(_FAKE_SENDER.texts)
            bad = client.post(
                "/dashboard/chat/retry/999999999",
                data={"back": "chat"},
                follow_redirects=True,
            )
            assert "Fail hua message nahi mila" in bad.text
            assert len(_FAKE_SENDER.texts) == sent_before
    finally:
        asyncio.run(_cleanup_rows(Session, ids))
        _cleanup_client(engine)


def test_dashboard_free_service_display(monkeypatch):
    """#18: price 0 wali service list me Free dikhe (₹0 nahi), save
    par saaf sanket; negative price reject barkarar."""
    engine, Session = _make_client(monkeypatch)
    created_id = None
    try:
        tag = uuid.uuid4().hex[:8]
        name = f"WSC Free Service {tag}"
        with TestClient(app) as client:
            _login(client)
            resp = client.post(
                "/dashboard/services/create",
                data={"name": name, "price_inr": "0", "duration_min": "30"},
                follow_redirects=True,
            )
            assert resp.status_code == 200
            assert "Free service set ho gayi" in resp.text
            assert "<b>Free</b>" in resp.text
            assert name in resp.text

            async def _svc():
                async with Session() as s:
                    row = (
                        await s.execute(select(Service).where(Service.name == name))
                    ).scalar_one()
                    return row.id, row.price_inr

            created_id, price = asyncio.run(_svc())
            assert price == Decimal("0.00")

            bad = client.post(
                f"/dashboard/services/{created_id}/price",
                data={"price_inr": "-5"},
                follow_redirects=True,
            )
            assert "Price 0 se kam nahi hoga" in bad.text
            _id, price_after = asyncio.run(_svc())
            assert price_after == Decimal("0.00")
    finally:
        if created_id:
            async def _del():
                async with Session() as s:
                    row = await s.get(Service, created_id)
                    if row:
                        await s.delete(row)
                    await s.commit()

            asyncio.run(_del())
        _cleanup_client(engine)


def test_dashboard_no_show_and_reschedule(monkeypatch):
    """#19a+d: No-show button status badle; reschedule asal engine se
    time badle, beet gaya samay reject, galat id 404."""
    from zoneinfo import ZoneInfo

    engine, Session = _make_client(monkeypatch)
    ids = asyncio.run(_seed_dashboard_rows(Session))
    try:
        async def _candidate():
            async with Session() as s:
                appt = await s.get(Appointment, ids["appointment_id"])
                staff = await s.get(Staff, appt.staff_id)
                tz = ZoneInfo("Asia/Kolkata")
                base_day = appt.starts_at.astimezone(tz).date()
                day_keys = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
                wh = staff.working_hours or {}
                for delta in range(1, 10):
                    day = base_day + timedelta(days=delta)
                    window = wh.get(day_keys[day.weekday()])
                    open_raw = close_raw = None
                    if isinstance(window, (list, tuple)) and len(window) == 2:
                        open_raw, close_raw = window
                    elif isinstance(window, dict):
                        open_raw = window.get("open") or window.get("start")
                        close_raw = window.get("close") or window.get("end")
                    if not open_raw or not close_raw:
                        continue
                    oh, om = str(open_raw).split(":")[:2]
                    ch, cm = str(close_raw).split(":")[:2]
                    open_min = int(oh) * 60 + int(om)
                    close_min = int(ch) * 60 + int(cm)
                    cand_min = open_min + 120
                    if cand_min + 30 <= close_min:
                        return day, f"{cand_min // 60:02d}:{cand_min % 60:02d}"
                return None, None

        cand_date, cand_time = asyncio.run(_candidate())
        assert cand_date is not None, "staff ke khule din ka candidate nahi mila"

        with TestClient(app) as client:
            _login(client)
            page = client.get(f"/dashboard/bookings?date_q={cand_date.isoformat()}")
            assert page.status_code == 200

            # Seed booking clash par dinon aage ja sakti hai —
            # page usi ki asal date ka kholo, aaj/kal ka andaza
            # nahi (warna no_show button dikhega hi nahi).
            seed_day = ids["appointment_start"].astimezone(
                ZoneInfo("Asia/Kolkata")).date().isoformat()
            today_page = client.get(f"/dashboard/bookings?date_q={seed_day}")
            assert ids["customer_name"] in today_page.text
            assert 'value="no_show"' in today_page.text
            assert "Time badlo" in today_page.text
            assert f"/dashboard/bookings/{ids['appointment_id']}/reschedule" in today_page.text

            # Beet gaya samay reject, booking wahi rahe
            yesterday = (datetime.now(ZoneInfo("Asia/Kolkata")) - timedelta(days=1)).date().isoformat()
            past = client.post(
                f"/dashboard/bookings/{ids['appointment_id']}/reschedule",
                data={"new_date": yesterday, "new_time": "11:00"},
                follow_redirects=True,
            )
            assert "beet gaya hai" in past.text

            # Galat id 404 (dusre business ki booking bhi yahi paayegi)
            missing = client.post(
                "/dashboard/bookings/999999999/reschedule",
                data={"new_date": cand_date.isoformat(), "new_time": cand_time},
                follow_redirects=False,
            )
            assert missing.status_code == 404

            ok = client.post(
                f"/dashboard/bookings/{ids['appointment_id']}/reschedule",
                data={"new_date": cand_date.isoformat(), "new_time": cand_time},
                follow_redirects=True,
            )
            assert "Booking ka time badal gaya" in ok.text

            async def _appt_state():
                async with Session() as s:
                    a = await s.get(Appointment, ids["appointment_id"])
                    local = a.starts_at.astimezone(ZoneInfo("Asia/Kolkata"))
                    return local.date().isoformat(), local.strftime("%H:%M"), a.status

            got_date, got_time, _status = asyncio.run(_appt_state())
            assert (got_date, got_time) == (cand_date.isoformat(), cand_time)

            # No-show: reschedule ke baad booking future hai —
            # Audit2-18 niyam se samay se pehle No-show block hoga
            # (status confirmed rahega), beet chuki booking par
            # No-show asal me lagega.
            blocked = client.post(
                f"/dashboard/bookings/{ids['appointment_id']}/status",
                data={"status": "no_show", "date_q": cand_date.isoformat()},
                follow_redirects=True,
            )
            assert "samay se pehle" in blocked.text
            _d, _t, status_blocked = asyncio.run(_appt_state())
            assert status_blocked == "confirmed"

            past_start = asyncio.run(
                _move_appointment_to_past(Session, ids["appointment_id"])
            )
            past_day = past_start.astimezone(
                ZoneInfo("Asia/Kolkata")).date().isoformat()
            ns = client.post(
                f"/dashboard/bookings/{ids['appointment_id']}/status",
                data={"status": "no_show", "date_q": past_day},
                follow_redirects=True,
            )
            assert "no-show mark ho gayi" in ns.text
            _d, _t, status_after = asyncio.run(_appt_state())
            assert status_after == "no_show"
            day_page = client.get(f"/dashboard/bookings?date_q={past_day}")
            assert "No-show" in day_page.text
            assert ids["customer_name"] in day_page.text
    finally:
        asyncio.run(_cleanup_rows(Session, ids))
        _cleanup_client(engine)


def test_dashboard_closed_dates_and_booking_settings_preserve(monkeypatch):
    """#19b+f: band din add/remove; booking settings save par
    closed_dates + baaki settings keys barkarar (blob overwrite nahi)."""
    engine, Session = _make_client(monkeypatch)
    try:
        async def _biz_state():
            async with Session() as s:
                biz = (
                    await s.execute(select(Business).where(Business.wa_phone_number_id == "demo_salon_phone_id"))
                ).scalar_one()
                return biz.name, dict(biz.settings or {}), dict(biz.opening_hours or {})

        biz_name, settings_before, hours_before = asyncio.run(_biz_state())
        booking_before = dict(settings_before.get("booking") or {})
        # Audit-fix niyam: band din aaj se 2 saal ke andar ka ho
        # (2099 wali purani test date ab sahi reject hoti hai).
        # Isliye date aaj se 300 din aage, label bhi usi se.
        import calendar as _cal
        from datetime import date as _date

        _closed = _date.today() + timedelta(days=300)
        _closed_iso = _closed.isoformat()
        _closed_label = (
            f"{_closed.day} {_cal.month_name[_closed.month]} "
            f"{_closed.year}")
        with TestClient(app) as client:
            _login(client)
            add = client.post(
                "/dashboard/settings/closed-dates",
                data={"closed_date": _closed_iso},
                follow_redirects=True,
            )
            assert "Band din jud gaya" in add.text
            assert _closed_label in add.text

            # Booking settings save — baaki form asal values ke saath
            # (AI/notifications/hours badle bina sirf booking badle)
            _ai_before = settings_before.get("ai") or {}
            _notif_before = settings_before.get("notifications") or {}
            form_data = {
                "name": biz_name,
                "phone": settings_before.get("phone") or "",
                "address": settings_before.get("address") or "",
                "discount_limit_percent": str(_ai_before.get("discount_limit_percent", 10)),
                "language": _ai_before.get("language", "hinglish"),
                "min_lead_minutes": "45",
                "buffer_min": "15",
            }
            if _ai_before.get("enabled", True):
                form_data["ai_enabled"] = "1"
            for _k in ("voice", "photo", "reminder", "memory"):
                if _ai_before.get(_k, True):
                    form_data[_k] = "1"
            for _k in ("approval_alert", "lead_alert", "handoff_alert", "morning_report"):
                if _notif_before.get(_k, True):
                    form_data[_k] = "1"
            day_keys = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
            for key in day_keys:
                val = hours_before.get(key)
                if isinstance(val, (list, tuple)) and len(val) == 2:
                    form_data[f"open_{key}"] = val[0]
                    form_data[f"close_{key}"] = val[1]
                else:
                    form_data[f"closed_{key}"] = "1"
            save = client.post("/dashboard/settings/save", data=form_data, follow_redirects=True)
            assert "Settings save ho gayi" in save.text
            assert 'name="min_lead_minutes" value="45"' in save.text
            assert 'name="buffer_min" value="15"' in save.text

            _n, settings_after, _h = asyncio.run(_biz_state())
            booking = settings_after.get("booking") or {}
            assert booking.get("min_lead_minutes") == 45
            assert booking.get("buffer_min") == 15
            assert _closed_iso in (booking.get("closed_dates") or [])
            # Baaki keys barkarar: ai/notifications purane jaise
            assert (settings_after.get("ai") or {}).get("discount_limit_percent") == (
                (settings_before.get("ai") or {}).get("discount_limit_percent", 10)
            )

            bad = client.post(
                "/dashboard/settings/closed-dates",
                data={"closed_date": "galat-date"},
                follow_redirects=True,
            )
            assert "Band din ki date sahi chuno" in bad.text

            remove = client.post(
                "/dashboard/settings/closed-dates/remove",
                data={"closed_date": _closed_iso},
                follow_redirects=True,
            )
            assert "Band din hat gaya" in remove.text
            _n, settings_final, _h = asyncio.run(_biz_state())
            assert _closed_iso not in ((settings_final.get("booking") or {}).get("closed_dates") or [])
    finally:
        async def _restore():
            async with Session() as s:
                biz = (
                    await s.execute(select(Business).where(Business.wa_phone_number_id == "demo_salon_phone_id"))
                ).scalar_one()
                settings = dict(biz.settings or {})
                if booking_before:
                    settings["booking"] = booking_before
                else:
                    settings.pop("booking", None)
                biz.settings = settings
                await s.commit()

        asyncio.run(_restore())
        _cleanup_client(engine)


def test_dashboard_staff_breaks_editor(monkeypatch):
    """#19c: staff break working_hours["breaks"] me likhe, open/close
    barkarar; ulta time reject; khali save se break hate."""
    import json as _json

    engine, Session = _make_client(monkeypatch)
    try:
        async def _staff_state():
            async with Session() as s:
                biz = (
                    await s.execute(select(Business).where(Business.wa_phone_number_id == "demo_salon_phone_id"))
                ).scalar_one()
                staff = (
                    await s.execute(select(Staff).where(Staff.business_id == biz.id).order_by(Staff.id))
                ).scalars().first()
                return staff.id, _json.loads(_json.dumps(staff.working_hours or {}))

        staff_id, wh_before = asyncio.run(_staff_state())
        with TestClient(app) as client:
            _login(client)
            ok = client.post(
                f"/dashboard/settings/staff/{staff_id}/breaks",
                data={"break_start": "13:00", "break_end": "14:00"},
                follow_redirects=True,
            )
            assert "Break save ho gaya" in ok.text
            _id, wh_after = asyncio.run(_staff_state())
            assert wh_after.get("breaks") == [["13:00", "14:00"]]
            for key, val in wh_before.items():
                if key != "breaks":
                    assert wh_after.get(key) == val, f"working_hours[{key}] badal gaya"

            bad = client.post(
                f"/dashboard/settings/staff/{staff_id}/breaks",
                data={"break_start": "14:00", "break_end": "13:00"},
                follow_redirects=True,
            )
            assert "Break ka ant shuruaat se baad rakho" in bad.text
            _id, wh_bad = asyncio.run(_staff_state())
            assert wh_bad.get("breaks") == [["13:00", "14:00"]]

            clear = client.post(
                f"/dashboard/settings/staff/{staff_id}/breaks",
                data={"break_start": "", "break_end": ""},
                follow_redirects=True,
            )
            assert "Break hat gaya" in clear.text
            _id, wh_clear = asyncio.run(_staff_state())
            assert "breaks" not in wh_clear
    finally:
        async def _restore():
            async with Session() as s:
                staff = await s.get(Staff, staff_id)
                if staff:
                    staff.working_hours = wh_before
                    await s.commit()

        asyncio.run(_restore())
        _cleanup_client(engine)


def test_dashboard_go_live_checklist_db_ticks(monkeypatch):
    """#19e: go-live checklist ke tick DB sach par; template/production
    wale item note hain, jhootha tick nahi."""
    engine, Session = _make_client(monkeypatch)
    info = asyncio.run(_make_second_business(Session))
    try:
        with TestClient(app) as client:
            _login_as(client, info["username"], info["password"])
            page = client.get("/dashboard/onboarding")
            assert page.status_code == 200
            section = page.text[page.text.index("Go-live checklist"):]
            assert "WhatsApp number ID set hai" in section
            assert "Number ID set hai" in section
            assert "Abhi tak koi customer message nahi aaya" in section
            assert "Abhi price list upload nahi hui" in section
            assert "24h window ke bahar message ke liye Meta template approval chahiye" in section
            assert "Abhi test number par hai; asal number ke liye Meta business verification chahiye" in section
            assert "Baaki hai" in page.text

            asyncio.run(_add_inbound_message(Session, info["business_id"]))
            page2 = client.get("/dashboard/onboarding")
            section2 = page2.text[page2.text.index("Go-live checklist"):]
            assert "Pehla message" in section2 and "ko aaya" in section2
            assert "Abhi tak koi customer message nahi aaya" not in section2
            assert "Setup ho gaya" in page2.text
    finally:
        asyncio.run(_delete_business(Session, info["business_id"]))
        _cleanup_client(engine)


def test_dashboard_enginepack_wsc_file_asserts():
    """WS-C file saboot: har fix ka route/markup/text code me maujud."""
    root = Path(__file__).resolve().parents[1]
    py = (root / "app" / "api" / "dashboard.py").read_text(encoding="utf-8")
    tpl = {p.name: p.read_text(encoding="utf-8") for p in (root / "app" / "templates").glob("*.html")}
    js = (root / "app" / "static" / "dashboard-js.txt").read_text(encoding="utf-8")

    # #9 report note (clamp: pehle 62 din)
    assert "report_range_note" in py and "pehle 62 din dikh rahe hain" in py
    assert "report_range_note" in tpl["report.html"]
    # #10 login generic — business query branding se gayi
    assert '"business_name": "WhatsApp AI Employee OS"' in py
    assert "select(Business).order_by" not in py
    assert "Glow Studio Salon" not in tpl["base.html"].split("topbar")[1]
    # #16 template text sach
    assert "message nahi gaya — customer ko WhatsApp par alag se bata dein" in py
    # #4 Connected health
    assert "wa_setup_pending" in py
    # 2026-12-22 update: partial state ka sach settings.wa_partial_sub
    # se aata hai (delta-q60 spec §7 teen states + Q63 §15);
    # purani wa_setup_pending line template se gayi.
    assert "settings.wa_partial_sub" in tpl["settings.html"]
    assert "pehla customer message baki hai" in (root / "app" / "i18n.py").read_text(encoding="utf-8")
    assert "onboarding.step4_pending_badge" in tpl["onboarding.html"]
    assert 'Message.direction == "in"' in py
    # #15 failed jobs
    assert '"failed_jobs"' in py and "Job.status == \"failed\"" in py
    # 2026-12-22 update: Home failed-note i18n key se aata hai
    # (home.failed_note_post) — template me key, shabd i18n me.
    assert "home.failed_note_post" in tpl["home.html"]
    assert "message fail hue hain — Settings dekhein" in (root / "app" / "i18n.py").read_text(encoding="utf-8")
    assert "settings.failed_msgs" in tpl["settings.html"]
    assert "Fail hue message" in (root / "app" / "i18n.py").read_text(encoding="utf-8")
    assert "setLiveNumber('failed_jobs'" in js
    # #5 badge + retry
    assert '"/chat/retry/{message_id}"' in py
    assert "chat.failed_badge" in tpl["chat.html"]
    assert "Fail — customer ko nahi gaya" in (root / "app" / "i18n.py").read_text(encoding="utf-8")
    # 2026-12-22 update: handoffs fail badge i18n key se aata hai
    # (handoffs.fail_badge) — shabd i18n me upar pakka hai.
    assert "handoffs.fail_badge" in tpl["handoffs.html"]
    assert "chat.retry" in tpl["chat.html"]
    # #18 Free
    assert "effective_is_free" in py and "Free service set ho gayi" in py
    assert "{% if s.effective_is_free %}Free" in tpl["services.html"]
    # #19a no-show
    assert 'status == "no_show"' in py
    assert 'value="no_show"' in tpl["bookings.html"] and "bookings.no_show" in tpl["bookings.html"]
    # #19b band din
    assert '"/settings/closed-dates"' in py and '"/settings/closed-dates/remove"' in py
    # P1: "Khaas chhutti (tarikh)" — weekly band din se alag saaf shabd
    assert "settings.special_holiday" in tpl["settings.html"]
    assert "Khaas chhutti" in (root / "app" / "i18n.py").read_text(encoding="utf-8")
    # #19c breaks
    assert '"/settings/staff/{staff_id}/breaks"' in py
    assert 'hours["breaks"]' in py
    assert "settings.break_save" in tpl["settings.html"]
    # #19d reschedule
    assert '"/bookings/{appt_id}/reschedule"' in py
    assert "reschedule_appointment_detailed" in py
    assert "bookings.reschedule" in tpl["bookings.html"]
    # #19e checklist
    assert "onboarding.checklist_title" in tpl["onboarding.html"]
    assert "go_live_checklist" in py
    # #19f booking settings + contract shape
    assert 'name="min_lead_minutes"' in tpl["settings.html"]
    assert 'name="buffer_min"' in tpl["settings.html"]
    assert "BOOKING_SETTINGS_DEFAULTS" in py
    assert 'settings["booking"] = booking' in py
    assert '"closed_dates"' in py
    # Owner gates naye POSTs par
    for endpoint in (
        "/dashboard/bookings/reschedule",
        "/dashboard/settings/closed-dates",
        "/dashboard/settings/staff/breaks",
        "/dashboard/chat/retry",
    ):
        assert endpoint in py, endpoint
