"""security event type: add approval_decided (M6 Step 2)

Revision ID: c3d4e5f6a7b8
Revises: b2c3d4e5f6a7
Create Date: 2026-12-20

Admin approval decide hone par audit ke liye SecurityEvent
event_type='approval_decided' likha jata hai (S-4 Approvals). DB check
constraint ck_security_events_type me ye value nahi thi, isliye poora
decide request IntegrityError se gir jata tha. Constraint me value
jodo; audit likhna band nahi hota.
"""
from alembic import op

revision = "c3d4e5f6a7b8"
down_revision = "b2c3d4e5f6a7"
branch_labels = None
depends_on = None

_OLD = "event_type IN ('auth_failure','rate_limit','injection_attempt','grounding_fail','window_violation','idempotency_collision','provider_fail','price_draft_confirmed','business_type_changed')"
_NEW = "event_type IN ('auth_failure','rate_limit','injection_attempt','grounding_fail','window_violation','idempotency_collision','provider_fail','price_draft_confirmed','business_type_changed','approval_decided')"


def upgrade() -> None:
    op.drop_constraint("ck_security_events_type", "security_events", type_="check")
    op.create_check_constraint("ck_security_events_type", "security_events", _NEW)


def downgrade() -> None:
    op.drop_constraint("ck_security_events_type", "security_events", type_="check")
    op.create_check_constraint("ck_security_events_type", "security_events", _OLD)
