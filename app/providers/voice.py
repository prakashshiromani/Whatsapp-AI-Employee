"""Sarvam Saaras STT & Bulbul V4 Flash TTS REST adapter (M5 Part 1).

Design: m5-part1-pc-brief.md (verified 19 Dec 2026 against official docs).

- STT: POST https://api.sarvam.ai/speech-to-text, model saaras:v4,
  mode=translit (Roman output so the existing Hinglish pipeline runs
  unchanged), max 30 s/request -> ffmpeg chunks when longer.
- TTS: POST https://api.sarvam.ai/text-to-speech, model bulbul:v4-flash
  (explicit; API default is v3), speaker explicit (female persona
  aparna_hi_customer), output_audio_codec=opus @16000 Hz.
- Fallbacks (V-03/V-07): STT Sarvam -> faster-whisper (local only) ->
  ask_text; TTS Sarvam -> edge-tts (hi-IN-SwaraNeural) -> raise so the
  worker sends text only. Never stay silent.
- TTS cache (V-04): sha256(text|voice|model), memory + disk .cache/tts/.
  Step 7: edge-tts fallback ka audio bhi wahi key se cache hota hai, aur
  cache par size cap + purani safai hai. Sach ye hai ki Render Free par
  disk restart/sleep par ud jata hai — cache wahan sirf process ki umar
  bhar ka fayda hai, hamesha ka vaada nahi (asal sudhaar DB/object storage
  hoga, ₹0 me abhi nahi).

Provider calls happen only from providers/ (TRD rule 5). No SDKs for
Sarvam — plain httpx REST. No secrets are ever logged.
"""
import asyncio
import base64
from collections import OrderedDict
import hashlib
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import httpx

from app.config import get_settings

MAX_TTS_CHARS = 300
MIN_STT_CONFIDENCE = 0.5  # [Proposed] brief §3.1 — tune from proof transcripts
SARVAM_STT_MAX_SECONDS = 30.0
STT_CHUNK_SECONDS = 25.0

STT_URL = "https://api.sarvam.ai/speech-to-text"
TTS_URL = "https://api.sarvam.ai/text-to-speech"

# Sarvam pricing (official pricing page, brief §3.3) — cost estimates only.
STT_COST_INR_PER_MINUTE = 0.49
TTS_COST_INR_PER_1000_CHARS = 2.00

# Step 7 cache cap: disk par kul itne byte se zyada nahi, memory me itni
# entry se zyada nahi. Cap paar ho to sabse purani (mtime / LRU) pehle udti
# hai. Bina cap ke PC par .cache/tts badhta hi rehta tha (audit item 7).
TTS_CACHE_MAX_BYTES = 50 * 1024 * 1024
TTS_CACHE_MAX_MEMORY_ENTRIES = 128


class VoiceUnavailableError(RuntimeError):
    """TTS failed on every provider — worker must fall back to text only."""


@dataclass(frozen=True)
class STTResult:
    text: str
    confidence: float
    language_code: str = "hi-IN"
    latency_ms: int = 0
    # ok | low_confidence | too_long | ask_text
    status: str = "ok"
    provider: str = "sarvam"
    audio_seconds: float = 0.0


@dataclass(frozen=True)
class TTSResult:
    audio_bytes: bytes
    cache_key: str
    latency_ms: int = 0
    provider: str = "sarvam"
    cache_hit: bool = False
    mime: str = "audio/ogg"
    # True = OGG/Opus/mono, safe to send with audio.voice=true.
    # False = basic audio (e.g. MP3 from edge-tts without ffmpeg).
    is_voice_note: bool = True
    chars: int = 0


class VoiceProvider(Protocol):
    async def transcribe(self, audio_bytes: bytes, *, mime_type: str = "audio/ogg") -> STTResult: ...
    async def synthesize(self, text: str, *, language_code: str = "hi-IN") -> TTSResult: ...


# --------------------------------------------------------------------------
# Voice text shaping (V-05): <=300 chars, never cut price/date/time facts.
# --------------------------------------------------------------------------

_CRITICAL_RE = re.compile(
    r"(₹|\brs\.?\b|\bprice\b|\bbaje\b|\bappointment id\b|\bdec\b|\bjan\b|"
    r"\bfeb\b|\bmar\b|\bapr\b|\bmay\b|\bjun\b|\bjul\b|\baug\b|\bsep\b|"
    r"\boct\b|\bnov\b|\bkal\b|\bparso\b|\baaj\b|\d)",
    re.IGNORECASE,
)


def make_voice_text(reply: str, max_chars: int = MAX_TTS_CHARS) -> str:
    """Short spoken version of a reply (<= max_chars).

    Sentences carrying price/date/time/ID facts are kept whole — trimming
    must never cut a price or a date (brief §5.7). Remaining budget is
    filled with the reply's leading sentences, in original order.
    """
    # WhatsApp bold markers are visual only — never speak asterisks.
    text = " ".join((reply or "").replace("*", "").split())
    if len(text) <= max_chars:
        return text

    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]
    if not sentences:
        return text[:max_chars].rstrip()

    critical = [s for s in sentences if _CRITICAL_RE.search(s)]
    chosen: list[str] = []
    used = 0

    def _add(sentence: str) -> bool:
        nonlocal used
        extra = len(sentence) + (1 if chosen else 0)
        if used + extra > max_chars:
            return False
        chosen.append(sentence)
        used += extra
        return True

    # Critical facts first (in original order), then leading sentences.
    for s in critical:
        _add(s)
    for s in sentences:
        if s not in chosen:
            _add(s)

    if not chosen:
        # Single over-long sentence with no safe cut point: hard cap.
        return text[:max_chars].rstrip()
    return " ".join(chosen)


# --------------------------------------------------------------------------
# ffmpeg helpers (duration probe, chunking, OGG conversion)
# --------------------------------------------------------------------------


def _ffmpeg_path() -> str | None:
    return shutil.which("ffmpeg")


def _ffprobe_path() -> str | None:
    return shutil.which("ffprobe")


def probe_duration_seconds(audio_bytes: bytes) -> float | None:
    """Audio duration via ffprobe; None when ffprobe is unavailable."""
    probe = _ffprobe_path()
    if not probe or not audio_bytes:
        return None
    try:
        with tempfile.NamedTemporaryFile(suffix=".audio", delete=False) as tmp:
            tmp.write(audio_bytes)
            tmp_path = tmp.name
        try:
            out = subprocess.run(
                [
                    probe, "-v", "error",
                    "-show_entries", "format=duration",
                    "-of", "default=noprint_wrappers=1:nokey=1",
                    tmp_path,
                ],
                capture_output=True, text=True, timeout=15,
            )
            return float(out.stdout.strip())
        finally:
            Path(tmp_path).unlink(missing_ok=True)
    except Exception:
        return None


def _run_ffmpeg(args: list[str], timeout: float = 60.0) -> bool:
    exe = _ffmpeg_path()
    if not exe:
        return False
    try:
        out = subprocess.run(
            [exe, "-y", "-v", "error", *args],
            capture_output=True, timeout=timeout,
        )
        return out.returncode == 0
    except Exception:
        return False


def chunk_audio(audio_bytes: bytes, chunk_seconds: float = STT_CHUNK_SECONDS) -> list[bytes] | None:
    """Split audio into <=chunk_seconds OGG pieces; None without ffmpeg."""
    if not _ffmpeg_path():
        return None
    try:
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "in.audio"
            src.write_bytes(audio_bytes)
            pattern = str(Path(td) / "chunk_%03d.ogg")
            ok = _run_ffmpeg([
                "-i", str(src),
                "-f", "segment", "-segment_time", str(int(chunk_seconds)),
                "-c:a", "libopus", "-ac", "1", "-b:a", "24k",
                pattern,
            ])
            if not ok:
                return None
            pieces = sorted(Path(td).glob("chunk_*.ogg"))
            chunks = [p.read_bytes() for p in pieces if p.stat().st_size > 0]
            return chunks or None
    except Exception:
        return None


def convert_to_ogg_opus(audio_bytes: bytes, suffix: str = ".audio") -> bytes | None:
    """Convert any audio bytes to OGG/Opus/mono (WhatsApp voice format)."""
    if not _ffmpeg_path():
        return None
    try:
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / f"in{suffix}"
            dst = Path(td) / "out.ogg"
            src.write_bytes(audio_bytes)
            ok = _run_ffmpeg([
                "-i", str(src),
                "-c:a", "libopus", "-ac", "1", "-b:a", "24k", "-ar", "16000",
                str(dst),
            ])
            if ok and dst.exists() and dst.stat().st_size > 0:
                return dst.read_bytes()
            return None
    except Exception:
        return None


def is_ogg_container(audio_bytes: bytes) -> bool:
    return bool(audio_bytes) and audio_bytes[:4] == b"OggS"


# --------------------------------------------------------------------------
# Sarvam client with fallback chain
# --------------------------------------------------------------------------


class SarvamVoiceClient:
    """Sarvam REST voice adapter + whisper/edge fallbacks + TTS cache."""

    def __init__(
        self,
        api_key: str,
        *,
        stt_model: str = "saaras:v4",
        stt_mode: str = "translit",
        tts_model: str = "bulbul:v4-flash",
        tts_speaker: str = "aparna_hi_customer",
        tts_language: str = "hi-IN",
        edge_tts_voice: str = "hi-IN-SwaraNeural",
        whisper_model: str = "small",
        app_env: str = "dev",
        cache_dir: str | Path = ".cache/tts",
        cache_max_bytes: int = TTS_CACHE_MAX_BYTES,
        cache_max_memory_entries: int = TTS_CACHE_MAX_MEMORY_ENTRIES,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.api_key = api_key
        self.stt_model = stt_model
        self.stt_mode = stt_mode
        self.tts_model = tts_model
        self.tts_speaker = tts_speaker
        self.tts_language = tts_language
        self.edge_tts_voice = edge_tts_voice
        self.whisper_model = whisper_model
        self.app_env = app_env
        self.cache_dir = Path(cache_dir)
        self.cache_max_bytes = max(cache_max_bytes, 0)
        self.cache_max_memory_entries = max(cache_max_memory_entries, 0)
        self._transport = transport
        # key -> (audio, kind) jahan kind "ogg" ya "mp3" hai; LRU kram.
        self._tts_cache: OrderedDict[str, tuple[bytes, str]] = OrderedDict()
        self._whisper = None  # lazy faster-whisper model

    # -- HTTP plumbing -----------------------------------------------------

    def _client(self, timeout: float) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=timeout, transport=self._transport)

    # -- STT ---------------------------------------------------------------

    async def _sarvam_stt_once(self, audio_bytes: bytes, mime_type: str) -> tuple[str, float, str]:
        """One Sarvam STT call. Returns (transcript, confidence, language_code)."""
        headers = {"api-subscription-key": self.api_key}
        # File ka naam asal format jaisa ho — app ki m4a recording
        # pehle "voice.ogg" naam se ja rahi thi, Sarvam use galat
        # container samajhkar fail/slow ho sakta tha.
        ext = {
            "audio/ogg": "ogg", "audio/m4a": "m4a",
            "audio/x-m4a": "m4a", "audio/mp4": "m4a",
            "audio/mpeg": "mp3", "audio/mp3": "mp3",
            "audio/wav": "wav", "audio/x-wav": "wav",
            "audio/aac": "aac", "audio/webm": "webm",
            "audio/flac": "flac",
        }.get((mime_type or "").split(";")[0].strip().lower(), "ogg")
        files = {"file": (f"voice.{ext}", audio_bytes, mime_type)}
        data = {"model": self.stt_model, "mode": self.stt_mode}
        last_exc: Exception | None = None
        for attempt in range(2):  # one retry, only for 429/503 (brief §3.1)
            try:
                async with self._client(20.0) as client:
                    resp = await client.post(STT_URL, headers=headers, files=files, data=data)
                if resp.status_code in (429, 503) and attempt == 0:
                    await asyncio.sleep(1.0)
                    continue
                resp.raise_for_status()
                payload = resp.json()
                transcript = str(payload.get("transcript", "")).strip()
                prob = payload.get("language_probability")
                if prob is None:
                    # No true confidence in REST response (brief §3.1):
                    # proxy = language_probability, else presence heuristic.
                    confidence = 0.9 if transcript else 0.0
                else:
                    confidence = float(prob)
                return transcript, confidence, str(payload.get("language_code", "hi-IN"))
            except httpx.HTTPStatusError as exc:
                last_exc = exc
                if exc.response.status_code in (429, 503) and attempt == 0:
                    await asyncio.sleep(1.0)
                    continue
                raise
            except Exception as exc:  # timeout / network
                last_exc = exc
                raise
        raise last_exc or RuntimeError("Sarvam STT failed")

    async def _whisper_stt(self, audio_bytes: bytes) -> str | None:
        """faster-whisper local fallback. Local only — never on deployed."""
        # Sirf local dev me. Pehle sirf exact "prod" rukta tha —
        # APP_ENV=production/staging par Render par model download
        # hokar request minutes tak atki rehti thi (mic bug).
        if (self.app_env or "").strip().lower() not in (
                "dev", "local", "development", ""):
            return None
        try:
            from faster_whisper import WhisperModel  # lazy import
        except Exception:
            return None
        try:
            if self._whisper is None:
                self._whisper = WhisperModel(
                    self.whisper_model, device="cpu", compute_type="int8"
                )
            with tempfile.NamedTemporaryFile(suffix=".ogg", delete=False) as tmp:
                tmp.write(audio_bytes)
                tmp_path = tmp.name
            try:
                segments, _info = await asyncio.to_thread(
                    lambda: self._whisper.transcribe(tmp_path, language="hi")
                )
                text = " ".join(seg.text.strip() for seg in segments).strip()
                return text or None
            finally:
                Path(tmp_path).unlink(missing_ok=True)
        except Exception:
            return None

    async def transcribe(self, audio_bytes: bytes, *, mime_type: str = "audio/ogg") -> STTResult:
        t0 = time.monotonic()

        def _done(**kw) -> STTResult:
            kw.setdefault("latency_ms", int((time.monotonic() - t0) * 1000))
            return STTResult(**kw)

        if not audio_bytes:
            return _done(text="", confidence=0.0, status="low_confidence")

        duration = await asyncio.to_thread(probe_duration_seconds, audio_bytes)
        audio_seconds = float(duration or 0.0)

        # V-08: Sarvam REST accepts max 30 s per request.
        pieces: list[bytes] = [audio_bytes]
        if duration is not None and duration > SARVAM_STT_MAX_SECONDS:
            chunks = await asyncio.to_thread(chunk_audio, audio_bytes)
            if not chunks:
                return _done(
                    text="", confidence=0.0, status="too_long",
                    audio_seconds=audio_seconds,
                )
            pieces = chunks

        if not self.api_key:
            whisper_text = await self._whisper_stt(audio_bytes)
            if whisper_text:
                return _done(
                    text=whisper_text, confidence=0.9, provider="faster-whisper",
                    audio_seconds=audio_seconds,
                )
            return _done(text="", confidence=0.0, status="ask_text", audio_seconds=audio_seconds)

        try:
            transcripts: list[str] = []
            confidences: list[float] = []
            language_code = "hi-IN"
            for piece in pieces:
                text, conf, language_code = await self._sarvam_stt_once(piece, mime_type)
                if text:
                    transcripts.append(text)
                confidences.append(conf)
            transcript = " ".join(transcripts).strip()
            confidence = min(confidences) if confidences else 0.0
            if not transcript or confidence < MIN_STT_CONFIDENCE:
                return _done(
                    text=transcript, confidence=confidence, status="low_confidence",
                    language_code=language_code, audio_seconds=audio_seconds,
                )
            return _done(
                text=transcript, confidence=confidence,
                language_code=language_code, audio_seconds=audio_seconds,
            )
        except Exception:
            # Sarvam down / key rejected / rate limited -> whisper -> ask_text.
            whisper_text = await self._whisper_stt(audio_bytes)
            if whisper_text:
                return _done(
                    text=whisper_text, confidence=0.9, provider="faster-whisper",
                    audio_seconds=audio_seconds,
                )
            return _done(text="", confidence=0.0, status="ask_text", audio_seconds=audio_seconds)

    # -- TTS ---------------------------------------------------------------

    def _cache_key(self, text: str) -> str:
        raw = f"{text}|{self.tts_speaker}|{self.tts_model}".encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    def _cache_get_entry(self, key: str) -> tuple[bytes, str] | None:
        """(audio, kind) do; kind "ogg" (voice note) ya "mp3" (basic audio).

        Edge-tts ka bina-ffmpeg MP3 bhi cache hota hai, lekin use OGG bolkar
        kabhi nahi bheja jata — kind saath rehta hai taaki mime/is_voice_note
        sach bole.
        """
        if key in self._tts_cache:
            self._tts_cache.move_to_end(key)
            return self._tts_cache[key]
        for kind in ("ogg", "mp3"):
            try:
                path = self.cache_dir / f"{key}.{kind}"
                if path.exists() and path.stat().st_size > 0:
                    data = path.read_bytes()
                    self._remember(key, data, kind)
                    return data, kind
            except Exception:
                pass
        return None

    def _cache_get(self, key: str) -> bytes | None:
        entry = self._cache_get_entry(key)
        return entry[0] if entry else None

    def _remember(self, key: str, data: bytes, kind: str) -> None:
        self._tts_cache[key] = (data, kind)
        self._tts_cache.move_to_end(key)
        while len(self._tts_cache) > self.cache_max_memory_entries:
            self._tts_cache.popitem(last=False)  # sabse purana (LRU) bahar

    def _prune_disk_cache(self, keep: Path) -> None:
        """Disk cap: kul size cap se zyada ho to purani file pehle udao.

        Abhi likhi file (keep) kabhi nahi udti; wo akeli cap se badi ho to
        disk par rehti hai lekin agli safai me purani hokar ud jayegi.
        """
        try:
            files = [
                f for f in self.cache_dir.iterdir()
                if f.is_file() and f.suffix in (".ogg", ".mp3")
            ]
            total = sum(f.stat().st_size for f in files)
            for f in sorted(files, key=lambda f: f.stat().st_mtime):
                if total <= self.cache_max_bytes:
                    break
                if f == keep:
                    continue
                total -= f.stat().st_size
                f.unlink(missing_ok=True)
        except Exception:
            pass  # safai fail ho to TTS nahi rukna chahiye

    def _cache_put(self, key: str, data: bytes, kind: str = "ogg") -> None:
        self._remember(key, data, kind)
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            path = self.cache_dir / f"{key}.{kind}"
            path.write_bytes(data)
            self._prune_disk_cache(keep=path)
        except Exception:
            pass  # cache is an optimization; never fail TTS over it

    async def _sarvam_tts(self, text: str, language_code: str) -> bytes:
        headers = {
            "api-subscription-key": self.api_key,
            "Content-Type": "application/json",
        }
        body = {
            "text": text,
            "language_code": language_code,
            "model": self.tts_model,
            "speaker": self.tts_speaker,
            "output_audio_codec": "opus",
            "speech_sample_rate": 16000,
            "enable_preprocessing": True,
        }
        async with self._client(15.0) as client:
            resp = await client.post(TTS_URL, headers=headers, json=body)
            resp.raise_for_status()
            data = resp.json()
        audios = data.get("audios") or []
        if not audios:
            raise RuntimeError("Sarvam TTS returned empty audio")
        return base64.b64decode(audios[0])

    async def _edge_tts(self, text: str) -> bytes | None:
        try:
            import edge_tts  # lazy import; unofficial demo fallback (brief §3.5)
        except Exception:
            return None
        try:
            communicate = edge_tts.Communicate(text, self.edge_tts_voice)
            chunks: list[bytes] = []
            async for chunk in communicate.stream():
                if chunk.get("type") == "audio" and chunk.get("data"):
                    chunks.append(chunk["data"])
            return b"".join(chunks) or None
        except Exception:
            return None

    async def synthesize(self, text: str, *, language_code: str = "hi-IN") -> TTSResult:
        t0 = time.monotonic()
        spoken = make_voice_text(text, MAX_TTS_CHARS)
        if not spoken:
            raise VoiceUnavailableError("empty TTS text")

        cache_key = self._cache_key(spoken)
        cached = self._cache_get_entry(cache_key)
        if cached is not None:
            data, kind = cached
            return TTSResult(
                audio_bytes=data, cache_key=cache_key, latency_ms=0,
                provider="sarvam" if kind == "ogg" else "edge-tts",
                cache_hit=True, chars=len(spoken),
                mime="audio/ogg" if kind == "ogg" else "audio/mpeg",
                is_voice_note=(kind == "ogg"),
            )

        # Primary: Sarvam Bulbul v4-flash.
        if self.api_key:
            try:
                raw = await self._sarvam_tts(spoken, language_code or self.tts_language)
                if is_ogg_container(raw):
                    audio, is_voice = raw, True
                else:
                    converted = await asyncio.to_thread(convert_to_ogg_opus, raw, ".opus")
                    if converted is None:
                        raise RuntimeError("Sarvam opus output is not OGG and ffmpeg unavailable")
                    audio, is_voice = converted, True
                self._cache_put(cache_key, audio)
                return TTSResult(
                    audio_bytes=audio, cache_key=cache_key,
                    latency_ms=int((time.monotonic() - t0) * 1000),
                    provider="sarvam", chars=len(spoken), is_voice_note=is_voice,
                )
            except Exception:
                pass  # fall through to edge-tts

        # Fallback: edge-tts (MP3 -> OGG when ffmpeg exists, else basic audio).
        mp3 = await self._edge_tts(spoken)
        if mp3:
            converted = await asyncio.to_thread(convert_to_ogg_opus, mp3, ".mp3")
            if converted is not None:
                # Step 7: edge fallback bhi cache — Sarvam band ho to har
                # baar naya audio nahi banna chahiye (audit item 7).
                self._cache_put(cache_key, converted, kind="ogg")
                return TTSResult(
                    audio_bytes=converted, cache_key=cache_key,
                    latency_ms=int((time.monotonic() - t0) * 1000),
                    provider="edge-tts", chars=len(spoken),
                )
            self._cache_put(cache_key, mp3, kind="mp3")
            return TTSResult(
                audio_bytes=mp3, cache_key=cache_key,
                latency_ms=int((time.monotonic() - t0) * 1000),
                provider="edge-tts", mime="audio/mpeg",
                is_voice_note=False, chars=len(spoken),
            )

        raise VoiceUnavailableError("TTS failed on Sarvam and edge-tts")


def stt_cost_inr(audio_seconds: float) -> float:
    return round(max(audio_seconds, 0.0) / 60.0 * STT_COST_INR_PER_MINUTE, 4)


def tts_cost_inr(chars: int, *, cache_hit: bool = False, provider: str = "sarvam") -> float:
    if cache_hit or provider != "sarvam":
        return 0.0
    return round(max(chars, 0) / 1000.0 * TTS_COST_INR_PER_1000_CHARS, 4)


def get_voice_client() -> SarvamVoiceClient:
    s = get_settings()
    return SarvamVoiceClient(
        api_key=s.sarvam_api_key,
        stt_model=s.sarvam_stt_model,
        stt_mode=s.sarvam_stt_mode,
        tts_model=s.sarvam_tts_model,
        tts_speaker=s.tts_speaker,
        tts_language=s.tts_language,
        edge_tts_voice=s.edge_tts_voice,
        whisper_model=s.whisper_model,
        app_env=s.app_env,
    )
