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

from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.api.admin import get_admin_wa_sender
from app.config import get_settings
from app.db.connection import get_db
from app.db.models import (
    Appointment,
    Approval,
    Business,
    Conversation,
    Customer,
    Handoff,
    Lead,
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
    resp = client.post(
        "/dashboard/login",
        data={"username": "owner", "password": "demo-admin-pass-change-me"},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert "Aaj ka Din" in resp.text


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
        cust = Customer(business_id=biz.id, wa_id=f"m6d_{tag}", name=f"M6 Dash Customer {tag}")
        s.add(cust)
        await s.flush()
        ids["customer_id"] = cust.id
        ids["customer_name"] = cust.name

        now = datetime.now(timezone.utc)
        start = now + timedelta(hours=2)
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
            action={"type": "discount", "amount_inr": "800", "detail": "M6 test discount"},
            status="pending",
            expires_at=now + timedelta(hours=24),
        )
        s.add(approval)
        await s.flush()
        ids["approval_id"] = approval.id
        await s.commit()
    return ids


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
                assert resp.headers["location"] == "/dashboard/login"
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
            # Seeded appointment aaj ya kal ki date par dikhni chahiye
            found = ids["customer_name"] in bookings.text
            if not found:
                tomorrow = (datetime.now(timezone.utc) + timedelta(days=1)).date().isoformat()
                bookings2 = client.get(f"/dashboard/bookings?date_q={tomorrow}")
                found = ids["customer_name"] in bookings2.text
            assert found, "Seeded appointment S-3 par nahi dikhi"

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
            menu_start = more.text.index('<div class="menu-list">')
            menu_html = more.text[menu_start:]
            order_idx = [
                menu_html.index(x)
                for x in ["Services &amp; Price", "Documents", "Report", "Evals", "Handoff", "Test Chat", "Settings"]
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
                # Safai: purana price wapas (500)
                client.post(
                    f"/dashboard/services/{svc_id}/price",
                    data={"price_inr": str(original)},
                    follow_redirects=True,
                )
                _, restored = asyncio.run(_haircut())
                assert restored == original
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

            async def _pending():
                async with Session() as s:
                    from sqlalchemy import func as _f

                    return (
                        await s.execute(
                            select(_f.count(Approval.id))
                            .join(Conversation, Conversation.id == Approval.conversation_id)
                            .join(Customer, Customer.id == Conversation.customer_id)
                            .where(Customer.business_id == ids["business_id"], Approval.status == "pending")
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
    """S-1 branded login: card par business naam + avatar initials.

    Assert topbar ke BAAD wale hisse (login card) par hai — topbar me
    naam pehle se tha, card wali branding hi naya fix hai. Customer
    data phir bhi nahi (no-data-leak test upar hai).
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
            # Slice <main> se — topbar ka purana naam/avatar is jaanch ko
            # galti se pass na kar de; branding login card par chahiye.
            main_start = lp.text.index("<main") if "<main" in lp.text else lp.text.index("Admin Login")
            card = lp.text[main_start:]
            assert "Admin Login" in card
            assert biz_name in card
            initials = "".join(w[0] for w in biz_name.split() if w)[:2].upper()
            assert initials in card
            assert "avatar" in card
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
            # Seeded lead hot hai -> "Score 80" numeric + hot badge dono
            assert re.search(r"Score\D{0,40}80", leads.text), "Leads par numeric score nahi dikha"
            assert "hot" in leads.text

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

            async def _pending():
                async with Session() as s:
                    from sqlalchemy import func as _f

                    return (
                        await s.execute(
                            select(_f.count(Approval.id))
                            .join(Conversation, Conversation.id == Approval.conversation_id)
                            .join(Customer, Customer.id == Conversation.customer_id)
                            .where(Customer.business_id == ids["business_id"], Approval.status == "pending")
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

    # Demo animations: badge bounce, popIn, check-draw, shake
    assert "@keyframes bounceB" in css
    assert "@keyframes popIn" in css
    assert ".checksvg circle" in css
    assert "animation: shakeX var(--dur) ease 2" in css

    # S-11: demo ke 8 sound + click, demo wale naam
    for label in (
        "Nayi Booking", "Naya Message", "Success", "Approval Alert",
        "Handoff Alert", "Error", "Order / Payment", "Subah Report",
    ):
        assert label in settings_html
    assert 'data-sound-test="pop"' in settings_html
    assert settings_html.count("data-sound-test=") == 9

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
            ):
                assert key in data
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
