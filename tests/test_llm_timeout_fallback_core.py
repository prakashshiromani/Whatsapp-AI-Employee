"""LLM timeout fallback guards (27 Dec live job 111)."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NODES = (ROOT / "app/agents/nodes.py").read_text(encoding="utf-8")
JOBS = (ROOT / "app/worker/jobs.py").read_text(encoding="utf-8")


def test_llm_call_12s_cap():
    assert "asyncio.wait_for(\n                llm.generate(" in NODES
    assert "timeout=12.0" in NODES


def test_timeout_raise_nahi_fallback():
    loop = NODES.split("for _ in range(MAX_TOOL_LOOPS):", 1)[1]
    assert "except asyncio.TimeoutError:" not in loop.split("llm_usage.append")[0]
    assert '"provider_fail"' in loop


def test_check_slots_baad_deterministic_offer():
    assert "Deterministic slot offer (27 Dec live job 111)" in NODES
    assert "_build_open_day_offer(" in NODES.split("Deterministic slot offer", 1)[1][:900]


def test_jobs_timeout_par_fallback_bhejta_hai():
    seg = JOBS.split("llm timeout after 25s", 1)[1][:1200]
    assert "_send_whatsapp_reply(" in seg
    assert '"provider_fail"' in seg
    assert "raise" not in seg.split("return await _done()")[0]


def test_bas_aage_multi_none_par_llm_nahi():
    assert "Bas-aage deterministic (27 Dec job 111)" in NODES
    seg = NODES.split("Bas-aage deterministic", 1)[1][:800]
    assert "us din slot nahi ban paya" in seg
