"""messages: add reply_id for interactive taps (M6 Step 1)

Revision ID: b2c3d4e5f6a7
Revises: a1b2c3d4e5f6
Create Date: 2026-12-20

Interactive list/button replies carry a tapped id (slot rows use
slot_YYYYMMDD_HHMM_staffId). The worker needs that id to re-validate
the tapped slot server-side, so it is stored on the inbound message
row; body keeps the human title.
"""
from alembic import op
import sqlalchemy as sa

revision = "b2c3d4e5f6a7"
down_revision = "a1b2c3d4e5f6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("messages", sa.Column("reply_id", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("messages", "reply_id")
