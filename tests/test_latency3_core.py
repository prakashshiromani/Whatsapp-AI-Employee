"""Latency pack 3 pure tests — bina DB, source guard.

Jo round-trip kata hai wo wapas na aaye: watermark dobara nahi,
bina-commit refresh nahi, already_fresh asal me maana jata hai,
webhook cust+conv ek statement. Sync tests, utf-8.
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JOBS = (ROOT / "app" / "worker" / "jobs.py").read_text(encoding="utf-8")
WEBHOOK = (ROOT / "app" / "api" / "webhook.py").read_text(encoding="utf-8")


def test_watermark_dobara_query_nahi():
    claimed = JOBS.split("async def _process_claimed_job", 1)[1].split(
        "async def process_job", 1
    )[0]
    assert "fail_watermark_hint" in claimed
    assert "if fail_watermark_hint is not None:" in claimed
    claim = JOBS.split("async def process_job", 1)[1]
    assert "fail_watermark_hint=fail_watermark" in claim


def test_burst_refresh_sirf_sibling_par():
    claimed = JOBS.split("async def _process_claimed_job", 1)[1]
    assert "if sibling_job_ids:\n            await _refresh_rows(db, msg, conv, cust, biz)" in claimed


def test_sweep_refresh_sirf_sweep_chale_tab():
    claimed = JOBS.split("async def _process_claimed_job", 1)[1]
    assert "_sweep_ran = False" in claimed
    assert "if _sweep_ran:\n            await _refresh_rows(db, biz, conv, cust, msg, *group_msgs)" in claimed


def test_approval_precheck_biz_refresh_nahi():
    fn = JOBS.split("async def _approval_pending_precheck", 1)[1].split(
        "async def _handle_media_message", 1
    )[0]
    assert "_refresh_rows(db, biz)" not in fn
    assert "biz_type" in fn


def test_cust_refresh_sirf_voice_media_par():
    claimed = JOBS.split("async def _process_claimed_job", 1)[1]
    assert "if is_voice or media_msgs:\n            await _refresh_rows(db, cust)" in claimed


def test_send_already_fresh_maana_jata_hai():
    fn = JOBS.split("async def _send_whatsapp_reply", 1)[1].split(
        "async def _finish_jobs", 1
    )[0]
    assert "if not already_fresh:\n        await _refresh_rows(db, customer, conversation)" in fn
    assert "business_settings" in fn


def test_webhook_cust_conv_ek_statement():
    assert "WITH c AS (" in WEBHOOK
    assert "UPDATE conversations SET last_inbound_at = :now" in WEBHOOK
    assert '"cid": conv_id,' in WEBHOOK
    assert "conv.last_inbound_at = now" not in WEBHOOK


def test_redis_nahi_hai():
    for src in (JOBS, WEBHOOK):
        assert "import redis" not in src
        assert "from redis" not in src
