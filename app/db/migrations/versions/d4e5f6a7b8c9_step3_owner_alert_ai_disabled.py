"""M6 Step 3: owner_alert event + ai_disabled handoff reason

Revision ID: d4e5f6a7b8c9
Revises: c3d4e5f6a7b8
Create Date: 2026-12-20

Step 3 wiring ke liye do nayi constraint values:
- security_events.event_type me 'owner_alert' (approval/handoff/lead
  alert ka record; notifications toggle band ho to record nahi banta).
- handoffs.reason me 'ai_disabled' (AI master toggle band ho to customer
  message owner ki handoff queue me dikhta hai, gayab nahi hota).
"""
from alembic import op

revision = "d4e5f6a7b8c9"
down_revision = "c3d4e5f6a7b8"
branch_labels = None
depends_on = None

_EVENTS_OLD = "event_type IN ('auth_failure','rate_limit','injection_attempt','grounding_fail','window_violation','idempotency_collision','provider_fail','price_draft_confirmed','business_type_changed','approval_decided')"
_EVENTS_NEW = "event_type IN ('auth_failure','rate_limit','injection_attempt','grounding_fail','window_violation','idempotency_collision','provider_fail','price_draft_confirmed','business_type_changed','approval_decided','owner_alert')"
_REASON_OLD = "reason IN ('rag_miss','grounding_fail','complaint','unclear','provider_fail','rate_limit','customer_request','unknown_price')"
_REASON_NEW = "reason IN ('rag_miss','grounding_fail','complaint','unclear','provider_fail','rate_limit','customer_request','unknown_price','ai_disabled')"


def upgrade() -> None:
    op.drop_constraint("ck_security_events_type", "security_events", type_="check")
    op.create_check_constraint("ck_security_events_type", "security_events", _EVENTS_NEW)
    op.drop_constraint("ck_handoffs_reason", "handoffs", type_="check")
    op.create_check_constraint("ck_handoffs_reason", "handoffs", _REASON_NEW)


def downgrade() -> None:
    op.drop_constraint("ck_handoffs_reason", "handoffs", type_="check")
    op.create_check_constraint("ck_handoffs_reason", "handoffs", _REASON_OLD)
    op.drop_constraint("ck_security_events_type", "security_events", type_="check")
    op.create_check_constraint("ck_security_events_type", "security_events", _EVENTS_OLD)
