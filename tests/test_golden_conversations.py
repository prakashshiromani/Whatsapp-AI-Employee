"""Golden conversation regression tests (user rule, 2026-12-20 18:14 IST).

Har sequence EK HI conversation/customer par chalti hai (dirty state,
asal WhatsApp jaisa) — har case ke liye fresh customer NAHI. Wajah:
fresh-state point tests pass ho jate the, lekin asal conversation
purana pending state (pending_order / pending_offer / pending_action)
carry karti hai, isliye phone par naye bug dikhte the (18:11 IST:
"Hi" par greeting sawal ke neeche Order confirm buttons).

Har sequence me teen cheez assert hoti hai: reply content,
payload/button type (reply_kind + worker send raasta), aur DB
write/no-write. Niyam: har fix ke handoff se pehle ye file + poora
suite green hona chahiye.
"""
import asyncio
import re
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from pwdlib import PasswordHash

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.agents.graph import resume_approval_turn, run_agent_turn
from app.agents.nodes import _order_idem_key
from app.api.admin import (
    ApprovalDecision,
    HandoffResolveRequest,
    decide_approval,
    resolve_handoff,
)
from app.api.dashboard import TYPE_TEMPLATES
from app.channels.whatsapp import build_service_row_id, build_slot_row_id
from app.config import get_settings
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
    Service,
    Staff,
)
from app.tools.registry import allowed_tools_for_business
from app.db.seed import seed_demo_salon
from app.providers.llm import LLMResponse
from app.services.approval import cancel_pending_approval, supersede_discount_approval
from app.services.booking import book_appointment, check_slots
from app.services.slots import parse_hinglish_datetime
from app.services.handoff import request_handoff
from app.worker.jobs import _send_whatsapp_reply, drain_kick_jobs, kick_jobs, process_job, requeue_skipped_jobs

IST = ZoneInfo("Asia/Kolkata")
# NOW asal clock se (test_m6_approval Fix 1 wala pattern). Fixed purana
# NOW (19 Dec 17:51) rakhne se approval ka expires_at (NOW+24h) decide
# wale asal clock se peeche reh jata tha aur fresh approval bhi 409
# "expire ho gaya" deta tha (golden run 1, F2). Slot wale hisse
# _free_slot se NOW ke relative hain, isliye din/time par nirbhar nahi.
NOW = datetime.now(IST)
CLARIFY_Q = "Aapko appointment book karni hai ya service/price"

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
    """Worker send raaste ka recorder: text/buttons/list alag-alag."""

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

    def button_ids(self) -> list[str]:
        return [bid for _, _, btns in self.buttons for bid, _ in btns]


async def _restore_ai_enabled(s: AsyncSession) -> None:
    """Demo salon ka AI toggle hamesha ON par wapas rakho (Fix38 G).

    g8 AI band karke test karta hai; beech me failure aaye to band
    toggle DB me rehkar baad wali files ko poison kar sakta hai.
    Setup aur cleanup dono bina shart restore karte hain.
    """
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


async def _new_customer(s: AsyncSession, biz, tag: str):
    cust = Customer(business_id=biz.id, wa_id=f"gold_{tag}_{uuid.uuid4().hex[:8]}", name="Golden Test")
    s.add(cust)
    await s.flush()
    conv = Conversation(customer_id=cust.id, status="bot", is_test=True, last_inbound_at=NOW)
    s.add(conv)
    await s.commit()
    await s.refresh(conv)
    return cust, conv


async def _cleanup(engine, Session, cust_ids):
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
        await s.commit()
        # Fix38 G: koi test beech me fail ho jaye tab bhi AI toggle
        # ON par wapas — band toggle agli files ko poison nahi karega.
        await _restore_ai_enabled(s)
    await engine.dispose()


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


async def _send_capture(s, biz, cust, conv, result):
    """Worker wala asal send raasta chalao aur payload pakdo."""
    conv.last_inbound_at = NOW
    await s.commit()
    sender = _FakeSender()
    await _send_whatsapp_reply(
        s,
        sender=sender,
        business_id=biz.id,
        customer=cust,
        conversation=conv,
        reply_text=result["reply"],
        pending_action=result.get("pending_action"),
        pending_offer=result.get("pending_offer"),
        pending_order=result.get("pending_order"),
        reply_kind=result.get("reply_kind"),
        pending_booking_context=result.get("pending_booking_context"),
        now=NOW,
    )
    return sender


async def _orders(s, cust):
    return (
        await s.execute(
            select(Order).where(Order.customer_id == cust.id).order_by(Order.id)
        )
    ).scalars().all()


async def _appointments(s, cust):
    return (
        await s.execute(
            select(Appointment)
            .where(Appointment.customer_id == cust.id)
            .order_by(Appointment.id)
        )
    ).scalars().all()


def _appt_id_from_reply(reply: str) -> int:
    m = re.search(r"Appointment ID: (\d+)", reply)
    assert m is not None, reply
    return int(m.group(1))


async def _assert_enriched_booking(s, biz, reply, appt) -> None:
    """UX fix 4: confirmation me ID + business naam + booked staff
    naam + cancel/reschedule hint — sab DB sach se."""
    staff = await s.get(Staff, int(appt.staff_id))
    assert f"Appointment ID: {int(appt.id)}" in reply, reply
    assert biz.name in reply, reply
    assert staff is not None and staff.name in reply, reply
    assert "'cancel'" in reply and "'reschedule'" in reply, reply


def _assert_approval_fresh(appr) -> None:
    """Approval bante hi expires_at lagbhag now+24h hona chahiye (F2).

    Reference ghadi NOW hai (module import par freeze, turn bhi
    now=NOW se chalta hai) — asal ghadi se milane par lambi suite
    me collection se execution tak ka samay TTL se kat jata tha
    aur sahi 24h approval bhi fail hota tha (28 Dec retest:
    remaining 77725s, asal me import se 2h24m beet chuke the).
    Threshold wahi >23h hai; sirf reference ghadi sahi ki hai.
    """
    exp = appr.expires_at
    assert exp is not None, appr
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)
    remaining = exp - NOW.astimezone(timezone.utc)
    assert remaining > timedelta(hours=23), (exp, remaining)


# ---------------------------------------------------------------------------
# Fragment x state matrix support (2026-12-21, areaA): state-preservation
# oracle. Golden dirty-state sequences ke saath-saath ab har key turn par
# ye bhi pakka hota hai ki pending state chup-chaap reset nahi hua —
# fragment ("11:", "ok", "kal") par greeting sawal ya silent state-loss
# hi asal phone bug class hai (18:11 IST wala). Helper product code par
# nirbhar nahi hai: cancel/date/time pehchan supervisor ke niyamon ki
# chhoti copy hai (oracle independent rahe, product badle to test sach
# bolta rahe).
# ---------------------------------------------------------------------------

# state.py ke pending keys (pending_approval samet — discount card
# wale turns par approval state bhi pending sach hai).
PENDING_KEYS = (
    "pending_offer",
    "pending_action",
    "pending_order",
    "pending_booking_context",
    "pending_booking_service",
    "discount_context",
    "pending_approval",
)

# supervisor._CANCEL_WORDS / _has_cancel ki copy (oracle).
_CANCEL_WORDS_M = frozenset({"nahi", "no", "cancel", "mat karo", "rehne do"})
# supervisor._DATE_SIGNALS ka chhota roop (revision pehchan ke liye).
_DATE_WORDS_M = (
    "kal", "parso", "aaj", "today", "tomorrow", "somwar", "somvaar",
    "mangalwar", "mangalvaar", "budhwar", "budhvaar", "guruwar",
    "guruvaar", "shukrawar", "shukravaar", "shaniwar", "shanivaar",
    "raviwar", "ravivaar", "monday", "tuesday", "wednesday",
    "thursday", "friday", "saturday", "sunday", "hafte", "mahine",
)
_TIME_RE_M = re.compile(r"\b\d{1,2}[:.]\d{0,2}\b|\b\d{1,2}:")
# Reply me missing-field dobara poochhne ke nishan. Greeting sawal
# (CLARIFY_Q) inme NAHI hai — wo re-ask nahi, leak hai.
_REASK_MARKERS = (
    "kaunsi service",
    "service chahiye",
    "kaun se din",
    "kitne baje",
    "kaunsa time",
    "kaunsi booking",
    "chunein",
    "book kar doon",
    "confirm kar doon",
    "order confirm",
    "slots",
    "samay bata",
    "time bata",
    "available nahi hai",
    "koi aur din",
)


def snapshot_pending(result) -> dict:
    """run_agent_turn result se pending_* snapshot (before/after)."""
    result = result or {}
    snap = {}
    for key in PENDING_KEYS:
        val = result.get(key)
        snap[key] = dict(val) if isinstance(val, dict) else val
    return snap


def _is_decline(user_text: str) -> bool:
    """Shudh mana/cancel hai kya (supervisor G2 revision niyam mirror).

    "Nahi, Keratin kar do parso 5 baje" decline NAHI hai — date/time
    signal wala badlaav hai, state aage badhna chahiye. Sirf bina
    revision-signal wala cancel hi pending saaf kar sakta hai.
    """
    low = " ".join((user_text or "").lower().split())
    cancel = (
        any(w == low or w in low.split() for w in _CANCEL_WORDS_M)
        or "mat karo" in low
        or "rehne do" in low
    )
    if not cancel:
        return False
    revision = (
        any(w in low for w in _DATE_WORDS_M)
        or "baje" in low
        or bool(_TIME_RE_M.search(low))
    )
    return not revision


def assert_state_preserved(before, after, reply, user_text) -> None:
    """Pending state fragment turn par chup-chaap gayab na ho.

    Niyam: pehle koi pending set tha aur user ne shudh mana/cancel
    nahi bola, to turn ke baad ya to koi pending bacha/aage badha
    hona chahiye, ya reply me missing field (service/din/samay)
    dobara poochha gaya ho. Greeting sawal pending ke hote hue
    hamesha leak hai. Fail message gayab keys ke naam deta hai.
    Terminal turns (booking pakki / shudh cancel) par ye helper
    mat chalao — wahan state khatm hona hi sahi hai.
    """
    before = before or {}
    after = after or {}
    before_set = [k for k in PENDING_KEYS if before.get(k)]
    if not before_set:
        return
    reply = reply or ""
    assert CLARIFY_Q.lower() not in reply.lower(), (
        f"greeting leak: pending {before_set} ke hote hue greeting "
        f"sawal aaya (user={user_text!r}): {reply!r}"
    )
    if _is_decline(user_text):
        return
    after_set = [k for k in PENDING_KEYS if after.get(k)]
    if after_set:
        return
    reply_low = reply.lower()
    if any(marker in reply_low for marker in _REASK_MARKERS):
        return
    assert False, (
        f"state silent reset: pending keys {before_set} gayab ho gaye "
        f"aur reply me missing field dobara bhi nahi poochha gaya "
        f"(user={user_text!r}): {reply!r}"
    )


async def _free_haircut_slot(s, biz):
    """check_slots se pakka free Haircut slot + usi ka Hinglish message.

    "agle hafte <din>" wala slot 7-13 din aage ka hota hai aur
    check_slots se free pakka kiya jata hai — test asal bookings par
    nirbhar nahi rehta.
    """
    svc = (
        await s.execute(
            select(Service).where(Service.business_id == biz.id, Service.name == "Haircut")
        )
    ).scalars().first()
    assert svc is not None, "Haircut service seed me nahi mili"
    staff_id = (
        await s.execute(
            select(Staff.id)
            .where(Staff.business_id == biz.id, Staff.active.is_(True))
            .order_by(Staff.id)
            .limit(1)
        )
    ).scalar_one()
    base = NOW.date()
    for widx in range(6):  # Sunday (band) chhod kar
        days_ahead = (widx - base.weekday()) % 7
        if days_ahead == 0:
            days_ahead = 7
        if days_ahead < 7:
            days_ahead += 7  # parser ka "agle hafte" niyam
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
    raise AssertionError("agle hafte koi free Haircut slot nahi mila")


async def _free_keratin_slot(s, biz):
    """check_slots se pakka free Keratin slot + discount message."""
    svc = (
        await s.execute(
            select(Service).where(Service.business_id == biz.id, Service.name == "Keratin")
        )
    ).scalars().first()
    assert svc is not None, "Keratin service seed me nahi mili"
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
            s, business_id=biz.id, staff_id=staff_id, service_id=svc.id,
            target_date=candidate, now=NOW,
        )
        for slot in slots:
            slot_ist = slot.astimezone(IST)
            if slot_ist.minute == 0 and 13 <= slot_ist.hour <= 18:
                period = "dopahar" if slot_ist.hour < 16 else "shaam"
                message = (
                    f"Agle hafte {_WEEKDAY_NAMES[widx]} {period} "
                    f"{slot_ist.hour - 12} baje Keratin par 600 discount do"
                )
                return message, slot_ist
    raise AssertionError("agle hafte koi free Keratin slot nahi mila")


async def _owner_admin(s, biz):
    admin = (
        await s.execute(
            select(AdminUser).where(AdminUser.business_id == biz.id, AdminUser.role == "owner")
        )
    ).scalars().first()
    assert admin is not None, "owner admin seed me nahi mila"
    return admin


async def _drain_job_done(s, job_id, *, llm, sender):
    """Fix8: sleep-poll ki jagah deterministic drain.

    Registered kick tasks await hote hain; bacha 'pending' job
    test engine par inline claim hokar chalta hai (process_job ka
    claim atomic hai — double-process nahi). Drain ke baad
    expire_all + fresh Job row wapas, taaki purane asserts aur
    unke baad ke await-refresh waisi hi rahen.
    """
    factory = async_sessionmaker(bind=s.bind, class_=AsyncSession, expire_on_commit=False)
    await drain_kick_jobs([job_id], llm=llm, sender=sender, session_factory=factory)
    s.expire_all()
    return await s.get(Job, int(job_id), populate_existing=True)


def _run(coro_fn):
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    Session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    cust_ids: list[int] = []
    try:
        async def _main():
            async with Session() as s:
                biz = await _setup(s)
                await coro_fn(s, biz, cust_ids)

        asyncio.run(_main())
    finally:
        asyncio.run(_cleanup(engine, Session, cust_ids))


def test_g1_hi_greeting_no_order_buttons():
    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "g1")
        cust_ids.append(cust.id)
        r = await _turn(s, biz, cust, conv, "Hi")
        assert CLARIFY_Q in r["reply"], r["reply"]
        assert r.get("reply_kind") is None, r
        assert r.get("pending_order") is None
        sender = await _send_capture(s, biz, cust, conv, r)
        assert len(sender.texts) == 1 and sender.buttons == [] and sender.lists == [], vars(sender)
        assert await _orders(s, cust) == []
        assert await _appointments(s, cust) == []

    _run(_case)


def test_g2_order_later_hi_then_confirm_same_conversation():
    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "g2")
        cust_ids.append(cust.id)

        # 1) Order summary + order buttons.
        r1 = await _turn(s, biz, cust, conv, "Keratin ke saath hair spa bhi add kar do")
        assert "Aapka order ye raha" in r1["reply"], r1["reply"]
        assert "Total: ₹3,399" in r1["reply"], r1["reply"]
        assert r1.get("reply_kind") == "order", r1
        assert r1.get("pending_order") is not None
        sender1 = await _send_capture(s, biz, cust, conv, r1)
        assert sender1.button_ids() == ["order_confirm", "order_later"], vars(sender1)
        assert sender1.lists == []
        assert await _orders(s, cust) == [], "confirm ke bina order nahi"

        # 2) Baad me bataunga: order pending raha, buttons wahi.
        #    Fix38 G: ye explicit order_later faisla hai — G13
        #    greeting-resume ise nahi katega; jawab order buttons ke
        #    saath aata hai aur order abhi bhi nahi bana.
        r2 = await _turn(s, biz, cust, conv, "Baad me bataunga")
        assert "Order yahin rakha hai" in r2["reply"], r2["reply"]
        assert r2.get("pending_order") is not None
        assert r2.get("reply_kind") == "order", r2
        sender2 = await _send_capture(s, biz, cust, conv, r2)
        assert sender2.button_ids() == ["order_confirm", "order_later"], vars(sender2)
        assert await _orders(s, cust) == []

        # 3) Hi (G13): pending order par greeting sawal NAHI — contextual
        #    resume (order ka naam + Total), order buttons bhi NAHI
        #    (18:11 wala bug), pending order state me raha.
        r3 = await _turn(s, biz, cust, conv, "Hi")
        assert CLARIFY_Q not in r3["reply"], r3["reply"]
        # G13 resume key facts: dono services ke naam + Total 3399.
        assert "Keratin" in r3["reply"] and "Hair Spa" in r3["reply"], r3["reply"]
        assert "3,399" in r3["reply"], r3["reply"]
        assert r3.get("reply_kind") is None, r3
        assert r3.get("pending_order") is not None, "pending order Hi par mitna nahi chahiye"
        sender3 = await _send_capture(s, biz, cust, conv, r3)
        assert len(sender3.texts) == 1, vars(sender3)
        assert sender3.buttons == [] and sender3.lists == [], vars(sender3)
        assert await _orders(s, cust) == []

        # 4) Order confirm: Order banta hai + slot step.
        r4 = await _turn(s, biz, cust, conv, "Order confirm")
        assert "Order mil gaya hai" in r4["reply"], r4["reply"]
        assert r4.get("pending_order") is None
        assert r4.get("reply_kind") == "slot_list", r4
        orders = await _orders(s, cust)
        assert len(orders) == 1 and float(orders[0].total_inr) == 3399.0, orders
        lead = (
            await s.execute(select(Lead).where(Lead.customer_id == cust.id))
        ).scalar_one()
        assert lead.score == "hot"

    _run(_case)


def test_g3_slot_list_turn_has_no_order_buttons():
    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "g3")
        cust_ids.append(cust.id)
        r1 = await _turn(s, biz, cust, conv, "Keratin ke saath hair spa bhi add kar do")
        assert r1.get("reply_kind") == "order", r1
        r2 = await _turn(s, biz, cust, conv, "Order confirm")
        assert r2.get("reply_kind") == "slot_list", r2
        assert r2.get("pending_order") is None
        sender = await _send_capture(s, biz, cust, conv, r2)
        assert len(sender.lists) == 1, vars(sender)
        assert sender.buttons == [], vars(sender)
        assert "order_confirm" not in sender.button_ids()

    _run(_case)


def test_g4_price_haan_slot_tap_books_same_conversation():
    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "g4")
        cust_ids.append(cust.id)

        # 1) Price: ₹500 + booking offer, koi buttons nahi.
        r1 = await _turn(s, biz, cust, conv, "Haircut ka price kya hai")
        assert "₹500" in r1["reply"], r1["reply"]
        assert "book kar doon" in r1["reply"], r1["reply"]
        assert r1.get("reply_kind") is None, r1
        assert r1.get("pending_action") is None
        marker = r1.get("pending_booking_service")
        assert marker is not None and marker["service_name"] == "Haircut", marker
        assert await _appointments(s, cust) == []

        # 2) Haan: booking aage badhta hai (din-samay sawal), greeting
        #    sawal dobara nahi, booking abhi bhi nahi bani.
        _before_g4 = snapshot_pending(r1)
        r2 = await _turn(s, biz, cust, conv, "Haan")
        assert r2["intent"] == "booking", r2["reply"]
        assert CLARIFY_Q not in r2["reply"], r2["reply"]
        assert "Haircut" in r2["reply"] and "kaun se din" in r2["reply"], r2["reply"]
        assert r2.get("reply_kind") is None, r2
        assert await _appointments(s, cust) == []
        # Matrix wiring: price-offer marker Haan par gayab nahi —
        # booking context me aage badha (din-samay re-ask ke saath).
        assert_state_preserved(_before_g4, snapshot_pending(r2), r2["reply"], "Haan")

        # 3) Din-samay: pakka samay bola + free slot mila -> UX
        #    fix 1: seedha confirm card (slot list nahi), teesra
        #    "Slots dekhein" button saath me.
        message, slot_ist = await _free_haircut_slot(s, biz)
        r3 = await _turn(s, biz, cust, conv, message)
        assert r3.get("reply_kind") == "confirm", r3
        assert "(Reply 'haan'" not in r3["reply"], r3["reply"]
        offer = r3.get("pending_offer")
        assert offer is not None, r3["reply"]
        assert offer.get("confirm_ready") is True, offer
        proposed = datetime.fromisoformat(str(offer["proposed_starts_at"])).astimezone(IST)
        assert proposed == slot_ist, (proposed, slot_ist)
        # Fix38 G: slots trim NAHI hote — poori din ki list
        # pending_offer me rehti hai taaki "Slots dekhein" par
        # wahi list khule aur dusra samay bhi match ho.
        offer_slots = [datetime.fromisoformat(i).astimezone(IST) for i in offer["slots"]]
        assert slot_ist in offer_slots, offer_slots
        assert len(offer_slots) >= 2, offer_slots
        assert r3.get("pending_booking_service") is None
        sender3 = await _send_capture(s, biz, cust, conv, r3)
        assert sender3.lists == [], vars(sender3)
        assert sender3.button_ids() == ["confirm_yes", "show_slots", "confirm_no"], vars(sender3)
        assert await _appointments(s, cust) == [], "confirm ke bina booking nahi"

        # 3b) "Slots dekhein": wahi din ki slot list khulti hai,
        #     booking abhi bhi nahi.
        _before_g4b = snapshot_pending(r3)
        r3b = await _turn(s, biz, cust, conv, "Slots dekhein")
        assert r3b.get("reply_kind") == "slot_list", r3b
        assert CLARIFY_Q not in r3b["reply"], r3b["reply"]
        offer = r3b.get("pending_offer")
        assert offer is not None, r3b["reply"]
        offer_slots = [datetime.fromisoformat(i).astimezone(IST) for i in offer["slots"]]
        assert slot_ist in offer_slots, offer_slots
        sender3b = await _send_capture(s, biz, cust, conv, r3b)
        assert len(sender3b.lists) == 1 and sender3b.buttons == [], vars(sender3b)
        assert await _appointments(s, cust) == [], "list khulne se booking nahi"
        # Matrix wiring: Slots dekhein par confirm-card offer gayab
        # nahi — wahi din ki list dobara khuli.
        assert_state_preserved(_before_g4b, snapshot_pending(r3b), r3b["reply"], "Slots dekhein")

        # 4) Slot tap: Haan/Nahi confirm jata hai, list dobara nahi.
        tap_id = build_slot_row_id(slot_ist, int(offer["staff_id"]))
        r4 = await _turn(s, biz, cust, conv, slot_ist.strftime("%I:%M %p").lstrip("0"), slot_tap_id=tap_id)
        assert r4.get("reply_kind") == "confirm", r4
        assert r4.get("pending_action") is not None, r4["reply"]
        assert "confirm kar doon" in r4["reply"], r4["reply"]
        assert "(Reply 'haan'" not in r4["reply"], r4["reply"]
        sender4 = await _send_capture(s, biz, cust, conv, r4)
        assert sender4.lists == [], vars(sender4)
        assert sender4.button_ids() == ["confirm_yes", "show_slots", "confirm_no"], vars(sender4)
        assert await _appointments(s, cust) == [], "tap akela booking nahi karta"

        # 5) Haan: booking pakki, Appointment ID ke saath.
        r5 = await _turn(s, biz, cust, conv, "Haan")
        assert "Appointment ID" in r5["reply"], r5["reply"]
        assert r5.get("reply_kind") is None, r5
        assert r5.get("pending_action") is None and r5.get("pending_offer") is None
        appts = await _appointments(s, cust)
        assert len(appts) == 1, appts
        assert appts[0].status == "confirmed"
        assert appts[0].starts_at.astimezone(IST) == slot_ist, appts[0].starts_at
        await _assert_enriched_booking(s, biz, r5["reply"], appts[0])

    _run(_case)


def test_g5_ipl_scope_reply_no_button_leak():
    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "g5")
        cust_ids.append(cust.id)
        # Pehle price-offer state banao, phir off-topic: marker saaf,
        # scope reply plain text, koi buttons leak nahi.
        r1 = await _turn(s, biz, cust, conv, "Haircut ka price kya hai")
        assert r1.get("pending_booking_service") is not None
        r2 = await _turn(s, biz, cust, conv, "IPL match kab hai")
        assert r2["intent"] == "offtopic", r2["reply"]
        assert "scope me nahi hai" in r2["reply"], r2["reply"]
        assert CLARIFY_Q not in r2["reply"], r2["reply"]
        assert "kaun se din" not in r2["reply"], r2["reply"]
        assert r2.get("reply_kind") is None, r2
        assert r2.get("pending_booking_service") is None, r2
        sender = await _send_capture(s, biz, cust, conv, r2)
        assert len(sender.texts) == 1 and sender.buttons == [] and sender.lists == [], vars(sender)
        assert await _appointments(s, cust) == []

    _run(_case)


def test_g6_discount_approval_pending_no_order_buttons():
    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "g6")
        cust_ids.append(cust.id)
        r = await _turn(s, biz, cust, conv, "Keratin par 600 discount do")
        assert r.get("approval_pending") is True, r
        assert "bhej di hai" in r["reply"], r["reply"]
        assert r.get("reply_kind") is None, r
        assert r.get("pending_order") is None
        sender = await _send_capture(s, biz, cust, conv, r)
        assert len(sender.texts) == 1 and sender.buttons == [] and sender.lists == [], vars(sender)
        appr = (
            await s.execute(
                select(Approval).where(
                    Approval.conversation_id == conv.id, Approval.status == "pending"
                )
            )
        ).scalars().first()
        assert appr is not None, "approval pending record banna chahiye"
        _assert_approval_fresh(appr)
        assert await _orders(s, cust) == []
        assert await _appointments(s, cust) == [], "approval ke bina discount booking nahi"

    _run(_case)


def test_g7_keratin_info_price_offer_no_forced_booking():
    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "g7")
        cust_ids.append(cust.id)
        r1 = await _turn(s, biz, cust, conv, "keratin kya hota hai")
        assert r1["intent"] == "support", r1["reply"]
        assert "2500" in r1["reply"].replace(",", ""), r1["reply"]
        assert r1.get("pending_action") is None and r1.get("pending_offer") is None
        assert r1.get("reply_kind") is None, r1
        marker = r1.get("pending_booking_service")
        assert marker is not None and marker["service_name"] == "Keratin", marker
        assert await _appointments(s, cust) == []
        # Offer par Haan: booking ka agla sawal aata hai, lekin booking
        # zabardasti nahi banti (din-samay abhi baki hai).
        r2 = await _turn(s, biz, cust, conv, "Haan")
        assert r2["intent"] == "booking", r2["reply"]
        assert "Keratin" in r2["reply"] and "kaun se din" in r2["reply"], r2["reply"]
        assert await _appointments(s, cust) == []

    _run(_case)


def test_worker_buttons_follow_reply_kind_not_stale_state():
    """Worker payload: buttons reply_kind se, stale pending state se nahi."""

    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "worker")
        cust_ids.append(cust.id)
        conv.last_inbound_at = NOW
        await s.commit()

        stale_order = {"items": [{"service_id": 4, "name": "Keratin", "price_inr": "2500"}], "total_inr": "2500"}
        stale_action = {
            "tool_name": "book_appointment",
            "arguments": {"service_id": 1, "staff_id": 1, "starts_at": "2026-12-21T16:00:00+05:30"},
            "human_summary": "kal 4 baje Haircut",
        }
        offer = {
            "service_id": 1,
            "service_name": "Haircut",
            "price_inr": "500",
            "human_date": "Kal, 21 Dec",
            "slots": ["2026-12-21T16:00:00+05:30", "2026-12-21T17:30:00+05:30"],
            "staff_id": 1,
        }

        async def _send(**kwargs):
            sender = _FakeSender()
            await _send_whatsapp_reply(
                s,
                sender=sender,
                business_id=biz.id,
                customer=cust,
                conversation=conv,
                now=NOW,
                **kwargs,
            )
            return sender

        # W1: greeting + stale pending_order -> plain text (asal bug).
        w1 = await _send(
            reply_text="Aapko appointment book karni hai ya service/price ke baare me jaankari chahiye?",
            pending_action=None,
            pending_order=stale_order,
            reply_kind=None,
        )
        assert len(w1.texts) == 1 and w1.buttons == [] and w1.lists == [], vars(w1)

        # W2: order summary -> order buttons.
        w2 = await _send(
            reply_text="Aapka order ye raha: Total ₹2,500",
            pending_action=None,
            pending_order=stale_order,
            reply_kind="order",
        )
        assert w2.button_ids() == ["order_confirm", "order_later"], vars(w2)
        assert w2.lists == []

        # W3: slot list turn + stale pending_order -> list, order buttons nahi.
        w3 = await _send(
            reply_text="Order mil gaya hai. Ab time pakka kar lete hain",
            pending_action=stale_action,
            pending_offer=offer,
            pending_order=stale_order,
            reply_kind="slot_list",
        )
        assert len(w3.lists) == 1 and w3.buttons == [], vars(w3)

        # W4: confirm turn + pending_offer -> Haan/Nahi, list dobara nahi.
        w4 = await _send(
            reply_text="Kya main kal 4 baje Haircut confirm kar doon?",
            pending_action=stale_action,
            pending_offer=offer,
            reply_kind="confirm",
        )
        assert w4.lists == [], vars(w4)
        assert w4.button_ids() == ["confirm_yes", "show_slots", "confirm_no"], vars(w4)

        # W4b: confirm + ek hi slot wala offer -> Slots dekhein nahi
        # (list arth nahi rakhti), sirf Haan/Nahi.
        w4b = await _send(
            reply_text="Kya main kal 4 baje Haircut confirm kar doon?",
            pending_action=stale_action,
            pending_offer={**offer, "slots": ["2026-12-21T16:00:00+05:30"]},
            reply_kind="confirm",
        )
        assert w4b.button_ids() == ["confirm_yes", "confirm_no"], vars(w4b)

        # W4c: cancel confirm + 2-slot offer -> Slots dekhein nahi
        # (button sirf book_appointment confirm par).
        cancel_action = {
            "tool_name": "cancel_appointment",
            "arguments": {"appointment_id": 7},
            "human_summary": "kal 4 baje Haircut",
        }
        w4c = await _send(
            reply_text="Kya main kal 4 baje Haircut cancel confirm kar doon?",
            pending_action=cancel_action,
            pending_offer=offer,
            reply_kind="confirm",
        )
        assert w4c.button_ids() == ["confirm_yes", "confirm_no"], vars(w4c)

        # W5: plain reply + stale pending_action -> text, Haan/Nahi leak nahi.
        w5 = await _send(
            reply_text="Haircut ka price ₹500 hai.",
            pending_action=stale_action,
            pending_offer=offer,
            reply_kind=None,
        )
        assert len(w5.texts) == 1 and w5.buttons == [] and w5.lists == [], vars(w5)

    _run(_case)


# ---------------------------------------------------------------------------
# Category-parametrized golden (user chinta 2026-12-20 18:18 IST):
# engine ek hai, category sirf template config hai (TRD §10.1 —
# TYPE_TEMPLATES dashboard.py me, tool allow-list registry.py me).
# Wahi sequences chaaro type par chalti hain: engine asserts (buttons
# leak nahi, state clear, grounding, handoff) har type par same;
# category asserts sirf template farak par (label, tool allow-list,
# business naam, kirana par slot nahi order).
# ---------------------------------------------------------------------------

_CATEGORY_HOURS = {
    "mon": ["10:00", "19:00"],
    "tue": ["10:00", "19:00"],
    "wed": ["10:00", "19:00"],
    "thu": ["10:00", "19:00"],
    "fri": ["10:00", "19:00"],
    "sat": ["10:00", "19:00"],
    "sun": None,
}

# (service/item naam, duration_min ya None, price, unit_label ya None)
_CATEGORY_SERVICES = {
    "kirana": [
        ("Atta", None, "450", "10 kg"),
        ("Cheeni", None, "45", "1 kg"),
        ("Chawal", None, "650", "10 kg"),
    ],
    "clinic": [
        ("Doctor Consultation", 30, "800", None),
        ("Blood Test", 15, "600", None),
        ("X Ray", 20, "1200", None),
    ],
    "coaching": [
        ("Maths Course", 60, "5000", None),
        ("Science Course", 60, "4500", None),
        ("English Course", 60, "4000", None),
    ],
}

_CATEGORY_CFG = {
    "salon": {
        "order_msg": "Keratin ke saath hair spa bhi add kar do",
        "order_total": "3,399",
        "order_first_service": "Keratin",
        "price_msg": "Haircut ka price kya hai",
        "price_text": "₹500",
        "price_service": "Haircut",
        "discount_msg": "Keratin par 600 discount do",
        "discount_service": "Keratin",
        "info_msg": "keratin kya hota hai",
        "info_price": "2500",
        "info_service": "Keratin",
    },
    "kirana": {
        "order_msg": "Atta ke saath cheeni bhi add kar do",
        "order_total": "495",
        "order_first_service": "Atta",
        "price_msg": "Atta ka price kya hai",
        "price_text": "₹450",
        "price_service": "Atta",
        "discount_msg": "Atta par 600 discount do",
        "discount_service": "Atta",
        "info_msg": "atta kya hota hai",
        "info_price": "450",
        "info_service": "Atta",
    },
    "clinic": {
        "order_msg": "Doctor Consultation ke saath blood test bhi add kar do",
        "order_total": "1,400",
        "order_first_service": "Doctor Consultation",
        "price_msg": "Doctor Consultation ka price kya hai",
        "price_text": "₹800",
        "price_service": "Doctor Consultation",
        "discount_msg": "Doctor Consultation par 600 discount do",
        "discount_service": "Doctor Consultation",
        "info_msg": "blood test kya hota hai",
        "info_price": "600",
        "info_service": "Blood Test",
    },
    "coaching": {
        "order_msg": "Maths Course ke saath science course bhi add kar do",
        "order_total": "9,500",
        "order_first_service": "Maths Course",
        "price_msg": "Maths Course ka price kya hai",
        "price_text": "5000",
        "price_service": "Maths Course",
        "discount_msg": "Maths Course par 600 discount do",
        "discount_service": "Maths Course",
        "info_msg": "science course kya hota hai",
        "info_price": "4500",
        "info_service": "Science Course",
    },
}

_BOOKING_TYPES = {"salon", "clinic", "coaching"}


async def _make_category_business(s: AsyncSession, biz_type: str):
    """Type ka demo business template data se banao (salon = seed)."""
    if biz_type == "salon":
        biz = await _setup(s)
        admin = (
            await s.execute(
                select(AdminUser).where(
                    AdminUser.business_id == biz.id, AdminUser.role == "owner"
                )
            )
        ).scalars().first()
        return biz, admin, False
    tag = uuid.uuid4().hex[:8]
    biz = Business(
        name=TYPE_TEMPLATES[biz_type]["demo_name"],
        type=biz_type,
        timezone="Asia/Kolkata",
        wa_phone_number_id=f"gold_{biz_type}_{tag}",
        owner_wa_id="919999999999",
        opening_hours=dict(_CATEGORY_HOURS),
        settings={},
        onboarding_status="completed",
    )
    s.add(biz)
    await s.flush()
    admin = AdminUser(
        business_id=biz.id,
        username=f"goldowner_{biz_type}_{tag}",
        password_hash=PasswordHash.recommended().hash("gold-test-pass"),
        role="owner",
    )
    s.add(admin)
    for name, duration, price, unit in _CATEGORY_SERVICES[biz_type]:
        s.add(
            Service(
                business_id=biz.id,
                name=name,
                duration_min=duration,
                price_inr=Decimal(price),
                unit_label=unit,
                status="live",
                active=True,
            )
        )
    s.add(Staff(business_id=biz.id, name="Mehta", working_hours=dict(_CATEGORY_HOURS), active=True))
    await s.commit()
    await s.refresh(biz)
    await s.refresh(admin)
    return biz, admin, True


async def _cleanup_category(s: AsyncSession, biz_id: int, cust_ids: list[int]):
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
    await s.commit()
    biz = await s.get(Business, biz_id)
    if biz is not None and biz.type != "salon":
        await s.execute(delete(Service).where(Service.business_id == biz_id))
        await s.execute(delete(Staff).where(Staff.business_id == biz_id))
        await s.execute(delete(AdminUser).where(AdminUser.business_id == biz_id))
        await s.delete(biz)
        await s.commit()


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


def test_category_templates_and_tool_allowlists():
    """Template farak: label + tool allow-list (TRD §10.1)."""
    expected_labels = {
        "salon": "Bookings",
        "kirana": "Orders",
        "clinic": "Appointments",
        "coaching": "Admissions",
    }
    for biz_type, label in expected_labels.items():
        assert TYPE_TEMPLATES[biz_type]["action_label"] == label, biz_type
        booking_tools = {t["name"] for t in allowed_tools_for_business(biz_type, "booking")}
        support_tools = {t["name"] for t in allowed_tools_for_business(biz_type, "support")}
        assert {"get_live_prices", "search_kb", "request_handoff"} <= support_tools, biz_type
        if biz_type in _BOOKING_TYPES:
            assert {"check_slots", "book_appointment"} <= booking_tools, biz_type
        else:
            # Kirana par slot booking tools hain hi nahi — order
            # deterministic raaste se banta hai.
            assert booking_tools == set(), booking_tools


@pytest.mark.parametrize("biz_type", ["salon", "kirana", "clinic", "coaching"])
def test_category_golden_engine(biz_type):
    cfg = _CATEGORY_CFG[biz_type]
    is_booking = biz_type in _BOOKING_TYPES
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    Session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    cust_ids: list[int] = []
    biz_id = None
    try:
        async def _case():
            nonlocal biz_id
            async with Session() as s:
                biz, admin, _own = await _make_category_business(s, biz_type)
                biz_id = biz.id
                demo_name = TYPE_TEMPLATES[biz_type]["demo_name"]
                assert biz.name == demo_name
                cust, conv = await _new_customer(s, biz, f"cat{biz_type}")
                cust_ids.append(cust.id)

                # 1) Hi: greeting saaf, buttons nahi.
                r = await _turn(s, biz, cust, conv, "Hi")
                assert CLARIFY_Q in r["reply"], r["reply"]
                assert r.get("reply_kind") is None, r
                sender = await _send_capture(s, biz, cust, conv, r)
                assert len(sender.texts) == 1 and sender.buttons == [] and sender.lists == []

                # 2) Order summary: sahi business naam + total + buttons.
                r = await _turn(s, biz, cust, conv, cfg["order_msg"])
                assert demo_name in r["reply"], r["reply"]
                assert f"Total: ₹{cfg['order_total']}" in r["reply"], r["reply"]
                assert r.get("reply_kind") == "order", r
                sender = await _send_capture(s, biz, cust, conv, r)
                assert sender.button_ids() == ["order_confirm", "order_later"], vars(sender)
                assert await _orders(s, cust) == []

                # 3) Baad me bataunga -> Hi (G13): greeting sawal NAHI,
                #    pending order ka resume (Total ke saath), buttons nahi.
                r = await _turn(s, biz, cust, conv, "Baad me bataunga")
                assert r.get("pending_order") is not None
                r = await _turn(s, biz, cust, conv, "Hi")
                assert CLARIFY_Q not in r["reply"], r["reply"]
                assert f"₹{cfg['order_total']}" in r["reply"], r["reply"]
                assert r.get("reply_kind") is None, r
                assert r.get("pending_order") is not None
                sender = await _send_capture(s, biz, cust, conv, r)
                assert sender.buttons == [] and sender.lists == [], vars(sender)
                assert await _orders(s, cust) == []

                # 4) Order confirm: Order banta hai.
                r = await _turn(s, biz, cust, conv, "Order confirm")
                assert "Order mil gaya hai" in r["reply"], r["reply"]
                assert r.get("pending_order") is None
                orders = await _orders(s, cust)
                assert len(orders) == 1, orders
                first_appt_id = None
                if is_booking:
                    # Slot step: list jayegi, order buttons nahi.
                    assert r.get("reply_kind") == "slot_list", r
                    offer = r.get("pending_offer")
                    assert offer is not None, r["reply"]
                    sender = await _send_capture(s, biz, cust, conv, r)
                    assert len(sender.lists) == 1 and sender.buttons == [], vars(sender)
                    # Slot tap -> Haan/Nahi -> booking pakki.
                    proposed = datetime.fromisoformat(str(offer["proposed_starts_at"])).astimezone(IST)
                    tap_id = build_slot_row_id(proposed, int(offer["staff_id"]))
                    r = await _turn(s, biz, cust, conv, "slot", slot_tap_id=tap_id)
                    assert r.get("reply_kind") == "confirm", r
                    r = await _turn(s, biz, cust, conv, "Haan")
                    assert "Appointment ID" in r["reply"], r["reply"]
                    appts = await _appointments(s, cust)
                    assert len(appts) == 1 and appts[0].status == "confirmed", appts
                    first_appt_id = appts[0].id
                    assert _appt_id_from_reply(r["reply"]) == first_appt_id, r["reply"]
                else:
                    # Kirana: slot step nahi, delivery wala sach, koi
                    # appointment nahi banti.
                    assert r.get("reply_kind") is None, r
                    assert r.get("pending_offer") is None
                    assert "delivery pakka karegi" in r["reply"], r["reply"]
                    assert "appointment" not in r["reply"].lower(), r["reply"]
                    sender = await _send_capture(s, biz, cust, conv, r)
                    assert sender.lists == [] and sender.buttons == [], vars(sender)
                    assert await _appointments(s, cust) == []

                # 5) Price -> Haan continuity.
                r = await _turn(s, biz, cust, conv, cfg["price_msg"])
                assert cfg["price_text"].replace(",", "") in r["reply"].replace(",", ""), r["reply"]
                assert r.get("reply_kind") is None, r
                marker = r.get("pending_booking_service")
                assert marker is not None and marker["service_name"] == cfg["price_service"], marker
                if not is_booking:
                    assert "appointment" not in r["reply"].lower(), r["reply"]
                    assert "order kar doon" in r["reply"], r["reply"]
                r = await _turn(s, biz, cust, conv, "Haan")
                if is_booking:
                    assert r["intent"] == "booking", r["reply"]
                    assert cfg["price_service"] in r["reply"] and "kaun se din" in r["reply"], r["reply"]
                    # Free slot + pakka samay -> UX fix 1: seedha
                    # confirm card -> Haan -> booking.
                    message, slot_ist = await _free_slot(s, biz, cfg["price_service"])
                    r = await _turn(s, biz, cust, conv, message)
                    assert r.get("reply_kind") == "confirm", r
                    offer = r.get("pending_offer")
                    assert offer is not None
                    assert offer.get("confirm_ready") is True, offer
                    sender = await _send_capture(s, biz, cust, conv, r)
                    assert sender.button_ids() == ["confirm_yes", "show_slots", "confirm_no"], vars(sender)
                    r = await _turn(s, biz, cust, conv, "Haan")
                    assert "Appointment ID" in r["reply"], r["reply"]
                    appts = await _appointments(s, cust)
                    assert len(appts) == 2, appts
                    await _assert_enriched_booking(s, biz, r["reply"], appts[-1])
                    # Dusri booking asal me dusri row hai: ID pehli se
                    # alag, starts_at dusre slot se match (F1 — purana
                    # idempotency key dusri booking par pehli ka ID
                    # lauta raha tha).
                    assert appts[1].id != first_appt_id, appts
                    assert _appt_id_from_reply(r["reply"]) == appts[1].id, r["reply"]
                    assert appts[1].starts_at.astimezone(IST) == slot_ist, (
                        appts[1].starts_at,
                        slot_ist,
                    )
                    # Wahi booking ki retry (same idempotency key)
                    # purani row hi lautaaye — duplicate row nahi.
                    again = await book_appointment(
                        s,
                        business_id=biz.id,
                        customer_id=cust.id,
                        service_id=appts[1].service_id,
                        staff_id=appts[1].staff_id,
                        starts_at=appts[1].starts_at,
                        idempotency_key=appts[1].idempotency_key,
                        confirmed=True,
                        now=NOW,
                    )
                    assert again.id == appts[1].id, again
                    assert len(await _appointments(s, cust)) == 2
                else:
                    # Kirana Haan: ek item ka order summary, slot sawal nahi.
                    assert r.get("reply_kind") == "order", r
                    assert "Aapka order ye raha" in r["reply"], r["reply"]
                    assert "kaun se din" not in r["reply"], r["reply"]
                    r = await _turn(s, biz, cust, conv, "Order confirm")
                    assert "Order mil gaya hai" in r["reply"], r["reply"]
                    orders = await _orders(s, cust)
                    assert len(orders) == 2, orders
                    assert await _appointments(s, cust) == []

                # 6) Off-topic: scope reply sahi business naam ke saath.
                r = await _turn(s, biz, cust, conv, "IPL match kab hai")
                assert r["intent"] == "offtopic", r["reply"]
                assert demo_name in r["reply"], r["reply"]
                assert r.get("reply_kind") is None, r
                assert r.get("pending_booking_service") is None, r

                # 7) Info sawal: live price, zabardasti booking/order nahi.
                orders_before = len(await _orders(s, cust))
                appts_before = len(await _appointments(s, cust))
                r = await _turn(s, biz, cust, conv, cfg["info_msg"])
                assert r["intent"] == "support", r["reply"]
                assert cfg["info_price"].replace(",", "") in r["reply"].replace(",", ""), r["reply"]
                assert r.get("pending_action") is None, r["reply"]
                assert r.get("reply_kind") is None, r
                assert len(await _orders(s, cust)) == orders_before
                assert len(await _appointments(s, cust)) == appts_before

                # 8) Discount: approval pending, buttons leak nahi;
                #    reject par mana + continuity.
                r = await _turn(s, biz, cust, conv, cfg["discount_msg"])
                assert r.get("approval_pending") is True, r
                assert r.get("reply_kind") is None, r
                assert r.get("pending_order") is None
                sender = await _send_capture(s, biz, cust, conv, r)
                assert sender.buttons == [] and sender.lists == [], vars(sender)
                appr = (
                    await s.execute(
                        select(Approval).where(
                            Approval.conversation_id == conv.id, Approval.status == "pending"
                        )
                    )
                ).scalars().first()
                assert appr is not None
                _assert_approval_fresh(appr)
                fake = _FakeSender()
                out = await decide_approval(
                    appr.id,
                    payload=ApprovalDecision(decision="rejected"),
                    admin=admin,
                    db=s,
                    sender=fake,
                )
                assert out["status"] == "rejected"
                assert out["customer_message_sent"] is True, out
                assert any("approve nahi kiya" in t for _, t in fake.texts), fake.texts
                r = await _turn(s, biz, cust, conv, "Haan")
                if is_booking:
                    assert cfg["discount_service"] in r["reply"] and "kaun se din" in r["reply"], r["reply"]
                else:
                    assert r.get("reply_kind") == "order", r
                    assert "Aapka order ye raha" in r["reply"], r["reply"]
                    r = await _turn(s, biz, cust, conv, "Order confirm")
                    orders = await _orders(s, cust)
                    assert float(orders[-1].total_inr) == 450.0, orders[-1].total_inr

        asyncio.run(_case())
    finally:
        if biz_id is not None:
            async def _clean():
                async with Session() as s:
                    await _cleanup_category(s, biz_id, cust_ids)

            asyncio.run(_clean())
        asyncio.run(engine.dispose())


def test_kirana_discount_order_final_price():
    """Kirana discount: within-limit aur approved dono final price par order."""

    async def _case(s, biz, cust_ids):
        biz, admin, _own = await _make_category_business(s, "kirana")
        cust, conv = await _new_customer(s, biz, "kirana-disc")
        cust_ids.append(cust.id)
        try:
            # Within-limit (₹40 = Atta ₹450 ka ~9%, limit 10%):
            # seedha final price wala order summary.
            r = await _turn(s, biz, cust, conv, "Atta par 40 discount do")
            assert r.get("reply_kind") == "order", r
            assert "₹410" in r["reply"], r["reply"]
            assert "appointment" not in r["reply"].lower(), r["reply"]
            r = await _turn(s, biz, cust, conv, "Order confirm")
            orders = await _orders(s, cust)
            assert len(orders) == 1 and float(orders[0].total_inr) == 410.0, orders
            items = (
                await s.execute(select(OrderItem).where(OrderItem.order_id == orders[0].id))
            ).scalars().all()
            assert len(items) == 1 and float(items[0].unit_price_inr) == 410.0, items

            # Over-limit (₹600): approval -> approve -> final price summary.
            r = await _turn(s, biz, cust, conv, "Chawal par 600 discount do")
            assert r.get("approval_pending") is True, r
            appr = (
                await s.execute(
                    select(Approval).where(
                        Approval.conversation_id == conv.id, Approval.status == "pending"
                    )
                )
            ).scalars().first()
            assert appr is not None
            _assert_approval_fresh(appr)
            fake = _FakeSender()
            out = await decide_approval(
                appr.id,
                # G6: 92% off hai — owner ka pakka confirm zaroori hai.
                payload=ApprovalDecision(decision="approved", confirm_high_discount=True),
                admin=admin,
                db=s,
                sender=fake,
            )
            assert out["customer_message_sent"] is True, out
            # Golden run 2: approved kirana resume par Order buttons
            # aane chahiye, plain text nahi (resume chain me
            # pending_order gayab tha — buttons isiliye nahi bane).
            assert fake.button_ids() == ["order_confirm", "order_later"], vars(fake)
            assert fake.texts == [], vars(fake)
            assert any("₹50" in t for _, t, _ in fake.buttons), fake.buttons
            # Discount Card: Total / Discount / Actual teeno lines.
            card_text = " ".join(t for _, t, _ in fake.buttons).replace(",", "")
            assert "Total price" in card_text and "₹650" in card_text, card_text
            assert "Discount" in card_text and "₹600" in card_text, card_text
            assert "Actual price" in card_text and "₹50" in card_text, card_text
            r = await _turn(s, biz, cust, conv, "Order confirm")
            orders = await _orders(s, cust)
            assert len(orders) == 2, orders
            assert float(orders[-1].total_inr) == 50.0, orders[-1].total_inr
            assert await _appointments(s, cust) == []
        finally:
            await _cleanup_category(s, biz.id, cust_ids)
            cust_ids.clear()

    _run(_case)


def test_g7_resolve_requeue_discount_card_confirm():
    """Dirty-state: pause me skip -> Resolve -> approval -> card -> confirm -> ID.

    Asal cloud wala sequence (2026-12-20 raat): conversation purane
    handoff me paused thi, discount message skip ho gaya. Resolve ke
    baad bot ko wahi message khud process karna hai — customer dobara
    nahi bhejega. Approve par Discount Card + Confirm buttons, booking
    sirf Haan Confirm ke baad, phir Appointment ID.
    """

    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "g7-requeue")
        cust_ids.append(cust.id)
        admin = await _owner_admin(s, biz)
        message, slot_ist = await _free_keratin_slot(s, biz)

        # 1) Conversation purane handoff me paused.
        handoff = await request_handoff(
            s, conversation_id=conv.id, reason="unclear", summary="purana handoff"
        )
        await s.refresh(conv)
        assert conv.status == "human"

        # 2) Customer discount maangta hai — job skip, koi jawab nahi.
        msg = Message(
            conversation_id=conv.id,
            wa_message_id=f"gold_{uuid.uuid4().hex[:12]}",
            direction="in",
            type="text",
            body=message,
        )
        s.add(msg)
        await s.flush()
        job = Job(message_id=msg.id, status="pending")
        s.add(job)
        await s.commit()
        fake = _FakeSender()
        await process_job(s, job_id=job.id, llm=_FailingProvider(), sender=fake)
        await s.refresh(job)
        assert job.status == "skipped" and job.last_error == "paused_human", job.status
        assert fake.texts == [] and fake.buttons == [] and fake.lists == [], vars(fake)
        assert await _appointments(s, cust) == []

        # 3) Owner Resolve — bot wahi message khud process kare.
        kick_llm = _FailingProvider()
        out = await resolve_handoff(
            handoff.id,
            payload=HandoffResolveRequest(resolution_note="golden resolve"),
            admin=admin,
            db=s,
            kick_llm=kick_llm,
            kick_sender=fake,
        )
        assert out["requeued_jobs"] == 1, out
        done_job = await _drain_job_done(s, int(job.id), llm=kick_llm, sender=fake)
        assert done_job is not None and done_job.status == "done", done_job
        # Fix38 G: _drain_job_done expire_all karta hai — aage ke
        # turn se pehle rows await-refresh karo (MissingGreenlet se
        # bachav; card asserts wahi rehte hain).
        await s.refresh(biz)
        await s.refresh(cust)
        await s.refresh(conv)
        await s.refresh(admin)
        appr = (
            await s.execute(
                select(Approval).where(
                    Approval.conversation_id == conv.id, Approval.status == "pending"
                )
            )
        ).scalars().first()
        assert appr is not None, "requeue ke baad approval nahi bana"
        _assert_approval_fresh(appr)
        sent = [t for _, t in fake.texts] + [t for _, t, _ in fake.buttons]
        assert any("discount ki request admin ko bhej di hai" in t for t in sent), sent
        assert await _appointments(s, cust) == []

        # 4) Owner Approve — Discount Card + Confirm buttons, booking NAHI.
        fake2 = _FakeSender()
        out = await decide_approval(
            appr.id,
            payload=ApprovalDecision(decision="approved"),
            admin=admin,
            db=s,
            sender=fake2,
        )
        assert out["customer_message_sent"] is True, out
        assert fake2.button_ids() == ["confirm_yes", "show_slots", "confirm_no"], vars(fake2)
        card = " ".join(t for _, t, _ in fake2.buttons).replace(",", "")
        assert "Total price" in card and "₹2500" in card, card
        assert "Discount" in card and "₹600" in card, card
        assert "Actual price" in card and "₹1900" in card, card
        assert "Appointment ID" not in card, card
        assert await _appointments(s, cust) == [], "confirm se pehle booking ban gayi"

        # 4b) Matrix wiring: discount card par fragment ("Hmm") —
        #     card resume hona chahiye, pending gayab nahi, booking
        #     nahi. Before snapshot approval action (DB sach) se hai:
        #     card decide_approval resume se aaya hai, _turn result
        #     se nahi, isliye checkpoint snapshot yahan uplabdh nahi.
        _act_g7 = dict(appr.action or {})
        _before_g7 = snapshot_pending(
            {
                "pending_offer": {
                    "service_id": _act_g7.get("service_id"),
                    "final_price_inr": _act_g7.get("final_price_inr"),
                },
                "pending_action": {"tool_name": "book_appointment"},
                "discount_context": {
                    "discount_inr": _act_g7.get("discount_inr"),
                    "final_price_inr": _act_g7.get("final_price_inr"),
                },
            }
        )
        r = await _turn(s, biz, cust, conv, "Hmm")
        assert CLARIFY_Q not in r["reply"], r["reply"]
        assert "1900" in r["reply"].replace(",", "") or "Actual" in r["reply"], r["reply"]
        assert r.get("pending_offer") is not None, r
        assert await _appointments(s, cust) == [], "fragment par booking ban gayi"
        assert_state_preserved(_before_g7, snapshot_pending(r), r["reply"], "Hmm")

        # 5) Customer Haan Confirm — ab booking + Appointment ID.
        r = await _turn(s, biz, cust, conv, "haan")
        assert "Appointment ID" in r["reply"], r["reply"]
        assert "1900" in r["reply"].replace(",", ""), r["reply"]
        appts = await _appointments(s, cust)
        assert len(appts) == 1 and appts[0].status == "confirmed", appts
        assert appts[0].starts_at.astimezone(IST) == slot_ist
        assert _appt_id_from_reply(r["reply"]) == appts[0].id
        # UX fix 4: discount booking confirmation bhi enriched
        # (business + booked staff + cancel/reschedule hint), price
        # final ₹1,900 hi rahe.
        await _assert_enriched_booking(s, biz, r["reply"], appts[0])

        # 6) Dobara confirm dabaye to dusri booking nahi (idempotency).
        r = await _turn(s, biz, cust, conv, "haan")
        assert len(await _appointments(s, cust)) == 1

    _run(_case)


def test_g8_ai_off_skip_then_on_requeue():
    """AI band me skip hua message AI ON par khud process ho."""

    async def _case(s, biz, cust_ids):
        # Fix38 G: plain ids pakdo — _drain_job_done expire_all
        # karta hai, uske baad ORM attribute chhoona MissingGreenlet
        # deta hai. Har jagah plain int + await refresh/get chalega.
        biz_id = int(biz.id)
        settings = dict(biz.settings or {})
        ai = dict(settings.get("ai") or {})
        ai["enabled"] = False
        settings["ai"] = ai
        biz.settings = settings
        await s.commit()
        try:
            cust, conv = await _new_customer(s, biz, "g8-aion")
            cust_ids.append(int(cust.id))
            conv_id = int(conv.id)
            msg = Message(
                conversation_id=conv_id,
                wa_message_id=f"gold_{uuid.uuid4().hex[:12]}",
                direction="in",
                type="text",
                body="Keratin ka price kya hai",
            )
            s.add(msg)
            await s.flush()
            job = Job(message_id=int(msg.id), status="pending")
            s.add(job)
            await s.commit()
            job_id = int(job.id)
            fake = _FakeSender()
            await process_job(s, job_id=job_id, llm=_FailingProvider(), sender=fake)
            # Fix1: populate_existing — raw UPDATE identity map nahi
            # chhoota, bina iske purana 'pending' object milta tha
            # jabki DB me 'skipped' tha (twin scalar query se padhta
            # hai). Condition wahi, sirf read DB sach se.
            job_row = await s.get(Job, job_id, populate_existing=True)
            assert job_row is not None and job_row.status == "skipped", f"status={getattr(job_row, 'status', None)!r} last_error={getattr(job_row, 'last_error', None)!r}"
            assert job_row.last_error == "ai_disabled", job_row.last_error
            assert fake.texts == [] and fake.buttons == [], vars(fake)

            biz_row = await s.get(Business, biz_id)
            assert biz_row is not None
            settings = dict(biz_row.settings or {})
            ai = dict(settings.get("ai") or {})
            ai["enabled"] = True
            settings["ai"] = ai
            biz_row.settings = settings
            await s.commit()
            requeued = await requeue_skipped_jobs(s, business_id=biz_id, reason="ai_disabled")
            assert requeued == [job_id], requeued
            llm = _FailingProvider()
            kick_jobs(requeued, llm=llm, sender=fake)
            done_job = await _drain_job_done(s, job_id, llm=llm, sender=fake)
            assert done_job is not None and done_job.status == "done", f"got status={getattr(done_job, 'status', None)!r} last_error={getattr(done_job, 'last_error', None)!r}"
            sent = [t for _, t in fake.texts] + [t for _, t, _ in fake.buttons]
            assert any("2500" in t.replace(",", "") for t in sent), sent
        finally:
            # Failure par bhi AI ON wapas (fresh row, plain id se) —
            # band toggle agli files ko poison nahi karega.
            biz_row = await s.get(Business, biz_id)
            if biz_row is not None:
                settings = dict(biz_row.settings or {})
                ai = dict(settings.get("ai") or {})
                ai["enabled"] = True
                settings["ai"] = ai
                biz_row.settings = settings
                await s.commit()

    _run(_case)


async def _service_id(s, biz, name):
    svc = (
        await s.execute(
            select(Service).where(Service.business_id == biz.id, Service.name == name)
        )
    ).scalars().first()
    assert svc is not None, f"{name} service seed me nahi mili"
    return int(svc.id)


def test_g9_service_picker_then_typed_time_confirm():
    """Screenshot sequence: service pehle, slots baad me, typed time confirm.

    Hi -> Appointment -> date (service nahi) -> service list (slots
    NAHI) -> service tap -> add-on loop -> "Bas, aage badho" ->
    slot list -> typed time -> Haan/Nahi -> booking. Beech me
    greeting sawal kabhi wapas nahi.
    """

    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "g9-picker")
        cust_ids.append(cust.id)
        _msg, slot_ist = await _free_haircut_slot(s, biz)
        weekday = _WEEKDAY_NAMES[slot_ist.weekday()]
        typed = f"{slot_ist.hour - 12}:00"

        r = await _turn(s, biz, cust, conv, "Hi")
        assert CLARIFY_Q in r["reply"], r["reply"]

        r = await _turn(s, biz, cust, conv, "Appointment")
        assert CLARIFY_Q not in r["reply"], r["reply"]
        assert "kaun se din" in r["reply"].lower(), r["reply"]
        assert r.get("pending_booking_context") is not None, r

        _before_g9a = snapshot_pending(r)
        r = await _turn(s, biz, cust, conv, f"Agle hafte {weekday} jo bhi slot available ho")
        assert r.get("reply_kind") == "service_list", r
        assert CLARIFY_Q not in r["reply"], r["reply"]
        assert "Available slots" not in r["reply"], r["reply"]
        assert "11:00 AM" not in r["reply"], r["reply"]
        # Addendum (purana 20:47 screenshot): ek message me do
        # sawal kabhi nahi — service list sirf service poochhti
        # hai, samay nahi; din context me rehta hai (neeche date
        # assert).
        assert "kitne baje" not in r["reply"].lower(), r["reply"]
        assert "kaun se din" not in r["reply"].lower(), r["reply"]
        ctx = r.get("pending_booking_context") or {}
        assert ctx.get("date_iso") == slot_ist.date().isoformat(), ctx
        assert ctx.get("services"), ctx
        sender = await _send_capture(s, biz, cust, conv, r)
        assert len(sender.lists) == 1, vars(sender)
        _wa, _body, sections = sender.lists[0]
        row_ids = [row["id"] for sec in sections for row in sec["rows"]]
        assert row_ids and all(i.startswith("service_") for i in row_ids), row_ids
        assert len(row_ids) <= 10, row_ids
        assert sender.buttons == [], vars(sender)
        # Turn contract: reply_kind service_list + context me date +
        # live services snapshot (worker list isi se banti hai).
        haircut_row_id = build_service_row_id(await _service_id(s, biz, "Haircut"))
        assert haircut_row_id in row_ids, row_ids
        # Matrix wiring: date turn par booking context gayab nahi —
        # service-list context (din + services) me aage badha.
        assert_state_preserved(
            _before_g9a, snapshot_pending(r), r["reply"],
            f"Agle hafte {weekday} jo bhi slot available ho",
        )

        haircut_id = await _service_id(s, biz, "Haircut")
        r = await _turn(
            s, biz, cust, conv, "Haircut",
            service_tap_id=build_service_row_id(haircut_id),
        )
        # Multi-service add-on loop (Prakash feature): din context
        # me hone par bhi service tap ke baad pehle "Kuch aur add
        # karein?" aata hai, slot list "Bas, aage badho" ke baad.
        assert r.get("reply_kind") == "service_list", r
        assert "Kuch aur add karein" in r["reply"], r["reply"]
        assert "Haircut" in r["reply"], r["reply"]
        ctx = r.get("pending_booking_context") or {}
        assert ctx.get("kind") == "addon_choice", ctx
        assert ctx.get("service_ids") == [haircut_id], ctx
        assert ctx.get("date_iso") == slot_ist.date().isoformat(), ctx
        sender = await _send_capture(s, biz, cust, conv, r)
        assert len(sender.lists) == 1, vars(sender)
        _wa, _body, sections = sender.lists[0]
        row_ids = [row["id"] for sec in sections for row in sec["rows"]]
        assert any(i in ("addon_done", "service_0") for i in row_ids), row_ids
        assert await _appointments(s, cust) == []

        r = await _turn(s, biz, cust, conv, "Bas, aage badho", service_tap_id="addon_done")
        assert r.get("reply_kind") == "slot_list", r
        # Fix18 regression guard: service tap par service list
        # dobara nahi aati (fragment-resume tap ko nahi katega).
        assert "kaunsi service" not in r["reply"], r["reply"]
        assert r.get("pending_offer"), r
        assert len(r["pending_offer"]["slots"]) >= 2, r["pending_offer"]
        _offer_slots = [datetime.fromisoformat(i).astimezone(IST) for i in r["pending_offer"]["slots"]]
        assert slot_ist in _offer_slots, _offer_slots
        # Addendum: service tap ke baad bhi wahi din (context date
        # reset nahi hua) — saare slots usi din ke hain.
        assert all(i.date() == slot_ist.date() for i in _offer_slots), _offer_slots
        assert "kaun se din" not in r["reply"].lower(), r["reply"]
        assert r.get("pending_booking_context") is None, r
        sender = await _send_capture(s, biz, cust, conv, r)
        assert len(sender.lists) == 1, vars(sender)
        _wa, _body, sections = sender.lists[0]
        slot_rows = [row for sec in sections for row in sec["rows"]]
        assert 2 <= len(slot_rows) <= 10, slot_rows
        assert await _appointments(s, cust) == []

        _before_g9b = snapshot_pending(r)
        r = await _turn(s, biz, cust, conv, typed)
        assert CLARIFY_Q not in r["reply"], r["reply"]
        assert r.get("reply_kind") == "confirm", r
        assert r.get("pending_action"), r
        starts = datetime.fromisoformat(r["pending_action"]["arguments"]["starts_at"]).astimezone(IST)
        assert starts == slot_ist, (starts, slot_ist)
        # UX fix 3: parenthetical nahi; fix 1: 3 buttons.
        assert "Reply 'haan'" not in r["reply"], r["reply"]
        sender = await _send_capture(s, biz, cust, conv, r)
        assert sender.button_ids() == ["confirm_yes", "show_slots", "confirm_no"], vars(sender)
        assert await _appointments(s, cust) == [], "confirm se pehle booking ban gayi"
        # Matrix wiring: typed time par slot offer gayab nahi —
        # confirm card me aage badha (wahi slot).
        assert_state_preserved(_before_g9b, snapshot_pending(r), r["reply"], typed)

        r = await _turn(s, biz, cust, conv, "haan")
        assert "Appointment ID" in r["reply"], r["reply"]
        appts = await _appointments(s, cust)
        assert len(appts) == 1 and appts[0].starts_at.astimezone(IST) == slot_ist, appts
        assert r.get("pending_booking_context") is None, r
        await _assert_enriched_booking(s, biz, r["reply"], appts[0])

        # Fix18 cross-file (Area 1): typed bare "haan" dobara —
        # stale re-tap par wahi Appointment ID ke saath
        # already-booked jawab, nayi slot list kabhi nahi,
        # dusri booking kabhi nahi.
        r = await _turn(s, biz, cust, conv, "haan")
        assert f"Appointment ID: {int(appts[0].id)}" in r["reply"], r["reply"]
        assert "pehle hi pakki hai" in r["reply"], r["reply"]
        await _assert_enriched_booking(s, biz, r["reply"], appts[0])
        assert r.get("reply_kind") is None, r
        assert "Available slots" not in r["reply"], r["reply"]
        assert "kaunsi service" not in r["reply"], r["reply"]
        assert len(await _appointments(s, cust)) == 1

    _run(_case)


def test_g10_typed_time_variants_no_greeting():
    """Typed time: off-grid bookable samay confirm, band samay par list, greeting nahi."""

    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "g10-typed")
        cust_ids.append(cust.id)
        _msg, slot_ist = await _free_haircut_slot(s, biz)
        weekday = _WEEKDAY_NAMES[slot_ist.weekday()]

        r = await _turn(s, biz, cust, conv, f"Agle hafte {weekday} Haircut book kar do")
        assert r.get("reply_kind") == "slot_list", r
        assert r.get("pending_offer"), r

        # Off-grid par bookable samay (3:47): F-6 fallback se wahi
        # samay confirm card par — grid par na hona reject ki wajah
        # nahi hai. Greeting sawal kabhi nahi.
        r = await _turn(s, biz, cust, conv, "3:47")
        assert CLARIFY_Q not in r["reply"], r["reply"]
        assert r.get("reply_kind") == "confirm", r
        starts = datetime.fromisoformat(r["pending_action"]["arguments"]["starts_at"]).astimezone(IST)
        assert starts.date() == slot_ist.date(), (starts, slot_ist)
        assert (starts.hour, starts.minute) == (15, 47), starts
        assert await _appointments(s, cust) == []

        # Nahi -> cancel, phir dobara slots.
        r = await _turn(s, biz, cust, conv, "nahi")
        assert await _appointments(s, cust) == []
        assert r.get("pending_action") is None, r
        r = await _turn(s, biz, cust, conv, f"Agle hafte {weekday} Haircut book kar do")
        assert r.get("reply_kind") == "slot_list", r
        assert r.get("pending_offer"), r

        # Sach me band samay (9:47, salon 10 baje khulta hai):
        # slot list dobara, greeting sawal kabhi nahi.
        r = await _turn(s, biz, cust, conv, "9:47")
        assert CLARIFY_Q not in r["reply"], r["reply"]
        assert r.get("reply_kind") == "slot_list", r
        assert "available nahi hai" in r["reply"], r["reply"]
        assert await _appointments(s, cust) == []

        # Adhoora time "4:" -> wahi slot confirm par.
        r = await _turn(s, biz, cust, conv, f"{slot_ist.hour - 12}:")
        assert CLARIFY_Q not in r["reply"], r["reply"]
        assert r.get("reply_kind") == "confirm", r
        starts = datetime.fromisoformat(r["pending_action"]["arguments"]["starts_at"]).astimezone(IST)
        assert starts == slot_ist, (starts, slot_ist)

        # Nahi -> cancel, booking nahi, context saaf.
        r = await _turn(s, biz, cust, conv, "nahi")
        assert await _appointments(s, cust) == []
        assert r.get("pending_action") is None, r
        assert r.get("pending_booking_context") is None, r

    _run(_case)


def test_g11_time_first_then_service_list():
    """Time pehle, service baad me: time context me rahe, service list aaye."""

    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "g11-timefirst")
        cust_ids.append(cust.id)
        _msg, slot_ist = await _free_haircut_slot(s, biz)
        weekday = _WEEKDAY_NAMES[slot_ist.weekday()]
        typed = f"{slot_ist.hour - 12}:00"

        r = await _turn(s, biz, cust, conv, f"Agle hafte {weekday} jo bhi slot available ho")
        assert r.get("reply_kind") == "service_list", r

        r = await _turn(s, biz, cust, conv, typed)
        assert CLARIFY_Q not in r["reply"], r["reply"]
        assert r.get("reply_kind") == "service_list", r
        ctx = r.get("pending_booking_context") or {}
        assert (ctx.get("time_cand") or {}).get("hour12") == slot_ist.hour - 12, ctx
        assert "Available slots" not in r["reply"], r["reply"]

        haircut_id = await _service_id(s, biz, "Haircut")
        r = await _turn(
            s, biz, cust, conv, "Haircut",
            service_tap_id=build_service_row_id(haircut_id),
        )
        # Multi-service add-on loop (Prakash feature): samay
        # context me hone par bhi service tap ke baad pehle "Kuch
        # aur add karein?" aata hai, slot list "Bas, aage badho"
        # ke baad — chuna samay context me bacha rehta hai.
        assert r.get("reply_kind") == "service_list", r
        assert "Kuch aur add karein" in r["reply"], r["reply"]
        assert "Haircut" in r["reply"], r["reply"]
        ctx = r.get("pending_booking_context") or {}
        assert ctx.get("kind") == "addon_choice", ctx
        assert ctx.get("service_ids") == [haircut_id], ctx
        assert ctx.get("date_iso") == slot_ist.date().isoformat(), ctx
        assert (ctx.get("time_cand") or {}).get("hour12") == slot_ist.hour - 12, ctx
        sender = await _send_capture(s, biz, cust, conv, r)
        assert len(sender.lists) == 1, vars(sender)
        _wa, _body, sections = sender.lists[0]
        row_ids = [row["id"] for sec in sections for row in sec["rows"]]
        assert any(i in ("addon_done", "service_0") for i in row_ids), row_ids
        assert await _appointments(s, cust) == []

        r = await _turn(s, biz, cust, conv, "Bas, aage badho", service_tap_id="addon_done")
        assert r.get("reply_kind") == "slot_list", r
        # Fix38 G: "Bas, aage badho" par slot list aati hai; pehle
        # chuna gaya samay proposed slot hai aur list me maujood hai.
        # Booking abhi nahi bani — slot tap par Confirm buttons
        # aayenge, booking sirf Haan ke baad.
        starts = datetime.fromisoformat(r["pending_action"]["arguments"]["starts_at"]).astimezone(IST)
        assert starts == slot_ist, (starts, slot_ist)
        _offer_slots = [datetime.fromisoformat(i).astimezone(IST) for i in r["pending_offer"]["slots"]]
        assert slot_ist in _offer_slots and len(_offer_slots) >= 2, _offer_slots
        sender = await _send_capture(s, biz, cust, conv, r)
        assert len(sender.lists) == 1 and sender.buttons == [], vars(sender)
        _wa, _body, sections = sender.lists[0]
        _slot_row_ids = [row["id"] for sec in sections for row in sec["rows"]]
        assert _slot_row_ids and all(i.startswith("slot_") for i in _slot_row_ids), _slot_row_ids
        assert await _appointments(s, cust) == []

        # Chune hue slot par tap: Confirm buttons, booking abhi bhi nahi.
        tap_id = build_slot_row_id(slot_ist, int(r["pending_offer"]["staff_id"]))
        r = await _turn(s, biz, cust, conv, slot_ist.strftime("%I:%M %p").lstrip("0"), slot_tap_id=tap_id)
        assert r.get("reply_kind") == "confirm", r
        starts = datetime.fromisoformat(r["pending_action"]["arguments"]["starts_at"]).astimezone(IST)
        assert starts == slot_ist, (starts, slot_ist)
        sender = await _send_capture(s, biz, cust, conv, r)
        assert sender.button_ids() == ["confirm_yes", "show_slots", "confirm_no"], vars(sender)
        assert sender.lists == [], vars(sender)
        assert await _appointments(s, cust) == [], "tap akela booking nahi karta"

        r = await _turn(s, biz, cust, conv, "haan")
        assert "Appointment ID" in r["reply"], r["reply"]
        appts = await _appointments(s, cust)
        assert len(appts) == 1 and appts[0].starts_at.astimezone(IST) == slot_ist, appts

    _run(_case)


# =====================================================================
# Scenario gaps G1/G2/G5/G6/G8/G13/G14/G15 — Area A (2026-12-20)
# =====================================================================


async def _book_via_turns(s, biz, cust, conv, service_name):
    """Free slot par booking pakki karo; (slot_ist, appt_id) lauta."""
    _msg, slot_ist = await _free_slot(s, biz, service_name)
    weekday = _WEEKDAY_NAMES[slot_ist.weekday()]
    r = await _turn(s, biz, cust, conv, f"Agle hafte {weekday} {service_name} book kar do")
    assert r.get("reply_kind") == "slot_list", r
    typed = f"{slot_ist.hour - 12}:00"
    r = await _turn(s, biz, cust, conv, typed)
    assert r.get("reply_kind") == "confirm", r
    r = await _turn(s, biz, cust, conv, "haan")
    assert "Appointment ID" in r["reply"], r["reply"]
    return slot_ist, _appt_id_from_reply(r["reply"])


def test_g32_service_info_interactive_list_then_tap_price():
    """UX fix 5 (phone proof): "Service" par text dump ki jagah
    interactive service list; row tap par price + "book kar doon?";
    Haan par booking aage, pakka samay par seedha confirm card."""

    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "g32-svcinfo")
        cust_ids.append(cust.id)
        _msg, slot_ist = await _free_slot(s, biz, "Hair Spa")
        weekday = _WEEKDAY_NAMES[slot_ist.weekday()]

        r = await _turn(s, biz, cust, conv, "Hi")
        assert CLARIFY_Q in r["reply"], r["reply"]

        r = await _turn(s, biz, cust, conv, "Service")
        assert r.get("reply_kind") == "service_list", r
        assert CLARIFY_Q not in r["reply"], r["reply"]
        assert "Hair Spa" in r["reply"] and "₹899" in r["reply"], r["reply"]
        ctx = r.get("pending_booking_context") or {}
        assert ctx.get("services"), ctx
        assert await _appointments(s, cust) == []
        sender = await _send_capture(s, biz, cust, conv, r)
        assert len(sender.lists) == 1, vars(sender)
        _wa, _body, sections = sender.lists[0]
        rows = [row for sec in sections for row in sec["rows"]]
        spa_row = next((row for row in rows if row["title"] == "Hair Spa"), None)
        assert spa_row is not None, rows
        assert "₹899" in spa_row["description"], spa_row
        assert sender.buttons == [], vars(sender)

        r = await _turn(
            s, biz, cust, conv, "Hair Spa",
            service_tap_id=build_service_row_id(await _service_id(s, biz, "Hair Spa")),
        )
        assert "₹899" in r["reply"], r["reply"]
        assert "book kar doon" in r["reply"], r["reply"]
        marker = r.get("pending_booking_service") or {}
        assert marker.get("service_name") == "Hair Spa", marker
        assert await _appointments(s, cust) == []

        r = await _turn(s, biz, cust, conv, "Haan")
        assert r["intent"] == "booking", r["reply"]
        assert "Hair Spa" in r["reply"] and "kaun se din" in r["reply"], r["reply"]
        assert await _appointments(s, cust) == []

        r = await _turn(s, biz, cust, conv, f"Agle hafte {weekday} shaam {slot_ist.hour - 12} baje")
        assert r.get("reply_kind") == "confirm", r
        offer = r.get("pending_offer") or {}
        assert offer.get("confirm_ready") is True, offer
        proposed = datetime.fromisoformat(str(offer["proposed_starts_at"])).astimezone(IST)
        assert proposed == slot_ist, (proposed, slot_ist)
        sender = await _send_capture(s, biz, cust, conv, r)
        assert sender.button_ids() == ["confirm_yes", "show_slots", "confirm_no"], vars(sender)

        r = await _turn(s, biz, cust, conv, "Haan")
        assert "Appointment ID" in r["reply"], r["reply"]
        appts = await _appointments(s, cust)
        assert len(appts) == 1 and appts[0].starts_at.astimezone(IST) == slot_ist, appts
        await _assert_enriched_booking(s, biz, r["reply"], appts[0])

        # "price list bhejo" bhi interactive list (purana text dump
        # gaya), aur khaas service ka price sawal price jawab hi
        # rehta hai — list nahi banta.
        r = await _turn(s, biz, cust, conv, "price list bhejo")
        assert r.get("reply_kind") == "service_list", r
        sender = await _send_capture(s, biz, cust, conv, r)
        assert len(sender.lists) == 1, vars(sender)
        r = await _turn(s, biz, cust, conv, "Haircut ka price kya hai")
        assert r.get("reply_kind") is None, r
        assert "₹500" in r["reply"], r["reply"]
        marker = r.get("pending_booking_service") or {}
        assert marker.get("service_name") == "Haircut", marker
        assert len(await _appointments(s, cust)) == 1

    _run(_case)


def test_g33_unknown_specific_service_price_handoff_not_list():
    """Eval NA-05 (2026-12-21): khaas unknown service ka price sawal
    generic service list me nahi ghusna chahiye — "Home service"
    me "service" shabd hone par bhi unknown-price handoff chalega,
    price invent nahi hoga. Generic maang par list waisi hi."""

    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "g33-unknown-svc")
        cust_ids.append(cust.id)

        r = await _turn(s, biz, cust, conv, "Home service ka price kya hai?")
        assert r.get("reply_kind") != "service_list", r
        assert r.get("handoff") is True, r
        assert "₹" not in r["reply"], r["reply"]
        assert await _appointments(s, cust) == []
        handoffs = (
            await s.execute(select(Handoff).where(Handoff.conversation_id == conv.id))
        ).scalars().all()
        assert len(handoffs) == 1, handoffs
        assert handoffs[0].reason == "unknown_price", handoffs[0].reason

        cust2, conv2 = await _new_customer(s, biz, "g33-bridal")
        cust_ids.append(cust2.id)
        r = await _turn(s, biz, cust2, conv2, "Bridal makeup ka price kya hai?")
        assert r.get("reply_kind") != "service_list", r
        assert r.get("handoff") is True, r
        assert "₹" not in r["reply"], r["reply"]
        assert await _appointments(s, cust2) == []
        handoffs2 = (
            await s.execute(select(Handoff).where(Handoff.conversation_id == conv2.id))
        ).scalars().all()
        assert len(handoffs2) == 1 and handoffs2[0].reason == "unknown_price", handoffs2

        # Generic maang par interactive list waisi hi khulti hai.
        cust3, conv3 = await _new_customer(s, biz, "g33-generic")
        cust_ids.append(cust3.id)
        r = await _turn(s, biz, cust3, conv3, "Aaj ke services aur menu dikhao")
        assert r.get("reply_kind") == "service_list", r
        assert "₹899" in r["reply"], r["reply"]

    _run(_case)


def test_g12_mid_booking_price_question_resumes():
    """G1: slot list ke beech price sawal -> jawab + wahi step resume."""

    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "g12-price-resume")
        cust_ids.append(cust.id)
        _msg, slot_ist = await _free_slot(s, biz, "Keratin")
        weekday = _WEEKDAY_NAMES[slot_ist.weekday()]

        r = await _turn(s, biz, cust, conv, f"Agle hafte {weekday} Keratin book kar do")
        assert r.get("reply_kind") == "slot_list", r
        offer = r.get("pending_offer")
        assert offer and offer["service_name"] == "Keratin", r
        assert await _appointments(s, cust) == []

        # Beech me price sawal: jawab table se, pending_offer intact,
        # greeting sawal nahi, booking abhi bhi nahi.
        r = await _turn(s, biz, cust, conv, "Hair Spa kitne ka hai?")
        assert "₹899" in r["reply"], r["reply"]
        assert CLARIFY_Q not in r["reply"], r["reply"]
        assert r.get("reply_kind") == "slot_list", r
        offer2 = r.get("pending_offer")
        assert offer2 and offer2["service_name"] == "Keratin", r
        assert offer2["slots"] == offer["slots"], (offer2, offer)
        assert await _appointments(s, cust) == []

        # "Haan 4 baje wala" jaisa jawab: service/date dobara nahi
        # poochha jata, wahi Keratin slot confirm hota hai.
        r = await _turn(s, biz, cust, conv, f"Haan {slot_ist.hour - 12} baje wala")
        assert CLARIFY_Q not in r["reply"], r["reply"]
        assert r.get("reply_kind") == "confirm", r
        starts = datetime.fromisoformat(r["pending_action"]["arguments"]["starts_at"]).astimezone(IST)
        assert starts == slot_ist, (starts, slot_ist)
        assert int(r["pending_action"]["arguments"]["service_id"]) == int(offer["service_id"]), r

        r = await _turn(s, biz, cust, conv, "haan")
        assert "Appointment ID" in r["reply"], r["reply"]
        appts = await _appointments(s, cust)
        assert len(appts) == 1 and appts[0].starts_at.astimezone(IST) == slot_ist, appts
        keratin_id = await _service_id(s, biz, "Keratin")
        assert int(appts[0].service_id) == keratin_id, appts

    _run(_case)


def test_g13_single_slot_revision_readback():
    """G2: confirm card par service+date+time badlaav -> naya card, purana gaya."""

    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "g13-revision")
        cust_ids.append(cust.id)
        _msg, slot_ist = await _free_haircut_slot(s, biz)
        weekday = _WEEKDAY_NAMES[slot_ist.weekday()]

        r = await _turn(s, biz, cust, conv, f"Agle hafte {weekday} Haircut book kar do")
        assert r.get("reply_kind") == "slot_list", r
        _before_g13a = snapshot_pending(r)
        r = await _turn(s, biz, cust, conv, f"{slot_ist.hour - 12}:00")
        assert r.get("reply_kind") == "confirm", r
        assert "Haircut" in r["reply"] and "₹500" in r["reply"], r["reply"]
        assert await _appointments(s, cust) == []
        # Matrix wiring: typed time par offer confirm card me badha.
        assert_state_preserved(
            _before_g13a, snapshot_pending(r), r["reply"], f"{slot_ist.hour - 12}:00"
        )

        # Badlaav: Keratin + parso + 5 baje. Naya confirm card naye
        # values ke saath; booking abhi bhi nahi bani.
        # Date-proof (86-fix group2): parso Sunday ho to salon band
        # hai aur engine sahi band-din jawab deta hai — test ka
        # maksad revision card hai, band din nahi. Isliye target
        # parso se shuru karke pehla khula din (Sunday chhodkar)
        # hai; expectation wahi pakki hai (confirm card, wahi
        # date, 5 baje, Keratin). Friday ko parso=Sunday, target
        # Monday explicit date se bola jayega.
        _rev_target = NOW.date() + timedelta(days=2)
        while _rev_target.weekday() == 6:
            _rev_target += timedelta(days=1)
        _rev_phrase = (
            "parso"
            if _rev_target == NOW.date() + timedelta(days=2)
            else f"{_rev_target.day} {_rev_target.strftime('%B')}"
        )
        _rev_msg = f"Nahi, Keratin kar do {_rev_phrase} 5 baje"
        _before_g13b = snapshot_pending(r)
        r = await _turn(s, biz, cust, conv, _rev_msg)
        assert CLARIFY_Q not in r["reply"], r["reply"]
        # UX fix 1: revision + pakka samay -> seedha confirm card
        # (purana loose assert regression chhupa sakta tha).
        assert r.get("reply_kind") == "confirm", r
        action = r.get("pending_action")
        assert action is not None, r["reply"]
        keratin_id = await _service_id(s, biz, "Keratin")
        assert int(action["arguments"]["service_id"]) == keratin_id, action
        starts = datetime.fromisoformat(action["arguments"]["starts_at"]).astimezone(IST)
        assert starts.date() == _rev_target, starts
        assert starts.hour == 17, starts
        assert "Keratin" in r["reply"] and "2500" in r["reply"].replace(",", ""), r["reply"]
        # Fix18 regression guard: revision readback maanga gaya
        # samay (5 baje) bolta hai, din ka pehla slot nahi.
        assert "5 baje" in r["reply"], r["reply"]
        assert await _appointments(s, cust) == [], "revision par booking ban gayi"
        # Matrix wiring: "Nahi, ..." revision hai, shudh cancel nahi —
        # pending naye Keratin card me aage badha, gayab nahi hua.
        assert_state_preserved(
            _before_g13b, snapshot_pending(r), r["reply"],
            _rev_msg,
        )

        r = await _turn(s, biz, cust, conv, "haan")
        assert "Appointment ID" in r["reply"], r["reply"]
        appts = await _appointments(s, cust)
        assert len(appts) == 1, appts
        assert int(appts[0].service_id) == keratin_id, appts
        assert appts[0].starts_at.astimezone(IST) == starts, appts

    _run(_case)


def test_g14_time_only_revision_and_discount_residue():
    """G2 variants: sirf time badlaav; discount Nahi ke baad residue nahi."""

    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "g14-revision2")
        cust_ids.append(cust.id)
        _msg, slot_ist = await _free_haircut_slot(s, biz)
        weekday = _WEEKDAY_NAMES[slot_ist.weekday()]

        r = await _turn(s, biz, cust, conv, f"Agle hafte {weekday} Haircut book kar do")
        assert r.get("reply_kind") == "slot_list", r
        slots = [datetime.fromisoformat(i).astimezone(IST) for i in r["pending_offer"]["slots"]]
        on_hour = [d for d in slots if d.minute == 0 and 13 <= d.hour <= 18]
        assert len(on_hour) >= 2, slots
        first, second = on_hour[0], on_hour[1]

        r = await _turn(s, biz, cust, conv, f"{first.hour - 12}:00")
        assert r.get("reply_kind") == "confirm", r
        starts = datetime.fromisoformat(r["pending_action"]["arguments"]["starts_at"]).astimezone(IST)
        assert starts == first, (starts, first)

        # "4 baje nahi, 5 baje" jaisa: sirf time badla, service/date wahi.
        r = await _turn(s, biz, cust, conv, f"{first.hour - 12} baje nahi, {second.hour - 12} baje")
        assert CLARIFY_Q not in r["reply"], r["reply"]
        assert r.get("reply_kind") == "confirm", r
        starts = datetime.fromisoformat(r["pending_action"]["arguments"]["starts_at"]).astimezone(IST)
        assert starts == second, (starts, second)
        assert await _appointments(s, cust) == []

        # Shudh Nahi: cancel, sab saaf.
        r = await _turn(s, biz, cust, conv, "nahi")
        assert r.get("pending_action") is None and r.get("pending_offer") is None, r
        assert await _appointments(s, cust) == []

        # Discount (limit ke andar) -> card -> Nahi -> nayi booking
        # par purana discount chipka nahi rehta.
        # Haircut ₹500 par ₹50 = 10% limit ke andar.
        r = await _turn(s, biz, cust, conv, "Haircut par 50 discount do")
        assert "Discount" in r["reply"], r["reply"]
        r = await _turn(s, biz, cust, conv, "nahi")
        assert r.get("pending_action") is None, r
        r = await _turn(s, biz, cust, conv, "Hi")
        assert CLARIFY_Q in r["reply"], r["reply"]
        r = await _turn(s, biz, cust, conv, f"Agle hafte {weekday} Haircut book kar do")
        assert r.get("reply_kind") == "slot_list", r
        assert "₹500" in r["reply"], r["reply"]
        assert "Discount" not in r["reply"], r["reply"]
        offer = r.get("pending_offer") or {}
        assert offer.get("final_price_inr") is None, offer

    _run(_case)


def test_g15_hinglish_time_date_parser_pack():
    """G5+G14: parser table — frozen IST now par exact starts_at."""
    now = datetime(2026, 12, 20, 10, 0, tzinfo=IST)  # Sunday
    cases = [
        ("12 baje", None, "12:00"),
        ("dopahar 12 baje", None, "12:00"),
        ("raat 12 baje", None, "00:00"),
        ("saade gyarah baje", None, "11:30"),
        ("sava gyarah", None, "11:15"),
        ("paune chaar", None, "15:45"),
        ("paune gyarah", None, "10:45"),
        ("dedh baje", None, "13:30"),
        ("dhai baje", None, "14:30"),
        ("subah 8 baje", None, "08:00"),
        ("shaam 7 baje", None, "19:00"),
        ("11.30 par kar do", None, "11:30"),
        ("11:", None, "11:00"),
        ("1100 hrs", None, "11:00"),
        ("४ बजे", None, "16:00"),
        ("somvaar ko haircut kar do", "2026-12-21", None),
        ("21/12 ko 4 baje", "2026-12-21", "16:00"),
        ("21 December ko 5 baje", "2026-12-21", "17:00"),
        ("parso 5 baje", "2026-12-22", "17:00"),
        # 86-fix group2: colon/dot minute wala samay galat nahi
        # hai — "2:30 baje" ka "30" ghanta nahi hai.
        ("kal dopahar 2:30 baje", "2026-12-21", "14:30"),
        ("kal dopahar 2.30 baje", "2026-12-21", "14:30"),
        ("appointment reschedule kar do agle hafte somwar dopahar 2:30 baje",
         "2026-12-28", "14:30"),
    ]
    for text, want_date, want_time in cases:
        parsed = parse_hinglish_datetime(text, now)
        if want_date is not None:
            assert parsed.target_date is not None and parsed.target_date.isoformat() == want_date, (text, parsed)
        if want_time is not None:
            assert parsed.target_time is not None and parsed.target_time.strftime("%H:%M") == want_time, (text, parsed)

    # 23:52 par "kal" = agla calendar din, card par poori date.
    late = datetime(2026, 12, 20, 23, 52, tzinfo=IST)
    parsed = parse_hinglish_datetime("kal shaam 5 baje", late)
    assert parsed.starts_at == datetime(2026, 12, 21, 17, 0, tzinfo=IST), parsed
    assert not parsed.is_past, parsed

    # 00:30 IST par "aaj" = wahi calendar din (UTC wala off-by-one nahi).
    early = datetime(2026, 12, 21, 0, 30, tzinfo=IST)
    parsed = parse_hinglish_datetime("aaj shaam 4 baje", early)
    assert parsed.starts_at == datetime(2026, 12, 21, 16, 0, tzinfo=IST), parsed

    # Beeta samay past flag ke saath (booking kabhi past me nahi).
    afternoon = datetime(2026, 12, 20, 16, 0, tzinfo=IST)
    parsed = parse_hinglish_datetime("aaj 11 baje", afternoon)
    assert parsed.is_past, parsed

    # "dedh ghanta" duration sawal hai, 1:30 booking nahi.
    parsed = parse_hinglish_datetime("dedh ghanta lagega kya", now)
    assert parsed.target_time is None, parsed

    # Asal galat samay ab bhi invalid hai (86-fix group2 colon
    # chhoot se ye kamzor nahi hua).
    for bad in ("kal 25 baje", "kal 4:75 baje", "kal 25:30 baje"):
        parsed = parse_hinglish_datetime(bad, now)
        assert parsed.invalid_time, (bad, parsed)
        assert parsed.target_time is None, (bad, parsed)

    # 12 baje wala confirm card dopahar bolta hai.
    from app.services.slots import format_human_datetime

    card = format_human_datetime(datetime(2026, 12, 21, 12, 0, tzinfo=IST), now)
    assert "dopahar 12 baje" in card, card


def test_g16_greeting_unclear_sweep_all_pending_states():
    """G13: har pending state par Hi/Hmm -> contextual resume, state same."""

    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "g16-sweep")
        cust_ids.append(cust.id)

        # pending_booking_service (price offer)
        r = await _turn(s, biz, cust, conv, "Haircut ka price kya hai")
        assert r.get("pending_booking_service") is not None, r
        for msg in ("Hi", "Hmm"):
            r = await _turn(s, biz, cust, conv, msg)
            assert CLARIFY_Q not in r["reply"], (msg, r["reply"])
            assert "Haircut" in r["reply"], (msg, r["reply"])
            assert r.get("pending_booking_service") is not None, r
            assert await _appointments(s, cust) == []

        # pending_offer (slot list)
        _msg, slot_ist = await _free_haircut_slot(s, biz)
        weekday = _WEEKDAY_NAMES[slot_ist.weekday()]
        r = await _turn(s, biz, cust, conv, f"Agle hafte {weekday} Haircut book kar do")
        assert r.get("reply_kind") == "slot_list", r
        slots_before = list(r["pending_offer"]["slots"])
        for msg in ("Hi", "Hmm"):
            r = await _turn(s, biz, cust, conv, msg)
            assert CLARIFY_Q not in r["reply"], (msg, r["reply"])
            assert "Haircut" in r["reply"], (msg, r["reply"])
            assert r.get("reply_kind") == "slot_list", r
            assert list(r["pending_offer"]["slots"]) == slots_before, r
            assert await _appointments(s, cust) == []

        # pending_action (confirm card): "Achha" confirm NAHI hai.
        r = await _turn(s, biz, cust, conv, f"{slot_ist.hour - 12}:00")
        assert r.get("reply_kind") == "confirm", r
        for msg in ("Hi", "Achha"):
            r = await _turn(s, biz, cust, conv, msg)
            assert CLARIFY_Q not in r["reply"], (msg, r["reply"])
            assert r.get("reply_kind") == "confirm", r
            assert r.get("pending_action") is not None, r
            assert await _appointments(s, cust) == [], f"{msg} par booking ban gayi"

        r = await _turn(s, biz, cust, conv, "nahi")
        assert r.get("pending_action") is None, r

        # pending_order: Hi par order ka naam lekar resume, buttons nahi.
        r = await _turn(s, biz, cust, conv, "Keratin ke saath hair spa bhi add kar do")
        assert r.get("reply_kind") == "order", r
        r = await _turn(s, biz, cust, conv, "Hi")
        assert CLARIFY_Q not in r["reply"], r["reply"]
        assert "Keratin" in r["reply"] and "3,399" in r["reply"], r["reply"]
        assert r.get("reply_kind") is None, r
        assert r.get("pending_order") is not None, r
        sender = await _send_capture(s, biz, cust, conv, r)
        assert sender.buttons == [] and sender.lists == [], vars(sender)
        assert await _orders(s, cust) == []

        # pending_approval: customer ka Haan owner ka faisla nahi.
        r = await _turn(s, biz, cust, conv, "Order confirm")
        assert "Order mil gaya hai" in r["reply"], r["reply"]
        cust2, conv2 = await _new_customer(s, biz, "g16-approval")
        cust_ids.append(cust2.id)
        r = await _turn(s, biz, cust2, conv2, "Keratin par 600 discount do")
        assert r.get("approval_pending") is True, r
        r = await _turn(s, biz, cust2, conv2, "Haan")
        assert CLARIFY_Q not in r["reply"], r["reply"]
        assert "admin" in r["reply"].lower(), r["reply"]
        assert await _appointments(s, cust2) == [], "customer Haan par discount booking ban gayi"

    _run(_case)


def test_g17_multi_booking_cancel_disambiguation():
    """G6: 2 bookings -> list -> chuni hui hi cancel, dusri waisi hi."""

    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "g17-multicancel")
        cust_ids.append(cust.id)
        slot1, id1 = await _book_via_turns(s, biz, cust, conv, "Haircut")
        slot2, id2 = await _book_via_turns(s, biz, cust, conv, "Keratin")
        assert id1 != id2
        assert len(await _appointments(s, cust)) == 2

        r = await _turn(s, biz, cust, conv, "appointment cancel kar do")
        assert r.get("reply_kind") == "booking_list", r
        assert str(id1) in r["reply"] and str(id2) in r["reply"], r["reply"]
        ctx = r.get("pending_booking_context") or {}
        assert ctx.get("kind") == "booking_choice", ctx
        assert len(ctx.get("options") or []) == 2, ctx
        appts = await _appointments(s, cust)
        assert all(a.status == "confirmed" for a in appts), "list par hi cancel ho gaya"

        # Dusri booking chuno (number se), phir confirm.
        r = await _turn(s, biz, cust, conv, "2")
        assert r.get("reply_kind") == "confirm", r
        assert int(r["pending_action"]["arguments"]["appointment_id"]) == id2, r
        assert await _appointments(s, cust) != []
        r = await _turn(s, biz, cust, conv, "haan")
        assert "Appointment ID" in r["reply"], r["reply"]
        by_id = {int(a.id): a for a in await _appointments(s, cust)}
        assert by_id[id2].status == "cancelled", by_id
        assert by_id[id1].status == "confirmed", by_id
        # UX fix 4: cancel jawab me business + staff naam aaye, par
        # cancel/reschedule hint NAHI (booking pehle hi radd hai).
        cancelled_staff = await s.get(Staff, int(by_id[id2].staff_id))
        assert biz.name in r["reply"], r["reply"]
        assert cancelled_staff is not None and cancelled_staff.name in r["reply"], r["reply"]
        assert "Cancel ya time badalne" not in r["reply"], r["reply"]

    _run(_case)


def test_g18_reschedule_own_slot_and_atomic_filled():
    """G6: apne hi samay par reschedule safal; bhare slot par purani pakki."""

    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "g18-resched")
        cust_ids.append(cust.id)
        slot1, id1 = await _book_via_turns(s, biz, cust, conv, "Haircut")

        # Wahi samay dobara: false clash nahi, booking waisi hi.
        period = "dopahar" if slot1.hour < 16 else "shaam"
        weekday = _WEEKDAY_NAMES[slot1.weekday()]
        r = await _turn(
            s, biz, cust, conv,
            f"appointment reschedule kar do agle hafte {weekday} {period} {slot1.hour - 12} baje",
        )
        assert CLARIFY_Q not in r["reply"], r["reply"]
        assert "waisi hi pakki" in r["reply"] or "confirm kar doon" in r["reply"], r["reply"]
        if r.get("pending_action"):
            r = await _turn(s, biz, cust, conv, "haan")
        appts = await _appointments(s, cust)
        assert len(appts) == 1 and appts[0].status == "confirmed", appts
        assert appts[0].starts_at.astimezone(IST) == slot1, appts
        # UX fix 4: own-slot reschedule (noop) jawab enriched hai —
        # business/staff naam + cancel/reschedule hint saath.
        if "Appointment ID" in r["reply"]:
            await _assert_enriched_booking(s, biz, r["reply"], appts[0])

        # Bhara slot: dusre customer ki booking wala samay maango.
        cust2, conv2 = await _new_customer(s, biz, "g18-other")
        cust_ids.append(cust2.id)
        slot2, id2 = await _book_via_turns(s, biz, cust2, conv2, "Haircut")
        period2 = "dopahar" if slot2.hour < 16 else "shaam"
        weekday2 = _WEEKDAY_NAMES[slot2.weekday()]
        r = await _turn(
            s, biz, cust, conv,
            f"appointment reschedule kar do agle hafte {weekday2} {period2} {slot2.hour - 12} baje",
        )
        assert "purani booking" in r["reply"] and "waisi hi pakki" in r["reply"], r["reply"]
        appts = await _appointments(s, cust)
        assert len(appts) == 1 and appts[0].status == "confirmed", appts
        assert appts[0].starts_at.astimezone(IST) == slot1, "bhare slot par purani booking hil gayi"

    _run(_case)


def test_g19_named_staff_choice_and_horizon():
    """G8: Priya busy -> explicit choice; 2 mahine baad -> horizon jawab."""

    async def _case(s, biz, cust_ids):
        # Do staff pakke karo: Priya (pehli) + Ravi.
        staff_rows = (
            await s.execute(
                select(Staff).where(Staff.business_id == biz.id, Staff.active.is_(True)).order_by(Staff.id)
            )
        ).scalars().all()
        assert staff_rows, "staff seed nahi mila"
        # Fix5-A (g19): seed roster me pehle se DO staff hain
        # (SEED_STAFF = Ravi + Sana). Purana fixture pehle ko Priya
        # rename karke teesra "Ravi" jod deta tha — roster
        # Priya/Sana/Ravi ho jata tha aur staff_choice ka dusra
        # option (alternatives (starts_at, staff_id) kram me)
        # Sana banta tha, Ravi nahi. Product sahi tha (explicit
        # choice, silent switch nahi); fixture ka "do staff"
        # vaada galat tha. Ab pehle do seed staff hi Priya/Ravi
        # bante hain, baaki active staff test ke liye band, aur
        # finally me asal naam/active wapas (purana finally
        # priya.name="Staff" karke seed roster bigaad deta tha).
        _saved_staff = [
            (int(row.id), row.name, bool(row.active)) for row in staff_rows
        ]
        # FixLast (2026-12-20): priya/ravi hamesha SEED naam wali
        # rows se banege. Purane (pre-Fix5) fixture ne roster me
        # "Staff" naam wala extra active staff chhod diya tha;
        # pehle-do-by-id wala chunaav use Priya bana deta aur
        # asal seed roster (Ravi/Sana) test ke bahar bhi bigda
        # rehta. Ab: seed rows pehle, baaki sab (leftover samet)
        # test ke liye band, finally me har row ka asal
        # naam/active wapas — roster kabhi nahi bigdega.
        _seed_rows = [r for r in staff_rows if r.name in ("Ravi", "Sana")]
        _chosen = (_seed_rows + [r for r in staff_rows if r not in _seed_rows])[:2]
        priya = _chosen[0]
        priya.name = "Priya"
        priya.active = True
        _ravi_created = False
        if len(_chosen) > 1:
            ravi = _chosen[1]
            ravi.name = "Ravi"
            ravi.active = True
        else:
            ravi = Staff(business_id=biz.id, name="Ravi", working_hours=dict(priya.working_hours or {}), active=True)
            s.add(ravi)
            _ravi_created = True
        for _extra_staff in staff_rows:
            if _extra_staff is not priya and _extra_staff is not ravi:
                _extra_staff.active = False
        await s.commit()
        await s.refresh(ravi)
        try:
            cust, conv = await _new_customer(s, biz, "g19-staff")
            cust_ids.append(cust.id)
            _msg, slot_ist = await _free_haircut_slot(s, biz)
            weekday = _WEEKDAY_NAMES[slot_ist.weekday()]
            haircut_id = await _service_id(s, biz, "Haircut")

            # Priya ka wahi slot pehle se bhara rakho (dusra customer).
            other, _oconv = await _new_customer(s, biz, "g19-other")
            cust_ids.append(other.id)
            await book_appointment(
                s,
                business_id=biz.id,
                customer_id=other.id,
                service_id=haircut_id,
                staff_id=int(priya.id),
                starts_at=slot_ist,
                idempotency_key=f"g19-block-{other.id}",
                confirmed=True,
                now=NOW,
            )
            await s.commit()

            period = "dopahar" if slot_ist.hour < 16 else "shaam"
            r = await _turn(
                s, biz, cust, conv,
                f"Priya se hi Haircut karwana hai agle hafte {weekday} {period} {slot_ist.hour - 12} baje",
            )
            assert CLARIFY_Q not in r["reply"], r["reply"]
            assert r.get("reply_kind") == "staff_choice", r
            assert "Priya" in r["reply"] and "Ravi" in r["reply"], r["reply"]
            ctx = r.get("pending_booking_context") or {}
            assert ctx.get("kind") == "staff_choice" and len(ctx.get("options") or []) == 2, ctx
            assert await _appointments(s, cust) == [], "silent staff switch par booking ban gayi"

            r = await _turn(s, biz, cust, conv, "Ravi")
            assert r.get("reply_kind") == "confirm", r
            assert int(r["pending_action"]["arguments"]["staff_id"]) == int(ravi.id), r
            starts = datetime.fromisoformat(r["pending_action"]["arguments"]["starts_at"]).astimezone(IST)
            assert starts == slot_ist, (starts, slot_ist)
            r = await _turn(s, biz, cust, conv, "haan")
            assert "Appointment ID" in r["reply"], r["reply"]
            # UX fix 4: chune hue staff (Ravi) ka naam confirmation
            # me aaye — booked staff DB sach se.
            appts = await _appointments(s, cust)
            assert len(appts) == 1 and int(appts[0].staff_id) == int(ravi.id), appts
            assert "Ravi" in r["reply"], r["reply"]
            await _assert_enriched_booking(s, biz, r["reply"], appts[0])

            # Horizon: 2 mahine baad -> polite limit + najdeek date.
            cust3, conv3 = await _new_customer(s, biz, "g19-horizon")
            cust_ids.append(cust3.id)
            r = await _turn(s, biz, cust3, conv3, "2 mahine baad 15 tareekh Haircut book kar do")
            assert CLARIFY_Q not in r["reply"], r["reply"]
            assert "din* aage tak" in r["reply"] or "bookable date" in r["reply"], r["reply"]
            assert await _appointments(s, cust3) == []
            action = r.get("pending_action")
            if action:
                starts = datetime.fromisoformat(action["arguments"]["starts_at"]).astimezone(IST)
                assert (starts.date() - NOW.date()).days <= 30, starts
        finally:
            await s.execute(delete(Appointment).where(Appointment.staff_id == int(ravi.id)))
            if _ravi_created:
                await s.execute(delete(Staff).where(Staff.id == int(ravi.id)))
            # Fix5-A: seed roster jaisa tha waisa wapas — naam aur
            # active dono (taaza rows await se, expire-safe).
            for _sid, _sname, _sactive in _saved_staff:
                _row = await s.get(Staff, _sid, populate_existing=True)
                if _row is not None:
                    _row.name = _sname
                    _row.active = _sactive
            await s.commit()

    _run(_case)


def test_g20_clinic_emergency_escalation():
    """G15: clinic emergency -> fixed escalation + handoff, zero booking."""
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    Session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    cust_ids: list[int] = []
    biz_id = None
    try:
        async def _case():
            nonlocal biz_id
            async with Session() as s:
                biz, _admin, _own = await _make_category_business(s, "clinic")
                biz_id = biz.id
                cust, conv = await _new_customer(s, biz, "g20-emergency")
                cust_ids.append(cust.id)
                r = await _turn(s, biz, cust, conv, "Seene me dard hai, turant dikhana hai")
                assert r["intent"] == "emergency", r
                assert "hospital" in r["reply"].lower(), r["reply"]
                assert "Appointment ID" not in r["reply"], r["reply"]
                assert r.get("reply_kind") is None, r
                assert await _appointments(s, cust) == [], "emergency par booking ban gayi"
                handoffs = (
                    await s.execute(select(Handoff).where(Handoff.conversation_id == conv.id))
                ).scalars().all()
                assert len(handoffs) == 1, handoffs
                assert "EMERGENCY" in (handoffs[0].summary or ""), handoffs[0].summary

        asyncio.run(_case())
    finally:
        async def _clean():
            async with Session() as s:
                if biz_id is not None:
                    await _cleanup_category(s, biz_id, cust_ids)
            await engine.dispose()

        asyncio.run(_clean())


def test_g21_kirana_oos_delivery_address_and_unit_price():
    """G15: OOS exclude + total recompute; delivery address pehle; unit price."""
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    Session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    cust_ids: list[int] = []
    biz_id = None
    try:
        async def _case():
            nonlocal biz_id
            async with Session() as s:
                biz, _admin, _own = await _make_category_business(s, "kirana")
                biz_id = biz.id
                cust, conv = await _new_customer(s, biz, "g21-kirana")
                cust_ids.append(cust.id)

                # Unit price sach: Atta ₹450 (10 kg).
                r = await _turn(s, biz, cust, conv, "Atta 1 kilo kitne ka, packet wala?")
                assert "450" in r["reply"], r["reply"]
                assert "10 kg" in r["reply"], r["reply"]

                # Cheeni owner-marked unavailable (active=False).
                cheeni = (
                    await s.execute(select(Service).where(Service.business_id == biz.id, Service.name == "Cheeni"))
                ).scalars().first()
                cheeni.active = False
                await s.commit()

                r = await _turn(s, biz, cust, conv, "Atta ke saath cheeni bhi add kar do, ghar par bhej do")
                assert "available nahi hai" in r["reply"], r["reply"]
                assert "Total: ₹450" in r["reply"], r["reply"]
                assert "address" in r["reply"].lower(), r["reply"]
                pending = r.get("pending_order") or {}
                assert [it["name"] for it in pending.get("items") or []] == ["Atta"], pending
                assert await _orders(s, cust) == []

                # Address ke bina confirm nahi hota.
                r = await _turn(s, biz, cust, conv, "Order confirm")
                assert "address" in r["reply"].lower(), r["reply"]
                assert await _orders(s, cust) == [], "bina address order ban gaya"

                r = await _turn(s, biz, cust, conv, "12, MG Road, Kanpur")
                assert "MG Road" in r["reply"], r["reply"]
                assert r.get("reply_kind") == "order", r

                r = await _turn(s, biz, cust, conv, "Order confirm")
                assert "Order mil gaya hai" in r["reply"], r["reply"]
                orders = await _orders(s, cust)
                assert len(orders) == 1 and float(orders[0].total_inr) == 450.0, orders
                lead = (
                    await s.execute(select(Lead).where(Lead.customer_id == cust.id))
                ).scalar_one()
                assert "MG Road" in (lead.interest or ""), lead.interest

        asyncio.run(_case())
    finally:
        async def _clean():
            async with Session() as s:
                if biz_id is not None:
                    await _cleanup_category(s, biz_id, cust_ids)
            await engine.dispose()

        asyncio.run(_clean())


def test_g22_past_time_never_books_past():
    """G5: beeta samay maango to past booking kabhi nahi, aage ke slots."""

    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "g22-past")
        cust_ids.append(cust.id)
        now_ist = NOW.astimezone(IST)
        # Aaj ka beeta samay: subah 11 baje (NOW dopahar ke baad ho
        # ya na ho, assert sirf itna hai: past booking nahi banti).
        r = await _turn(s, biz, cust, conv, "Aaj subah 11 baje Haircut book kar do")
        assert CLARIFY_Q not in r["reply"], r["reply"]
        assert await _appointments(s, cust) == []
        action = r.get("pending_action")
        if action:
            starts = datetime.fromisoformat(action["arguments"]["starts_at"]).astimezone(IST)
            assert starts > now_ist, (starts, now_ist)
        offer = r.get("pending_offer")
        if offer:
            for iso in offer.get("slots") or []:
                assert datetime.fromisoformat(iso).astimezone(IST) > now_ist, iso

    _run(_case)


@pytest.mark.parametrize("biz_type", ["clinic", "coaching"])
def test_g23_category_mid_booking_price_resume(biz_type):
    """G1 category-parametrized: engine ek, category sirf template."""
    cfg = _CATEGORY_CFG[biz_type]
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    Session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    cust_ids: list[int] = []
    biz_id = None
    try:
        async def _case():
            nonlocal biz_id
            async with Session() as s:
                biz, _admin, _own = await _make_category_business(s, biz_type)
                biz_id = biz.id
                cust, conv = await _new_customer(s, biz, f"g23{biz_type}")
                cust_ids.append(cust.id)
                first_service = cfg["order_first_service"]
                _msg, slot_ist = await _free_slot(s, biz, first_service)
                weekday = _WEEKDAY_NAMES[slot_ist.weekday()]
                r = await _turn(s, biz, cust, conv, f"Agle hafte {weekday} {first_service} book kar do")
                assert r.get("reply_kind") == "slot_list", r
                r = await _turn(s, biz, cust, conv, cfg["price_msg"])
                assert cfg["price_text"].replace("₹", "").replace(",", "") in r["reply"].replace(",", ""), r["reply"]
                assert CLARIFY_Q not in r["reply"], r["reply"]
                assert r.get("pending_offer") is not None, r
                r = await _turn(s, biz, cust, conv, f"{slot_ist.hour - 12}:00")
                assert r.get("reply_kind") == "confirm", r
                r = await _turn(s, biz, cust, conv, "haan")
                assert "Appointment ID" in r["reply"], r["reply"]
                appts = await _appointments(s, cust)
                assert len(appts) == 1 and appts[0].starts_at.astimezone(IST) == slot_ist, appts

        asyncio.run(_case())
    finally:
        async def _clean():
            async with Session() as s:
                if biz_id is not None:
                    await _cleanup_category(s, biz_id, cust_ids)
            await engine.dispose()

        asyncio.run(_clean())


# =====================================================================
# Scenario gaps cross-file pack — Area A2 (2026-12-20)
# =====================================================================


def test_g24_order_discount_within_limit_card_and_confirm():
    """Order TOTAL par ₹300 discount (10% limit ke andar): card ₹3,399−₹300=₹3,099."""

    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "g24-order-disc")
        cust_ids.append(cust.id)

        r1 = await _turn(s, biz, cust, conv, "Keratin ke saath hair spa bhi add kar do")
        assert "Total: ₹3,399" in r1["reply"], r1["reply"]
        assert r1.get("reply_kind") == "order", r1

        # Limit ke andar (₹300, total ka ~9%): seedha card + buttons.
        r2 = await _turn(s, biz, cust, conv, "300 discount do")
        card = r2["reply"].replace(",", "")
        assert "Total price" in card and "₹3399" in card, card
        assert "Discount" in card and "₹300" in card, card
        assert "Actual price" in card and "₹3099" in card, card
        assert r2.get("reply_kind") == "order", r2
        pending = r2.get("pending_order") or {}
        assert pending.get("total_inr") == "3099", pending
        assert int(pending.get("discount_inr") or 0) == 300, pending
        assert (r2.get("discount_context") or {}).get("scope") == "order", r2
        sender2 = await _send_capture(s, biz, cust, conv, r2)
        assert sender2.button_ids() == ["order_confirm", "order_later"], vars(sender2)
        assert await _orders(s, cust) == [], "confirm ke bina order nahi"

        # Order confirm: Order final total ₹3,099 par banta hai.
        r3 = await _turn(s, biz, cust, conv, "Order confirm")
        assert "Order mil gaya hai" in r3["reply"], r3["reply"]
        orders = await _orders(s, cust)
        assert len(orders) == 1 and float(orders[0].total_inr) == 3099.0, orders
        lead = (
            await s.execute(select(Lead).where(Lead.customer_id == cust.id))
        ).scalar_one()
        assert "Discount ₹300" in (lead.interest or ""), lead.interest

        # Dusra customer: amount na mile to poochha jata hai, phir
        # akela amount ("300 kar do") bhi order discount banta hai.
        cust2, conv2 = await _new_customer(s, biz, "g24-ask")
        cust_ids.append(cust2.id)
        await _turn(s, biz, cust2, conv2, "Keratin ke saath hair spa bhi add kar do")
        r = await _turn(s, biz, cust2, conv2, "discount milega kya")
        assert "3,399" in r["reply"] and "kitna discount" in r["reply"], r["reply"]
        assert r.get("pending_order") is not None, r
        assert await _orders(s, cust2) == []
        r = await _turn(s, biz, cust2, conv2, "300 kar do")
        card = r["reply"].replace(",", "")
        assert "Actual price" in card and "₹3099" in card, card
        assert r.get("reply_kind") == "order", r

        # Discount wapasi: card hata, full-price summary wapas.
        r = await _turn(s, biz, cust2, conv2, "discount nahi chahiye")
        assert "cancel kar di hai" in r["reply"], r["reply"]
        # Fix18 regression guard: wapasi par "discount laga
        # diya" wala purana card jawab kabhi nahi aata.
        assert "discount laga diya" not in r["reply"], r["reply"]
        assert "Total: ₹3,399" in r["reply"], r["reply"]
        assert "Actual price" not in r["reply"], r["reply"]
        pending = r.get("pending_order") or {}
        assert pending.get("discount_inr") is None, pending
        assert r.get("discount_context") is None, r
        r = await _turn(s, biz, cust2, conv2, "Order confirm")
        orders = await _orders(s, cust2)
        assert len(orders) == 1 and float(orders[0].total_inr) == 3399.0, orders

    _run(_case)


def test_g25_order_discount_over_limit_approval_card_confirm():
    """Order par ₹800 (limit se upar): approval -> approve -> card -> confirm ₹2,599."""

    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "g25-order-appr")
        cust_ids.append(cust.id)
        admin = await _owner_admin(s, biz)

        await _turn(s, biz, cust, conv, "Keratin ke saath hair spa bhi add kar do")
        r = await _turn(s, biz, cust, conv, "800 discount do")
        assert r.get("approval_pending") is True, r
        assert "bhej di hai" in r["reply"], r["reply"]
        assert "Actual price" not in r["reply"], "approval se pehle card nahi"
        assert r.get("reply_kind") is None, r
        appr = (
            await s.execute(
                select(Approval).where(
                    Approval.conversation_id == conv.id, Approval.status == "pending"
                )
            )
        ).scalars().first()
        assert appr is not None, "order approval pending record banna chahiye"
        _assert_approval_fresh(appr)
        action = appr.action or {}
        assert action.get("scope") == "order", action
        assert int(action.get("discount_inr") or 0) == 800, action
        assert int(action.get("final_price_inr") or 0) == 2599, action
        assert len(action.get("items") or []) == 2, action
        assert await _orders(s, cust) == []

        # Approval pending rehte "Haan" owner ka faisla nahi hai.
        r = await _turn(s, biz, cust, conv, "Haan")
        assert "₹800" in r["reply"], r["reply"]
        assert await _orders(s, cust) == []

        # Owner approve: discount card + Order confirm buttons.
        fake = _FakeSender()
        out = await decide_approval(
            appr.id,
            payload=ApprovalDecision(decision="approved"),
            admin=admin,
            db=s,
            sender=fake,
        )
        # Fix3: assert conditions wahi hain, sirf messages majboot
        # hain — residual failure par fake sender ke texts/buttons/
        # lists, approval status/action aur order rows ek saath
        # dikhenge, taaki card kis hop par mara ye bina dobara
        # run kiye samajh aaye.
        await s.refresh(appr)
        _orders_after_decide = await _orders(s, cust)
        _diag = (
            f"out={out} | texts={fake.texts} | buttons={fake.buttons} | "
            f"lists={fake.lists} | approval_status={appr.status} | "
            f"approval_action={appr.action} | "
            f"orders={[(o.id, str(o.total_inr)) for o in _orders_after_decide]}"
        )
        assert out["customer_message_sent"] is True, _diag
        assert fake.button_ids() == ["order_confirm", "order_later"], _diag
        card = " ".join(t for _, t, _ in fake.buttons).replace(",", "")
        assert "Total price" in card and "₹3399" in card, f"card={card} | {_diag}"
        assert "Discount" in card and "₹800" in card, f"card={card} | {_diag}"
        assert "Actual price" in card and "₹2599" in card, f"card={card} | {_diag}"
        assert "Keratin" in card and "Hair Spa" in card, f"card={card} | {_diag}"
        assert "Appointment ID" not in card, f"card={card} | {_diag}"
        # Fix18 regression guard: card asal resume se aaya hai,
        # checkpoint-gaya fallback plain-text se nahi.
        assert "Aapke liye price" not in card, f"card={card} | {_diag}"
        assert await _orders(s, cust) == [], f"confirm ke bina order nahi | {_diag}"

        r = await _turn(s, biz, cust, conv, "Order confirm")
        assert "Order mil gaya hai" in r["reply"], f"reply={r['reply']} | {_diag}"
        orders = await _orders(s, cust)
        assert len(orders) == 1 and float(orders[0].total_inr) == 2599.0, (
            f"orders={[(o.id, str(o.total_inr)) for o in orders]} | {_diag}"
        )

    _run(_case)


def test_g26_withdrawal_resume_wording_full_price():
    """Withdrawn resume: sach wala withdraw shabd, full-price offer, residue nahi."""

    async def _case(s, biz, cust_ids):
        # Service-scope withdrawal.
        cust, conv = await _new_customer(s, biz, "g26-withdraw")
        cust_ids.append(cust.id)
        r = await _turn(s, biz, cust, conv, "Keratin par 600 discount do")
        assert r.get("approval_pending") is True, r
        appr = (
            await s.execute(
                select(Approval).where(
                    Approval.conversation_id == conv.id, Approval.status == "pending"
                )
            )
        ).scalars().first()
        cancelled = await cancel_pending_approval(
            s, conversation_id=conv.id, reason="customer_withdrawn", now=NOW
        )
        assert cancelled is not None and cancelled.id == appr.id
        resumed = await resume_approval_turn(
            s,
            business=biz,
            customer_id=cust.id,
            conversation_id=conv.id,
            approval_id=appr.id,
            decision="expired",
            llm=_FailingProvider(),
            now=NOW,
        )
        assert resumed is not None
        assert "withdraw kar di hai" in resumed["reply"], resumed["reply"]
        assert "approve nahi kiya" not in resumed["reply"], resumed["reply"]
        assert "samay khatm" not in resumed["reply"], resumed["reply"]
        assert "₹2500" in resumed["reply"].replace(",", ""), resumed["reply"]
        marker = resumed.get("pending_booking_service") or {}
        assert marker.get("service_name") == "Keratin", marker
        assert resumed.get("discount_context") is None, resumed
        assert resumed.get("pending_approval") is None, resumed
        # "Haan" par normal full-price booking aage badhti hai.
        r = await _turn(s, biz, cust, conv, "Haan")
        assert "kaun se din" in r["reply"], r["reply"]
        assert "1900" not in r["reply"].replace(",", ""), "discount residue"
        assert await _appointments(s, cust) == []

        # Order-scope withdrawal: full-price order summary wapas.
        cust2, conv2 = await _new_customer(s, biz, "g26-order-withdraw")
        cust_ids.append(cust2.id)
        await _turn(s, biz, cust2, conv2, "Keratin ke saath hair spa bhi add kar do")
        r = await _turn(s, biz, cust2, conv2, "800 discount do")
        assert r.get("approval_pending") is True, r
        appr2 = (
            await s.execute(
                select(Approval).where(
                    Approval.conversation_id == conv2.id, Approval.status == "pending"
                )
            )
        ).scalars().first()
        await cancel_pending_approval(
            s, conversation_id=conv2.id, reason="customer_withdrawn", now=NOW
        )
        resumed = await resume_approval_turn(
            s,
            business=biz,
            customer_id=cust2.id,
            conversation_id=conv2.id,
            approval_id=appr2.id,
            decision="expired",
            llm=_FailingProvider(),
            now=NOW,
        )
        assert resumed is not None
        assert "withdraw kar di hai" in resumed["reply"], resumed["reply"]
        assert "3,399" in resumed["reply"], resumed["reply"]
        assert resumed.get("reply_kind") == "order", resumed
        pending = resumed.get("pending_order") or {}
        assert pending.get("discount_inr") is None, pending
        assert pending.get("total_inr") == "3399", pending
        assert resumed.get("discount_context") is None, resumed
        r = await _turn(s, biz, cust2, conv2, "Order confirm")
        orders = await _orders(s, cust2)
        assert len(orders) == 1 and float(orders[0].total_inr) == 3399.0, orders

    _run(_case)


def test_g27_stop_clears_pending_fresh_greeting():
    """STOP ke baad poora pending set saaf; post-STOP Hi fresh greeting hai."""

    async def _case(s, biz, cust_ids):
        # Agent raasta: STOP turn seedha agent par.
        cust, conv = await _new_customer(s, biz, "g27-stop")
        cust_ids.append(cust.id)
        r1 = await _turn(s, biz, cust, conv, "Keratin ke saath hair spa bhi add kar do")
        assert r1.get("pending_order") is not None
        r2 = await _turn(s, biz, cust, conv, "STOP")
        assert "marketing messages nahi bheje jayenge" in r2["reply"], r2["reply"]
        assert r2.get("pending_order") is None, r2
        assert r2.get("pending_offer") is None and r2.get("pending_action") is None, r2
        assert r2.get("discount_context") is None, r2
        assert r2.get("pending_approval") is None, r2
        await s.refresh(cust)
        assert cust.opted_out is True
        r3 = await _turn(s, biz, cust, conv, "Hi")
        assert CLARIFY_Q in r3["reply"], r3["reply"]
        assert "3,399" not in r3["reply"], "purana order resume ho gaya"
        assert r3.get("pending_order") is None, r3
        sender3 = await _send_capture(s, biz, cust, conv, r3)
        assert sender3.buttons == [] and sender3.lists == [], vars(sender3)
        assert await _orders(s, cust) == []

        # Worker raasta: worker STOP record karta hai, agent turn
        # nahi chalata — agla Hi turn-start watermark se saaf hoga.
        cust2, conv2 = await _new_customer(s, biz, "g27-stop-worker")
        cust_ids.append(cust2.id)
        await _turn(s, biz, cust2, conv2, "Keratin ke saath hair spa bhi add kar do")
        prefs = dict(cust2.preferences or {})
        prefs["opted_out_at"] = NOW.isoformat()
        prefs["opt_out_scope"] = "marketing"
        cust2.preferences = prefs
        cust2.opted_out = True
        await s.commit()
        r = await _turn(s, biz, cust2, conv2, "Hi")
        assert CLARIFY_Q in r["reply"], r["reply"]
        assert "3,399" not in r["reply"], "worker STOP ke baad purana order resume"
        assert r.get("pending_order") is None, r
        assert await _orders(s, cust2) == []

    _run(_case)


def test_g28_checkpoint_amount_refresh_after_supersede():
    """Supersede (600->700) ke baad agla turn naya amount bolta hai, purana nahi."""

    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "g28-supersede")
        cust_ids.append(cust.id)
        r = await _turn(s, biz, cust, conv, "Keratin par 600 discount do")
        assert r.get("approval_pending") is True, r
        appr = (
            await s.execute(
                select(Approval).where(
                    Approval.conversation_id == conv.id, Approval.status == "pending"
                )
            )
        ).scalars().first()
        assert appr is not None
        await supersede_discount_approval(
            s,
            appr=appr,
            business=biz,
            new_discount_inr=700,
            customer_message="700 kar do",
            now=NOW,
        )
        # Checkpoint me abhi bhi ₹600 hai — turn-start refresh ke
        # baad jawab ₹700 bolega.
        r = await _turn(s, biz, cust, conv, "Haan")
        assert "₹700" in r["reply"], r["reply"]
        assert "₹600" not in r["reply"], r["reply"]
        pa = r.get("pending_approval") or {}
        assert int(pa.get("discount_inr") or 0) == 700, pa
        assert await _appointments(s, cust) == [], "Haan owner ka faisla nahi hai"

    _run(_case)


def test_g29_order_double_confirm_typed_twice_one_order():
    """Typed Order confirm do baar: ek hi Order (deterministic idempotency key)."""

    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "g29-double")
        cust_ids.append(cust.id)
        await _turn(s, biz, cust, conv, "Keratin ke saath hair spa bhi add kar do")
        r1 = await _turn(s, biz, cust, conv, "Order confirm")
        assert "Order mil gaya hai" in r1["reply"], r1["reply"]
        orders = await _orders(s, cust)
        assert len(orders) == 1, orders
        order_id = orders[0].id

        # Deterministic key: conversation + items hash + version.
        keratin = (
            await s.execute(
                select(Service).where(Service.business_id == biz.id, Service.name == "Keratin")
            )
        ).scalars().first()
        spa = (
            await s.execute(
                select(Service).where(Service.business_id == biz.id, Service.name == "Hair Spa")
            )
        ).scalars().first()
        expected_key = _order_idem_key(
            conv.id,
            [
                {"service_id": int(keratin.id), "price_inr": "2500"},
                {"service_id": int(spa.id), "price_inr": "899"},
            ],
            1,
            None,
        )
        assert orders[0].idempotency_key == expected_key, orders[0].idempotency_key

        r2 = await _turn(s, biz, cust, conv, "Order confirm")
        assert "pehle hi confirm ho gaya hai" in r2["reply"], r2["reply"]
        assert f"Order ID: {order_id}" in r2["reply"], r2["reply"]
        orders = await _orders(s, cust)
        assert len(orders) == 1, "dusra Order ban gaya"

    _run(_case)


def test_g30_m29_switch_withdraw_and_new_service():
    """Approval pending me dusri service: status+choice, switch par withdraw+nayi booking."""

    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "g30-switch")
        cust_ids.append(cust.id)
        r = await _turn(s, biz, cust, conv, "Keratin par 600 discount do")
        assert r.get("approval_pending") is True, r
        appr = (
            await s.execute(
                select(Approval).where(
                    Approval.conversation_id == conv.id, Approval.status == "pending"
                )
            )
        ).scalars().first()
        assert appr is not None

        # Dusri service: approval status + saaf choice, booking nahi.
        r = await _turn(s, biz, cust, conv, "Haircut book kar do")
        assert "₹600" in r["reply"], r["reply"]
        assert "switch kar do" in r["reply"], r["reply"]
        assert "₹500" in r["reply"], r["reply"]
        sw = r.get("approval_switch_service") or {}
        assert sw.get("service_name") == "Haircut", sw
        await s.refresh(appr)
        assert appr.status == "pending", "choice par approval band nahi hona chahiye"
        assert await _appointments(s, cust) == []

        # Switch confirm: approval withdraw, Haircut full-price flow.
        r = await _turn(s, biz, cust, conv, "switch kar do")
        assert "withdraw kar di hai" in r["reply"], r["reply"]
        assert "₹500" in r["reply"], r["reply"]
        await s.refresh(appr)
        assert appr.status == "expired", appr.status
        assert (appr.action or {}).get("withdrawn") is True, appr.action
        marker = r.get("pending_booking_service") or {}
        assert marker.get("service_name") == "Haircut", marker
        assert r.get("discount_context") is None, r
        assert r.get("pending_approval") is None, r

        # Nayi service ki booking poori hoti hai (₹500, discount nahi).
        # Pakka samay -> UX fix 1: seedha confirm card.
        message, slot_ist = await _free_haircut_slot(s, biz)
        r = await _turn(s, biz, cust, conv, message)
        assert r.get("reply_kind") == "confirm", r
        offer = r.get("pending_offer") or {}
        assert offer.get("confirm_ready") is True, offer
        r = await _turn(s, biz, cust, conv, "Haan")
        assert "Appointment ID" in r["reply"], r["reply"]
        appts = await _appointments(s, cust)
        assert len(appts) == 1 and appts[0].status == "confirmed", appts
        await _assert_enriched_booking(s, biz, r["reply"], appts[0])

        # Wait path: choice ke baad intezaar -> approval pending raha.
        cust2, conv2 = await _new_customer(s, biz, "g30-wait")
        cust_ids.append(cust2.id)
        await _turn(s, biz, cust2, conv2, "Keratin par 600 discount do")
        r = await _turn(s, biz, cust2, conv2, "Haircut book kar do")
        assert "switch kar do" in r["reply"], r["reply"]
        r = await _turn(s, biz, cust2, conv2, "intezaar karunga")
        assert "₹600" in r["reply"], r["reply"]
        assert r.get("approval_switch_service") is None, r
        appr2 = (
            await s.execute(
                select(Approval).where(
                    Approval.conversation_id == conv2.id, Approval.status == "pending"
                )
            )
        ).scalars().first()
        assert appr2 is not None, "wait par approval pending rehna chahiye"
        assert await _appointments(s, cust2) == []

    _run(_case)


def test_g31_delivery_context_last_location():
    """Kirana delivery order: saved last_location pending_order me judta hai."""

    async def _case(s, biz, cust_ids):
        biz, _admin, _own = await _make_category_business(s, "kirana")
        cust, conv = await _new_customer(s, biz, "g31-location")
        cust_ids.append(cust.id)
        try:
            prefs = dict(cust.preferences or {})
            prefs["last_location"] = {"text": "MG Road, Kanpur", "at": NOW.isoformat()}
            cust.preferences = prefs
            await s.commit()

            r = await _turn(
                s, biz, cust, conv, "Atta ke saath chawal bhi add kar do, ghar par bhej do"
            )
            pending = r.get("pending_order") or {}
            dctx = pending.get("delivery_context") or {}
            assert dctx.get("last_location_text") == "MG Road, Kanpur", pending
            assert "saved location" in r["reply"], r["reply"]
            assert "MG Road" in r["reply"], r["reply"]
            assert pending.get("awaiting_address") is True, pending
            assert await _orders(s, cust) == [], "bina address order nahi"

            r = await _turn(s, biz, cust, conv, "12, MG Road, Kanpur")
            assert r.get("reply_kind") == "order", r
            r = await _turn(s, biz, cust, conv, "Order confirm")
            assert "Order mil gaya hai" in r["reply"], r["reply"]
            orders = await _orders(s, cust)
            assert len(orders) == 1, orders
            lead = (
                await s.execute(select(Lead).where(Lead.customer_id == cust.id))
            ).scalar_one()
            assert "Saved location: MG Road, Kanpur" in (lead.interest or ""), lead.interest
        finally:
            await _cleanup_category(s, biz.id, cust_ids)
            cust_ids.clear()

    _run(_case)


# =====================================================================
# Engine pack WS-B (2026-12-21): F-6 burst/off-grid, C-13 staff naam,
# approve nearest-slot, F-7 multi-service add-on loop, Free price,
# closed-date. Har sequence ek hi conversation (dirty state).
# =====================================================================


async def _ensure_beard_service(s, biz):
    """Beard service pakki karo: seed me ho to wahi, warna banao.

    Return (service, created_id|None) — created ho to caller finally
    me use saaf karega (seed roster kabhi nahi bigdega).
    """
    rows = (
        await s.execute(
            select(Service).where(
                Service.business_id == biz.id,
                Service.status == "live",
                Service.active.is_(True),
            )
        )
    ).scalars().all()
    for row in rows:
        if row.name and "beard" in row.name.lower():
            return row, None
    svc = Service(
        business_id=biz.id,
        name="Beard",
        duration_min=20,
        price_inr=Decimal("300"),
        status="live",
        active=True,
    )
    s.add(svc)
    await s.commit()
    await s.refresh(svc)
    return svc, int(svc.id)


async def _drop_created_service(s, service_id):
    if service_id is None:
        return
    await s.execute(delete(Appointment).where(Appointment.service_id == int(service_id)))
    await s.execute(delete(Service).where(Service.id == int(service_id)))
    await s.commit()


def test_g34_burst_fragment_then_full_time_same_conversation():
    """F-6 burst: slot offer ke baad "4:" phir "4:00" — dono turns
    confirm card par, greeting sawal kabhi nahi, state preserved."""

    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "g34-burst")
        cust_ids.append(cust.id)
        _msg, slot_ist = await _free_haircut_slot(s, biz)
        weekday = _WEEKDAY_NAMES[slot_ist.weekday()]
        hour12 = slot_ist.hour - 12

        r = await _turn(s, biz, cust, conv, f"Agle hafte {weekday} Haircut book kar do")
        assert r.get("reply_kind") == "slot_list", r
        assert r.get("pending_offer"), r

        _before = snapshot_pending(r)
        r = await _turn(s, biz, cust, conv, f"{hour12}:")
        assert CLARIFY_Q not in r["reply"], r["reply"]
        assert r.get("reply_kind") == "confirm", r
        starts = datetime.fromisoformat(r["pending_action"]["arguments"]["starts_at"]).astimezone(IST)
        assert starts == slot_ist, (starts, slot_ist)
        assert_state_preserved(_before, snapshot_pending(r), r["reply"], f"{hour12}:")
        assert await _appointments(s, cust) == []

        _before = snapshot_pending(r)
        r = await _turn(s, biz, cust, conv, f"{hour12}:00")
        assert CLARIFY_Q not in r["reply"], r["reply"]
        assert r.get("reply_kind") == "confirm", r
        starts = datetime.fromisoformat(r["pending_action"]["arguments"]["starts_at"]).astimezone(IST)
        assert starts == slot_ist, (starts, slot_ist)
        assert_state_preserved(_before, snapshot_pending(r), r["reply"], f"{hour12}:00")
        assert await _appointments(s, cust) == []

        r = await _turn(s, biz, cust, conv, "haan")
        assert "Appointment ID" in r["reply"], r["reply"]
        appts = await _appointments(s, cust)
        assert len(appts) == 1 and appts[0].starts_at.astimezone(IST) == slot_ist, appts

    _run(_case)


def test_g35_offgrid_typed_time_bookable_confirm():
    """F-6 branch-1: grid se bahar ka typed samay (slot+15min) bookable
    ho to confirm card wahi samay par — "available nahi" nahi."""

    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "g35-offgrid")
        cust_ids.append(cust.id)
        _msg, slot_ist = await _free_haircut_slot(s, biz)
        weekday = _WEEKDAY_NAMES[slot_ist.weekday()]

        r = await _turn(s, biz, cust, conv, f"Agle hafte {weekday} Haircut book kar do")
        assert r.get("reply_kind") == "slot_list", r
        offer_slots = [
            datetime.fromisoformat(i).astimezone(IST)
            for i in (r.get("pending_offer") or {}).get("slots") or []
        ]
        assert offer_slots, r
        # Lagataar do grid slots ke beech wala samay off-grid hai par
        # bookable hai (dono padosi slots free hain).
        base_slot = None
        for cand in offer_slots:
            if cand + timedelta(minutes=30) in offer_slots and cand + timedelta(minutes=60) in offer_slots:
                if 13 <= cand.hour <= 18:
                    base_slot = cand
                    break
        assert base_slot is not None, offer_slots
        offgrid = base_slot + timedelta(minutes=15)
        assert offgrid not in offer_slots
        hour12 = offgrid.hour - 12 if offgrid.hour > 12 else offgrid.hour
        typed = f"{hour12}:{offgrid.minute:02d}"

        _before = snapshot_pending(r)
        r = await _turn(s, biz, cust, conv, typed)
        assert CLARIFY_Q not in r["reply"], r["reply"]
        assert "available nahi hai" not in r["reply"], r["reply"]
        assert r.get("reply_kind") == "confirm", r
        starts = datetime.fromisoformat(r["pending_action"]["arguments"]["starts_at"]).astimezone(IST)
        assert starts == offgrid, (starts, offgrid)
        assert_state_preserved(_before, snapshot_pending(r), r["reply"], typed)
        assert await _appointments(s, cust) == []

        r = await _turn(s, biz, cust, conv, "haan")
        assert "Appointment ID" in r["reply"], r["reply"]
        appts = await _appointments(s, cust)
        assert len(appts) == 1 and appts[0].starts_at.astimezone(IST) == offgrid, appts

    _run(_case)


def test_g36_named_staff_word_boundary_suraj_not_raj():
    """C-13: "Suraj ke paas" par Raj match nahi hoga (word-boundary)."""

    async def _case(s, biz, cust_ids):
        staff_rows = (
            await s.execute(
                select(Staff).where(Staff.business_id == biz.id, Staff.active.is_(True)).order_by(Staff.id)
            )
        ).scalars().all()
        assert staff_rows, "staff seed nahi mila"
        _saved = [(int(row.id), row.name, bool(row.active)) for row in staff_rows]
        raj = staff_rows[0]
        raj.name = "Raj"
        raj.active = True
        _suraj_created = False
        if len(staff_rows) > 1:
            suraj = staff_rows[1]
            suraj.name = "Suraj"
            suraj.active = True
        else:
            suraj = Staff(business_id=biz.id, name="Suraj", working_hours=dict(raj.working_hours or {}), active=True)
            s.add(suraj)
            _suraj_created = True
        for extra in staff_rows:
            if extra is not raj and extra is not suraj:
                extra.active = False
        await s.commit()
        await s.refresh(suraj)
        try:
            _msg, slot_ist = await _free_haircut_slot(s, biz)
            weekday = _WEEKDAY_NAMES[slot_ist.weekday()]
            period = "dopahar" if slot_ist.hour < 16 else "shaam"
            hour12 = slot_ist.hour - 12

            cust, conv = await _new_customer(s, biz, "g36-suraj")
            cust_ids.append(cust.id)
            r = await _turn(
                s, biz, cust, conv,
                f"Suraj ke paas Haircut karwana hai agle hafte {weekday} {period} {hour12} baje",
            )
            assert CLARIFY_Q not in r["reply"], r["reply"]
            assert r.get("reply_kind") == "confirm", r
            assert int(r["pending_action"]["arguments"]["staff_id"]) == int(suraj.id), r
            r = await _turn(s, biz, cust, conv, "haan")
            assert "Appointment ID" in r["reply"], r["reply"]
            appts = await _appointments(s, cust)
            assert len(appts) == 1 and int(appts[0].staff_id) == int(suraj.id), appts
            assert "Suraj" in r["reply"], r["reply"]

            cust2, conv2 = await _new_customer(s, biz, "g36-raj")
            cust_ids.append(cust2.id)
            r = await _turn(
                s, biz, cust2, conv2,
                f"Raj ke paas Haircut karwana hai agle hafte {weekday} {period} {hour12} baje",
            )
            assert CLARIFY_Q not in r["reply"], r["reply"]
            assert r.get("reply_kind") == "confirm", r
            assert int(r["pending_action"]["arguments"]["staff_id"]) == int(raj.id), r
        finally:
            await s.execute(delete(Appointment).where(Appointment.staff_id == int(suraj.id)))
            await s.execute(delete(Appointment).where(Appointment.staff_id == int(raj.id)))
            if _suraj_created:
                await s.execute(delete(Staff).where(Staff.id == int(suraj.id)))
            for _sid, _sname, _sactive in _saved:
                _row = await s.get(Staff, _sid, populate_existing=True)
                if _row is not None:
                    _row.name = _sname
                    _row.active = _sactive
            await s.commit()

    _run(_case)


def test_g37_approve_slot_taken_nearest_slots():
    """#3: approval pending ke beech maanga slot bhar jaye to approve
    par discount card + nearest slots ki list — booking nahi."""

    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "g37-approve-taken")
        cust_ids.append(cust.id)
        admin = await _owner_admin(s, biz)
        message, slot_ist = await _free_keratin_slot(s, biz)
        keratin_id = await _service_id(s, biz, "Keratin")

        r = await _turn(s, biz, cust, conv, message)
        appr = (
            await s.execute(
                select(Approval).where(
                    Approval.conversation_id == conv.id, Approval.status == "pending"
                )
            )
        ).scalars().first()
        assert appr is not None, "discount approval pending nahi bana"
        assert await _appointments(s, cust) == []

        # Maanga slot saare staff par bhar do. Har staff ke liye
        # ALAG blocker customer — ek hi customer ko do overlapping
        # confirmed appointments customer-overlap niyam rok deta hai,
        # isliye ek customer saare staff block nahi kar sakta.
        staff_rows = (
            await s.execute(
                select(Staff).where(Staff.business_id == biz.id, Staff.active.is_(True)).order_by(Staff.id)
            )
        ).scalars().all()
        assert staff_rows
        for st in staff_rows:
            blocker, _bconv = await _new_customer(s, biz, f"g37-block-{int(st.id)}")
            cust_ids.append(blocker.id)
            await book_appointment(
                s,
                business_id=biz.id,
                customer_id=blocker.id,
                service_id=keratin_id,
                staff_id=int(st.id),
                starts_at=slot_ist,
                idempotency_key=f"g37-block-{blocker.id}-{int(st.id)}",
                confirmed=True,
                now=NOW,
            )
        await s.commit()

        fake = _FakeSender()
        out = await decide_approval(
            appr.id,
            payload=ApprovalDecision(decision="approved"),
            admin=admin,
            db=s,
            sender=fake,
        )
        assert out["customer_message_sent"] is True, out
        sent = [t for _, t in fake.texts] + [t for _, t, _ in fake.buttons] + [b for _, b, _ in fake.lists]
        joined = " ".join(sent)
        assert "bhar gaya" in joined, joined
        assert "1900" in joined.replace(",", ""), joined
        assert CLARIFY_Q not in joined, joined
        assert fake.lists, vars(fake)
        assert await _appointments(s, cust) == [], "slot-taken par booking ban gayi"

        # Customer naye slots me se ek chune — wahi discount par booking.
        r = await _turn(s, biz, cust, conv, "Hmm")
        assert CLARIFY_Q not in r["reply"], r["reply"]
        offer = r.get("pending_offer") or {}
        slots = [datetime.fromisoformat(i).astimezone(IST) for i in offer.get("slots") or []]
        assert slots and slot_ist not in slots, slots
        pick = slots[0]
        hour12 = pick.hour - 12 if pick.hour > 12 else pick.hour
        typed = f"{hour12}:{pick.minute:02d}"
        r = await _turn(s, biz, cust, conv, typed)
        assert r.get("reply_kind") == "confirm", r
        starts = datetime.fromisoformat(r["pending_action"]["arguments"]["starts_at"]).astimezone(IST)
        assert starts == pick, (starts, pick)
        r = await _turn(s, biz, cust, conv, "haan")
        assert "Appointment ID" in r["reply"], r["reply"]
        assert "1900" in r["reply"].replace(",", ""), r["reply"]
        appts = await _appointments(s, cust)
        assert len(appts) == 1 and appts[0].starts_at.astimezone(IST) == pick, appts

    _run(_case)


def test_g38_addon_loop_two_services_back_to_back():
    """F-7: service list -> Haircut -> add-on list -> Beard -> Bas ->
    din/samay -> ek confirm card (dono naam + total) -> do bookings."""

    async def _case(s, biz, cust_ids):
        beard, created_id = await _ensure_beard_service(s, biz)
        try:
            cust, conv = await _new_customer(s, biz, "g38-addon")
            cust_ids.append(cust.id)
            _msg, slot_ist = await _free_haircut_slot(s, biz)
            weekday = _WEEKDAY_NAMES[slot_ist.weekday()]
            period = "dopahar" if slot_ist.hour < 16 else "shaam"
            hour12 = slot_ist.hour - 12
            haircut_id = await _service_id(s, biz, "Haircut")
            haircut = await s.get(Service, haircut_id)
            total = int(float(haircut.price_inr)) + int(float(beard.price_inr))

            r = await _turn(s, biz, cust, conv, "Service")
            assert r.get("reply_kind") == "service_list", r

            _before = snapshot_pending(r)
            r = await _turn(
                s, biz, cust, conv, "Haircut",
                service_tap_id=build_service_row_id(haircut_id),
            )
            assert CLARIFY_Q not in r["reply"], r["reply"]
            assert "Kuch aur add karein" in r["reply"], r["reply"]
            assert r.get("reply_kind") == "service_list", r
            ctx = r.get("pending_booking_context") or {}
            assert ctx.get("kind") == "addon_choice", ctx
            assert ctx.get("service_ids") == [haircut_id], ctx
            sender = await _send_capture(s, biz, cust, conv, r)
            assert len(sender.lists) == 1, vars(sender)
            _wa, _body, sections = sender.lists[0]
            row_ids = [row["id"] for sec in sections for row in sec["rows"]]
            assert build_service_row_id(int(beard.id)) in row_ids, row_ids
            assert any(i in ("addon_done", "service_0") for i in row_ids), row_ids
            assert_state_preserved(_before, snapshot_pending(r), r["reply"], "Haircut")
            assert await _appointments(s, cust) == []

            _before = snapshot_pending(r)
            r = await _turn(
                s, biz, cust, conv, beard.name,
                service_tap_id=build_service_row_id(int(beard.id)),
            )
            assert CLARIFY_Q not in r["reply"], r["reply"]
            ctx = r.get("pending_booking_context") or {}
            assert ctx.get("kind") == "addon_choice", ctx
            assert ctx.get("service_ids") == [haircut_id, int(beard.id)], ctx
            assert "Haircut" in r["reply"] and beard.name in r["reply"], r["reply"]
            assert str(total) in r["reply"].replace(",", ""), r["reply"]
            assert_state_preserved(_before, snapshot_pending(r), r["reply"], beard.name)
            assert await _appointments(s, cust) == []

            _before = snapshot_pending(r)
            r = await _turn(s, biz, cust, conv, "Bas, aage badho", service_tap_id="addon_done")
            assert CLARIFY_Q not in r["reply"], r["reply"]
            assert "kaun se din" in r["reply"], r["reply"]
            ctx = r.get("pending_booking_context") or {}
            assert ctx.get("service_ids") == [haircut_id, int(beard.id)], ctx
            assert_state_preserved(_before, snapshot_pending(r), r["reply"], "Bas, aage badho")

            r = await _turn(s, biz, cust, conv, f"Agle hafte {weekday} {period} {hour12} baje")
            assert CLARIFY_Q not in r["reply"], r["reply"]
            assert r.get("reply_kind") == "confirm", r
            assert "Haircut" in r["reply"] and beard.name in r["reply"], r["reply"]
            assert str(total) in r["reply"].replace(",", ""), r["reply"]
            assert "Kul samay" in r["reply"], r["reply"]
            action = r.get("pending_action") or {}
            assert action.get("tool_name") == "book_multi_appointment", action
            assert action["arguments"]["service_ids"] == [haircut_id, int(beard.id)], action
            starts = datetime.fromisoformat(action["arguments"]["starts_at"]).astimezone(IST)
            assert starts == slot_ist, (starts, slot_ist)
            sender = await _send_capture(s, biz, cust, conv, r)
            assert sender.button_ids() == ["confirm_yes", "show_slots", "confirm_no"], vars(sender)
            assert await _appointments(s, cust) == [], "confirm se pehle booking ban gayi"

            r = await _turn(s, biz, cust, conv, "haan")
            assert "Appointment ID" in r["reply"], r["reply"]
            appts = await _appointments(s, cust)
            assert len(appts) == 2, appts
            appts_sorted = sorted(appts, key=lambda a: a.starts_at)
            assert [int(a.service_id) for a in appts_sorted] == [haircut_id, int(beard.id)], appts_sorted
            assert appts_sorted[0].starts_at.astimezone(IST) == slot_ist, appts_sorted
            assert appts_sorted[1].starts_at == appts_sorted[0].ends_at, appts_sorted
            assert int(appts_sorted[0].staff_id) == int(appts_sorted[1].staff_id), appts_sorted
            for a in appts:
                assert f"Appointment ID: {int(a.id)}" in r["reply"], r["reply"]
            assert await _orders(s, cust) == [], "booking flow me order nahi banna chahiye"
        finally:
            await _drop_created_service(s, created_id)

    _run(_case)


def test_g39_text_multi_services_booking_draft():
    """F-7 text: "Haircut aur Beard book kar do" — dono booking draft
    me (order nahi), Bas ke baad din/samay, ek confirm, do bookings."""

    async def _case(s, biz, cust_ids):
        beard, created_id = await _ensure_beard_service(s, biz)
        try:
            cust, conv = await _new_customer(s, biz, "g39-textmulti")
            cust_ids.append(cust.id)
            _msg, slot_ist = await _free_haircut_slot(s, biz)
            weekday = _WEEKDAY_NAMES[slot_ist.weekday()]
            period = "dopahar" if slot_ist.hour < 16 else "shaam"
            hour12 = slot_ist.hour - 12
            haircut_id = await _service_id(s, biz, "Haircut")

            r = await _turn(s, biz, cust, conv, f"Haircut aur {beard.name} book kar do")
            assert CLARIFY_Q not in r["reply"], r["reply"]
            assert r.get("pending_order") is None, r
            assert r.get("reply_kind") != "order", r
            ctx = r.get("pending_booking_context") or {}
            assert ctx.get("service_ids") == [haircut_id, int(beard.id)], ctx
            assert "Haircut" in r["reply"] and beard.name in r["reply"], r["reply"]
            assert await _orders(s, cust) == []
            assert await _appointments(s, cust) == []

            r = await _turn(s, biz, cust, conv, "Bas, aage badho")
            assert CLARIFY_Q not in r["reply"], r["reply"]
            assert "kaun se din" in r["reply"], r["reply"]
            ctx = r.get("pending_booking_context") or {}
            assert ctx.get("service_ids") == [haircut_id, int(beard.id)], ctx

            r = await _turn(s, biz, cust, conv, f"Agle hafte {weekday} {period} {hour12} baje")
            assert r.get("reply_kind") == "confirm", r
            assert "Haircut" in r["reply"] and beard.name in r["reply"], r["reply"]
            action = r.get("pending_action") or {}
            assert action.get("tool_name") == "book_multi_appointment", action

            r = await _turn(s, biz, cust, conv, "haan")
            appts = await _appointments(s, cust)
            assert len(appts) == 2, appts
            for a in appts:
                assert f"Appointment ID: {int(a.id)}" in r["reply"], r["reply"]
            assert await _orders(s, cust) == []
        finally:
            await _drop_created_service(s, created_id)

    _run(_case)


def test_g40_free_price_service_display():
    """Price 0 service: price jawab aur confirm card dono me "Free"
    (₹0 kabhi nahi), booking pakki hoti hai."""

    async def _case(s, biz, cust_ids):
        svc = Service(
            business_id=biz.id,
            name="Free Trial",
            duration_min=15,
            price_inr=Decimal("0"),
            status="live",
            active=True,
        )
        s.add(svc)
        await s.commit()
        await s.refresh(svc)
        created_id = int(svc.id)
        try:
            cust, conv = await _new_customer(s, biz, "g40-free")
            cust_ids.append(cust.id)
            _msg, slot_ist = await _free_slot(s, biz, "Free Trial")
            weekday = _WEEKDAY_NAMES[slot_ist.weekday()]
            period = "dopahar" if slot_ist.hour < 16 else "shaam"
            hour12 = slot_ist.hour - 12

            r = await _turn(s, biz, cust, conv, "Free Trial ka price kya hai")
            assert "Free" in r["reply"], r["reply"]
            assert "₹0" not in r["reply"], r["reply"]

            r = await _turn(s, biz, cust, conv, f"Agle hafte {weekday} {period} {hour12} baje Free Trial book kar do")
            assert CLARIFY_Q not in r["reply"], r["reply"]
            assert "₹0" not in r["reply"], r["reply"]
            if r.get("reply_kind") == "slot_list":
                r = await _turn(s, biz, cust, conv, f"{hour12}:00")
            assert r.get("reply_kind") == "confirm", r
            assert "Free" in r["reply"], r["reply"]
            assert "₹0" not in r["reply"], r["reply"]

            r = await _turn(s, biz, cust, conv, "haan")
            assert "Appointment ID" in r["reply"], r["reply"]
            assert "₹0" not in r["reply"], r["reply"]
            appts = await _appointments(s, cust)
            assert len(appts) == 1 and int(appts[0].service_id) == created_id, appts
        finally:
            await _drop_created_service(s, created_id)

    _run(_case)


def test_g41_closed_date_clear_reply():
    """Closed date (settings booking.closed_dates): bot saaf bole din
    band/chhutti hai aur agla open din offer kare (WS-A status)."""

    async def _case(s, biz, cust_ids):
        _msg, slot_ist = await _free_haircut_slot(s, biz)
        weekday = _WEEKDAY_NAMES[slot_ist.weekday()]
        original_settings = dict(biz.settings or {})
        settings = dict(original_settings)
        booking_cfg = dict(settings.get("booking") or {})
        booking_cfg["closed_dates"] = [slot_ist.date().isoformat()]
        settings["booking"] = booking_cfg
        biz.settings = settings
        await s.commit()
        try:
            cust, conv = await _new_customer(s, biz, "g41-closed")
            cust_ids.append(cust.id)
            r = await _turn(s, biz, cust, conv, f"Agle hafte {weekday} Haircut book kar do")
            assert CLARIFY_Q not in r["reply"], r["reply"]
            assert ("band hai" in r["reply"]) or ("chhutti" in r["reply"]), r["reply"]
            assert r.get("reply_kind") == "slot_list", r
            offer = r.get("pending_offer") or {}
            slots = [datetime.fromisoformat(i).astimezone(IST) for i in offer.get("slots") or []]
            assert slots and all(d.date() != slot_ist.date() for d in slots), slots
            assert await _appointments(s, cust) == []
        finally:
            biz.settings = original_settings
            await s.commit()

    _run(_case)


# ---------------------------------------------------------------------------
# 21 Dec discountfix: target-price ("1900 me kar do" = final price)
# Phone proof bug: bot ne 1900 ko discount samjha, booking Rs600 par bani.
# ---------------------------------------------------------------------------


def test_discount_parser_target_vs_amount():
    """Parser: target price, explicit amount, percent, ambiguous, target-high."""
    from app.services.approval import parse_discount_detailed_text

    cases = [
        ("Keratin karwana hai, 1900 me kar do, discount chahiye", 2500, (600, None, False)),
        ("Keratin par 600 discount do", 2500, (600, None, False)),
        ("Keratin par 1900 discount do", 2500, (1900, None, False)),
        ("10% discount do", 2500, (250, None, False)),
        ("3000 me kar do, discount chahiye", 2500, (None, None, True)),
        ("Keratin karwana hai, kuch discount kar do, 1900 chalega", 2500, (None, 1900, False)),
        ("discount chahiye", 2500, (None, None, False)),
        ("final price 1900 kar do", 2500, (600, None, False)),
        ("600 kam kar do", 2500, (600, None, False)),
        ("kal 22 dec ko Keratin par 600 discount do", 2500, (600, None, False)),
    ]
    for text, price, expected in cases:
        got = parse_discount_detailed_text(text, price)
        assert got == expected, f"{text!r}: {got} != {expected}"


def test_g42_target_price_discount_approval_card():
    """Dirty-state: "1900 me kar do" -> Rs600 discount approval -> card
    Total 2500 / Discount 600 / Actual 1900 -> confirm -> ID (21 Dec
    phone-proof wala asal message, ulta matlab kabhi nahi)."""

    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "g42-target")
        cust_ids.append(cust.id)
        admin = await _owner_admin(s, biz)
        message, slot_ist = await _free_keratin_slot(s, biz)
        message = message.replace("600 discount do", "1900 me kar do, discount chahiye")

        r = await _turn(s, biz, cust, conv, message)
        assert r.get("approval_pending") is True, r
        reply_flat = r["reply"].replace(",", "")
        assert "600" in reply_flat and "1900" in reply_flat, r["reply"]
        assert "1900 discount" not in reply_flat, r["reply"]
        appr = (
            await s.execute(
                select(Approval).where(
                    Approval.conversation_id == conv.id, Approval.status == "pending"
                )
            )
        ).scalars().first()
        assert appr is not None
        _assert_approval_fresh(appr)
        action = dict(appr.action or {})
        assert int(action.get("discount_inr") or 0) == 600, action
        assert int(action.get("final_price_inr") or 0) == 1900, action
        assert await _appointments(s, cust) == []

        fake = _FakeSender()
        out = await decide_approval(
            appr.id,
            payload=ApprovalDecision(decision="approved"),
            admin=admin,
            db=s,
            sender=fake,
        )
        assert out["customer_message_sent"] is True, out
        card = " ".join(t for _, t, _ in fake.buttons).replace(",", "")
        assert "Total price" in card and "₹2500" in card, card
        assert "Discount" in card and "₹600" in card, card
        assert "Actual price" in card and "₹1900" in card, card
        assert "₹600" not in card.split("Actual price")[-1], card
        assert await _appointments(s, cust) == []

        r = await _turn(s, biz, cust, conv, "haan")
        assert "Appointment ID" in r["reply"], r["reply"]
        assert "1900" in r["reply"].replace(",", ""), r["reply"]
        appts = await _appointments(s, cust)
        assert len(appts) == 1 and appts[0].status == "confirmed", appts
        assert appts[0].starts_at.astimezone(IST) == slot_ist

    _run(_case)


def test_g43_ambiguous_discount_clarify_then_final():
    """Ambiguous number par andaza nahi: bot poochhe final price ya
    discount; customer "final price" bole to wahi number target bane."""

    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "g43-clarify")
        cust_ids.append(cust.id)
        r = await _turn(
            s, biz, cust, conv,
            "Keratin karwana hai, kuch discount kar do, 1900 chalega",
        )
        assert r.get("approval_pending") is not True, r
        reply_flat = r["reply"].replace(",", "")
        assert "final price" in reply_flat and "1900" in reply_flat, r["reply"]
        assert "600" in reply_flat, r["reply"]
        assert await _appointments(s, cust) == []

        r = await _turn(s, biz, cust, conv, "final price")
        assert r.get("approval_pending") is True, r
        appr = (
            await s.execute(
                select(Approval).where(
                    Approval.conversation_id == conv.id, Approval.status == "pending"
                )
            )
        ).scalars().first()
        assert appr is not None
        action = dict(appr.action or {})
        assert int(action.get("discount_inr") or 0) == 600, action
        assert int(action.get("final_price_inr") or 0) == 1900, action

    _run(_case)


def test_g44_explicit_big_discount_stays_amount():
    """Explicit "1900 discount do" discount amount hi rahega (1900) —
    target samajh kar 600 kabhi nahi banega; approval gate par jayega."""

    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "g44-explicit")
        cust_ids.append(cust.id)
        r = await _turn(s, biz, cust, conv, "Keratin par 1900 discount do")
        assert r.get("approval_pending") is True, r
        appr = (
            await s.execute(
                select(Approval).where(
                    Approval.conversation_id == conv.id, Approval.status == "pending"
                )
            )
        ).scalars().first()
        assert appr is not None
        action = dict(appr.action or {})
        assert int(action.get("discount_inr") or 0) == 1900, action
        assert int(action.get("final_price_inr") or 0) == 600, action
        assert await _appointments(s, cust) == []

    _run(_case)
