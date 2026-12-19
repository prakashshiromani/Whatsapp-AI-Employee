"""Optional Langfuse tracing for voice turns (M5 Part 1, brief §5.9).

The project had Langfuse keys in config but no tracing code yet. This
helper is deliberately failure-proof: tracing must never break a voice
turn. Every event is also written as a structured log line
(`langfuse_span name=... ms=...`) so proof files can be built from
terminal logs even before the SDK is installed.

Install: `pip install langfuse` (in requirements.txt). Without the SDK
or without keys, events are log-only.
"""
from typing import Any

from app.config import get_settings

_client: Any = None
_client_tried = False


def _langfuse_client() -> Any:
    global _client, _client_tried
    if _client_tried:
        return _client
    _client_tried = True
    try:
        s = get_settings()
        if not s.langfuse_public_key or not s.langfuse_secret_key:
            return None
        from langfuse import Langfuse  # lazy: SDK optional at runtime

        _client = Langfuse(
            public_key=s.langfuse_public_key,
            secret_key=s.langfuse_secret_key,
            host=s.langfuse_base_url,
        )
    except Exception:
        _client = None
    return _client


def trace_voice_event(name: str, *, latency_ms: int = 0, **metadata: Any) -> None:
    """Record one voice-turn span (stt / tts / wa_media_upload / wa_send_voice)."""
    meta = " ".join(f"{k}={v}" for k, v in metadata.items())
    print(f"langfuse_span name={name} ms={latency_ms} {meta}".rstrip(), flush=True)
    client = _langfuse_client()
    if client is None:
        return
    try:
        # Langfuse v3 SDK; fall back to v2 trace API when present.
        if hasattr(client, "start_as_current_observation"):
            with client.start_as_current_observation(
                as_type="span", name=name, metadata={**metadata, "latency_ms": latency_ms}
            ):
                pass
        elif hasattr(client, "trace"):
            client.trace(name=name, metadata={**metadata, "latency_ms": latency_ms})
    except Exception:
        pass  # observability must never break the reply path


def flush_tracing() -> None:
    client = _langfuse_client()
    if client is None:
        return
    try:
        client.flush()
    except Exception:
        pass
