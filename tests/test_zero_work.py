"""3 Zero-Work Guard tests (TRD §7 / M0 exit criteria)."""
from app.services.run_summary import build_run_summary


def test_booking_intent_zero_changes_fails():
    summary = build_run_summary(
        intent="booking",
        tools_ran=["check_slots", "book_appointment"],
        changes_made=0,
        no_change_reason=None,
        run_id="run-1",
        writes_attempted=1,
    )
    assert summary.final_status == "ZERO_WORK_FAIL"


def test_faq_intent_zero_changes_succeeds():
    summary = build_run_summary(
        intent="faq",
        tools_ran=["search_kb"],
        changes_made=0,
        run_id="run-2",
    )
    assert summary.final_status == "success"


def test_booking_slot_full_reason_is_no_change_ok():
    summary = build_run_summary(
        intent="booking",
        tools_ran=["check_slots"],
        changes_made=0,
        no_change_reason="SLOT_FULL",
        run_id="run-3",
    )
    assert summary.final_status == "no_change_ok"
