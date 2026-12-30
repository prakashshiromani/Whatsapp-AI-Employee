"""Help Bot chat history — chat + message tables.

help_bot_chats: owner ki ek baat-cheet. help_bot_chat_messages:
uske andar ke message, bot jawab ke snapshot ke saath (draft
card purani chat me waisa hi dikhe). Draft/change par chat_id
judta hai taaki pending draft/Undo apni chat ke saath sahi
rahe; chat delete hone par draft/change SET NULL se bache
rehte hain (pending draft gayab nahi hota). Push se pehle
cloud-migrate chalana hoga, warna live backend history save
nahi kar payega.

Revision ID: helpbotchat20261230
Revises: audit2_20261230
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "helpbotchat20261230"
down_revision = "audit2_20261230"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "help_bot_chats",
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
        sa.Column("title", sa.Text(), nullable=False,
                  server_default=""),
        sa.Column("language", sa.Text(), nullable=False,
                  server_default="english"),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True),
                  nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "language IN ('hinglish','english','hindi')",
            name="ck_help_bot_chats_language",
        ),
    )
    op.create_index(
        "idx_help_bot_chats_owner", "help_bot_chats",
        ["business_id", "admin_user_id",
         sa.text("updated_at DESC")],
    )
    # Draft/change pehle chat_id column, phir message table
    # (message draft/change ko FK se jodta hai).
    op.add_column(
        "help_bot_drafts",
        sa.Column(
            "chat_id", sa.BigInteger(),
            sa.ForeignKey("help_bot_chats.id",
                          ondelete="SET NULL")),
    )
    op.add_column(
        "help_bot_changes",
        sa.Column(
            "chat_id", sa.BigInteger(),
            sa.ForeignKey("help_bot_chats.id",
                          ondelete="SET NULL")),
    )
    op.create_table(
        "help_bot_chat_messages",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "chat_id", sa.BigInteger(),
            sa.ForeignKey("help_bot_chats.id",
                          ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "business_id", sa.BigInteger(),
            sa.ForeignKey("businesses.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False,
                  server_default="message"),
        sa.Column("text", sa.Text(), nullable=False,
                  server_default=""),
        sa.Column("payload", postgresql.JSONB(), nullable=False,
                  server_default=sa.text("'{}'::jsonb")),
        sa.Column(
            "draft_id", sa.BigInteger(),
            sa.ForeignKey("help_bot_drafts.id",
                          ondelete="SET NULL")),
        sa.Column(
            "change_id", sa.BigInteger(),
            sa.ForeignKey("help_bot_changes.id",
                          ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "role IN ('owner','bot')",
            name="ck_help_bot_chat_messages_role",
        ),
    )
    op.create_index(
        "idx_help_bot_chat_messages_chat",
        "help_bot_chat_messages", ["chat_id", "id"],
    )


def downgrade() -> None:
    op.drop_index("idx_help_bot_chat_messages_chat",
                  table_name="help_bot_chat_messages")
    op.drop_table("help_bot_chat_messages")
    op.drop_column("help_bot_changes", "chat_id")
    op.drop_column("help_bot_drafts", "chat_id")
    op.drop_index("idx_help_bot_chats_owner",
                  table_name="help_bot_chats")
    op.drop_table("help_bot_chats")
