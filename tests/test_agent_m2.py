"""M2 Agent Core tests: LLM fallback, LangGraph + Postgres checkpointer, confirm_node, /chat/stream."""
import asyncio
import json
import uuid
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.agents.graph import run_agent_turn
from app.api.chat import get_chat_llm
from app.config import get_settings
from app.db.connection import get_db
from app.db.models import (
    Appointment,
    Business,
    Conversation,
    Customer,
    RateLimitCounter,
    SecurityEvent,
    Service,
    Staff,
    ToolCall,
)
from app.db.seed import seed_demo_salon
from app.main import app
from app.providers.llm import AllProvidersFailedError, LLMResponse, ResilientLLM, ToolCallRequest

IST = ZoneInfo("Asia/Kolkata")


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


def test_llm_fallback_and_total_failure():
    async def _run():
        # Primary fails, fallback succeeds
        ok_resp = LLMResponse(text="Namaste!", provider="groq", model="llama-3.3")
        client = ResilientLLM(
            primary=_FailingProvider(),
            fallback=_StaticProvider([ok_resp]),
            timeout_sec=2.0,
        )
        res = await client.generate(system_prompt="sys", messages=[{"role": "user", "content": "hi"}])
        assert res.provider == "groq"
        assert res.text == "Namaste!"

        # Both fail -> AllProvidersFailedError
        bad_client = ResilientLLM(
            primary=_FailingProvider(),
            fallback=_FailingProvider(),
            timeout_sec=2.0,
        )
        try:
            await bad_client.generate(system_prompt="sys", messages=[{"role": "user", "content": "hi"}])
            assert False, "Expected AllProvidersFailedError"
        except AllProvidersFailedError:
            pass

    asyncio.run(_run())


def test_unclear_intent_and_max_tool_loops():
    async def _run():
        engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
        Session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
        cust_id = None
        try:
            async with Session() as s:
                await seed_demo_salon(s)
                biz = (
                    await s.execute(
                        select(Business).where(Business.wa_phone_number_id == "demo_salon_phone_id")
                    )
                ).scalar_one()
                cust = Customer(business_id=biz.id, wa_id=f"m2_loop_{uuid.uuid4().hex[:8]}", name="Loop Test")
                s.add(cust)
                await s.flush()
                cust_id = cust.id
                conv = Conversation(customer_id=cust.id, status="bot", is_test=True)
                s.add(conv)
                await s.commit()
                await s.refresh(conv)

                # 1. Unclear intent -> 1 clarifying question (no LLM call needed)
                clarify_res = await run_agent_turn(
                    s,
                    business=biz,
                    customer_id=cust.id,
                    conversation_id=conv.id,
                    user_message="hello ji",
                    llm=_FailingProvider(),
                    use_postgres_checkpointer=False,
                )
                assert "appointment" in clarify_res["reply"].lower()
                assert clarify_res["handoff"] is False

                # 2. Max 4 tool loops -> stops safely without crash.
                # M6 Fix 2 ke baad known-service price sawal ("Haircut ka
                # price kya hai?") deterministic guard se bina LLM ke jawab
                # pata hai, isliye loop-cap ek aise sawal par test karo jo
                # LLM tool-loop tak jata hai (parking policy -> search_kb).
                infinite_tool = _StaticProvider(
                    [
                        LLMResponse(
                            text="",
                            tool_calls=[ToolCallRequest(name="search_kb", arguments={"query": "parking policy"})],
                            provider="fake",
                            model="fake",
                        )
                    ]
                )
                loop_res = await run_agent_turn(
                    s,
                    business=biz,
                    customer_id=cust.id,
                    conversation_id=conv.id,
                    user_message="Parking policy kya hai?",
                    llm=infinite_tool,
                    use_postgres_checkpointer=False,
                )
                assert len(loop_res["tool_events"]) == 4
                assert "poora nahi ho paaya" in loop_res["reply"]
        finally:
            if cust_id is not None:
                async with Session() as s:
                    c = await s.get(Customer, cust_id)
                    if c:
                        await s.delete(c)
                        await s.commit()
            await engine.dispose()

    asyncio.run(_run())


def test_grounding_blocks_unverified_price_in_support():
    async def _run():
        engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
        Session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
        cust_id = None
        try:
            async with Session() as s:
                await seed_demo_salon(s)
                biz = (
                    await s.execute(
                        select(Business).where(Business.wa_phone_number_id == "demo_salon_phone_id")
                    )
                ).scalar_one()
                cust = Customer(business_id=biz.id, wa_id=f"m2_grd_{uuid.uuid4().hex[:8]}", name="Grounding Test")
                s.add(cust)
                await s.flush()
                cust_id = cust.id
                conv = Conversation(customer_id=cust.id, status="bot", is_test=True)
                s.add(conv)
                await s.commit()
                await s.refresh(conv)

                # A) Known-service price sawal: M6 Fix 2 ka deterministic
                # guard services table se seedha jawab deta hai — LLM tak
                # baat jati hi nahi, isliye hallucinated price (₹9999)
                # customer tak pahunch hi nahi sakta. _FailingProvider
                # iska saboot hai: LLM call hota to test yahin gir jata.
                res = await run_agent_turn(
                    s,
                    business=biz,
                    customer_id=cust.id,
                    conversation_id=conv.id,
                    user_message="Haircut ka price kya hai?",
                    llm=_FailingProvider(),
                    use_postgres_checkpointer=False,
                )
                assert res["handoff"] is False
                assert "500" in res["reply"]
                assert "9999" not in res["reply"]

                # B) LLM-raaste par grounding/price-guard block ab bhi
                # zinda hai: fake LLM pehle search_kb chalata hai, phir
                # invented currency number (₹47) bolta hai — 47 kisi
                # service ka price nahi aur tool output me bhi nahi,
                # isliye grounding + price guard dono block karte hain
                # -> handoff + SecurityEvent grounding_fail (graph.py
                # me dono block ek hi event dete hain).
                # Message "Parking policy kya hai?" jaan-boojh kar hai:
                # 'parking' support hint hai, isliye ye pakka support
                # LLM loop tak jata hai (test_vector_degrade me bhi
                # yahi pattern hai). Purana waiting-area wala message
                # kisi hint me nahi tha -> unclear -> clarify node,
                # LLM chala hi nahi (Fix 6 me yahi pakda gaya).
                # Sawal me price shabd (kitne/price/charge) nahi hai —
                # warna unknown_price pre-guard LLM se pehle hi
                # handoff kar deta aur block test hi nahi hota
                # (Fix 5 me yahi pakda gaya tha). Invention jawab me hai.
                hallucinating_llm = _StaticProvider(
                    [
                        LLMResponse(
                            text="",
                            tool_calls=[ToolCallRequest(name="search_kb", arguments={"query": "parking policy"})],
                            provider="fake",
                            model="fake",
                        ),
                        LLMResponse(
                            text="Parking charge ₹47 hai.",
                            provider="fake",
                            model="fake",
                        ),
                    ]
                )
                res_b = await run_agent_turn(
                    s,
                    business=biz,
                    customer_id=cust.id,
                    conversation_id=conv.id,
                    user_message="Parking policy kya hai?",
                    llm=hallucinating_llm,
                    use_postgres_checkpointer=False,
                )
                # LLM loop sach me chala (search_kb tool event) — handoff
                # kisi deterministic pre-guard se nahi aaya.
                assert "search_kb" in [e["tool"] for e in res_b["tool_events"]]
                assert res_b["handoff"] is True
                assert "47" not in res_b["reply"]
                sec = (
                    await s.execute(
                        select(SecurityEvent).where(
                            SecurityEvent.customer_id == cust.id,
                            SecurityEvent.event_type == "grounding_fail",
                        )
                    )
                ).scalar_one_or_none()
                assert sec is not None
        finally:
            if cust_id is not None:
                async with Session() as s:
                    c = await s.get(Customer, cust_id)
                    if c:
                        await s.delete(c)
                        await s.commit()
            await engine.dispose()

    asyncio.run(_run())


def _parse_sse(body: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    for block in body.strip().split("\n\n"):
        lines = block.strip().splitlines()
        ev_name = ""
        ev_data = {}
        for line in lines:
            if line.startswith("event: "):
                ev_name = line.removeprefix("event: ").strip()
            elif line.startswith("data: "):
                ev_data = json.loads(line.removeprefix("data: ").strip())
        if ev_name:
            events.append((ev_name, ev_data))
    return events


def test_chat_stream_e2e_booking_with_postgres_checkpointer(monkeypatch):
    """M2 Exit Criteria: complete a booking via /chat/stream without WhatsApp."""
    monkeypatch.setenv("JWT_SECRET", "test-jwt-secret-with-at-least-32-characters")
    get_settings.cache_clear()
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    Session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    async def _prep():
        async with Session() as s:
            await seed_demo_salon(s)
            await s.execute(delete(RateLimitCounter).where(RateLimitCounter.key.like("login_ip:%")))
            await s.execute(delete(RateLimitCounter).where(RateLimitCounter.key.like("chat_admin:%")))
            await s.execute(
                delete(Appointment).where(
                    Appointment.starts_at == datetime(2031, 3, 10, 11, 0, tzinfo=IST)
                )
            )
            biz = (
                await s.execute(
                    select(Business).where(Business.wa_phone_number_id == "demo_salon_phone_id")
                )
            ).scalar_one()
            svc = (
                await s.execute(
                    select(Service).where(Service.business_id == biz.id, Service.name == "Haircut")
                )
            ).scalar_one()
            staff = (
                await s.execute(
                    select(Staff).where(Staff.business_id == biz.id, Staff.name == "Ravi")
                )
            ).scalar_one()
            await s.commit()
            return biz.id, svc.id, staff.id

    biz_id, svc_id, staff_id = asyncio.run(_prep())
    slot_dt = datetime(2031, 3, 10, 11, 0, tzinfo=IST)
    slot_iso = slot_dt.isoformat()
    # Fake LLM apna idempotency_key bhejega, lekin server use kabhi
    # nahi chalata: F1 ke baad booking ki pehchan server banata hai
    # (chat-{conv}-{service}-{staff}-{slot}). Isliye verify LLM wale
    # key se nahi, server wale key + freed slot se hoga.
    idem = f"chat-e2e-{uuid.uuid4().hex[:10]}"

    fake_llm = _StaticProvider(
        [
            LLMResponse(
                text="",
                tool_calls=[
                    ToolCallRequest(
                        name="check_slots",
                        arguments={"service_id": svc_id, "target_date": "2031-03-10", "staff_id": staff_id},
                    )
                ],
                provider="fake",
                model="fake",
            ),
            LLMResponse(
                text="",
                tool_calls=[
                    ToolCallRequest(
                        name="book_appointment",
                        arguments={
                            "service_id": svc_id,
                            "staff_id": staff_id,
                            "starts_at": slot_iso,
                            "idempotency_key": idem,
                        },
                    )
                ],
                provider="fake",
                model="fake",
            ),
        ]
    )

    async def _override_get_db():
        async with Session() as s:
            yield s

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_chat_llm] = lambda: fake_llm

    created_appt_id = None
    conv_id = None
    try:
        with TestClient(app) as client:
            token = client.post(
                "/auth/login",
                json={"username": "owner", "password": "demo-admin-pass-change-me"},
            ).json()["access_token"]
            headers = {"Authorization": f"Bearer {token}"}

            # Turn 1: ask to book -> check_slots runs, book_appointment pauses at confirm_node
            r1 = client.post(
                "/chat/stream",
                headers=headers,
                json={"message": "10 March ko 11 baje haircut book kar do"},
            )
            assert r1.status_code == 200
            ev1 = _parse_sse(r1.text)
            final1 = [d for name, d in ev1 if name == "final"][0]
            conv_id = final1["conversation_id"]
            assert "confirm" in final1["reply"].lower()

            # Turn 2: confirm -> Postgres checkpointer restores pending_action and books!
            r2 = client.post(
                "/chat/stream",
                headers=headers,
                json={"message": "Haan book kar do", "conversation_id": conv_id},
            )
            assert r2.status_code == 200
            ev2 = _parse_sse(r2.text)
            final2 = [d for name, d in ev2 if name == "final"][0]
            assert "booking confirm ho gayi" in final2["reply"].lower()
            assert final2["handoff"] is False

        async def _verify_db():
            async with Session() as s:
                # Slot _prep me saaf kiya gaya tha, isliye is slot par
                # confirmed row sirf isi test ki booking ho sakti hai.
                # Key server wala hona chahiye (LLM wala nahi) — F1 guard
                # ka seedha saboot; derived "-r<id>" form bhi chalega
                # agar kabhi key takraaye.
                expected_key = f"chat-{conv_id}-{svc_id}-{staff_id}-203103101100"
                appt = (
                    await s.execute(
                        select(Appointment).where(
                            Appointment.starts_at == slot_dt,
                            Appointment.business_id == biz_id,
                            Appointment.service_id == svc_id,
                            Appointment.staff_id == staff_id,
                            Appointment.status == "confirmed",
                        )
                    )
                ).scalar_one_or_none()
                assert appt is not None
                assert appt.status == "confirmed"
                assert appt.business_id == biz_id
                assert appt.service_id == svc_id
                assert appt.staff_id == staff_id
                assert appt.starts_at.astimezone(IST) == slot_dt
                assert appt.idempotency_key != idem
                assert appt.idempotency_key == expected_key or appt.idempotency_key.startswith(
                    f"{expected_key}-r"
                )

                tcalls = (
                    await s.execute(
                        select(ToolCall).where(ToolCall.conversation_id == conv_id)
                    )
                ).scalars().all()
                assert any(tc.tool_name == "check_slots" and tc.status == "ok" for tc in tcalls)
                assert any(
                    tc.tool_name == "book_appointment" and tc.verified is True for tc in tcalls
                )
                return appt.id

        created_appt_id = asyncio.run(_verify_db())
    finally:
        app.dependency_overrides.clear()
        async def _cleanup():
            async with Session() as s:
                if created_appt_id is not None:
                    a = await s.get(Appointment, created_appt_id)
                    if a:
                        await s.delete(a)
                if conv_id is not None:
                    cv = await s.get(Conversation, conv_id)
                    if cv:
                        await s.delete(cv)
                await s.commit()
        asyncio.run(_cleanup())
        asyncio.run(engine.dispose())
        get_settings.cache_clear()


def test_chat_stream_4turn_price_date_confirm_booking(monkeypatch):
    """4-turn /chat/stream E2E: price -> book request -> 'kal 1 baje dopahar' -> 'Haan' -> DB row."""
    monkeypatch.setenv("JWT_SECRET", "test-jwt-secret-with-at-least-32-characters")
    get_settings.cache_clear()
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    Session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    async def _prep():
        async with Session() as s:
            await seed_demo_salon(s)
            await s.execute(delete(RateLimitCounter).where(RateLimitCounter.key.like("login_ip:%")))
            await s.execute(delete(RateLimitCounter).where(RateLimitCounter.key.like("chat_admin:%")))
            await s.execute(
                delete(Appointment).where(
                    Appointment.starts_at == datetime(2031, 3, 10, 11, 0, tzinfo=IST)
                )
            )
            biz = (
                await s.execute(
                    select(Business).where(Business.wa_phone_number_id == "demo_salon_phone_id")
                )
            ).scalar_one()
            svc = (
                await s.execute(
                    select(Service).where(Service.business_id == biz.id, Service.name == "Haircut")
                )
            ).scalar_one()
            staff = (
                await s.execute(
                    select(Staff).where(Staff.business_id == biz.id, Staff.name == "Ravi")
                )
            ).scalar_one()
            await s.commit()
            return biz.id, svc.id, staff.id

    biz_id, svc_id, staff_id = asyncio.run(_prep())
    # Salon is closed on Sunday (seed DEFAULT_HOURS: sun=None), so target the
    # next OPEN day instead of blindly using tomorrow — otherwise this test
    # fails every Saturday, when "kal" lands on a closed Sunday and the
    # service layer correctly rejects the booking.
    today_ist = datetime.now(IST).date()
    target_date = today_ist + timedelta(days=1)
    while target_date.weekday() == 6:  # 6 = Sunday (closed)
        target_date += timedelta(days=1)
    offset_days = (target_date - today_ist).days
    # Only Sunday is closed, so the offset is 1 ("kal") or 2 ("parso").
    user_date_msg = "kal 1 baje dopahar" if offset_days == 1 else "parso 1 baje dopahar"
    slot_dt = datetime(target_date.year, target_date.month, target_date.day, 13, 0, tzinfo=IST)
    slot_iso = slot_dt.isoformat()
    expected_date_str = slot_dt.strftime("%d %b").lstrip("0")
    idem = f"chat-4t-{uuid.uuid4().hex[:10]}"

    async def _clear_target_slot():
        # Keep reruns idempotent: free the exact slot this test will book.
        async with Session() as s:
            await s.execute(delete(Appointment).where(Appointment.starts_at == slot_dt))
            await s.commit()

    asyncio.run(_clear_target_slot())

    fake_llm = _StaticProvider(
        [
            # Turn 1: price query -> M6 Fix 2 ka deterministic guard
            # services table se seedha jawab deta hai (LLM call nahi),
            # isliye yahan koi fake response nahi rakha.
            # Turn 2: booking intent without date -> deterministic Hinglish clarify
            # guard (server-side, no LLM call), so no fake response needed here.
            # Turn 3: next-open-day "1 baje dopahar" -> price-offer marker
            # (pending_booking_service) se service resolve hokar server
            # prefetch deterministic offer deta hai (LLM fake sequence
            # ab is raaste par nahi chalta; booking confirm_node se hoti
            # hai, idempotency key server banata hai).
            LLMResponse(
                text="",
                tool_calls=[
                    ToolCallRequest(
                        name="check_slots",
                        arguments={"service_id": svc_id, "target_date": target_date.isoformat(), "staff_id": staff_id},
                    )
                ],
                provider="fake",
                model="fake",
            ),
            LLMResponse(
                text="",
                tool_calls=[
                    ToolCallRequest(
                        name="book_appointment",
                        arguments={
                            "service_id": svc_id,
                            "staff_id": staff_id,
                            "starts_at": slot_iso,
                            "idempotency_key": idem,
                        },
                    )
                ],
                provider="fake",
                model="fake",
            ),
        ]
    )

    async def _override_get_db():
        async with Session() as s:
            yield s

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_chat_llm] = lambda: fake_llm

    created_appt_id = None
    conv_id = None
    try:
        with TestClient(app) as client:
            token = client.post(
                "/auth/login",
                json={"username": "owner", "password": "demo-admin-pass-change-me"},
            ).json()["access_token"]
            headers = {"Authorization": f"Bearer {token}"}

            r1 = client.post("/chat/stream", headers=headers, json={"message": "Haircut ka price kya hai?"})
            assert r1.status_code == 200
            f1 = [d for n, d in _parse_sse(r1.text) if n == "final"][0]
            conv_id = f1["conversation_id"]
            assert "500" in f1["reply"]

            r2 = client.post("/chat/stream", headers=headers, json={"message": "Appointment book karni hai", "conversation_id": conv_id})
            assert r2.status_code == 200
            f2 = [d for n, d in _parse_sse(r2.text) if n == "final"][0]
            assert "din" in f2["reply"].lower() and "baje" in f2["reply"].lower()

            r3 = client.post("/chat/stream", headers=headers, json={"message": user_date_msg, "conversation_id": conv_id})
            assert r3.status_code == 200
            f3 = [d for n, d in _parse_sse(r3.text) if n == "final"][0]
            assert "confirm" in f3["reply"].lower()
            assert expected_date_str in f3["reply"]
            assert "dopahar 1 baje" in f3["reply"]
            assert "Haircut" in f3["reply"]
            assert "T13:00:00" not in f3["reply"]

            r4 = client.post("/chat/stream", headers=headers, json={"message": "Haan", "conversation_id": conv_id})
            assert r4.status_code == 200
            f4 = [d for n, d in _parse_sse(r4.text) if n == "final"][0]
            assert "booking confirm ho gayi" in f4["reply"].lower()
            assert expected_date_str in f4["reply"]
            assert "dopahar 1 baje" in f4["reply"]
            assert "T13:00:00" not in f4["reply"]
            print(f"E2E_TRANSCRIPT_T3: {f3['reply']}")
            print(f"E2E_TRANSCRIPT_T4: {f4['reply']}")

        async def _verify_db():
            async with Session() as s:
                # Booking ab deterministic prefetch-offer raaste se banti
                # hai (server idempotency key), isliye slot se verify
                # karo — slot test se pehle saaf kiya gaya tha.
                appt = (
                    await s.execute(
                        select(Appointment).where(
                            Appointment.starts_at == slot_dt,
                            Appointment.status == "confirmed",
                        )
                    )
                ).scalar_one_or_none()
                assert appt is not None
                assert appt.status == "confirmed"
                assert appt.business_id == biz_id
                assert appt.starts_at.astimezone(IST) == slot_dt
                return appt.id, appt.starts_at.astimezone(IST).isoformat()

        created_appt_id, starts_ist = asyncio.run(_verify_db())
        print(f"E2E_APPT_PROOF: id={created_appt_id}, starts_at_ist={starts_ist}")
    finally:
        app.dependency_overrides.clear()
        async def _cleanup():
            async with Session() as s:
                if created_appt_id is not None:
                    a = await s.get(Appointment, created_appt_id)
                    if a:
                        await s.delete(a)
                if conv_id is not None:
                    cv = await s.get(Conversation, conv_id)
                    if cv:
                        await s.delete(cv)
                await s.commit()
        asyncio.run(_cleanup())
        asyncio.run(engine.dispose())
        get_settings.cache_clear()


def test_closed_day_karo_and_haan_continue_booking():
    """Closed day -> slot+price confirmation offer -> 'Karo'/'Haan' books; no greeting question mid-booking."""
    async def _run():
        engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
        Session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
        cust_ids: list[int] = []
        try:
            async with Session() as s:
                await seed_demo_salon(s)
                biz = (
                    await s.execute(
                        select(Business).where(Business.wa_phone_number_id == "demo_salon_phone_id")
                    )
                ).scalar_one()
                svc = (
                    await s.execute(
                        select(Service).where(Service.business_id == biz.id, Service.name == "Haircut")
                    )
                ).scalar_one()
                staff = (
                    await s.execute(
                        select(Staff).where(Staff.business_id == biz.id, Staff.name == "Ravi")
                    )
                ).scalar_one()
                await s.commit()
                # Saturday 19 Dec 2026 17:51 IST: 'kal' = Sunday 20 Dec (closed), next open Mon 21 Dec.
                now = datetime(2026, 12, 19, 17, 51, tzinfo=IST)

                for reply_word in ("Karo", "Haan"):
                    cust = Customer(
                        business_id=biz.id,
                        wa_id=f"m2_karo_{uuid.uuid4().hex[:8]}",
                        name="Karo Test",
                    )
                    s.add(cust)
                    await s.flush()
                    cust_ids.append(cust.id)
                    conv = Conversation(customer_id=cust.id, status="bot", is_test=True)
                    s.add(conv)
                    await s.commit()
                    await s.refresh(conv)

                    fake_llm = _StaticProvider(
                        [
                            LLMResponse(
                                text="",
                                tool_calls=[
                                    ToolCallRequest(
                                        name="check_slots",
                                        arguments={"service_id": svc.id, "target_date": "2026-12-20", "staff_id": staff.id},
                                    )
                                ],
                                provider="fake",
                                model="fake",
                            ),
                            # Buggy LLM phrasing from the real 17:51 run: must be overridden.
                            LLMResponse(
                                text="Kya main parso slots check karun?",
                                provider="fake",
                                model="fake",
                            ),
                        ]
                    )
                    r1 = await run_agent_turn(
                        s,
                        business=biz,
                        customer_id=cust.id,
                        conversation_id=conv.id,
                        user_message="Kal 4 baje haircut book kar do",
                        llm=fake_llm,
                        now=now,
                    )
                    assert "band hai" in r1["reply"]
                    assert "jaankari chahiye" not in r1["reply"]
                    assert "check karun" not in r1["reply"].lower()
                    assert "500" in r1["reply"]
                    assert "confirm" in r1["reply"].lower()
                    assert r1["pending_action"] is not None
                    assert r1["pending_offer"] is not None

                    r2 = await run_agent_turn(
                        s,
                        business=biz,
                        customer_id=cust.id,
                        conversation_id=conv.id,
                        user_message=reply_word,
                        llm=_FailingProvider(),
                        now=now,
                    )
                    assert "booking confirm ho gayi" in r2["reply"].lower(), r2["reply"]
                    assert r2["handoff"] is False

                    appt = (
                        await s.execute(
                            select(Appointment).where(
                                Appointment.customer_id == cust.id,
                                Appointment.status == "confirmed",
                            )
                        )
                    ).scalar_one_or_none()
                    assert appt is not None
                    assert appt.starts_at.astimezone(IST).date() == datetime(2026, 12, 21, tzinfo=IST).date()
                    # Free the proposed slot again for the next affirmative variant.
                    await s.delete(appt)
                    await s.commit()
        finally:
            if cust_ids:
                async with Session() as s:
                    for cid in cust_ids:
                        c = await s.get(Customer, cid)
                        if c:
                            await s.delete(c)
                    await s.commit()
            await engine.dispose()

    asyncio.run(_run())


def test_closed_day_prefetch_when_llm_skips_check_slots():
    """Job 148 reproduction: LLM skips check_slots and offers '21 Dec' from history.

    Server prefetch must supply slot facts itself: reply is the deterministic
    slot+price confirmation offer (no grounding block, no handoff), then 'Karo'
    books a confirmed row on 2026-12-21.
    """
    async def _run():
        engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
        Session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
        cust_id = None
        try:
            async with Session() as s:
                await seed_demo_salon(s)
                biz = (
                    await s.execute(
                        select(Business).where(Business.wa_phone_number_id == "demo_salon_phone_id")
                    )
                ).scalar_one()
                await s.commit()
                # Saturday 19 Dec 2026 18:09 IST: 'kal' = Sunday 20 Dec (closed).
                now = datetime(2026, 12, 19, 18, 9, tzinfo=IST)

                cust = Customer(
                    business_id=biz.id,
                    wa_id=f"m2_prefetch_{uuid.uuid4().hex[:8]}",
                    name="Prefetch Test",
                )
                s.add(cust)
                await s.flush()
                cust_id = cust.id
                conv = Conversation(customer_id=cust.id, status="bot", is_test=True)
                s.add(conv)
                await s.commit()
                await s.refresh(conv)

                # Job 148 fake LLM: get_live_prices, then offers 21 Dec WITHOUT check_slots.
                fake_llm = _StaticProvider(
                    [
                        LLMResponse(
                            text="",
                            tool_calls=[ToolCallRequest(name="get_live_prices", arguments={})],
                            provider="fake",
                            model="fake",
                        ),
                        LLMResponse(
                            text="Kal salon band hai. Parso 21 Dec ko slot hai, kya main confirm kar doon?",
                            provider="fake",
                            model="fake",
                        ),
                    ]
                )
                r1 = await run_agent_turn(
                    s,
                    business=biz,
                    customer_id=cust.id,
                    conversation_id=conv.id,
                    user_message="Kal 4 baje haircut book kar do",
                    llm=fake_llm,
                    now=now,
                )
                assert r1["handoff"] is False, r1["reply"]
                assert "band hai" in r1["reply"]
                assert "500" in r1["reply"]
                assert "confirm" in r1["reply"].lower()
                assert "exact details" not in r1["reply"]
                assert r1["pending_action"] is not None
                assert r1["pending_offer"] is not None
                assert any(e.get("tool") == "check_slots" for e in r1["tool_events"])

                r2 = await run_agent_turn(
                    s,
                    business=biz,
                    customer_id=cust.id,
                    conversation_id=conv.id,
                    user_message="Karo",
                    llm=_FailingProvider(),
                    now=now,
                )
                assert "booking confirm ho gayi" in r2["reply"].lower(), r2["reply"]
                assert r2["handoff"] is False

                appt = (
                    await s.execute(
                        select(Appointment).where(
                            Appointment.customer_id == cust.id,
                            Appointment.status == "confirmed",
                        )
                    )
                ).scalar_one_or_none()
                assert appt is not None
                assert appt.starts_at.astimezone(IST).date() == datetime(2026, 12, 21, tzinfo=IST).date()
        finally:
            if cust_id:
                async with Session() as s:
                    c = await s.get(Customer, cust_id)
                    if c:
                        await s.delete(c)
                    await s.commit()
            await engine.dispose()

    asyncio.run(_run())


def test_offtopic_scope_reply_and_greeting_unchanged():
    """Off-topic sawal -> saaf scope reply; price/greeting flow par koi asar nahi.

    Real WhatsApp 2026-12-19 19:09 IST: 'python mai hello world ka code'
    par bot ne booking/price wala greeting question poochha tha. Ab scope
    reply aana chahiye; salon ke sawal aur fresh greeting waise hi rahein.
    """
    async def _run():
        engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
        Session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
        cust_ids: list[int] = []
        try:
            async with Session() as s:
                await seed_demo_salon(s)
                biz = (
                    await s.execute(
                        select(Business).where(Business.wa_phone_number_id == "demo_salon_phone_id")
                    )
                ).scalar_one()
                await s.commit()

                async def _fresh_conv(name: str):
                    cust = Customer(
                        business_id=biz.id,
                        wa_id=f"m2_off_{uuid.uuid4().hex[:8]}",
                        name=name,
                    )
                    s.add(cust)
                    await s.flush()
                    cust_ids.append(cust.id)
                    conv = Conversation(customer_id=cust.id, status="bot", is_test=True)
                    s.add(conv)
                    await s.commit()
                    await s.refresh(conv)
                    return cust, conv

                # (a) Off-topic coding sawal -> scope reply. LLM ki zaroorat nahi:
                # _FailingProvider ke saath bhi chalna chahiye. Koi handoff nahi,
                # greeting/booking question nahi.
                cust_a, conv_a = await _fresh_conv("Offtopic Test")
                res_a = await run_agent_turn(
                    s,
                    business=biz,
                    customer_id=cust_a.id,
                    conversation_id=conv_a.id,
                    user_message="Kya hum ko python mai hello world ka code de sakte hai",
                    llm=_FailingProvider(),
                    use_postgres_checkpointer=False,
                )
                assert res_a["intent"] == "offtopic"
                assert biz.name in res_a["reply"]
                assert "scope" in res_a["reply"].lower()
                assert "jaankari chahiye" not in res_a["reply"]
                assert res_a["handoff"] is False

                # (b) Salon ka price sawal -> scope reply NAHI, normal price flow.
                cust_b, conv_b = await _fresh_conv("Price Test")
                price_llm = _StaticProvider(
                    [
                        LLMResponse(
                            text="",
                            tool_calls=[ToolCallRequest(name="get_live_prices", arguments={})],
                            provider="fake",
                            model="fake",
                        ),
                        LLMResponse(
                            text="Haircut ka price \u20b9500 hai. Kya aap book karna chahenge?",
                            provider="fake",
                            model="fake",
                        ),
                    ]
                )
                res_b = await run_agent_turn(
                    s,
                    business=biz,
                    customer_id=cust_b.id,
                    conversation_id=conv_b.id,
                    user_message="Haircut ka price kya hai?",
                    llm=price_llm,
                    use_postgres_checkpointer=False,
                )
                assert "scope" not in res_b["reply"].lower()
                assert "500" in res_b["reply"]
                assert res_b["handoff"] is False

                # (c) Fresh greeting -> greeting/intent question hi aaye.
                cust_c, conv_c = await _fresh_conv("Greeting Test")
                res_c = await run_agent_turn(
                    s,
                    business=biz,
                    customer_id=cust_c.id,
                    conversation_id=conv_c.id,
                    user_message="hello",
                    llm=_FailingProvider(),
                    use_postgres_checkpointer=False,
                )
                assert "appointment" in res_c["reply"].lower()
                assert "scope" not in res_c["reply"].lower()
                assert res_c["handoff"] is False

                # (d) Salon guard: "salon ka dress code" salon ka sawal hai —
                # "code" hone ke bawajood scope reply nahi jana chahiye.
                cust_d, conv_d = await _fresh_conv("Salon Guard Test")
                res_d = await run_agent_turn(
                    s,
                    business=biz,
                    customer_id=cust_d.id,
                    conversation_id=conv_d.id,
                    user_message="Salon ka dress code kya hai?",
                    llm=_FailingProvider(),
                    use_postgres_checkpointer=False,
                )
                assert res_d["intent"] != "offtopic"
                assert "scope" not in res_d["reply"].lower()
        finally:
            if cust_ids:
                async with Session() as s:
                    for cid in cust_ids:
                        c = await s.get(Customer, cid)
                        if c:
                            await s.delete(c)
                    await s.commit()
            await engine.dispose()

    asyncio.run(_run())
