"""M7 Step 0 mobile sessions — token login ke liye nayi table.

Sirf mobile_sessions table + index bante hain. Koi maujooda table
nahi badalti, isliye ye migration website ko chhu hi nahi sakti.
Refresh token DB me sirf sha256 hash me rahega.

Revision ID: m3n4o5p6q7r8
Revises: l2m3n4o5p6q7

PC par verify karna hai: asal head `alembic heads` se dekho. Agar
head l2m3n4o5p6q7 se aage badh gaya hai to down_revision usi head
par rakho aur revision naam pattern ke hisaab se aage badhao.
Local DB pehle, Neon sirf push par cloud-migrate se.
"""
import sqlalchemy as sa
from alembic import op

revision = "m3n4o5p6q7r8"
down_revision = "l2m3n4o5p6q7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "mobile_sessions",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "admin_user_id", sa.BigInteger(),
            sa.ForeignKey("admin_users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "business_id", sa.BigInteger(),
            sa.ForeignKey("businesses.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("refresh_token_hash", sa.Text(), nullable=False, unique=True),
        sa.Column("prev_refresh_token_hash", sa.Text()),
        sa.Column("prev_valid_until", sa.DateTime(timezone=True)),
        sa.Column("device_name", sa.Text()),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("last_used_at", sa.DateTime(timezone=True)),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
    )
    op.create_index(
        "idx_mobile_sessions_prev_hash",
        "mobile_sessions",
        ["prev_refresh_token_hash"],
    )
    op.create_index(
        "idx_mobile_sessions_admin",
        "mobile_sessions",
        ["admin_user_id"],
    )


def downgrade() -> None:
    op.drop_index("idx_mobile_sessions_admin", table_name="mobile_sessions")
    op.drop_index("idx_mobile_sessions_prev_hash", table_name="mobile_sessions")
    op.drop_table("mobile_sessions")
