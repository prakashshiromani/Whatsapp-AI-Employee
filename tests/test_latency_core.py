"""Latency pack pure tests (26 Dec 2026) — bina DB, bina network.

TTL cache ka vyavhaar + source guard: jo round-trip kata hai wo
wapas na aaye, memory send ke baad hi likhe, checkpointer saver
singleton rahe, Redis kahin na ghuse. Sync tests, async def test_
ek bhi nahi. Source utf-8 se padha jata hai (Windows cp1252
₹/— bigaad deta hai).
"""
from __future__ import annotations

from pathlib import Path

from app.services.ttl_cache import TTLCache

ROOT = Path(__file__).resolve().parents[1]
JOBS = (ROOT / "app" / "worker" / "jobs.py").read_text(encoding="utf-8")
GRAPH = (ROOT / "app" / "agents" / "graph.py").read_text(encoding="utf-8")


def test_ttl_cache_hit_expiry_invalidate():
    clock = {"t": 100.0}
    cache = TTLCache(clock=lambda: clock["t"])
    assert cache.get("k") is None
    cache.set("k", True, ttl_seconds=60)
    assert cache.get("k") is True
    clock["t"] = 159.9
    assert cache.get("k") is True
    clock["t"] = 160.0
    assert cache.get("k") is None  # expiry par miss
    cache.set("k", 1, ttl_seconds=10)
    cache.invalidate("k")
    assert cache.get("k") is None


def test_ttl_cache_max_entries():
    cache = TTLCache(max_entries=2, clock=lambda: 0.0)
    cache.set("a", 1, ttl_seconds=100)
    cache.set("b", 2, ttl_seconds=100)
    cache.set("c", 3, ttl_seconds=100)
    assert cache.get("c") == 3
    assert len(cache._data) == 2


def test_interactive_tap_par_debounce_sleep_nahi():
    burst = JOBS.split("async def _collect_burst_group", 1)[1].split(
        "async def _release_jobs", 1
    )[0]
    assert 'first_msg.type == "interactive"' in burst
    # Latency pack 4: debounce env se tune hota hai, default 0.9 hi hai
    # (merge vyavhaar nahi badla), seema 0.3-1.5 ke andar bandhi hai.
    assert 'os.environ.get("BURST_DEBOUNCE_SECONDS", "0.9")' in JOBS
    assert "BURST_DEBOUNCE_SECONDS = _burst_debounce_seconds()" in JOBS


def test_ai_flag_ek_baar_padha_jata_hai():
    claimed = JOBS.split("async def _process_claimed_job", 1)[1]
    assert claimed.count("_ai_enabled_fresh(db, biz_id)") == 1
    assert "if not _ai_on:" in claimed


def test_expiry_sweep_throttle_hai():
    assert "_EXPIRY_SWEEP_CACHE" in JOBS
    assert "EXPIRY_SWEEP_TTL_SECONDS = 60.0" in JOBS


def test_memory_send_ke_baad_likhti_hai():
    claimed = JOBS.split("async def _process_claimed_job", 1)[1]
    send_at = claimed.index("reply send ok")
    memory_at = claimed.index("await _record_memory_from_reply(")
    assert send_at < memory_at
    # Send se pehle dohra refresh + jobs update query gaya.
    ready_to_send = claimed.split("llm reply ready", 1)[1].split(
        "reply send ok", 1
    )[0]
    # Latency pack 3/4: send se pehle refresh bilkul nahi (already_fresh).
    assert ready_to_send.count("_refresh_rows(db, cust, conv)") == 0
    assert "UPDATE jobs SET updated_at" not in ready_to_send
    assert "already_fresh=True" in ready_to_send


def test_turn_timing_log_hai():
    assert "turn timing precheck_ms=" in JOBS
    assert "agent_ms=" in JOBS and "send_ms=" in JOBS and "total_ms=" in JOBS


def test_checkpointer_saver_singleton_hai():
    assert "async def _get_pg_saver()" in GRAPH
    assert "async def _reset_pg_saver()" in GRAPH
    # from_conn_string sirf singleton banane me — har turn nahi.
    assert GRAPH.count("AsyncPostgresSaver.from_conn_string") == 1
    # Fail par reset, atka pool chipka nahi rehta.
    assert GRAPH.count("await _reset_pg_saver()") >= 3


def test_redis_nahi_hai():
    for src in (JOBS, GRAPH):
        assert "import redis" not in src
        assert "from redis" not in src
