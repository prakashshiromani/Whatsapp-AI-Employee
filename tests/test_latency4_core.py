"""Latency pack 4 (combined 3+4) pure tests — bina DB, source guard.

Jo chakkar kata hai wo wapas na aaye: burst signal bina dusri
select nahi, bina-sibling refresh nahi, gates ek statement,
send refresh ek JOIN, graph customer dobara nahi padhta,
budget log line maujood. Sync tests, utf-8.
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JOBS = (ROOT / "app" / "worker" / "jobs.py").read_text(encoding="utf-8")
WEBHOOK = (ROOT / "app" / "api" / "webhook.py").read_text(encoding="utf-8")
GRAPH = (ROOT / "app" / "agents" / "graph.py").read_text(encoding="utf-8")


def test_burst_signal_registry_aur_webhook_signal():
    assert "def signal_burst_arrival(conversation_id: int) -> None:" in JOBS
    assert "_BURST_ARRIVAL_EVENTS" in JOBS
    assert "signal_burst_arrival(_cid)" in WEBHOOK
    # Signal commit ke baad hi — pehle nahi.
    assert WEBHOOK.index("await asyncio.wait_for(db.commit()") < WEBHOOK.index(
        "signal_burst_arrival(_cid)"
    )


def test_burst_dusri_select_signal_bina_nahi():
    fn = JOBS.split("async def _collect_burst_group", 1)[1].split(
        "async def _release_jobs", 1
    )[0]
    assert "asyncio.wait_for(_arrival.wait()" in fn
    assert "if not _signalled:\n            break" in fn
    assert "await asyncio.sleep(BURST_DEBOUNCE_SECONDS)" not in fn


def test_burst_refresh_sirf_sibling_claim_par():
    fn = JOBS.split("async def _collect_burst_group", 1)[1].split(
        "async def _release_jobs", 1
    )[0]
    assert "if sibling_job_ids:\n        await _refresh_rows(db, *ordered)" in fn


def test_sibling_messages_ek_in_query():
    fn = JOBS.split("async def _collect_burst_group", 1)[1].split(
        "async def _release_jobs", 1
    )[0]
    assert "Message.id.in_(_claimed_mids)" in fn
    assert "await db.get(Message, int(mid))" not in fn


def test_gates_ek_statement_cap_aur_pending_discount():
    assert "async def _check_daily_cap_and_pending_discount(" in JOBS
    assert "has_pending_discount" in JOBS
    assert "action->>'type' = 'discount'" in JOBS
    claimed = JOBS.split("async def _process_claimed_job", 1)[1]
    assert "_cap_ok, _pending_discount_hint = (" in claimed
    assert "pending_discount_hint=_pending_discount_hint" in claimed


def test_approval_precheck_hint_false_par_query_nahi():
    fn = JOBS.split("async def _approval_pending_precheck", 1)[1].split(
        "async def _handle_media_message", 1
    )[0]
    assert "if pending_discount_hint is False:\n        return None" in fn


def test_send_refresh_ek_join_query():
    assert "async def _refresh_cust_conv(" in JOBS
    claimed = JOBS.split("async def _process_claimed_job", 1)[1]
    assert "await _refresh_cust_conv(db, cust, conv)" in claimed


def test_graph_opted_out_plain_value_se():
    assert "customer_opted_out_at: str | None = None" in GRAPH
    assert "if customer_opted_out_at is not None:" in GRAPH
    claimed = JOBS.split("async def _process_claimed_job", 1)[1]
    assert "customer_opted_out_at=_opted_out_at_plain" in claimed


def test_graph_approval_get_populate_existing():
    assert "Approval, int(_pa_prev[\"approval_id\"]), populate_existing=True" in GRAPH
    assert "await db.refresh(_appr_row)" not in GRAPH


def test_budget_log_line():
    assert "LATENCY_BUDGET_PRECHECK_MS = 2500" in JOBS
    assert "def _latency_budget_ok(" in JOBS
    assert "budget_ok={" in JOBS
    assert "burst_ms={" in JOBS
    assert "gates_ms={" in JOBS


def test_debounce_env_seema_me():
    assert 'os.environ.get("BURST_DEBOUNCE_SECONDS", "0.9")' in JOBS
    assert "return min(1.5, max(0.3, value))" in JOBS


def test_redis_nahi_hai():
    for src in (JOBS, WEBHOOK, GRAPH):
        assert "import redis" not in src
        assert "from redis" not in src
