"""Latency pack 2 pure tests — bina DB, source guard + SQL shape.

Jo round-trip kata hai wo wapas na aaye. Sync tests, utf-8.
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JOBS = (ROOT / "app" / "worker" / "jobs.py").read_text(encoding="utf-8")
BOOKING = (ROOT / "app" / "services" / "booking.py").read_text(encoding="utf-8")
WEBHOOK = (ROOT / "app" / "api" / "webhook.py").read_text(encoding="utf-8")


def test_mapped_ids_ek_query():
    fn = BOOKING.split("async def staff_service_mapped_ids", 1)[1].split(
        "async def staff_eligible_for_service", 1
    )[0]
    assert fn.count("session.execute") == 1
    assert "to_regclass('staff_services') IS NOT NULL" in fn


def test_booked_intervals_sab_staff_ek_query():
    assert "_booked_intervals_all_staff" in BOOKING
    assert "staff_id = ANY(:staff_ids)" in BOOKING
    detailed = BOOKING.split("async def check_slots_detailed", 1)[1].split(
        "async def _check_staff_overlap", 1
    )[0]
    assert "_booked_intervals_all_staff(" in detailed
    assert "booked=_booked_map.get" in detailed


def test_biz_service_staff_join_query():
    assert "select(Business, Service)" in BOOKING
    assert "select(Service, Staff, Business)" in BOOKING


def test_stuck_sweep_throttle():
    assert "_STUCK_SWEEP_CACHE" in JOBS
    assert "STUCK_SWEEP_TTL_SECONDS = 60.0" in JOBS


def test_claim_watermark_returning_me():
    claim = JOBS.split("async def process_job", 1)[1]
    assert "AS watermark" in claim
    assert "_conversation_message_watermark(\n                                    db, peek_conversation_id" not in claim
    assert "select(Message, Conversation, Customer, Business)" in claim


def test_send_refresh_do_query():
    # Latency pack 3/4: send se pehle refresh gaya hi (already_fresh=True
    # asal me maana jata hai), do query wala purana guard ab zero query hai.
    claimed = JOBS.split("async def _process_claimed_job", 1)[1]
    ready = claimed.split("llm reply ready", 1)[1].split("reply send ok", 1)[0]
    assert "_refresh_rows(db, cust, conv)" not in ready
    assert "_refresh_rows(db, biz, cust, conv, msg)" not in ready
    assert "already_fresh=True" in ready


def test_webhook_msg_job_cte():
    assert "WITH m AS" in WEBHOOK
    assert "INSERT INTO jobs (message_id, status)\n                      SELECT id, 'pending' FROM m" in WEBHOOK
    assert "ON CONFLICT (wa_message_id) DO NOTHING" in WEBHOOK


def test_redis_nahi_hai():
    for src in (JOBS, BOOKING, WEBHOOK):
        assert "import redis" not in src
        assert "from redis" not in src
