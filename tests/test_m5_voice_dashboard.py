"""M5 tests: Sarvam Voice STT/TTS pipeline, TTS fallback, and Jinja2 Admin Dashboard."""
import asyncio
import uuid
from datetime import datetime, timezone

from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import get_settings
from app.db.connection import get_db
from app.db.models import Business, Conversation, Customer, Job, Message, RateLimitCounter
from app.db.seed import seed_demo_salon
from app.main import app
from app.providers.llm import LLMResponse
from app.providers.voice import MAX_TTS_CHARS, STTResult, TTSResult
from app.worker.jobs import process_job


class _MockVoiceSender:
    def __init__(self) -> None:
        self.sent_texts: list[tuple[str, str]] = []
        self.sent_audios: list[tuple[str, bytes]] = []
        self.sent_buttons: list[tuple[str, str, list[tuple[str, str]]]] = []

    async def download_media(self, media_id: str) -> bytes:
        return b"OggS-fake-audio"

    async def send_text(self, to_wa_id: str, text: str) -> dict:
        self.sent_texts.append((to_wa_id, text))
        return {"ok": True}

    async def send_audio(self, to_wa_id: str, audio_bytes: bytes) -> dict:
        self.sent_audios.append((to_wa_id, audio_bytes))
        return {"ok": True}

    async def send_interactive_buttons(
        self, to_wa_id: str, body_text: str, buttons: list[tuple[str, str]]
    ) -> dict:
        self.sent_buttons.append((to_wa_id, body_text, buttons))
        return {"ok": True}


class _MockVoiceProvider:
    def __init__(self, *, confidence: float = 0.92, fail_tts: bool = False) -> None:
        self.confidence = confidence
        self.fail_tts = fail_tts
        self.synthesized_texts: list[str] = []

    async def transcribe(self, audio_bytes: bytes, *, mime_type: str = "audio/ogg") -> STTResult:
        return STTResult(text="Haircut ka price kya hai?", confidence=self.confidence, latency_ms=50)

    async def synthesize(self, text: str, *, language_code: str = "hi-IN") -> TTSResult:
        if self.fail_tts:
            raise RuntimeError("TTS service unavailable")
        self.synthesized_texts.append(text)
        return TTSResult(audio_bytes=b"fake-tts-audio", cache_key="abc123", latency_ms=40)


class _StaticLLM:
    def __init__(self, text: str) -> None:
        self._text = text

    async def generate(self, **kwargs) -> LLMResponse:
        return LLMResponse(text=self._text, provider="fake", model="fake")


def test_voice_stt_tts_and_fallback():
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

                # G3 burst coalescing (2026-12-20): ek hi conversation
                # ke saare pending jobs ek hi turn me mil jate hain —
                # pehla process_job siblings ko claim karke done/
                # coalesced kar deta hai, isliye dusra process_job
                # claim na milne par False deta tha. Har voice
                # scenario ko apna customer+conversation+job do taaki
                # teeno process_job alag-alag chalein.
                jids = []
                for idx in range(3):
                    cust = Customer(business_id=biz.id, wa_id=f"vc_{uuid.uuid4().hex[:8]}", name="Voice User")
                    s.add(cust)
                    await s.flush()
                    cust_ids.append(cust.id)
                    conv = Conversation(
                        customer_id=cust.id,
                        status="bot",
                        is_test=False,
                        last_inbound_at=datetime.now(timezone.utc),
                    )
                    s.add(conv)
                    await s.flush()
                    m = Message(
                        conversation_id=conv.id,
                        wa_message_id=f"wamid.vc.{uuid.uuid4().hex}.{idx}",
                        direction="in",
                        type="audio",
                        media_id=f"media_{idx}",
                    )
                    s.add(m)
                    await s.flush()
                    j = Job(message_id=m.id, status="pending")
                    s.add(j)
                    await s.flush()
                    jids.append(j.id)
                await s.commit()

            # 1. Happy path: audio in -> STT -> LLM (long reply clipped to <=300) -> TTS audio out
            sender1 = _MockVoiceSender()
            voice1 = _MockVoiceProvider(confidence=0.92, fail_tts=False)
            long_reply = "A" * 400
            async with Session() as s:
                ok1 = await process_job(
                    s,
                    job_id=jids[0],
                    llm=_StaticLLM(long_reply),
                    sender=sender1,
                    voice=voice1,
                    use_postgres_checkpointer=False,
                )
            assert ok1 is True
            assert len(sender1.sent_audios) == 1
            assert len(voice1.synthesized_texts[0]) <= MAX_TTS_CHARS

            # 2. TTS failure -> graceful fallback to text reply
            sender2 = _MockVoiceSender()
            voice2 = _MockVoiceProvider(confidence=0.92, fail_tts=True)
            async with Session() as s:
                ok2 = await process_job(
                    s,
                    job_id=jids[1],
                    llm=_StaticLLM("Haircut 500 ka hai."),
                    sender=sender2,
                    voice=voice2,
                    use_postgres_checkpointer=False,
                )
            assert ok2 is True
            assert len(sender2.sent_audios) == 0
            assert len(sender2.sent_texts) == 1

            # 3. Low STT confidence -> polite retry prompt
            sender3 = _MockVoiceSender()
            voice3 = _MockVoiceProvider(confidence=0.20, fail_tts=False)
            async with Session() as s:
                ok3 = await process_job(
                    s,
                    job_id=jids[2],
                    llm=_StaticLLM("Ignored"),
                    sender=sender3,
                    voice=voice3,
                    use_postgres_checkpointer=False,
                )
            assert ok3 is True
            assert len(sender3.sent_texts) == 1
            assert "dobara bolein" in sender3.sent_texts[0][1].lower()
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


def test_dashboard_jinja_pages_auth_and_render(monkeypatch):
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
    try:
        with TestClient(app) as client:
            # Unauthenticated /dashboard redirects to /dashboard/login
            unauth = client.get("/dashboard", follow_redirects=False)
            assert unauth.status_code == 303
            assert unauth.headers["location"] == "/dashboard/login"

            # Login page renders
            lp = client.get("/dashboard/login")
            assert lp.status_code == 200
            assert "Admin Login" in lp.text

            # Wrong password shows Hinglish error
            bad = client.post(
                "/dashboard/login",
                data={"username": "owner", "password": "wrong"},
            )
            assert bad.status_code == 401
            assert "Password galat hai" in bad.text

            # Valid login sets cookie and renders all dashboard pages
            ok = client.post(
                "/dashboard/login",
                data={"username": "owner", "password": "demo-admin-pass-change-me"},
                follow_redirects=True,
            )
            assert ok.status_code == 200
            assert "Aaj ka Din" in ok.text

            for path, expected_text in [
                ("/dashboard/bookings", "Bookings"),
                ("/dashboard/handoffs", "Handoff"),
                ("/dashboard/services", "Services &amp; Price"),
                ("/dashboard/documents", "Documents"),
                ("/dashboard/chat", "Test Chat"),
            ]:
                resp = client.get(path)
                assert resp.status_code == 200
                assert expected_text in resp.text
    finally:
        app.dependency_overrides.clear()
        asyncio.run(engine.dispose())
        get_settings.cache_clear()
