"""M4 WhatsApp Webhook, Replay, Advisory Lock, Interactive Buttons & 24h Window tests."""
import asyncio
import hashlib
import hmac
import json
import re
import uuid
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.api.admin import get_admin_wa_sender
from app.api.webhook import get_webhook_llm, get_webhook_sender
from app.config import get_settings
from app.db.connection import engine as app_engine, get_db
from app.db.models import Appointment, Business, Conversation, Customer, Handoff, Job, Message, RateLimitCounter, SecurityEvent, Service, Staff
from app.db.seed import seed_demo_salon
from app.main import app
from app.providers.llm import LLMResponse, ToolCallRequest
from app.worker.jobs import _send_whatsapp_reply, process_job

APP_SECRET = "test-wa-app-secret-12345"
VERIFY_TOKEN = "test-wa-verify-token"


class _MockSender:
    def __init__(self) -> None:
        self.sent_texts: list[tuple[str, str]] = []
        self.sent_buttons: list[tuple[str, str, list[tuple[str, str]]]] = []

    async def send_text(self, to_wa_id: str, text: str) -> dict:
        self.sent_texts.append((to_wa_id, text))
        return {"ok": True}

    async def send_interactive_buttons(
        self, to_wa_id: str, body_text: str, buttons: list[tuple[str, str]]
    ) -> dict:
        self.sent_buttons.append((to_wa_id, body_text, buttons))
        return {"ok": True}


class _StaticLLM:
    def __init__(self, responses: list[LLMResponse]) -> None:
        self._responses = list(responses)
        self._idx = 0

    async def generate(self, **kwargs) -> LLMResponse:
        r = self._responses[min(self._idx, len(self._responses) - 1)]
        self._idx += 1
        return r


def _sign(raw: bytes, secret: str = APP_SECRET) -> str:
    return "sha256=" + hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()


def _wa_payload(wa_id: str, wa_msg_id: str, msg_dict: dict) -> bytes:
    body = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "metadata": {"phone_number_id": "demo_salon_phone_id"},
                            "contacts": [{"wa_id": wa_id, "profile": {"name": "Test User"}}],
                            "messages": [{"from": wa_id, "id": wa_msg_id, **msg_dict}],
                        }
                    }
                ]
            }
        ],
    }
    return json.dumps(body).encode("utf-8")


def test_webhook_get_verify_and_post_hmac_rejected(monkeypatch):
    monkeypatch.setenv("WA_VERIFY_TOKEN", VERIFY_TOKEN)
    monkeypatch.setenv("WA_APP_SECRET", APP_SECRET)
    get_settings.cache_clear()
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    Session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    async def _override_get_db():
        async with Session() as s:
            yield s

    app.dependency_overrides[get_db] = _override_get_db
    try:
        with TestClient(app) as client:
            # GET /webhook valid -> 200 challenge
            ok = client.get(
                "/webhook",
                params={
                    "hub.mode": "subscribe",
                    "hub.challenge": "CHALLENGE_123",
                    "hub.verify_token": VERIFY_TOKEN,
                },
            )
            assert ok.status_code == 200
            assert ok.text == "CHALLENGE_123"

            # GET /webhook wrong token -> 403
            bad_get = client.get(
                "/webhook",
                params={
                    "hub.mode": "subscribe",
                    "hub.challenge": "CHALLENGE_123",
                    "hub.verify_token": "wrong-token",
                },
            )
            assert bad_get.status_code == 403

            # POST /webhook invalid HMAC -> 401, no message saved
            raw = _wa_payload(f"wa_{uuid.uuid4().hex[:8]}", f"wamid.{uuid.uuid4().hex}", {"type": "text", "text": {"body": "hi"}})
            bad_post = client.post(
                "/webhook",
                content=raw,
                headers={"X-Hub-Signature-256": _sign(raw, "wrong-secret")},
            )
            assert bad_post.status_code == 401
    finally:
        app.dependency_overrides.clear()
        asyncio.run(app_engine.dispose())
        asyncio.run(engine.dispose())
        get_settings.cache_clear()


def test_webhook_replay_5x_creates_single_message_and_job(monkeypatch):
    monkeypatch.setenv("WA_APP_SECRET", APP_SECRET)
    get_settings.cache_clear()
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    Session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    mock_sender = _MockSender()

    async def _prep():
        async with Session() as s:
            await seed_demo_salon(s)

    asyncio.run(_prep())

    async def _override_get_db():
        async with Session() as s:
            yield s

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_webhook_llm] = lambda: _StaticLLM([LLMResponse(text="Namaste!", provider="fake", model="fake")])
    app.dependency_overrides[get_webhook_sender] = lambda: mock_sender

    wa_id = f"9198{uuid.uuid4().hex[:8]}"
    wa_msg_id = f"wamid.{uuid.uuid4().hex}"
    raw = _wa_payload(wa_id, wa_msg_id, {"type": "text", "text": {"body": "hello ji"}})

    try:
        with TestClient(app) as client:
            for _ in range(5):
                resp = client.post(
                    "/webhook",
                    content=raw,
                    headers={"X-Hub-Signature-256": _sign(raw)},
                )
                assert resp.status_code == 200
                assert resp.json() == {"status": "received"}

        async def _verify():
            async with Session() as s:
                msg_count = (
                    await s.execute(
                        select(func.count(Message.id)).where(Message.wa_message_id == wa_msg_id)
                    )
                ).scalar_one()
                assert msg_count == 1
                msg = (
                    await s.execute(select(Message).where(Message.wa_message_id == wa_msg_id))
                ).scalar_one()
                job_count = (
                    await s.execute(select(func.count(Job.id)).where(Job.message_id == msg.id))
                ).scalar_one()
                assert job_count == 1

        asyncio.run(_verify())
    finally:
        app.dependency_overrides.clear()
        async def _cleanup():
            async with Session() as s:
                c = (
                    await s.execute(select(Customer).where(Customer.wa_id == wa_id))
                ).scalar_one_or_none()
                if c:
                    await s.delete(c)
                    await s.commit()
        asyncio.run(_cleanup())
        asyncio.run(app_engine.dispose())
        asyncio.run(engine.dispose())
        get_settings.cache_clear()


def test_per_customer_ordering_interactive_and_window_guard():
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
                cust = Customer(business_id=biz.id, wa_id=f"ord_{uuid.uuid4().hex[:8]}", name="Order Test")
                s.add(cust)
                await s.flush()
                cust_id = cust.id
                conv = Conversation(
                    customer_id=cust.id,
                    status="bot",
                    is_test=False,
                    last_inbound_at=datetime.now(timezone.utc),
                )
                s.add(conv)
                await s.flush()

                job_ids: list[int] = []
                for idx in range(3):
                    m = Message(
                        conversation_id=conv.id,
                        wa_message_id=f"wamid.ord.{uuid.uuid4().hex}.{idx}",
                        direction="in",
                        type="interactive",
                        body="hello ji",
                    )
                    s.add(m)
                    await s.flush()
                    j = Job(message_id=m.id, status="pending")
                    s.add(j)
                    await s.flush()
                    job_ids.append(j.id)
                await s.commit()

            sender = _MockSender()
            llm = _StaticLLM([LLMResponse(text="Ok", provider="fake", model="fake")])

            async def _run_job(jid: int) -> bool:
                async with Session() as s:
                    return await process_job(
                        s,
                        job_id=jid,
                        llm=llm,
                        sender=sender,
                        use_postgres_checkpointer=False,
                    )

            # 3 concurrent jobs for the same customer serialized by pg_advisory_xact_lock
            # G3 contract: har interactive tap apna alag turn hai —
            # 3 interactive messages = 3 turns = 3 replies, aur koi
            # job pending me atka nahi rehna chahiye (fixfull
            # 2026-12-20 failure 10: deferral jobs ko pending chhod
            # deta tha aur sirf 1 reply jata tha).
            results = await asyncio.gather(*[_run_job(jid) for jid in job_ids])
            assert results == [True, True, True]
            assert len(sender.sent_texts) == 3
            async with Session() as s:
                statuses = [
                    (await s.get(Job, jid)).status for jid in job_ids
                ]
                assert statuses == ["done", "done", "done"]

            # Verify 24h window guard blocks outbound message when window > 24h old
            async with Session() as s:
                conv_db = await s.get(Conversation, conv.id)
                cust_db = await s.get(Customer, cust_id)
                assert conv_db is not None and cust_db is not None
                conv_db.last_inbound_at = datetime.now(timezone.utc) - timedelta(hours=25)
                await s.commit()

                await _send_whatsapp_reply(
                    s,
                    sender=sender,
                    business_id=biz.id,
                    customer=cust_db,
                    conversation=conv_db,
                    reply_text="Should be blocked",
                    pending_action=None,
                    now=datetime.now(timezone.utc),
                )
                assert len(sender.sent_texts) == 3  # still 3, not 4!
                sec = (
                    await s.execute(
                        select(SecurityEvent).where(
                            SecurityEvent.customer_id == cust_id,
                            SecurityEvent.event_type == "window_violation",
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


def test_admin_handoff_queue_reply_and_resolve(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "test-jwt-secret-with-at-least-32-characters")
    get_settings.cache_clear()
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    Session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    mock_sender = _MockSender()

    async def _prep():
        async with Session() as s:
            await seed_demo_salon(s)
            from sqlalchemy import delete
            await s.execute(delete(RateLimitCounter).where(RateLimitCounter.key.like("login_ip:%")))
            biz = (
                await s.execute(
                    select(Business).where(Business.wa_phone_number_id == "demo_salon_phone_id")
                )
            ).scalar_one()
            cust = Customer(business_id=biz.id, wa_id=f"ho_{uuid.uuid4().hex[:8]}", name="Handoff User")
            s.add(cust)
            await s.flush()
            conv = Conversation(
                customer_id=cust.id,
                status="human",
                is_test=False,
                last_inbound_at=datetime.now(timezone.utc),
            )
            s.add(conv)
            await s.flush()
            s.add(
                Message(
                    conversation_id=conv.id,
                    wa_message_id=f"wamid.ho.{uuid.uuid4().hex}",
                    direction="in",
                    type="text",
                    body="Manager se baat karni hai",
                )
            )
            ho = Handoff(
                conversation_id=conv.id,
                reason="customer_request",
                summary="Customer asked for manager",
                status="open",
            )
            s.add(ho)
            await s.commit()
            await s.refresh(ho)
            return cust.id, conv.id, ho.id

    cust_id, conv_id, ho_id = asyncio.run(_prep())

    async def _override_get_db():
        async with Session() as s:
            yield s

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_admin_wa_sender] = lambda: mock_sender

    try:
        with TestClient(app) as client:
            token = client.post(
                "/auth/login",
                json={"username": "owner", "password": "demo-admin-pass-change-me"},
            ).json()["access_token"]
            headers = {"Authorization": f"Bearer {token}"}

            q = client.get("/admin/handoffs?status=open", headers=headers)
            assert q.status_code == 200
            assert any(h["id"] == ho_id for h in q.json()["handoffs"])

            # Idempotent human reply (2x same key -> 1 send)
            r1 = client.post(
                f"/admin/handoffs/{ho_id}/reply",
                headers={**headers, "Idempotency-Key": "rep-1"},
                json={"message": "Ji boliye, main manager hoon."},
            )
            r2 = client.post(
                f"/admin/handoffs/{ho_id}/reply",
                headers={**headers, "Idempotency-Key": "rep-1"},
                json={"message": "Ji boliye, main manager hoon."},
            )
            assert r1.status_code == 200
            assert r2.status_code == 200
            assert len(mock_sender.sent_texts) == 1

            # Resolve -> conversation status resumes to 'bot'
            res = client.post(
                f"/admin/handoffs/{ho_id}/resolve",
                headers=headers,
                json={"resolution_note": "Resolved on chat"},
            )
            assert res.status_code == 200
            assert res.json()["status"] == "resolved"

        async def _verify_conv():
            async with Session() as s:
                conv_db = await s.get(Conversation, conv_id)
                assert conv_db is not None and conv_db.status == "bot"

        asyncio.run(_verify_conv())
    finally:
        app.dependency_overrides.clear()
        async def _cleanup():
            async with Session() as s:
                c = await s.get(Customer, cust_id)
                if c:
                    await s.delete(c)
                    await s.commit()
        asyncio.run(_cleanup())
        asyncio.run(app_engine.dispose())
        asyncio.run(engine.dispose())
        get_settings.cache_clear()


def _parse_proposed_slot(confirm_body: str, IST) -> datetime:
    """Parse the bot's proposed slot from its confirmation text.

    Handles the human forms the bot uses, e.g. "parso, 21 Dec ko subah
    11:30 baje" or "kal, 20 Dec ko dopahar 1 baje". The proposed slot is
    the first free one, so the test must not hardcode a clock time.
    """
    months = {
        "Jan": 1, "Feb": 2, "Mar": 3, "Apr": 4, "May": 5, "Jun": 6,
        "Jul": 7, "Aug": 8, "Sep": 9, "Oct": 10, "Nov": 11, "Dec": 12,
    }
    m = re.search(
        r"(\d{1,2}) (Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) ko "
        r"(subah|dopahar|shaam) (\d{1,2})(?::(\d{2}))? baje",
        confirm_body,
    )
    assert m is not None, f"proposed slot not found in reply: {confirm_body}"
    day, mon_name, part, hour_s, min_s = m.groups()
    hour = int(hour_s)
    minute = int(min_s) if min_s else 0
    if part in ("dopahar", "shaam") and hour != 12:
        hour += 12
    if part == "subah" and hour == 12:
        hour = 0
    now = datetime.now(IST)
    proposed = datetime(now.year, months[mon_name], int(day), hour, minute, tzinfo=IST)
    if proposed.date() < now.date():
        proposed = proposed.replace(year=now.year + 1)
    return proposed


def test_webhook_single_turn_booking_e2e(monkeypatch):
    """WhatsApp webhook->worker path: single-turn 'Kal 11 baje haircut book kar do' -> 'Haan' -> DB row."""
    from datetime import timedelta
    from zoneinfo import ZoneInfo

    IST = ZoneInfo("Asia/Kolkata")
    monkeypatch.setenv("WA_APP_SECRET", APP_SECRET)
    get_settings.cache_clear()
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    Session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    mock_sender = _MockSender()

    async def _prep():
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
            return biz.id, svc.id, staff.id

    biz_id, svc_id, staff_id = asyncio.run(_prep())
    target_day = datetime.now(IST).date() + timedelta(days=2)  # Monday/open day
    if target_day.weekday() == 6:
        target_day += timedelta(days=1)
    slot_dt = datetime(target_day.year, target_day.month, target_day.day, 11, 0, tzinfo=IST)
    idem = f"wa-e2e-{uuid.uuid4().hex[:10]}"

    async def _clear_slot():
        # A previous failed run can leak a confirmed row at slot_dt (e.g. ID 406
        # on 2026-12-19), which would block the 11:00 proposal. Remove only
        # test-customer rows (wa_id 9198...) at this slot; real bookings stay.
        async with Session() as s:
            await s.execute(
                delete(Appointment)
                .where(Appointment.business_id == biz_id)
                .where(Appointment.starts_at == slot_dt)
                .where(
                    Appointment.customer_id.in_(
                        select(Customer.id).where(Customer.wa_id.like("9198%"))
                    )
                )
            )
            await s.commit()

    asyncio.run(_clear_slot())

    llm = _StaticLLM(
        [
            LLMResponse(
                text="",
                tool_calls=[
                    ToolCallRequest(
                        name="check_slots",
                        arguments={
                            "service_id": svc_id,
                            "target_date": target_day.isoformat(),
                            "staff_id": staff_id,
                        },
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
                            "starts_at": slot_dt.isoformat(),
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
    app.dependency_overrides[get_webhook_llm] = lambda: llm
    app.dependency_overrides[get_webhook_sender] = lambda: mock_sender

    wa_id = f"9198{uuid.uuid4().hex[:8]}"
    msg1_id = f"wamid.e2e1.{uuid.uuid4().hex}"
    msg2_id = f"wamid.e2e2.{uuid.uuid4().hex}"
    p1 = _wa_payload(wa_id, msg1_id, {"type": "text", "text": {"body": "Kal 11 baje haircut book kar do"}})
    p2 = _wa_payload(wa_id, msg2_id, {"type": "text", "text": {"body": "Haan"}})

    appt_id = None
    try:
        with TestClient(app) as client:
            r1 = client.post("/webhook", content=p1, headers={"X-Hub-Signature-256": _sign(p1)})
            assert r1.status_code == 200
            assert len(mock_sender.sent_buttons) == 1
            confirm_body = mock_sender.sent_buttons[0][1]
            assert "Haircut" in confirm_body
            assert "confirm kar doon" in confirm_body
            # The bot proposes the first FREE slot, which is not always
            # 11:00 (real bookings may already hold it — on 2026-12-19 the
            # bot correctly offered 11:30). Parse the proposed date/time
            # from the confirmation text and verify against that instead
            # of hardcoding 11:00.
            proposed_dt = _parse_proposed_slot(confirm_body, IST)

            r2 = client.post("/webhook", content=p2, headers={"X-Hub-Signature-256": _sign(p2)})
            assert r2.status_code == 200
            assert len(mock_sender.sent_texts) == 1
            final_body = mock_sender.sent_texts[0][1]
            assert "booking confirm ho gayi" in final_body.lower()
            print(f"WA_E2E_T1_REPLY: {confirm_body}")
            print(f"WA_E2E_T2_REPLY: {final_body}")
            # Verify the exact row the customer was told about. (The prefetch
            # closed-day path books with a server-generated idempotency key,
            # not the scripted fake-LLM `idem`, so look up by this ID.)
            m = re.search(r"Appointment ID: (\d+)", final_body)
            assert m is not None, f"no appointment ID in reply: {final_body}"
            appt_id = int(m.group(1))

        async def _verify():
            async with Session() as s:
                appt = await s.get(Appointment, appt_id)
                assert appt is not None
                assert appt.status == "confirmed"
                assert appt.business_id == biz_id
                assert appt.starts_at.astimezone(IST) == proposed_dt
                print(f"WA_E2E_DB_ROW: id={appt.id}, starts_at_ist={appt.starts_at.astimezone(IST).isoformat()}, status={appt.status}")

        asyncio.run(_verify())
    finally:
        app.dependency_overrides.clear()
        async def _cleanup():
            async with Session() as s:
                if appt_id is not None:
                    a = await s.get(Appointment, appt_id)
                    if a:
                        await s.delete(a)
                c = (
                    await s.execute(select(Customer).where(Customer.wa_id == wa_id))
                ).scalar_one_or_none()
                if c:
                    await s.delete(c)
                await s.commit()
        asyncio.run(_cleanup())
        asyncio.run(app_engine.dispose())
        asyncio.run(engine.dispose())
        get_settings.cache_clear()
