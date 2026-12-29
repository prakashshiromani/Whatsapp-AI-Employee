"""Step 7 dashboard tests (26 Dec 2026) — security page, delivery
tick, Settings Memory toggle.

Pure/template tests VM par chalte hain (koi DB/FastAPI import nahi).
DB tests sync wrapper style me hain (project me pytest-asyncio nahi —
async def test_ bilkul nahi) aur sirf local DB par chalte hain.

Contract jo ye tests bandhte hain:
- security_events owner-only page par dikhe, business_id session se,
  customer phone masked, hash/ip kabhi nahi.
- Chat page par outgoing message ki haalat messages.status se:
  bheja/pahuncha/padha/fail; failed+retry jaisa tha waisa.
- Memory toggle asal checkbox, settings['ai']['memory'] DB write,
  default OFF, owner-only (staff ko badge, POST par 403).
  Voice/Photo abhi bhi disabled (coming soon).
"""
from __future__ import annotations

import asyncio
import os
import uuid
from pathlib import Path
from urllib.parse import urlparse

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


# ---------- Pure: security label/detail/mask ----------

def test_security_sab_event_type_ka_label_aur_matlab_hai():
    from app.api.dashboard_step7 import (
        SECURITY_EVENT_TYPES,
        security_event_label_key,
        security_event_meaning_key,
    )
    from app.i18n import TRANSLATIONS, translate

    # DB check constraint ke 16 type — ek bhi chhoota to page par
    # key khud dikhegi, isliye ginati bhi bandhi hai.
    assert len(SECURITY_EVENT_TYPES) == 16
    for event_type in SECURITY_EVENT_TYPES:
        for key in (
            security_event_label_key(event_type),
            security_event_meaning_key(event_type),
        ):
            assert key in TRANSLATIONS, key
            for lang in ("hinglish", "english", "hindi"):
                text = translate(lang, key)
                assert text and text != key, (lang, key)


def test_security_detail_sirf_whitelist_hash_ip_kabhi_nahi():
    from app.api.dashboard_step7 import security_detail_line

    line = security_detail_line(
        {
            "endpoint": "/dashboard/settings/save",
            "action": "role_reject",
            "username_hash": "abc123hashvalue",
            "ip": "203.0.113.9",
            "token": "gupt-token",
        },
        "hinglish",
    )
    assert "/dashboard/settings/save" in line
    assert "role_reject" in line
    assert "abc123hashvalue" not in line
    assert "203.0.113.9" not in line
    assert "gupt-token" not in line
    # Whitelist key hi na ho to khaali line — jhoothi detail nahi.
    assert security_detail_line({"username_hash": "x"}, "hinglish") == ""
    assert security_detail_line(None, "hinglish") == ""
    assert security_detail_line("galat", "hinglish") == ""


def test_security_detail_phone_jaisa_number_masked():
    from app.api.dashboard_step7 import customer_label, security_detail_line

    line = security_detail_line(
        {"filename": "price-919876543210.pdf", "invented": ["₹999"]},
        "hinglish",
    )
    assert "919876543210" not in line
    assert "***3210" in line
    assert "₹999" in line
    # Customer pehchan: naam + masked, ya sirf masked. Poora kabhi nahi.
    assert customer_label("Ramesh", "919876543210") == "Ramesh (***3210)"
    assert customer_label(None, "919876543210") == "***3210"
    assert customer_label("", "") == "***"


def test_security_severity_badge_aur_filter():
    from app.api.dashboard_step7 import (
        normalize_severity_filter,
        severity_badge_class,
        severity_label_key,
    )
    from app.i18n import translate

    assert severity_badge_class("high") == "cancel"
    assert severity_badge_class("medium") == "pend"
    assert severity_badge_class("low") == "cold"
    assert severity_badge_class("anjaan") == "cold"
    assert translate("hinglish", severity_label_key("high")) == "Gambheer"
    assert normalize_severity_filter("high") == "high"
    assert normalize_severity_filter(" HIGH ") == "high"
    assert normalize_severity_filter("sab-kuch") == "all"
    assert normalize_severity_filter(None) == "all"
    assert normalize_severity_filter("'; DROP TABLE") == "all"


# ---------- Pure: delivery tick ----------

def test_delivery_status_ke_chaar_haal_aur_unknown():
    from app.api.dashboard_step7 import delivery_status_view
    from app.i18n import translate

    cases = {
        "sent": ("Bheja", "cold", "✓"),
        "delivered": ("Pahuncha", "hand", "✓✓"),
        "read": ("Padha", "ok", "✓✓"),
        "failed": ("Fail", "cancel", "✕"),
    }
    for status, (label, badge, ticks) in cases.items():
        key, got_badge, got_ticks = delivery_status_view(status)
        assert translate("hinglish", key) == label, status
        assert got_badge == badge, status
        assert got_ticks == ticks, status
    # Status khaali/anjaan: andaza nahi, "pata nahi".
    for status in (None, "", "queued"):
        key, badge, ticks = delivery_status_view(status)
        assert translate("hinglish", key) == "Haalat pata nahi"
        assert ticks == ""


# ---------- Pure: memory toggle contract ----------

def test_memory_default_off_owner_chalu_kare_tabhi_on():
    from app.api.dashboard_step7 import memory_enabled_from_settings

    assert memory_enabled_from_settings(None) is False
    assert memory_enabled_from_settings({}) is False
    assert memory_enabled_from_settings({"ai": {}}) is False
    assert memory_enabled_from_settings({"ai": {"memory": False}}) is False
    assert memory_enabled_from_settings({"ai": {"memory": True}}) is True
    assert memory_enabled_from_settings({"ai": "galat"}) is False
    assert memory_enabled_from_settings("galat") is False


def test_settings_memory_asal_checkbox_voice_photo_asal_toggle():
    html = _read("app/templates/settings.html")
    # Memory: asal checkbox, hidden preserve-field gaya, disabled nahi.
    assert 'name="memory" value="1"' in html
    assert '<input type="hidden" name="memory"' not in html
    at = html.index('name="memory"')
    tag = html[html.rindex("<input", 0, at):html.index(">", at)]
    assert "disabled" not in tag
    # Owner-only pattern reminder jaisa: staff ko badge.
    assert "is_owner" in html[max(0, at - 200):at]
    assert "ai.memory" in html[at:at + 400]
    # Coming-soon section gaya: koi jhootha disabled claim nahi.
    assert "coming-soon-head" not in html
    assert "set-row is-coming" not in html
    # Voice/Photo bhi asal owner toggle hain (audit-fix):
    # hidden preserve-field nahi, checkbox disabled nahi,
    # ai.voice/ai.photo se bandha hai.
    for name in ("voice", "photo"):
        assert f'<input type="hidden" name="{name}"' not in html
        vat = html.index(f'name="{name}" value="1"')
        tag = html[html.rindex("<input", 0, vat):html.index(">", vat)]
        assert "disabled" not in tag, name
        assert "is_owner" in html[max(0, vat - 200):vat], name
        assert f"ai.{name}" in html[vat:vat + 400], name
    # Purana stale text gaya.
    i18n = _read("app/i18n.py")
    assert "Step 4 me judegi" not in i18n
    assert "not connected to the bot yet" not in i18n


def test_dashboard_route_aur_template_bandhe_hain():
    py = _read("app/api/dashboard.py")
    # Security route owner page gate + session business_id ke saath.
    assert '@router.get("/security"' in py
    at = py.index('@router.get("/security"')
    seg = py[at:py.index("\n@router", at + 10)]
    assert "_owner_page_gate" in seg
    assert '"/dashboard/security"' in seg
    assert "SecurityEvent.business_id == biz.id" in seg
    assert "security.html" in seg
    # Chat delivery: status DB se, test chat bahar, failed retry barkarar.
    assert "delivery_messages" in py
    assert 'Message.direction == "out"' in py
    assert '"/chat/retry/{message_id}"' in py
    # Memory default OFF wala helper settings page me laga hai.
    assert "_memory_on(settings)" in py
    assert '"memory": bool(ai.get("memory", True))' not in py

    security_html = _read("app/templates/security.html")
    assert "security_events" in security_html
    assert "ev.severity_label" in security_html
    assert "ev.customer" in security_html
    chat_html = _read("app/templates/chat.html")
    assert "delivery_messages" in chat_html
    assert "dm.status_label" in chat_html
    # Failed + retry jaisa tha waisa.
    assert "/dashboard/chat/retry/{{ fm.id }}" in chat_html
    more_html = _read("app/templates/more.html")
    assert 'href="/dashboard/security"' in more_html
    # More entry owner-only hisse me hai (evals ke baad, endif se pehle).
    assert more_html.index("/dashboard/security") < more_html.index(
        "/dashboard/chat"
    )


# ---------- DB proof (local DB, sync wrapper) ----------

pytestmark_db = pytest.mark.skipif(
    urlparse(os.environ.get("DATABASE_URL", "")).hostname
    not in (None, "localhost", "127.0.0.1"),
    reason="DB tests sirf local DB par",
)


def _make_client(monkeypatch):
    from fastapi.testclient import TestClient  # noqa: F401
    from sqlalchemy.ext.asyncio import (
        AsyncSession,
        async_sessionmaker,
        create_async_engine,
    )
    from sqlalchemy.pool import NullPool

    from app.api.admin import get_admin_wa_sender
    from app.config import get_settings
    from app.db.connection import get_db
    from app.db.seed import seed_demo_salon
    from app.main import app

    monkeypatch.setenv("JWT_SECRET", "test-jwt-secret-with-at-least-32-characters")
    get_settings.cache_clear()
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    Session = async_sessionmaker(
        bind=engine, class_=AsyncSession, expire_on_commit=False
    )

    async def _prep():
        from sqlalchemy import delete

        from app.db.models import RateLimitCounter

        async with Session() as s:
            await seed_demo_salon(s)
            await s.execute(
                delete(RateLimitCounter).where(
                    RateLimitCounter.key.like("login:%")
                )
            )
            await s.commit()

    asyncio.run(_prep())

    async def _override_get_db():
        async with Session() as s:
            yield s

    class _FakeSender:
        async def send_text(self, wa_id, text):
            return {"messages": [{"id": "wamid.step7fake"}]}

        async def send_interactive_buttons(self, wa_id, text, buttons):
            return {"messages": [{"id": "wamid.step7fake"}]}

        async def send_list_message(self, wa_id, body, button, sections):
            return {"messages": [{"id": "wamid.step7fake"}]}

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_admin_wa_sender] = lambda: _FakeSender()
    return engine, Session


def _cleanup_client(engine):
    from app.config import get_settings
    from app.main import app

    app.dependency_overrides.clear()
    asyncio.run(engine.dispose())
    get_settings.cache_clear()


def _login(client, username="owner", password="demo-admin-pass-change-me"):
    client.cookies.clear()
    resp = client.post(
        "/dashboard/login",
        data={"username": username, "password": password},
        follow_redirects=True,
    )
    assert resp.status_code == 200, resp.text[:300]
    assert "Admin Login" not in resp.text


async def _demo_biz(Session):
    from sqlalchemy import select

    from app.db.models import Business

    async with Session() as s:
        return (
            await s.execute(
                select(Business).where(
                    Business.wa_phone_number_id == "demo_salon_phone_id"
                )
            )
        ).scalar_one()


@pytestmark_db
def test_security_page_owner_apna_event_masked_doosra_business_nahi(monkeypatch):
    from fastapi.testclient import TestClient
    from pwdlib import PasswordHash
    from sqlalchemy import delete, select

    from app.db.models import AdminUser, Business, Customer, SecurityEvent
    from app.main import app

    engine, Session = _make_client(monkeypatch)
    tag = uuid.uuid4().hex[:8]
    phone = f"91{tag}3210"
    staff_username = f"s7staff{tag}"
    staff_password = f"s7-pass-{tag}"
    ids: dict = {}
    try:
        async def _seed():
            biz = await _demo_biz(Session)
            async with Session() as s:
                cust = Customer(
                    business_id=biz.id, wa_id=phone, name=f"S7 Cust {tag}"
                )
                s.add(cust)
                other = Business(
                    name=f"S7 Other {tag}", type="salon",
                    wa_phone_number_id=f"s7_other_{tag}",
                    # owner_wa_id NOT NULL hai, default nahi — bina
                    # iske seed IntegrityError deta tha (26 Dec PC run).
                    owner_wa_id="910000000098",
                )
                s.add(other)
                await s.flush()
                own = SecurityEvent(
                    business_id=biz.id,
                    customer_id=cust.id,
                    event_type="injection_attempt",
                    severity="high",
                    details={
                        "kind": f"s7kind{tag}",
                        "username_hash": f"s7hash{tag}",
                        "ip": "203.0.113.9",
                    },
                )
                foreign = SecurityEvent(
                    business_id=other.id,
                    event_type="auth_failure",
                    severity="high",
                    details={"endpoint": f"/s7foreign{tag}"},
                )
                staff = AdminUser(
                    business_id=biz.id,
                    username=staff_username,
                    password_hash=PasswordHash.recommended().hash(staff_password),
                    role="staff",
                )
                s.add_all([own, foreign, staff])
                await s.commit()
                return {
                    "biz_id": biz.id, "cust_id": cust.id,
                    "other_id": other.id, "staff_id": staff.id,
                }

        ids = asyncio.run(_seed())
        with TestClient(app) as client:
            _login(client)
            page = client.get("/dashboard/security")
            assert page.status_code == 200, page.text[:300]
            assert "Chaalaki wali koshish roki" in page.text
            assert "Gambheer" in page.text
            assert f"s7kind{tag}" in page.text
            assert "***3210" in page.text
            assert phone not in page.text
            assert f"s7hash{tag}" not in page.text
            assert "203.0.113.9" not in page.text
            # Doosre business ka event kabhi nahi.
            assert f"s7foreign{tag}" not in page.text
            # Severity filter: high me dikhe, low me nahi.
            high = client.get("/dashboard/security?sev=high")
            assert f"s7kind{tag}" in high.text
            low = client.get("/dashboard/security?sev=low")
            assert f"s7kind{tag}" not in low.text
            # More page par owner ko entry dikhe.
            more = client.get("/dashboard/more")
            assert 'href="/dashboard/security"' in more.text

            # Staff: seedha URL bhi band, entry bhi nahi.
            _login(client, username=staff_username, password=staff_password)
            blocked = client.get("/dashboard/security", follow_redirects=False)
            assert blocked.status_code == 303, blocked.status_code
            assert blocked.headers["location"].split("?")[0] == "/dashboard"
            more_staff = client.get("/dashboard/more")
            assert 'href="/dashboard/security"' not in more_staff.text
    finally:
        async def _cleanup():
            async with Session() as s:
                if ids.get("other_id"):
                    await s.execute(
                        delete(SecurityEvent).where(
                            SecurityEvent.business_id == ids["other_id"]
                        )
                    )
                    other = await s.get(Business, ids["other_id"])
                    if other is not None:
                        await s.delete(other)
                if ids.get("cust_id"):
                    await s.execute(
                        delete(SecurityEvent).where(
                            SecurityEvent.customer_id == ids["cust_id"]
                        )
                    )
                    cust = await s.get(Customer, ids["cust_id"])
                    if cust is not None:
                        await s.delete(cust)
                if ids.get("staff_id"):
                    staff = await s.get(AdminUser, ids["staff_id"])
                    if staff is not None:
                        await s.delete(staff)
                await s.commit()

        if ids:
            asyncio.run(_cleanup())
        _cleanup_client(engine)


@pytestmark_db
def test_chat_delivery_tick_chaaro_status_retry_barkarar(monkeypatch):
    from fastapi.testclient import TestClient

    from app.db.models import Conversation, Customer, Message
    from app.main import app

    engine, Session = _make_client(monkeypatch)
    tag = uuid.uuid4().hex[:8]
    cust_id = None
    failed_id = None
    try:
        async def _seed():
            biz = await _demo_biz(Session)
            async with Session() as s:
                cust = Customer(
                    business_id=biz.id,
                    wa_id=f"s7chat{tag}",
                    name=f"S7 Chat {tag}",
                )
                s.add(cust)
                await s.flush()
                conv = Conversation(
                    customer_id=cust.id, status="bot", is_test=False
                )
                test_conv = Conversation(
                    customer_id=cust.id, status="bot", is_test=True
                )
                s.add_all([conv, test_conv])
                await s.flush()
                rows = [
                    Message(conversation_id=conv.id, direction="out",
                            type="text", body=f"s7sent{tag}", status="sent"),
                    Message(conversation_id=conv.id, direction="out",
                            type="text", body=f"s7delivered{tag}",
                            status="delivered"),
                    Message(conversation_id=conv.id, direction="out",
                            type="text", body=f"s7read{tag}", status="read"),
                    Message(conversation_id=conv.id, direction="out",
                            type="text", body=f"s7failed{tag}",
                            status="failed"),
                    Message(conversation_id=conv.id, direction="in",
                            type="text", body=f"s7inbound{tag}"),
                    Message(conversation_id=test_conv.id, direction="out",
                            type="text", body=f"s7testchat{tag}",
                            status="read"),
                ]
                s.add_all(rows)
                await s.commit()
                return cust.id, rows[3].id

        cust_id, failed_id = asyncio.run(_seed())
        with TestClient(app) as client:
            _login(client)
            page = client.get("/dashboard/chat")
            assert page.status_code == 200, page.text[:300]
            for body in ("s7sent", "s7delivered", "s7read", "s7failed"):
                assert f"{body}{tag}" in page.text, body
            for label in ("Bheja", "Pahuncha", "Padha", "Fail"):
                assert label in page.text, label
            # Inbound aur test-chat message delivery list me nahi.
            assert f"s7inbound{tag}" not in page.text
            assert f"s7testchat{tag}" not in page.text
            # Failed + retry jaisa tha waisa.
            assert f"/dashboard/chat/retry/{failed_id}" in page.text
    finally:
        async def _cleanup():
            async with Session() as s:
                if cust_id:
                    cust = await s.get(Customer, cust_id)
                    if cust is not None:
                        await s.delete(cust)
                    await s.commit()

        if cust_id:
            asyncio.run(_cleanup())
        _cleanup_client(engine)


@pytestmark_db
def test_settings_memory_toggle_db_write_default_off_staff_403(monkeypatch):
    from fastapi.testclient import TestClient
    from pwdlib import PasswordHash

    from app.db.models import AdminUser, Business
    from app.main import app

    engine, Session = _make_client(monkeypatch)
    tag = uuid.uuid4().hex[:8]
    staff_username = f"s7mem{tag}"
    staff_password = f"s7-pass-{tag}"
    staff_id = None
    snapshot: dict = {}
    try:
        async def _state():
            biz = await _demo_biz(Session)
            return {
                "id": biz.id,
                "name": biz.name,
                "type": biz.type,
                "settings": dict(biz.settings or {}),
                "opening_hours": dict(biz.opening_hours or {}),
            }

        snapshot = asyncio.run(_state())

        async def _make_staff():
            async with Session() as s:
                staff = AdminUser(
                    business_id=snapshot["id"],
                    username=staff_username,
                    password_hash=PasswordHash.recommended().hash(staff_password),
                    role="staff",
                )
                s.add(staff)
                await s.commit()
                return staff.id

        staff_id = asyncio.run(_make_staff())

        def _form(memory_on: bool) -> dict:
            settings = snapshot["settings"]
            ai = settings.get("ai") or {}
            notif = settings.get("notifications") or {}
            form = {
                "name": snapshot["name"],
                "phone": settings.get("phone") or "",
                "address": settings.get("address") or "",
                "biz_type": snapshot["type"] or "salon",
                "discount_limit_inr": str(ai.get("discount_limit_inr", 500)),
            }
            if ai.get("enabled", True):
                form["ai_enabled"] = "1"
            for key in ("voice", "photo", "reminder"):
                if ai.get(key, True):
                    form[key] = "1"
            if memory_on:
                form["memory"] = "1"
            for key in (
                "approval_alert", "lead_alert", "handoff_alert",
                "morning_report",
            ):
                if notif.get(key, True):
                    form[key] = "1"
            for key in ("mon", "tue", "wed", "thu", "fri", "sat", "sun"):
                val = snapshot["opening_hours"].get(key)
                if isinstance(val, (list, tuple)) and len(val) == 2:
                    form[f"open_{key}"] = val[0]
                    form[f"close_{key}"] = val[1]
                else:
                    form[f"closed_{key}"] = "1"
            return form

        async def _memory_value():
            state = await _state()
            return (state["settings"].get("ai") or {}).get("memory")

        with TestClient(app) as client:
            _login(client)
            # Owner chalu kare -> DB me True + page par checked.
            resp = client.post(
                "/dashboard/settings/save", data=_form(True),
                follow_redirects=False,
            )
            assert resp.status_code == 303, resp.text[:300]
            assert asyncio.run(_memory_value()) is True
            page = client.get("/dashboard/settings")
            assert 'name="memory" value="1" checked' in page.text
            # Owner band kare -> DB me False.
            resp = client.post(
                "/dashboard/settings/save", data=_form(False),
                follow_redirects=False,
            )
            assert resp.status_code == 303, resp.text[:300]
            assert asyncio.run(_memory_value()) is False
            page = client.get("/dashboard/settings")
            assert 'name="memory" value="1" checked' not in page.text

            # Staff POST kare to 403, value nahi badlegi.
            _login(client, username=staff_username, password=staff_password)
            resp = client.post(
                "/dashboard/settings/save", data=_form(True),
                follow_redirects=False,
            )
            assert resp.status_code == 403, resp.status_code
            assert asyncio.run(_memory_value()) is False
    finally:
        async def _restore():
            async with Session() as s:
                if snapshot:
                    biz = await s.get(Business, snapshot["id"])
                    if biz is not None:
                        biz.settings = snapshot["settings"]
                        biz.opening_hours = snapshot["opening_hours"]
                        biz.name = snapshot["name"]
                if staff_id:
                    staff = await s.get(AdminUser, staff_id)
                    if staff is not None:
                        await s.delete(staff)
                await s.commit()

        asyncio.run(_restore())
        _cleanup_client(engine)
