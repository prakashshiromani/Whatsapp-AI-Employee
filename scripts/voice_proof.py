"""M5 Part 1 local voice proof (real Sarvam key). Run from project root:

    ..\\.venv\\Scripts\\python.exe scripts\\voice_proof.py

What it does (brief §7):
1. Bulbul TTS sample -> proof/m5/sample_tts.ogg (size, container check).
2. Saaras STT on that sample in translit + codemix modes.
3. Reply TTS sample ("Haircut ka price...").
4. Fallback demo: bad TTS model -> edge-tts/text path, no crash.
Writes proof/m5/01-voice-stt.txt ... 04-langfuse-trace.txt with real
numbers. Secrets are never printed.
"""
import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import get_settings
from app.providers.tracing import flush_tracing, trace_voice_event
from app.providers.voice import (
    SarvamVoiceClient,
    VoiceUnavailableError,
    get_voice_client,
    is_ogg_container,
    probe_duration_seconds,
    stt_cost_inr,
    tts_cost_inr,
)

PROOF_DIR = Path("proof/m5")


def _write(name: str, lines: list[str]) -> None:
    PROOF_DIR.mkdir(parents=True, exist_ok=True)
    (PROOF_DIR / name).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote proof/m5/{name}")


async def main() -> int:
    settings = get_settings()
    if not settings.sarvam_api_key:
        print("SARVAM_API_KEY .env me nahi hai — proof ruk gaya.")
        return 1

    client = get_voice_client()

    # 1) TTS sample -------------------------------------------------------
    sample_text = "Kal gyarah baje haircut book kar do"
    t0 = time.monotonic()
    tts = await client.synthesize(sample_text)
    tts_ms = int((time.monotonic() - t0) * 1000)
    sample_path = PROOF_DIR / "sample_tts.ogg"
    PROOF_DIR.mkdir(parents=True, exist_ok=True)
    sample_path.write_bytes(tts.audio_bytes)
    duration = probe_duration_seconds(tts.audio_bytes)
    container = "OGG (OggS magic ok)" if is_ogg_container(tts.audio_bytes) else "NOT OGG"
    _write(
        "02-voice-tts.txt",
        [
            "M5 Part 1 — TTS proof (REAL Sarvam call)",
            f"model={settings.sarvam_tts_model} speaker={settings.tts_speaker} language={settings.tts_language}",
            f"text={sample_text!r} chars={tts.chars}",
            f"file=proof/m5/sample_tts.ogg bytes={len(tts.audio_bytes)} duration_s={duration}",
            f"container={container} voice_note_ready={tts.is_voice_note} mime={tts.mime}",
            f"provider={tts.provider} cache_hit={tts.cache_hit} latency_ms={tts.latency_ms} wall_ms={tts_ms}",
            f"est_cost_inr={tts_cost_inr(tts.chars, cache_hit=tts.cache_hit, provider=tts.provider)}",
        ],
    )

    # Cache proof: same text again must be a hit with no API latency.
    tts2 = await client.synthesize(sample_text)

    # 2) STT round-trip, both modes --------------------------------------
    stt_lines = [
        "M5 Part 1 — STT proof (REAL Sarvam call)",
        f"sample=proof/m5/sample_tts.ogg bytes={len(tts.audio_bytes)} duration_s={duration}",
        f"spoken_text={sample_text!r}",
    ]
    for mode in ("translit", "codemix"):
        mode_client = SarvamVoiceClient(
            api_key=settings.sarvam_api_key,
            stt_model=settings.sarvam_stt_model,
            stt_mode=mode,
            tts_model=settings.sarvam_tts_model,
            tts_speaker=settings.tts_speaker,
        )
        t0 = time.monotonic()
        stt = await mode_client.transcribe(tts.audio_bytes)
        wall = int((time.monotonic() - t0) * 1000)
        stt_lines.append(
            f"mode={mode} status={stt.status} transcript={stt.text!r} "
            f"language={stt.language_code} confidence_proxy={stt.confidence} "
            f"latency_ms={stt.latency_ms} wall_ms={wall}"
        )
    stt_lines.append(f"tts_cache_second_call_hit={tts2.cache_hit}")
    stt_lines.append(
        f"stt_est_cost_inr={stt_cost_inr(float(duration or 0))} (audio_seconds={duration})"
    )
    _write("01-voice-stt.txt", stt_lines)

    # 3) Reply TTS sample --------------------------------------------------
    reply_text = "Haircut ka price paanch sau rupaye hai. Kya main kal gyarah baje book kar doon?"
    reply_tts = await client.synthesize(reply_text)
    (PROOF_DIR / "sample_reply.ogg").write_bytes(reply_tts.audio_bytes)
    reply_duration = probe_duration_seconds(reply_tts.audio_bytes)

    # 4) Fallback demo: bad model name must degrade, not crash ------------
    bad_client = SarvamVoiceClient(
        api_key=settings.sarvam_api_key,
        tts_model="bulbul:does-not-exist",
        tts_speaker=settings.tts_speaker,
        edge_tts_voice=settings.edge_tts_voice,
    )
    fallback_lines = [
        "M5 Part 1 — fallback proof (REAL calls)",
        "test: TTS model jaan-boojh kar galat (bulbul:does-not-exist)",
    ]
    try:
        fb = await bad_client.synthesize("Namaste, ye fallback test hai.")
        fallback_lines.append(
            f"result: provider={fb.provider} voice_note={fb.is_voice_note} "
            f"mime={fb.mime} bytes={len(fb.audio_bytes)} — crash nahi hua"
        )
    except VoiceUnavailableError:
        fallback_lines.append(
            "result: VoiceUnavailableError -> worker text-only bhejega (V-07), crash nahi"
        )

    # STT fallback demo: bad key -> whisper or ask_text.
    bad_key_client = SarvamVoiceClient(api_key="invalid-key-for-proof")
    stt_fb = await bad_key_client.transcribe(tts.audio_bytes)
    fallback_lines.append(
        f"stt bad-key test: status={stt_fb.status} provider={stt_fb.provider} "
        f"text={stt_fb.text!r} — crash nahi hua"
    )
    fallback_lines.append(
        f"reply_sample: file=proof/m5/sample_reply.ogg bytes={len(reply_tts.audio_bytes)} "
        f"duration_s={reply_duration} provider={reply_tts.provider}"
    )
    _write("03-voice-fallback.txt", fallback_lines)

    # 5) Tracing spans ------------------------------------------------------
    trace_voice_event("stt", latency_ms=stt.latency_ms, provider=stt.provider, mode="translit")
    trace_voice_event("tts", latency_ms=tts.latency_ms, provider=tts.provider, cache_hit=tts.cache_hit)
    flush_tracing()
    _write(
        "04-langfuse-trace.txt",
        [
            "M5 Part 1 — Langfuse/usage proof",
            "spans emitted by this script: stt, tts (see terminal langfuse_span lines)",
            f"langfuse_sdk_configured={bool(settings.langfuse_public_key and settings.langfuse_secret_key)}",
            f"langfuse_base_url={settings.langfuse_base_url}",
            "usage_log rows are written by the worker per voice turn "
            "(operation=stt/tts, audio_seconds, est_cost_inr, latency_ms).",
            f"this run: stt_ms={stt.latency_ms} tts_ms={tts.latency_ms} "
            f"stt_cost_inr={stt_cost_inr(float(duration or 0))} "
            f"tts_cost_inr={tts_cost_inr(tts.chars, cache_hit=tts.cache_hit, provider=tts.provider)}",
            "Screenshot: Langfuse dashboard me 'stt'/'tts' spans ka screenshot "
            "phone test ke baad yahan file naam ke saath jodo.",
        ],
    )
    print("voice proof done.")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
