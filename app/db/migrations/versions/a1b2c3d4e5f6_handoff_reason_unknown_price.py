"""handoff reason: add unknown_price

Revision ID: a1b2c3d4e5f6
Revises: f3a2f3e36fc7
Create Date: 2026-12-20

Unknown-service price questions now hand off to a human with
reason='unknown_price' (PRD Unknown Price -> Handoff). The DB check
constraint ck_handoffs_reason must allow the new reason.
"""
from alembic import op

revision = "a1b2c3d4e5f6"
down_revision = "f3a2f3e36fc7"
branch_labels = None
depends_on = None

_OLD = "reason IN ('rag_miss','grounding_fail','complaint','unclear','provider_fail','rate_limit','customer_request')"
_NEW = "reason IN ('rag_miss','grounding_fail','complaint','unclear','provider_fail','rate_limit','customer_request','unknown_price')"


def upgrade() -> None:
    op.drop_constraint("ck_handoffs_reason", "handoffs", type_="check")
    op.create_check_constraint("ck_handoffs_reason", "handoffs", _NEW)


def downgrade() -> None:
    op.drop_constraint("ck_handoffs_reason", "handoffs", type_="check")
    op.create_check_constraint("ck_handoffs_reason", "handoffs", _OLD)
