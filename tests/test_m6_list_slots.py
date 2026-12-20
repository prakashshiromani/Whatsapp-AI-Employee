"""M6 Step 1 tests: tappable slot list + server-side tap revalidation.

Covers: list payload shape/limits, list_reply parsing, a valid tap
going to the confirm flow, a stale (filled) slot offering fresh slots
instead of booking, and malformed/forged row ids never booking.
"""
import asyncio
import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.agents.graph import run_agent_turn
from app.agents.nodes import _match_typed_time, _parse_typed_time
from app.channels.whatsapp import (
    MetaWhatsAppClient,
    WebhookPayload,
    build_service_row_id,
    build_slot_row_id,
    parse_service_row_id,
    parse_slot_row_id,
    parse_webhook_events,
)
from app.worker.jobs import _service_list_payload, _slot_list_payload
from app.config import get_settings
from app.db.models import Appointment, Business, Conversation, Customer, Service, Staff
from app.db.seed import seed_demo_salon
from app.providers.llm import LLMResponse, ToolCallRequest
from app.providers.voice import make_voice_text
from app.security.grounding import extract_price_amounts, grounding_check, price_guard_check

IST = ZoneInfo("Asia/Kolkata")
# Saturday 19 Dec 2026 17:51 IST: 'kal' = Sunday 20 Dec (closed),
# next open day Mon 21 Dec — same fixed clock as the karo test.
NOW = datetime(2026, 12, 19, 17, 51, tzinfo=IST)


class _FailingProvider:
    async def generate(self, **kwargs) -> LLMResponse:
        raise RuntimeError("Simulated provider outage")


class _StaticProvider:
    def __init__(self, responses: list[LLMResponse]) -> None:
        self._responses = list(responses)
        self._idx = 0

    async def generate(self, **kwargs) -> LLMResponse:
        resp = self._responses[min(self._idx, len(self._responses) - 1)]
        self._idx += 1
        return resp


def test_list_message_payload_shape_and_limits():
    async def _run():
        client = MetaWhatsAppClient("", "")  # dry-run: payload comes back
        rows = [
            {
                "id": f"slot_20261221_{1000 + i * 30:04d}_1",
                "title": f"Slot number {i} with a very long title",
                "description": "x" * 120,
            }
            for i in range(12)
        ]
        res = await client.send_list_message(
            "917309772423",
            "Slots choose karein",
            "Slots dekhein",
            [{"title": "Kal, 21 Dec", "rows": rows}],
        )
        assert res["ok"] is True
        payload = res["payload"]
        assert payload["type"] == "interactive"
        inter = payload["interactive"]
        assert inter["type"] == "list"
        assert len(inter["action"]["button"]) <= 20
        sections = inter["action"]["sections"]
        all_rows = [r for s in sections for r in s["rows"]]
        assert len(all_rows) == 10  # Meta cap: 10 rows total
        for r in all_rows:
            assert len(r["id"]) <= 200
            assert len(r["title"]) <= 24
            assert len(r.get("description", "")) <= 72

        # No rows -> clean failure, caller falls back to text/buttons.
        bad = await client.send_list_message("917309772423", "x", "y", [])
        assert bad["ok"] is False

    asyncio.run(_run())


def test_bold_numbers_grounding_and_price_guard():
    # Bold markers must not hide numbers from the checks (M6 Step 1).
    ok = grounding_check("*kal, 21 Dec* ko *shaam 4 baje* *₹500*", ["21 Dec 4 500"])
    assert ok.ok, ok.invented
    bad = grounding_check("*₹999*", ["500"])
    assert not bad.ok and "999" in bad.invented
    # Split-marker forms still parse as prices.
    assert extract_price_amounts("₹*500*") == {"500"}
    assert extract_price_amounts("*500* rupaye") == {"500"}
    # A bold KB (old price list) price is still blocked.
    kb = price_guard_check("price *₹300* hai", ["Haircut 500"], {"300"})
    assert not kb.ok and "300" in kb.invented_prices
    # The live bold price passes.
    live = price_guard_check("*Haircut* *₹500*", ["Haircut ₹500"], {"300"})
    assert live.ok, live.invented_prices


def test_voice_text_strips_bold_markers():
    out = make_voice_text("*Haircut* ka price *₹500* hai. *Kal, 21 Dec* ko slot hai.")
    assert "*" not in out
    assert "₹500" in out and "21 Dec" in out


def test_list_reply_parsing_carries_row_id():
    payload = WebhookPayload.model_validate(
        {
            "object": "whatsapp_business_account",
            "entry": [
                {
                    "changes": [
                        {
                            "value": {
                                "metadata": {"phone_number_id": "1521069944419846"},
                                "contacts": [
                                    {"wa_id": "917309772423", "profile": {"name": "Prakash"}}
                                ],
                                "messages": [
                                    {
                                        "from": "917309772423",
                                        "id": "wamid.TESTLIST1",
                                        "type": "interactive",
                                        "interactive": {
                                            "type": "list_reply",
                                            "list_reply": {
                                                "id": "slot_20261221_1030_1",
                                                "title": "10:30 AM",
                                                "description": "Kal, 21 Dec",
                                            },
                                        },
                                    }
                                ],
                            }
                        }
                    ]
                }
            ],
        }
    )
    inbound, _ = parse_webhook_events(payload)
    assert len(inbound) == 1
    msg = inbound[0]
    assert msg.reply_kind == "list"
    assert msg.reply_id == "slot_20261221_1030_1"
    assert msg.body == "10:30 AM"
    # UX fix 4: contacts profile name parser se aata hai (webhook
    # use customer.name me sirf khali hone par bharta hai).
    assert msg.profile_name == "Prakash"
    parsed = parse_slot_row_id(msg.reply_id)
    assert parsed is not None
    d, t, staff_id = parsed
    assert (d.year, d.month, d.day) == (2026, 12, 21)
    assert (t.hour, t.minute) == (10, 30)
    assert staff_id == 1
    assert parse_slot_row_id("slot_garbage") is None
    assert parse_slot_row_id(None) is None


async def _offer_turn(s: AsyncSession, biz, svc, staff, cust, conv):
    """Turn 1: closed-day request -> deterministic offer with 2+ slots."""
    fake_llm = _StaticProvider(
        [
            LLMResponse(
                text="",
                tool_calls=[
                    ToolCallRequest(
                        name="check_slots",
                        arguments={
                            "service_id": svc.id,
                            "target_date": "2026-12-20",
                            "staff_id": staff.id,
                        },
                    )
                ],
                provider="fake",
                model="fake",
            ),
            LLMResponse(text="Kya main parso slots check karun?", provider="fake", model="fake"),
        ]
    )
    r1 = await run_agent_turn(
        s,
        business=biz,
        customer_id=cust.id,
        conversation_id=conv.id,
        user_message="Kal 4 baje haircut book kar do",
        llm=fake_llm,
        now=NOW,
    )
    assert r1["pending_offer"] is not None, r1["reply"]
    slots = list(r1["pending_offer"]["slots"])
    assert len(slots) >= 2, slots
    return r1, slots


async def _setup(s: AsyncSession):
    await seed_demo_salon(s)
    biz = (
        await s.execute(select(Business).where(Business.wa_phone_number_id == "demo_salon_phone_id"))
    ).scalar_one()
    svc = (
        await s.execute(select(Service).where(Service.business_id == biz.id, Service.name == "Haircut"))
    ).scalar_one()
    staff = (
        await s.execute(select(Staff).where(Staff.business_id == biz.id, Staff.name == "Ravi"))
    ).scalar_one()
    await s.commit()
    return biz, svc, staff


async def _new_customer(s: AsyncSession, biz, tag: str):
    cust = Customer(business_id=biz.id, wa_id=f"m6_{tag}_{uuid.uuid4().hex[:8]}", name="M6 Test")
    s.add(cust)
    await s.flush()
    conv = Conversation(customer_id=cust.id, status="bot", is_test=True)
    s.add(conv)
    await s.commit()
    await s.refresh(conv)
    return cust, conv


async def _cleanup(engine, Session, cust_ids):
    if cust_ids:
        async with Session() as s:
            for cid in cust_ids:
                c = await s.get(Customer, cid)
                if c:
                    await s.delete(c)
            await s.commit()
    await engine.dispose()


def test_slot_tap_valid_goes_to_confirm_then_books():
    async def _run():
        engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
        Session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
        cust_ids: list[int] = []
        try:
            async with Session() as s:
                biz, svc, staff = await _setup(s)
                cust, conv = await _new_customer(s, biz, "tap")
                cust_ids.append(cust.id)
                r1, slots = await _offer_turn(s, biz, svc, staff, cust, conv)
                # M6 Step 1: main words bold in the offer reply.
                assert "*₹500*" in r1["reply"], r1["reply"]
                assert "*Haircut*" in r1["reply"], r1["reply"]

                # Tap a slot that is NOT the proposed one.
                proposed = r1["pending_offer"]["proposed_starts_at"]
                tapped_iso = next(iso for iso in slots if iso != proposed)
                tapped_dt = datetime.fromisoformat(tapped_iso)
                row_id = build_slot_row_id(tapped_dt, staff.id)
                title = tapped_dt.astimezone(IST).strftime("%I:%M %p").lstrip("0")

                r2 = await run_agent_turn(
                    s,
                    business=biz,
                    customer_id=cust.id,
                    conversation_id=conv.id,
                    user_message=title,
                    llm=_FailingProvider(),
                    now=NOW,
                    slot_tap_id=row_id,
                )
                assert r2["handoff"] is False, r2["reply"]
                assert r2["pending_action"] is not None, r2["reply"]
                assert r2["pending_action"]["tool_name"] == "book_appointment"
                got = datetime.fromisoformat(r2["pending_action"]["arguments"]["starts_at"])
                assert got == tapped_dt, (got, tapped_dt)
                assert "confirm" in r2["reply"].lower()
                # Tap alone must NOT book.
                appt = (
                    await s.execute(
                        select(Appointment).where(Appointment.customer_id == cust.id)
                    )
                ).scalar_one_or_none()
                assert appt is None

                r3 = await run_agent_turn(
                    s,
                    business=biz,
                    customer_id=cust.id,
                    conversation_id=conv.id,
                    user_message="Haan",
                    llm=_FailingProvider(),
                    now=NOW,
                )
                assert "booking confirm ho gayi" in r3["reply"].lower(), r3["reply"]
                assert "*Appointment ID:" in r3["reply"], r3["reply"]
                appt = (
                    await s.execute(
                        select(Appointment).where(
                            Appointment.customer_id == cust.id,
                            Appointment.status == "confirmed",
                        )
                    )
                ).scalar_one()
                assert appt.starts_at == tapped_dt
        finally:
            await _cleanup(engine, Session, cust_ids)

    asyncio.run(_run())


def test_slot_tap_stale_slot_offers_fresh_no_booking():
    async def _run():
        engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
        Session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
        cust_ids: list[int] = []
        try:
            async with Session() as s:
                biz, svc, staff = await _setup(s)
                cust, conv = await _new_customer(s, biz, "stale")
                cust_ids.append(cust.id)
                other, _ = await _new_customer(s, biz, "blocker")
                cust_ids.append(other.id)
                r1, slots = await _offer_turn(s, biz, svc, staff, cust, conv)

                tapped_iso = slots[0]
                tapped_dt = datetime.fromisoformat(tapped_iso)
                # Someone else books the tapped slot after the list was sent.
                dur = svc.duration_min or 30
                s.add(
                    Appointment(
                        business_id=biz.id,
                        customer_id=other.id,
                        service_id=svc.id,
                        staff_id=staff.id,
                        starts_at=tapped_dt,
                        ends_at=tapped_dt + timedelta(minutes=dur),
                        status="confirmed",
                        idempotency_key=f"m6-stale-{uuid.uuid4().hex[:12]}",
                    )
                )
                await s.commit()

                row_id = build_slot_row_id(tapped_dt, staff.id)
                title = tapped_dt.astimezone(IST).strftime("%I:%M %p").lstrip("0")
                r2 = await run_agent_turn(
                    s,
                    business=biz,
                    customer_id=cust.id,
                    conversation_id=conv.id,
                    user_message=title,
                    llm=_FailingProvider(),
                    now=NOW,
                    slot_tap_id=row_id,
                )
                assert r2["handoff"] is False, r2["reply"]
                assert "bhar gaya" in r2["reply"], r2["reply"]
                # Fresh offer, but never the filled slot.
                assert r2["pending_action"] is not None, r2["reply"]
                got = datetime.fromisoformat(r2["pending_action"]["arguments"]["starts_at"])
                assert got != tapped_dt
                appt = (
                    await s.execute(
                        select(Appointment).where(Appointment.customer_id == cust.id)
                    )
                ).scalar_one_or_none()
                assert appt is None
        finally:
            await _cleanup(engine, Session, cust_ids)

    asyncio.run(_run())


def test_slot_tap_invalid_or_forged_id_never_books():
    async def _run():
        engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
        Session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
        cust_ids: list[int] = []
        try:
            async with Session() as s:
                biz, svc, staff = await _setup(s)
                cust, conv = await _new_customer(s, biz, "forge")
                cust_ids.append(cust.id)
                await _offer_turn(s, biz, svc, staff, cust, conv)

                # Malformed id: safe reply, no booking, no crash.
                r_bad = await run_agent_turn(
                    s,
                    business=biz,
                    customer_id=cust.id,
                    conversation_id=conv.id,
                    user_message="10:30 AM",
                    llm=_FailingProvider(),
                    now=NOW,
                    slot_tap_id="slot_garbage",
                )
                assert r_bad["handoff"] is False, r_bad["reply"]
                assert "samajh nahi aaya" in r_bad["reply"], r_bad["reply"]

                # Well-formed but never offered (23:59): revalidation must
                # refuse it and offer real slots instead.
                r_forge = await run_agent_turn(
                    s,
                    business=biz,
                    customer_id=cust.id,
                    conversation_id=conv.id,
                    user_message="11:59 PM",
                    llm=_FailingProvider(),
                    now=NOW,
                    slot_tap_id=f"slot_20261221_2359_{staff.id}",
                )
                assert r_forge["handoff"] is False, r_forge["reply"]
                if r_forge["pending_action"] is not None:
                    got = datetime.fromisoformat(
                        r_forge["pending_action"]["arguments"]["starts_at"]
                    ).astimezone(IST)
                    assert not (got.hour == 23 and got.minute == 59)

                appt = (
                    await s.execute(
                        select(Appointment).where(Appointment.customer_id == cust.id)
                    )
                ).scalar_one_or_none()
                assert appt is None
        finally:
            await _cleanup(engine, Session, cust_ids)

    asyncio.run(_run())


def test_typed_time_parse_and_match():
    assert _parse_typed_time("11:") == {"hour12": 11, "minute": 0, "ampm": None}
    assert _parse_typed_time("11:00") == {"hour12": 11, "minute": 0, "ampm": None}
    assert _parse_typed_time("11 baje") == {"hour12": 11, "minute": 0, "ampm": None}
    assert _parse_typed_time("gyarah baje") == {"hour12": 11, "minute": 0, "ampm": None}
    assert _parse_typed_time("1:30 pm") == {"hour12": 1, "minute": 30, "ampm": "pm"}
    assert _parse_typed_time("Keratin par 600 discount do") is None
    slots = ["2026-12-21T11:00:00+05:30", "2026-12-21T23:00:00+05:30", "2026-12-21T13:30:00+05:30"]
    cand = _parse_typed_time("11:00")
    assert len(_match_typed_time(slots, cand)) == 2  # AM/PM dono: ambiguous
    cand_pm = _parse_typed_time("11:00 pm")
    assert _match_typed_time(slots, cand_pm) == ["2026-12-21T23:00:00+05:30"]
    assert _match_typed_time(slots, _parse_typed_time("3:47")) == []


def test_slot_list_payload_caps_10_and_notes_more():
    slots = [f"2026-12-21T{10 + i // 2:02d}:{'00' if i % 2 == 0 else '30'}:00+05:30" for i in range(12)]
    payload = _slot_list_payload({
        "slots": slots,
        "staff_id": 1,
        "human_date": "kal, 21 Dec",
        "service_name": "Haircut",
        "price_inr": "500",
    })
    assert payload is not None
    body, sections = payload
    rows = [r for sec in sections for r in sec["rows"]]
    assert len(rows) == 10
    assert "likh kar bhej dijiye" in body
    # UX fix 2: page 2 ka header alag (baaki slots), page 1 waisa hi.
    assert "baaki slots" not in body, body
    payload2 = _slot_list_payload(
        {
            "slots": slots,
            "staff_id": 1,
            "human_date": "kal, 21 Dec",
            "service_name": "Haircut",
            "price_inr": "500",
        },
        page=1,
    )
    assert payload2 is not None
    body2, _sections2 = payload2
    assert "baaki slots (page 2)" in body2, body2


def test_service_list_payload_and_row_id():
    assert parse_service_row_id(build_service_row_id(7)) == 7
    assert parse_service_row_id("service_garbage") is None
    assert parse_service_row_id("slot_20261221_1100_1") is None
    payload = _service_list_payload(
        {
            "human_date": "kal, 21 Dec",
            "services": [
                {"id": 1, "name": "Haircut", "price_inr": 500, "duration_min": 30},
                {"id": 2, "name": "Keratin", "price_inr": 2500, "duration_min": 90},
            ],
        },
        "Kaunsi service chahiye?",
    )
    assert payload is not None
    body, sections = payload
    rows = [r for sec in sections for r in sec["rows"]]
    assert [r["id"] for r in rows] == ["service_1", "service_2"]
    assert rows[0]["description"] == "₹500 · 30 min"
    assert _service_list_payload(None, "x") is None
    assert _service_list_payload({"services": []}, "x") is None
