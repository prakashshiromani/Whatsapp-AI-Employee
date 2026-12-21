"""Q47/Q48/Q49 tests (21 Dec 2026 live phone-proof FAIL).

Live bug: negotiation ke beech customer ne "Meri Appointment ID 8
cancel kar do" bheja, bot ne "ye request cancel kar di hai" bol
diya aur Appointment ID 8 Confirmed hi rahi. Root cause:
classify_intent pending state par har cancel shabd ko
cancel_pending bana deta tha, isliye booking node ka asal
cancel handler chala hi nahi; explicit Appointment ID signal
kahin check hi nahi hota tha.

Q48: dashboard Bookings par Appointment ID kahin dikhta hi nahi
tha — customer "ID 8 cancel karo" bole to owner ko ID milta hi
nahi tha.

Q49: appointments par charged price ka snapshot nahi tha —
dashboard/report live Service.price_inr dikhate the, isliye
₹1,900 wali discounted booking ₹2,500 dikhti.

Golden rule: sequences EK HI conversation par dirty state ke
saath chalti hain (confirmed booking + negotiation state ek
saath), fresh-customer shortcuts nahi.
"""
import asyncio
import uuid
from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from pwdlib import PasswordHash
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.agents.graph import run_agent_turn
from app.agents.nodes import _q47b_bypass_decision, _q47b_explicit_id
from app.agents.supervisor import _explicit_appointment_change, classify_intent
from app.api.admin import ApprovalDecision, decide_approval, get_admin_wa_sender
from app.api.dashboard import _appt_price, _week_collection_chart
from app.channels.whatsapp import build_slot_row_id
from app.config import get_settings
from app.db.connection import get_db
from app.db.models import (
    AdminUser,
    Appointment,
    Approval,
    Business,
    Conversation,
    Customer,
    Job,
    Lead,
    Message,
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
NOW = datetime.now(IST)

_WEEKDAY_NAMES = {
    0: "somwar",
    1: "mangalwar",
    2: "budhwar",
    3: "guruwar",
    4: "shukrawar",
    5: "shaniwar",
}


class _FailingProvider:
    async def generate(self, **kwargs) -> LLMResponse:
        raise RuntimeError("Simulated provider outage")


class _FakeSender:
    def __init__(self):
        self.texts: list[tuple[str, str]] = []
        self.buttons: list[tuple[str, str, list]] = []
        self.lists: list[tuple[str, str, list]] = []

    async def send_text(self, wa_id, text):
        self.texts.append((wa_id, text))
        return {"ok": True}

    async def send_interactive_buttons(self, wa_id, text, buttons):
        self.buttons.append((wa_id, text, list(buttons)))
        return {"ok": True}

    async def send_list_message(self, wa_id, body, button, sections):
        self.lists.append((wa_id, body, sections))
        return {"ok": True}


async def _restore_ai_enabled(s: AsyncSession) -> None:
    biz = (
        await s.execute(select(Business).where(Business.wa_phone_number_id == "demo_salon_phone_id"))
    ).scalars().first()
    if biz is None:
        return
    settings = dict(biz.settings or {})
    ai = dict(settings.get("ai") or {})
    if ai.get("enabled") is not True:
        ai["enabled"] = True
        settings["ai"] = ai
        biz.settings = settings
        await s.commit()


async def _setup(s: AsyncSession):
    await seed_demo_salon(s)
    biz = (
        await s.execute(select(Business).where(Business.wa_phone_number_id == "demo_salon_phone_id"))
    ).scalar_one()
    await s.commit()
    await _restore_ai_enabled(s)
    await s.refresh(biz)
    return biz


async def _owner_admin(s, biz):
    admin = (
        await s.execute(
            select(AdminUser).where(AdminUser.business_id == biz.id, AdminUser.role == "owner")
        )
    ).scalars().first()
    assert admin is not None, "owner admin seed me nahi mila"
    return admin


async def _new_customer(s: AsyncSession, biz, tag: str, *, is_test: bool = True):
    cust = Customer(business_id=biz.id, wa_id=f"q47_{tag}_{uuid.uuid4().hex[:8]}", name="Q47 Test")
    s.add(cust)
    await s.flush()
    conv = Conversation(customer_id=cust.id, status="bot", is_test=is_test, last_inbound_at=NOW)
    s.add(conv)
    await s.commit()
    await s.refresh(conv)
    return cust, conv


async def _cleanup(engine, Session, cust_ids, admin_ids=()):
    async with Session() as s:
        for cid in cust_ids:
            await s.execute(delete(Appointment).where(Appointment.customer_id == cid))
            await s.execute(delete(Lead).where(Lead.customer_id == cid))
            await s.execute(delete(Order).where(Order.customer_id == cid))
            conv_ids = (
                await s.execute(select(Conversation.id).where(Conversation.customer_id == cid))
            ).scalars().all()
            for conv_id in conv_ids:
                msg_ids = (
                    await s.execute(select(Message.id).where(Message.conversation_id == conv_id))
                ).scalars().all()
                if msg_ids:
                    await s.execute(delete(Job).where(Job.message_id.in_(msg_ids)))
            c = await s.get(Customer, cid)
            if c:
                await s.delete(c)
        for aid in admin_ids:
            adm = await s.get(AdminUser, aid)
            if adm:
                await s.delete(adm)
        await s.commit()
        await _restore_ai_enabled(s)
    await engine.dispose()


def _run(coro_fn):
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    Session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    cust_ids: list[int] = []
    admin_ids: list[int] = []
    try:
        async def _main():
            async with Session() as s:
                biz = await _setup(s)
                await coro_fn(s, biz, cust_ids, admin_ids)

        asyncio.run(_main())
    finally:
        asyncio.run(_cleanup(engine, Session, cust_ids, admin_ids))


async def _turn(s, biz, cust, conv, message, slot_tap_id=None, service_tap_id=None):
    return await run_agent_turn(
        s,
        business=biz,
        customer_id=cust.id,
        conversation_id=conv.id,
        user_message=message,
        llm=_FailingProvider(),
        now=NOW,
        slot_tap_id=slot_tap_id,
        service_tap_id=service_tap_id,
    )


async def _appointments(s, cust):
    return (
        await s.execute(
            select(Appointment).where(Appointment.customer_id == cust.id).order_by(Appointment.id)
        )
    ).scalars().all()


async def _pending_approval(s, conv):
    return (
        await s.execute(
            select(Approval).where(
                Approval.conversation_id == conv.id, Approval.status == "pending"
            )
        )
    ).scalars().first()


async def _free_slot(s, biz, service_name: str):
    svc = (
        await s.execute(
            select(Service).where(Service.business_id == biz.id, Service.name == service_name)
        )
    ).scalars().first()
    assert svc is not None, f"{service_name} seed me nahi mili"
    staff_id = (
        await s.execute(
            select(Staff.id)
            .where(Staff.business_id == biz.id, Staff.active.is_(True))
            .order_by(Staff.id)
            .limit(1)
        )
    ).scalar_one()
    base = NOW.date()
    for widx in range(6):
        days_ahead = (widx - base.weekday()) % 7
        if days_ahead == 0:
            days_ahead = 7
        if days_ahead < 7:
            days_ahead += 7
        candidate = base + timedelta(days=days_ahead)
        slots = await check_slots(
            s,
            business_id=biz.id,
            staff_id=staff_id,
            service_id=svc.id,
            target_date=candidate,
            now=NOW,
        )
        for slot in slots:
            slot_ist = slot.astimezone(IST)
            if slot_ist.minute == 0 and 13 <= slot_ist.hour <= 18:
                period = "dopahar" if slot_ist.hour < 16 else "shaam"
                message = f"Agle hafte {_WEEKDAY_NAMES[widx]} {period} {slot_ist.hour - 12} baje"
                return message, slot_ist
    raise AssertionError(f"agle hafte koi free {service_name} slot nahi mila")


async def _book_keratin_full_price(s, biz, cust, conv):
    """Keratin full-price booking bana kar Appointment row do."""
    r = await _turn(s, biz, cust, conv, "Keratin book kar do")
    assert "Keratin" in r["reply"], r["reply"]
    message, slot_ist = await _free_slot(s, biz, "Keratin")
    r2 = await _turn(s, biz, cust, conv, message)
    assert r2.get("reply_kind") == "confirm", r2
    offer = r2.get("pending_offer")
    assert offer is not None, r2["reply"]
    tap_id = build_slot_row_id(slot_ist, int(offer["staff_id"]))
    r3 = await _turn(s, biz, cust, conv, "slot", slot_tap_id=tap_id)
    assert r3.get("reply_kind") == "confirm", r3
    assert await _appointments(s, cust) == [], "tap akela booking nahi karta"
    r4 = await _turn(s, biz, cust, conv, "Haan")
    assert "Appointment ID" in r4["reply"], r4["reply"]
    appts = await _appointments(s, cust)
    assert len(appts) == 1 and appts[0].status == "confirmed", appts
    return appts[0]


async def _reject_keratin_1200(s, biz, cust, conv):
    admin = await _owner_admin(s, biz)
    r = await _turn(s, biz, cust, conv, "Keratin karwana hai, 1200 me kar do, discount chahiye")
    assert r.get("approval_pending") is True, r
    appr = await _pending_approval(s, conv)
    assert appr is not None
    fake = _FakeSender()
    out = await decide_approval(
        appr.id,
        payload=ApprovalDecision(decision="rejected"),
        admin=admin,
        db=s,
        sender=fake,
    )
    assert out["status"] == "rejected"
    return admin


# ---------------------------------------------------------------------
# Q47a: classify_intent unit cases (DB nahi chahiye)
# ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "msg,kwargs,expected",
    [
        # Asal live-bug wala message, pending state ke saath.
        ("Meri Appointment ID 8 cancel kar do", {"has_pending": True}, "booking"),
        ("appointment cancel kar do", {"has_pending": True}, "booking"),
        ("booking cancel kar do", {"has_pending": True}, "booking"),
        ("Appointment ID 8 reschedule kar do", {"has_pending": True}, "booking"),
        ("meri booking radd kar do", {"has_pending": True}, "booking"),
        # Pending na ho tab bhi explicit cancel booking handler par.
        ("Appointment ID 8 cancel kar do", {"has_pending": False}, "booking"),
        # Bare cancel pending hi band karega (purana contract).
        ("cancel kar do", {"has_pending": True}, "cancel_pending"),
        # Discount wapasi appointment route nahi hai.
        ("discount cancel kar do", {"has_pending": True}, "cancel_pending"),
        # Pending order par order cancel waisa hi.
        (
            "order cancel kar do",
            {"has_pending": True, "has_pending_order": True},
            "order_cancel",
        ),
        (
            "order id 5 cancel kar do",
            {"has_pending": True, "has_pending_order": True},
            "order_cancel",
        ),
        # Approval pending ho to M28 waiting raasta untouched hai.
        (
            "Meri Appointment ID 8 cancel kar do",
            {"has_pending": True, "has_pending_approval": True},
            "approval_wait",
        ),
    ],
)
def test_q47_classify_explicit_appointment_change(msg, kwargs, expected):
    assert classify_intent(msg, **kwargs) == expected, msg


def test_q47_explicit_signal_helper_contract():
    assert _explicit_appointment_change("Meri Appointment ID 8 cancel kar do") is True
    assert _explicit_appointment_change("appointment id: 12 radd kar do") is True
    assert _explicit_appointment_change("booking shift kar do") is True
    assert _explicit_appointment_change("cancel kar do") is False
    assert _explicit_appointment_change("discount cancel kar do") is False
    assert _explicit_appointment_change("order cancel kar do") is False
    assert _explicit_appointment_change("1800 mai ho sakta hai") is False
    assert _explicit_appointment_change("kal 5 baje") is False


def test_q49_appt_price_helper_snapshot_first():
    svc = SimpleNamespace(price_inr=Decimal("2500"), offer_price_inr=None)
    discounted = SimpleNamespace(price_inr=1900)
    legacy = SimpleNamespace(price_inr=None)
    assert _appt_price(discounted, svc) == Decimal("1900")
    assert _appt_price(legacy, svc) == Decimal("2500")
    offer_svc = SimpleNamespace(price_inr=Decimal("2500"), offer_price_inr=Decimal("2200"))
    assert _appt_price(legacy, offer_svc) == Decimal("2200")


# ---------------------------------------------------------------------
# Q47 golden dirty-state (salon)
# ---------------------------------------------------------------------


def test_q47_cancel_by_id_mid_negotiation():
    async def _case(s, biz, cust_ids, admin_ids):
        cust, conv = await _new_customer(s, biz, "q47a")
        cust_ids.append(cust.id)

        # Pehle ek pakki booking (ID 8 wali jagah yahi hai).
        appt = await _book_keratin_full_price(s, biz, cust, conv)
        assert int(appt.price_inr) == 2500, appt.price_inr
        assert int(appt.discount_inr) == 0, appt.discount_inr

        # Phir negotiation state: reject -> within-limit counter
        # offer -> discount card (discount_context zinda hai).
        await _reject_keratin_1200(s, biz, cust, conv)
        r = await _turn(s, biz, cust, conv, "2100 me kar do")
        dc = r.get("discount_context") or {}
        assert int(dc.get("final_price_inr") or 0) == 2100, dc
        assert await _pending_approval(s, conv) is None

        # Asal live-bug wala turn: negotiation ke beech ID cancel.
        r2 = await _turn(s, biz, cust, conv, f"Meri Appointment ID {appt.id} cancel kar do")
        assert r2.get("approval_pending") is not True, r2
        assert await _pending_approval(s, conv) is None, "cancel par approval nahi banna chahiye"
        assert r2.get("reply_kind") == "confirm", r2
        assert f"Appointment ID {appt.id}" in r2["reply"], r2["reply"]
        assert "Keratin" in r2["reply"], r2["reply"]
        pending = r2.get("pending_action") or {}
        assert pending.get("tool_name") == "cancel_appointment", pending
        assert int((pending.get("arguments") or {}).get("appointment_id") or 0) == int(appt.id), pending
        # Confirm se pehle DB me koi badlaav nahi.
        rows = await _appointments(s, cust)
        assert len(rows) == 1 and rows[0].status == "confirmed", rows

        r3 = await _turn(s, biz, cust, conv, "Haan")
        assert "Booking cancel ho gayi" in r3["reply"], r3["reply"]
        assert f"Appointment ID: {appt.id}" in r3["reply"] or f"Appointment ID {appt.id}" in r3["reply"], r3["reply"]
        rows = await _appointments(s, cust)
        assert len(rows) == 1, "cancel par nayi booking nahi banni chahiye"
        assert rows[0].status == "cancelled", rows
        # Negotiation state poori saaf — purana discount agli
        # booking par nahi lagega.
        assert r3.get("discount_context") is None, r3
        assert r3.get("pending_action") is None, r3
        assert r3.get("pending_offer") is None, r3
        assert r3.get("pending_booking_context") is None, r3

    _run(_case)


def test_q47_cancel_wrong_id_no_write():
    async def _case(s, biz, cust_ids, admin_ids):
        cust, conv = await _new_customer(s, biz, "q47b")
        cust_ids.append(cust.id)
        appt = await _book_keratin_full_price(s, biz, cust, conv)

        r = await _turn(s, biz, cust, conv, "Meri Appointment ID 999999 cancel kar do")
        assert "999999" in r["reply"], r["reply"]
        assert "nahi mili" in r["reply"], r["reply"]
        assert r.get("reply_kind") != "confirm", r
        rows = await _appointments(s, cust)
        assert len(rows) == 1 and rows[0].status == "confirmed", rows

    _run(_case)


def test_q47_cancel_other_customer_id_no_write():
    async def _case(s, biz, cust_ids, admin_ids):
        cust_a, conv_a = await _new_customer(s, biz, "q47c1")
        cust_ids.append(cust_a.id)
        appt = await _book_keratin_full_price(s, biz, cust_a, conv_a)

        cust_b, conv_b = await _new_customer(s, biz, "q47c2")
        cust_ids.append(cust_b.id)
        r = await _turn(s, biz, cust_b, conv_b, f"Meri Appointment ID {appt.id} cancel kar do")
        assert f"{appt.id}" in r["reply"], r["reply"]
        assert "nahi mili" in r["reply"], r["reply"]
        rows = await _appointments(s, cust_a)
        assert len(rows) == 1 and rows[0].status == "confirmed", rows
        assert await _appointments(s, cust_b) == []

    _run(_case)


def test_q47_bare_cancel_mid_negotiation_still_cancel_pending():
    async def _case(s, biz, cust_ids, admin_ids):
        cust, conv = await _new_customer(s, biz, "q47d")
        cust_ids.append(cust.id)
        await _reject_keratin_1200(s, biz, cust, conv)
        r = await _turn(s, biz, cust, conv, "2100 me kar do")
        assert int((r.get("discount_context") or {}).get("final_price_inr") or 0) == 2100, r

        # Bare "cancel kar do" = pending band, appointment cancel
        # confirm card NAHI banna chahiye.
        r2 = await _turn(s, biz, cust, conv, "cancel kar do")
        pending = r2.get("pending_action") or {}
        assert pending.get("tool_name") != "cancel_appointment", r2
        assert await _appointments(s, cust) == []

    _run(_case)


# ---------------------------------------------------------------------
# Q49 price snapshot
# ---------------------------------------------------------------------


def test_q49_discounted_booking_stores_snapshot():
    async def _case(s, biz, cust_ids, admin_ids):
        cust, conv = await _new_customer(s, biz, "q49a")
        cust_ids.append(cust.id)
        await _reject_keratin_1200(s, biz, cust, conv)

        r = await _turn(s, biz, cust, conv, "2100 me kar do")
        offer = r.get("pending_offer")
        assert offer is not None, r["reply"]
        proposed = datetime.fromisoformat(str(offer["proposed_starts_at"])).astimezone(IST)
        tap_id = build_slot_row_id(proposed, int(offer["staff_id"]))
        r2 = await _turn(s, biz, cust, conv, "slot", slot_tap_id=tap_id)
        assert r2.get("reply_kind") == "confirm", r2
        r3 = await _turn(s, biz, cust, conv, "Haan")
        assert "Appointment ID" in r3["reply"], r3["reply"]
        appts = await _appointments(s, cust)
        assert len(appts) == 1 and appts[0].status == "confirmed", appts
        assert int(appts[0].price_inr) == 2100, appts[0].price_inr
        assert int(appts[0].discount_inr) == 400, appts[0].discount_inr

    _run(_case)


def test_q49_week_collection_uses_snapshot():
    async def _case(s, biz, cust_ids, admin_ids):
        cust, conv = await _new_customer(s, biz, "q49b", is_test=False)
        cust_ids.append(cust.id)
        admin = await _owner_admin(s, biz)
        svc = (
            await s.execute(
                select(Service).where(Service.business_id == biz.id, Service.name == "Keratin")
            )
        ).scalars().first()
        staff_id = (
            await s.execute(
                select(Staff.id)
                .where(Staff.business_id == biz.id, Staff.active.is_(True))
                .order_by(Staff.id)
                .limit(1)
            )
        ).scalar_one()
        starts = NOW + timedelta(hours=2)
        if starts.date().isocalendar()[:2] != NOW.date().isocalendar()[:2]:
            starts = NOW - timedelta(hours=2)
        appt = Appointment(
            business_id=biz.id,
            customer_id=cust.id,
            service_id=svc.id,
            staff_id=staff_id,
            starts_at=starts,
            ends_at=starts + timedelta(minutes=int(svc.duration_min or 60)),
            status="confirmed",
            price_inr=1900,
            discount_inr=600,
            idempotency_key=f"q49-week-{uuid.uuid4().hex[:12]}",
        )
        # Local DB me is hafte ki purani bookings ho sakti hain —
        # baseline pehle lo, phir sirf is booking ka 1900 judna chahiye
        # (live price 2500 nahi: snapshot ka saboot yahi hai).
        _chart0, baseline = await _week_collection_chart(s, biz.id, IST, admin)
        s.add(appt)
        await s.commit()

        _chart, total = await _week_collection_chart(s, biz.id, IST, admin)
        assert total == baseline + Decimal("1900"), (baseline, total)

    _run(_case)


def test_q48_q49_bookings_page_shows_id_and_snapshot_price(monkeypatch):
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    Session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    cust_ids: list[int] = []
    admin_ids: list[int] = []
    monkeypatch.setenv("JWT_SECRET", "test-jwt-secret-with-at-least-32-characters")
    get_settings.cache_clear()

    async def _prep():
        async with Session() as s:
            biz = await _setup(s)
            await s.execute(delete(RateLimitCounter).where(RateLimitCounter.key.like("login%")))
            await s.commit()
            cust, conv = await _new_customer(s, biz, "q49c", is_test=False)
            cust_ids.append(cust.id)
            username = f"q47owner_{uuid.uuid4().hex[:6]}"
            admin = AdminUser(
                business_id=biz.id,
                username=username,
                password_hash=PasswordHash.recommended().hash("q47-test-pass"),
                role="owner",
            )
            s.add(admin)
            await s.commit()
            await s.refresh(admin)
            admin_ids.append(admin.id)
            svc = (
                await s.execute(
                    select(Service).where(Service.business_id == biz.id, Service.name == "Keratin")
                )
            ).scalars().first()
            staff_id = (
                await s.execute(
                    select(Staff.id)
                    .where(Staff.business_id == biz.id, Staff.active.is_(True))
                    .order_by(Staff.id)
                    .limit(1)
                )
            ).scalar_one()
            starts = NOW + timedelta(hours=3)
            appt = Appointment(
                business_id=biz.id,
                customer_id=cust.id,
                service_id=svc.id,
                staff_id=staff_id,
                starts_at=starts,
                ends_at=starts + timedelta(minutes=int(svc.duration_min or 60)),
                status="confirmed",
                price_inr=1900,
                discount_inr=600,
                idempotency_key=f"q49-page-{uuid.uuid4().hex[:12]}",
            )
            s.add(appt)
            await s.commit()
            await s.refresh(appt)
            return username, int(appt.id), starts.astimezone(IST).date().isoformat()

    try:
        username, appt_id, date_q = asyncio.run(_prep())

        async def _override_get_db():
            async with Session() as s:
                yield s

        app.dependency_overrides[get_db] = _override_get_db
        app.dependency_overrides[get_admin_wa_sender] = lambda: _FakeSender()
        with TestClient(app) as client:
            resp = client.post(
                "/dashboard/login",
                data={"username": username, "password": "q47-test-pass"},
                follow_redirects=True,
            )
            assert resp.status_code == 200, resp.text[:300]
            assert "Admin Login" not in resp.text
            page = client.get(f"/dashboard/bookings?date_q={date_q}")
            assert page.status_code == 200, page.text[:300]
            # Q48: row marker + sheet me Appointment ID.
            assert f"ID {appt_id}" in page.text, page.text[:2000]
            assert "Appointment ID" in page.text, page.text[:2000]
            # Q49: discounted snapshot ₹1,900, service ka ₹2,500 nahi.
            assert "1,900" in page.text, page.text[:2000]
    finally:
        app.dependency_overrides.clear()
        asyncio.run(_cleanup(engine, Session, cust_ids, admin_ids))
        get_settings.cache_clear()


# ---------------------------------------------------------------------
# Q47b (matrix F1): confirm card pending hote hue explicit cancel
# ---------------------------------------------------------------------

_BOOK_PENDING = {"tool_name": "book_appointment", "arguments": {"service_id": 1}}
_CANCEL_PENDING_8 = {
    "tool_name": "cancel_appointment",
    "arguments": {"appointment_id": 8},
    "human_summary": "*Appointment ID 8* (*Keratin*, *kal 2:30 PM*) ki booking cancel",
}


@pytest.mark.parametrize(
    "msg,pending,expected",
    [
        # Booking/discount card par explicit ID cancel -> card phenko.
        ("Meri Appointment ID 8 cancel kar do", _BOOK_PENDING, "discard_and_handle"),
        ("booking cancel kar do", _BOOK_PENDING, "discard_and_handle"),
        ("Appointment ID 8 kal 5 baje reschedule kar do", _BOOK_PENDING, "discard_and_handle"),
        # Cancel card khud usi ID ka hai, wahi cancel dohraaya -> wahi card.
        ("Meri Appointment ID 8 cancel kar do", _CANCEL_PENDING_8, "keep_card"),
        ("booking cancel kar do", _CANCEL_PENDING_8, "keep_card"),
        # Cancel card doosri ID ka hai -> purana phenko, naya handler.
        ("Meri Appointment ID 9 cancel kar do", _CANCEL_PENDING_8, "discard_and_handle"),
        # Cancel card par reschedule maang -> reschedule handler.
        ("Appointment ID 8 kal 5 baje reschedule kar do", _CANCEL_PENDING_8, "discard_and_handle"),
        # Purane raaste waise hi: Haan/Nahi/bare cancel/discount/order.
        ("Haan", _BOOK_PENDING, "none"),
        ("Nahi", _BOOK_PENDING, "none"),
        ("cancel kar do", _BOOK_PENDING, "none"),
        ("discount cancel kar do", _BOOK_PENDING, "none"),
        ("order cancel kar do", _BOOK_PENDING, "none"),
        # Card hi nahi hai -> bypass ka kaam nahi (handler seedha chalta hai).
        ("Meri Appointment ID 8 cancel kar do", None, "none"),
    ],
)
def test_q47b_bypass_decision(msg, pending, expected):
    assert _q47b_bypass_decision(msg, pending) == expected


def test_q47b_explicit_id_parse():
    assert _q47b_explicit_id("Meri Appointment ID 8 cancel kar do") == 8
    assert _q47b_explicit_id("id: 12 cancel") == 12
    assert _q47b_explicit_id("booking cancel kar do") is None


async def _to_confirm_card(s, biz, cust, conv, service_name: str):
    """Real sequence se booking confirm card tak pahuncho (Haan baki)."""
    r = await _turn(s, biz, cust, conv, f"{service_name} book kar do")
    assert service_name in r["reply"], r["reply"]
    message, slot_ist = await _free_slot(s, biz, service_name)
    r2 = await _turn(s, biz, cust, conv, message)
    assert r2.get("reply_kind") == "confirm", r2
    offer = r2.get("pending_offer")
    assert offer is not None, r2["reply"]
    tap_id = build_slot_row_id(slot_ist, int(offer["staff_id"]))
    r3 = await _turn(s, biz, cust, conv, "slot", slot_tap_id=tap_id)
    assert r3.get("reply_kind") == "confirm", r3
    pending = r3.get("pending_action") or {}
    assert pending.get("tool_name") == "book_appointment", pending
    return r3, slot_ist


def test_q47b_explicit_cancel_discards_booking_confirm_card():
    async def _case(s, biz, cust_ids, admin_ids):
        cust, conv = await _new_customer(s, biz, "q47b1")
        cust_ids.append(cust.id)
        appt = await _book_keratin_full_price(s, biz, cust, conv)

        # Doosri booking ka confirm card pending karo.
        await _to_confirm_card(s, biz, cust, conv, "Hair Spa")
        assert len(await _appointments(s, cust)) == 1

        # Card pending hote hue pehli booking ka explicit cancel.
        r = await _turn(s, biz, cust, conv, f"Meri Appointment ID {appt.id} cancel kar do")
        assert r.get("reply_kind") == "confirm", r
        assert f"Appointment ID {appt.id}" in r["reply"], r["reply"]
        pending = r.get("pending_action") or {}
        assert pending.get("tool_name") == "cancel_appointment", pending
        assert int((pending.get("arguments") or {}).get("appointment_id") or 0) == int(appt.id), pending
        # Stale Hair Spa card execute nahi hua; DB ab bhi waisa hi.
        rows = await _appointments(s, cust)
        assert len(rows) == 1 and rows[0].status == "confirmed", rows

        r2 = await _turn(s, biz, cust, conv, "Haan")
        assert "Booking cancel ho gayi" in r2["reply"], r2["reply"]
        rows = await _appointments(s, cust)
        assert len(rows) == 1 and rows[0].status == "cancelled", rows
        assert r2.get("pending_action") is None, r2
        assert r2.get("discount_context") is None, r2

    _run(_case)


def test_q47b_explicit_cancel_discards_discount_confirm_card():
    async def _case(s, biz, cust_ids, admin_ids):
        cust, conv = await _new_customer(s, biz, "q47b2")
        cust_ids.append(cust.id)
        appt = await _book_keratin_full_price(s, biz, cust, conv)

        # Discount confirm card: reject -> 2100 counter -> slot tap.
        await _reject_keratin_1200(s, biz, cust, conv)
        r = await _turn(s, biz, cust, conv, "2100 me kar do")
        offer = r.get("pending_offer")
        assert offer is not None, r["reply"]
        proposed = datetime.fromisoformat(str(offer["proposed_starts_at"])).astimezone(IST)
        tap_id = build_slot_row_id(proposed, int(offer["staff_id"]))
        r2 = await _turn(s, biz, cust, conv, "slot", slot_tap_id=tap_id)
        assert r2.get("reply_kind") == "confirm", r2
        assert (r2.get("pending_action") or {}).get("tool_name") == "book_appointment", r2

        r3 = await _turn(s, biz, cust, conv, f"Meri Appointment ID {appt.id} cancel kar do")
        pending = r3.get("pending_action") or {}
        assert pending.get("tool_name") == "cancel_appointment", pending
        assert int((pending.get("arguments") or {}).get("appointment_id") or 0) == int(appt.id), pending
        # Discount negotiation card ke saath hi saaf — orphan state nahi.
        assert r3.get("discount_context") is None, r3
        rows = await _appointments(s, cust)
        assert len(rows) == 1 and rows[0].status == "confirmed", rows

        r4 = await _turn(s, biz, cust, conv, "Haan")
        assert "Booking cancel ho gayi" in r4["reply"], r4["reply"]
        rows = await _appointments(s, cust)
        assert len(rows) == 1, "discounted booking nahi banni chahiye"
        assert rows[0].status == "cancelled", rows
        assert int(rows[0].price_inr) == 2500, rows[0].price_inr

    _run(_case)


def test_q47b_cancel_card_repeat_same_id_keeps_card():
    async def _case(s, biz, cust_ids, admin_ids):
        cust, conv = await _new_customer(s, biz, "q47b3")
        cust_ids.append(cust.id)
        appt = await _book_keratin_full_price(s, biz, cust, conv)

        r = await _turn(s, biz, cust, conv, f"Meri Appointment ID {appt.id} cancel kar do")
        assert (r.get("pending_action") or {}).get("tool_name") == "cancel_appointment", r

        # Wahi cancel dobara: doosra card/execute nahi, wahi card.
        r2 = await _turn(s, biz, cust, conv, f"Appointment ID {appt.id} cancel kar do")
        assert r2.get("reply_kind") == "confirm", r2
        assert f"Appointment ID {appt.id}" in r2["reply"], r2["reply"]
        pending = r2.get("pending_action") or {}
        assert pending.get("tool_name") == "cancel_appointment", pending
        assert int((pending.get("arguments") or {}).get("appointment_id") or 0) == int(appt.id), pending
        rows = await _appointments(s, cust)
        assert len(rows) == 1 and rows[0].status == "confirmed", rows

        r3 = await _turn(s, biz, cust, conv, "Haan")
        assert "Booking cancel ho gayi" in r3["reply"], r3["reply"]
        rows = await _appointments(s, cust)
        assert len(rows) == 1 and rows[0].status == "cancelled", rows

    _run(_case)


def test_q47b_confirm_card_haan_books_nahi_rejects():
    async def _case(s, biz, cust_ids, admin_ids):
        cust_a, conv_a = await _new_customer(s, biz, "q47b4a")
        cust_ids.append(cust_a.id)
        await _to_confirm_card(s, biz, cust_a, conv_a, "Keratin")
        r = await _turn(s, biz, cust_a, conv_a, "Haan")
        assert "Appointment ID" in r["reply"], r["reply"]
        rows = await _appointments(s, cust_a)
        assert len(rows) == 1 and rows[0].status == "confirmed", rows

        cust_b, conv_b = await _new_customer(s, biz, "q47b4b")
        cust_ids.append(cust_b.id)
        await _to_confirm_card(s, biz, cust_b, conv_b, "Keratin")
        r2 = await _turn(s, biz, cust_b, conv_b, "Nahi")
        assert await _appointments(s, cust_b) == [], "Nahi par booking nahi banni chahiye"
        assert r2.get("pending_action") is None, r2

    _run(_case)


def test_q47b_bare_cancel_on_confirm_card_is_cancel_pending():
    """Bare "cancel kar do" confirm card par bhi request-band hai
    (cancel_pending): card phenka jata hai, appointment-cancel
    card nahi banta, koi booking nahi banti."""
    async def _case(s, biz, cust_ids, admin_ids):
        cust, conv = await _new_customer(s, biz, "q47b5")
        cust_ids.append(cust.id)
        await _to_confirm_card(s, biz, cust, conv, "Keratin")

        r = await _turn(s, biz, cust, conv, "cancel kar do")
        pending = r.get("pending_action") or {}
        assert pending.get("tool_name") != "cancel_appointment", r
        assert r.get("pending_action") is None, r
        assert await _appointments(s, cust) == []

    _run(_case)


def test_q47b_reschedule_from_confirm_card():
    async def _case(s, biz, cust_ids, admin_ids):
        cust, conv = await _new_customer(s, biz, "q47b6")
        cust_ids.append(cust.id)
        appt = await _book_keratin_full_price(s, biz, cust, conv)
        old_start = appt.starts_at.astimezone(IST)

        await _to_confirm_card(s, biz, cust, conv, "Hair Spa")

        slot_message, new_slot = await _free_slot(s, biz, "Keratin")
        assert new_slot != old_start, "naya slot purane se alag hona chahiye"
        r = await _turn(
            s, biz, cust, conv,
            f"Appointment ID {appt.id} {slot_message} reschedule kar do",
        )
        assert r.get("reply_kind") == "confirm", r
        pending = r.get("pending_action") or {}
        assert pending.get("tool_name") == "reschedule_appointment", pending
        assert int((pending.get("arguments") or {}).get("appointment_id") or 0) == int(appt.id), pending
        rows = await _appointments(s, cust)
        assert len(rows) == 1 and rows[0].status == "confirmed", rows
        assert rows[0].starts_at.astimezone(IST) == old_start, rows

        r2 = await _turn(s, biz, cust, conv, "Haan")
        rows = await _appointments(s, cust)
        assert len(rows) == 1 and rows[0].status == "confirmed", rows
        assert rows[0].starts_at.astimezone(IST) == new_slot, rows
        assert r2.get("pending_action") is None, r2

    _run(_case)
