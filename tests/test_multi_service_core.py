"""Multi-service picker entry guards (27 Dec 2026).

WhatsApp list single-select hai; date pata hone par list-tap par
add-on loop khulna chahiye. Source guards — asal flow PC matrix.
"""
from pathlib import Path

NODES = Path("app/agents/nodes.py").read_text(encoding="utf-8")


def test_picker_context_kind_set():
    assert '"kind": "service_picker"' in NODES


def test_addon_entry_on_tap_with_date():
    assert 'origin="service_picker_tap"' in NODES
    assert "date_iso=_eff_date.isoformat()" in NODES


def test_addon_entry_guards():
    block = NODES.split('origin="service_picker_tap"')[0].rsplit(
        "Multi-service (27 Dec", 1
    )[1]
    for guard in (
        "_typed is None",
        "not _discount_fresh_turn",
        "not pending_offer",
        "not _cancel_words",
    ):
        assert guard in block, guard


def test_list_hint_multi():
    assert "ek-ek karke add kar sakte hain" in NODES


def test_existing_multi_backend_kept():
    # book_multi chain + addon handler pehle se hai, hataya nahi.
    assert "book_multi_appointment" in NODES
    assert "MAX_BOOKING_SERVICES = 3" in NODES
