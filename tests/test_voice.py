"""M5 Part 1 voice unit tests — mocked Sarvam/WhatsApp, no real API calls.

Covers brief §7: STT parse + confidence proxy, >30 s chunking, whisper
fallback, TTS OGG + cache, edge-tts fallback, voice-text shaping
(price/date never cut), WhatsApp voice send payload, webhook media
parsing, WA-11 reply text, and the V-06 voice gate.
"""
import asyncio
import base64
import json

import httpx
import pytest

from app.channels.whatsapp import MetaWhatsAppClient, WebhookPayload, parse_webhook_events
from app.providers import voice as voice_mod
from app.providers.voice import (
    SarvamVoiceClient,
    VoiceUnavailableError,
    is_ogg_container,
    make_voice_text,
)

OGG_BYTES = b"OggS" + b"\x00" * 64 + b"fake-opus-payload"


def _client(handler, cache_dir="tests/.cache-tts-test", **kw) -> SarvamVoiceClient:
    return SarvamVoiceClient(
        api_key="test-key",
        transport=httpx.MockTransport(handler),
        cache_dir=cache_dir,
        **kw,
    )


# ---------------------------------------------------------------- STT ----


def test_stt_success_translit_parse():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = request.content
        seen["key"] = request.headers.get("api-subscription-key")
        return httpx.Response(
            200,
            json={
                "request_id": "r1",
                "transcript": "kal gyarah baje haircut book kar do",
                "language_code": "hi-IN",
                "language_probability": 0.93,
            },
        )

    res = asyncio.run(_client(handler).transcribe(OGG_BYTES))
    assert res.status == "ok"
    assert res.text == "kal gyarah baje haircut book kar do"
    assert res.confidence == 0.93
    assert res.provider == "sarvam"
    assert b"saaras:v4" in seen["body"]
    assert b"translit" in seen["body"]
    assert seen["key"] == "test-key"


def test_stt_low_confidence_and_empty():
    def low(request):
        return httpx.Response(
            200,
            json={"transcript": "kuch kuch", "language_code": "hi-IN", "language_probability": 0.30},
        )

    res = asyncio.run(_client(low).transcribe(OGG_BYTES))
    assert res.status == "low_confidence"

    def empty(request):
        return httpx.Response(
            200,
            json={"transcript": "", "language_code": "hi-IN", "language_probability": 0.99},
        )

    res2 = asyncio.run(_client(empty).transcribe(OGG_BYTES))
    assert res2.status == "low_confidence"


def test_stt_sarvam_fail_whisper_then_ask_text(monkeypatch):
    def forbidden(request):
        return httpx.Response(403, json={"error": "bad key"})

    client = _client(forbidden)

    async def fake_whisper(audio):
        return "kal chaar baje haircut"

    monkeypatch.setattr(client, "_whisper_stt", fake_whisper)
    res = asyncio.run(client.transcribe(OGG_BYTES))
    assert res.status == "ok"
    assert res.provider == "faster-whisper"
    assert res.text == "kal chaar baje haircut"

    async def no_whisper(audio):
        return None

    monkeypatch.setattr(client, "_whisper_stt", no_whisper)
    res2 = asyncio.run(client.transcribe(OGG_BYTES))
    assert res2.status == "ask_text"


def test_stt_too_long_without_ffmpeg(monkeypatch):
    monkeypatch.setattr(voice_mod, "probe_duration_seconds", lambda b: 45.0)
    monkeypatch.setattr(voice_mod, "chunk_audio", lambda b: None)

    def handler(request):  # must not be called
        raise AssertionError("STT API called for too-long audio")

    res = asyncio.run(_client(handler).transcribe(OGG_BYTES))
    assert res.status == "too_long"
    assert res.audio_seconds == 45.0


def test_stt_long_audio_chunked(monkeypatch):
    monkeypatch.setattr(voice_mod, "probe_duration_seconds", lambda b: 45.0)
    monkeypatch.setattr(voice_mod, "chunk_audio", lambda b: [b"chunk-a", b"chunk-b"])
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        text = "kal gyarah baje" if calls["n"] == 1 else "haircut book kar do"
        return httpx.Response(
            200,
            json={"transcript": text, "language_code": "hi-IN", "language_probability": 0.9},
        )

    res = asyncio.run(_client(handler).transcribe(OGG_BYTES))
    assert res.status == "ok"
    assert res.text == "kal gyarah baje haircut book kar do"
    assert calls["n"] == 2


# ---------------------------------------------------------------- TTS ----


def _tts_handler(counter, audio: bytes = OGG_BYTES, status: int = 200):
    def handler(request: httpx.Request) -> httpx.Response:
        counter["n"] += 1
        counter["json"] = json.loads(request.content)
        if status != 200:
            return httpx.Response(status, json={"error": "boom"})
        return httpx.Response(
            200, json={"request_id": "r2", "audios": [base64.b64encode(audio).decode()]}
        )

    return handler


def test_tts_success_ogg_and_cache(tmp_path):
    counter = {"n": 0}
    # Isolated empty cache: the shared tests/.cache-tts-test dir can hold a
    # stale entry from an earlier run, which made the first call a hit.
    client = _client(_tts_handler(counter), cache_dir=str(tmp_path / "tts-cache"))

    res = asyncio.run(client.synthesize("Haircut ka price 500 rupaye hai."))
    assert res.provider == "sarvam"
    assert res.is_voice_note is True
    assert is_ogg_container(res.audio_bytes)
    assert res.cache_hit is False
    body = counter["json"]
    assert body["model"] == "bulbul:v4-flash"
    assert body["speaker"] == "aparna_hi_customer"
    assert body["output_audio_codec"] == "opus"
    assert body["speech_sample_rate"] == 16000
    assert body["language_code"] == "hi-IN"

    res2 = asyncio.run(client.synthesize("Haircut ka price 500 rupaye hai."))
    assert res2.cache_hit is True
    assert counter["n"] == 1  # second call served from cache, no HTTP


def test_tts_non_ogg_converted(monkeypatch):
    counter = {"n": 0}
    client = _client(_tts_handler(counter, audio=b"raw-opus-no-container"))
    monkeypatch.setattr(voice_mod, "convert_to_ogg_opus", lambda b, s=".audio": OGG_BYTES)
    res = asyncio.run(client.synthesize("Namaste, booking confirm ho gayi hai."))
    assert res.is_voice_note is True
    assert is_ogg_container(res.audio_bytes)


def test_tts_sarvam_fail_edge_fallback(monkeypatch, tmp_path):
    counter = {"n": 0}
    # Alag cache: edge fallback bhi cache hota hai, shared cache
    # me "Namaste." reh jaye to agla all-fail test cache-hit par
    # bina provider bulaye pass ho jata tha (DID NOT RAISE).
    client = _client(_tts_handler(counter, status=400),
                     cache_dir=str(tmp_path / "tts-cache"))

    async def fake_edge(text):
        return b"ID3-fake-mp3"

    monkeypatch.setattr(client, "_edge_tts", fake_edge)
    monkeypatch.setattr(voice_mod, "convert_to_ogg_opus", lambda b, s=".audio": OGG_BYTES)
    res = asyncio.run(client.synthesize("Namaste."))
    assert res.provider == "edge-tts"
    assert res.is_voice_note is True

    monkeypatch.setattr(voice_mod, "convert_to_ogg_opus", lambda b, s=".audio": None)
    res2 = asyncio.run(client.synthesize("Namaste phir se."))
    assert res2.provider == "edge-tts"
    assert res2.is_voice_note is False
    assert res2.mime == "audio/mpeg"


def test_tts_all_providers_fail_raises(monkeypatch, tmp_path):
    counter = {"n": 0}
    # Khaali alag cache lazmi: shared cache me pichhle test ka
    # "Namaste." pada ho to synthesize cache-hit de deta hai aur
    # provider fail hone par bhi raise nahi hota — asal code
    # cache-hit par sahi hai, test ko provider raasta pakadna hai.
    client = _client(_tts_handler(counter, status=500),
                     cache_dir=str(tmp_path / "tts-cache"))

    async def no_edge(text):
        return None

    monkeypatch.setattr(client, "_edge_tts", no_edge)
    with pytest.raises(VoiceUnavailableError):
        asyncio.run(client.synthesize("Namaste."))
    assert counter["n"] >= 1  # Sarvam asal me bulaya gaya tha


# ------------------------------------------------------- voice text -----


def test_make_voice_text_keeps_price_date_id():
    reply = (
        "Dhanyavaad! Aapki booking ki jaankari ye rahi. "
        "Salon me kai services hain aur sabke daam alag hain, "
        "aap kabhi bhi aa sakte hain bina appointment ke bhi, "
        "lekin weekend par bheed zyada hoti hai isliye booking behtar hai. "
        "Booking confirm ho gayi! parso, 21 Dec ko subah 10:30 baje Haircut (₹500) — Appointment ID: 408. "
        "Koi badlav chahiye to bas likh dijiye, hum turant kar denge."
    )
    spoken = make_voice_text(reply, 300)
    assert len(spoken) <= 300
    assert "₹500" in spoken
    assert "21 Dec" in spoken
    assert "408" in spoken


def test_make_voice_text_hard_cap_and_short_passthrough():
    assert make_voice_text("Chhota jawab.", 300) == "Chhota jawab."
    assert len(make_voice_text("A" * 400, 300)) == 300


# ---------------------------------------------------- WhatsApp send -----


def test_whatsapp_send_voice_payload():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/media"):
            seen["upload_body"] = request.content
            return httpx.Response(200, json={"id": "media-123"})
        seen["message"] = json.loads(request.content)
        return httpx.Response(200, json={"messages": [{"id": "wamid.x"}]})

    client = MetaWhatsAppClient(
        "1521069944419846", "token", transport=httpx.MockTransport(handler)
    )
    out = asyncio.run(client.send_voice("917309772423", OGG_BYTES))
    assert out["messages"][0]["id"] == "wamid.x"
    assert b"audio/ogg" in seen["upload_body"]
    msg = seen["message"]
    assert msg["type"] == "audio"
    assert msg["audio"]["id"] == "media-123"
    assert msg["audio"]["voice"] is True


def test_whatsapp_upload_retry_then_fail():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(500, json={"error": "boom"})

    client = MetaWhatsAppClient(
        "1521069944419846", "token", transport=httpx.MockTransport(handler)
    )
    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(client.send_voice("917309772423", OGG_BYTES))
    assert calls["n"] == 2  # one retry, then raise (worker keeps text)


# --------------------------------------------------- webhook parsing ----


def _payload(messages):
    return WebhookPayload.model_validate(
        {
            "object": "whatsapp_business_account",
            "entry": [
                {
                    "id": "4613043995635774",
                    "changes": [
                        {
                            "field": "messages",
                            "value": {
                                "metadata": {"phone_number_id": "1521069944419846"},
                                "contacts": [
                                    {"wa_id": "917309772423", "profile": {"name": "Prakash"}}
                                ],
                                "messages": messages,
                            },
                        }
                    ],
                }
            ],
        }
    )


def test_webhook_parse_audio_video_image_caption():
    inbound, _ = parse_webhook_events(
        _payload(
            [
                {
                    "from": "917309772423",
                    "id": "wamid.1",
                    "type": "audio",
                    "audio": {"id": "media-a", "mime_type": "audio/ogg; codecs=opus", "voice": True},
                },
                {
                    "from": "917309772423",
                    "id": "wamid.2",
                    "type": "video",
                    "video": {"id": "media-v", "mime_type": "video/mp4"},
                },
                {
                    "from": "917309772423",
                    "id": "wamid.3",
                    "type": "image",
                    "image": {"id": "media-i", "caption": "Kal haircut book kar do"},
                },
            ]
        )
    )
    assert len(inbound) == 3
    audio, video, image = inbound
    assert audio.msg_type == "audio"
    assert audio.media_id == "media-a"
    assert audio.media_voice is True
    assert "opus" in (audio.media_mime or "")
    assert video.msg_type == "video"
    assert image.body == "Kal haircut book kar do"


# ------------------------------------------- WA-11 + voice gate (DB-free)


def test_wa11_reply_text_grounding_safe():
    pytest.importorskip("sqlalchemy")
    pytest.importorskip("langgraph")
    from app.worker.jobs import UNSUPPORTED_TYPE_REPLY

    assert "voice note" in UNSUPPORTED_TYPE_REPLY.lower()
    assert not any(ch.isdigit() for ch in UNSUPPORTED_TYPE_REPLY)


def test_voice_gate_text_inbound_no_tts():
    """V-06: TTS runs only when the inbound message was voice."""
    pytest.importorskip("sqlalchemy")
    pytest.importorskip("langgraph")
    from datetime import datetime, timezone
    from types import SimpleNamespace

    from app.providers.voice import TTSResult
    from app.worker.jobs import _send_whatsapp_reply

    class FakeDB:
        # _send_whatsapp_reply pehle _refresh_rows bulata hai
        # (Fix38: expired ORM attributes par MissingGreenlet rokne
        # ke liye) — wo db.flush() + db.get(..., populate_existing=
        # True) karta hai. Fake ko wahi session surface dena hoga
        # jo product is raaste par asal me istemal karta hai:
        # add/commit ke saath flush/get. get None deta hai (row
        # missing) — _refresh_rows use skip karke aage badhta hai.
        def __init__(self):
            self.added = []

        def add(self, obj):
            self.added.append(obj)

        async def flush(self):
            return None

        async def get(self, model, ident, **kwargs):
            return None

        async def commit(self):
            return None

    class FakeSender:
        def __init__(self):
            self.texts = []
            self.voices = []

        async def send_text(self, to, text):
            self.texts.append(text)
            return {"ok": True}

        async def send_interactive_buttons(self, to, body, buttons):
            self.texts.append(body)
            return {"ok": True}

        async def send_voice(self, to, data):
            self.voices.append(data)
            return {"ok": True}

        async def send_audio(self, to, data):
            self.voices.append(data)
            return {"ok": True}

        async def download_media(self, media_id):
            return b""

    class CountingVoice:
        def __init__(self):
            self.calls = 0

        async def transcribe(self, audio_bytes, *, mime_type="audio/ogg"):
            raise AssertionError("not used")

        async def synthesize(self, text, *, language_code="hi-IN"):
            self.calls += 1
            return TTSResult(audio_bytes=OGG_BYTES, cache_key="k", latency_ms=5, chars=len(text))

    now = datetime.now(timezone.utc)
    # preferences: _send_whatsapp_reply non-list jawab par
    # _clear_last_list(customer) bulata hai (G11) jo
    # customer.preferences padhta hai — fake customer ko wo
    # attribute bhi chahiye.
    cust = SimpleNamespace(id=1, wa_id="917309772423", preferences={})
    conv = SimpleNamespace(id=1, last_inbound_at=now)

    async def run(reply_with_voice: bool):
        sender = FakeSender()
        voice = CountingVoice()
        await _send_whatsapp_reply(
            FakeDB(),
            sender=sender,
            business_id=1,
            customer=cust,
            conversation=conv,
            reply_text="Haircut ka price 500 rupaye hai.",
            pending_action=None,
            now=now,
            voice_client=voice,
            reply_with_voice=reply_with_voice,
        )
        return sender, voice

    sender_text, voice_text = asyncio.run(run(False))
    assert voice_text.calls == 0
    assert len(sender_text.texts) == 1
    assert len(sender_text.voices) == 0

    sender_voice, voice_voice = asyncio.run(run(True))
    assert voice_voice.calls == 1
    assert len(sender_voice.texts) == 1  # text always sent (PRD §6.3)
    assert len(sender_voice.voices) == 1
