"""M7 Step 5 push token — mobile_sessions me 3 naye column.

Expo push token session (device) se juda hai. Column nullable
hain, purani rows par koi asar nahi. Push par cloud-migrate
chalana hoga, warna live backend token save nahi kar payega.

Revision ID: n4o5p6q7r8s9
Revises: m3n4o5p6q7r8
"""
import sqlalchemy as sa
from alembic import op

revision = "n4o5p6q7r8s9"
down_revision = "m3n4o5p6q7r8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "mobile_sessions", sa.Column("expo_push_token", sa.Text())
    )
    op.add_column(
        "mobile_sessions", sa.Column("push_platform", sa.Text())
    )
    op.add_column(
        "mobile_sessions",
        sa.Column("push_updated_at", sa.DateTime(timezone=True)),
    )
    op.create_index(
        "idx_mobile_sessions_push_token",
        "mobile_sessions",
        ["expo_push_token"],
    )


def downgrade() -> None:
    op.drop_index(
        "idx_mobile_sessions_push_token", table_name="mobile_sessions"
    )
    op.drop_column("mobile_sessions", "push_updated_at")
    op.drop_column("mobile_sessions", "push_platform")
    op.drop_column("mobile_sessions", "expo_push_token")
