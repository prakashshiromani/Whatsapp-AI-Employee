"""M7 Step 7 Help Bot — draft + change (Undo) tables.

help_bot_drafts: owner ke bole change ka draft card (pending ->
applied/expired/discarded), expiry ke saath. help_bot_changes:
apply hue change ka record, before/after snapshot ke saath taaki
Undo purani haalat wapas la sake. Push par cloud-migrate chalana
hoga, warna live backend draft save nahi kar payega.

Revision ID: p6q7r8s9t0u1
Revises: o5p6q7r8s9t0
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "p6q7r8s9t0u1"
down_revision = "o5p6q7r8s9t0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "help_bot_drafts",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "business_id", sa.BigInteger(),
            sa.ForeignKey("businesses.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "admin_user_id", sa.BigInteger(),
            sa.ForeignKey("admin_users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("actions", postgresql.JSONB(), nullable=False,
                  server_default=sa.text("'[]'::jsonb")),
        sa.Column("changes", postgresql.JSONB(), nullable=False,
                  server_default=sa.text("'[]'::jsonb")),
        sa.Column("source_text", sa.Text()),
        sa.Column("language", sa.Text(), nullable=False,
                  server_default="hinglish"),
        sa.Column("status", sa.Text(), nullable=False,
                  server_default="pending"),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("applied_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True),
                  nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "status IN ('pending','applied','expired','discarded')",
            name="ck_help_bot_drafts_status",
        ),
        sa.CheckConstraint(
            "language IN ('hinglish','english','hindi')",
            name="ck_help_bot_drafts_language",
        ),
    )
    op.create_index(
        "idx_help_bot_drafts_business", "help_bot_drafts",
        ["business_id", sa.text("created_at DESC")],
    )
    op.create_table(
        "help_bot_changes",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "business_id", sa.BigInteger(),
            sa.ForeignKey("businesses.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "admin_user_id", sa.BigInteger(),
            sa.ForeignKey("admin_users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "draft_id", sa.BigInteger(),
            sa.ForeignKey("help_bot_drafts.id", ondelete="SET NULL"),
        ),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("actions", postgresql.JSONB(), nullable=False,
                  server_default=sa.text("'[]'::jsonb")),
        sa.Column("changes", postgresql.JSONB(), nullable=False,
                  server_default=sa.text("'[]'::jsonb")),
        sa.Column("before_snapshot", postgresql.JSONB(),
                  nullable=False,
                  server_default=sa.text("'{}'::jsonb")),
        sa.Column("after_snapshot", postgresql.JSONB(),
                  nullable=False,
                  server_default=sa.text("'{}'::jsonb")),
        sa.Column("status", sa.Text(), nullable=False,
                  server_default="applied"),
        sa.Column("undone_at", sa.DateTime(timezone=True)),
        sa.Column(
            "undone_by_admin_id", sa.BigInteger(),
            sa.ForeignKey("admin_users.id", ondelete="SET NULL"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True),
                  nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "status IN ('applied','undone')",
            name="ck_help_bot_changes_status",
        ),
    )
    op.create_index(
        "idx_help_bot_changes_business", "help_bot_changes",
        ["business_id", sa.text("created_at DESC")],
    )


def downgrade() -> None:
    op.drop_index("idx_help_bot_changes_business",
                  table_name="help_bot_changes")
    op.drop_table("help_bot_changes")
    op.drop_index("idx_help_bot_drafts_business",
                  table_name="help_bot_drafts")
    op.drop_table("help_bot_drafts")
