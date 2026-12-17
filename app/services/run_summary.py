"""Run summary and Zero-Work Guard (TRD §7).

Ensures write intents never claim success when verified changes_made == 0
without a valid, explicit no_change_reason.
"""
from dataclasses import dataclass

WRITE_INTENTS = frozenset(
    {"booking", "reschedule", "cancel", "order", "lead", "handoff"}
)
VALID_NO_CHANGE_REASONS = frozenset(
    {"SLOT_FULL", "USER_CANCELLED", "OUTSIDE_WINDOW"}
)


@dataclass(frozen=True)
class RunSummary:
    run_id: str
    intent: str
    tools_ran: list[str]
    writes_attempted: int
    changes_made: int
    handoffs: int
    no_change_reason: str | None
    final_status: str


def build_run_summary(
    intent: str,
    tools_ran: list[str],
    changes_made: int,
    no_change_reason: str | None = None,
    *,
    run_id: str = "",
    writes_attempted: int = 0,
    handoffs: int = 0,
) -> RunSummary:
    """Compute final_status with Zero-Work Guard for write intents."""
    if intent in WRITE_INTENTS:
        if changes_made > 0:
            final_status = "success"
        elif no_change_reason in VALID_NO_CHANGE_REASONS:
            final_status = "no_change_ok"
        else:
            final_status = "ZERO_WORK_FAIL"
    else:
        final_status = "success"

    return RunSummary(
        run_id=run_id,
        intent=intent,
        tools_ran=tools_ran,
        writes_attempted=writes_attempted,
        changes_made=changes_made,
        handoffs=handoffs,
        no_change_reason=no_change_reason,
        final_status=final_status,
    )
