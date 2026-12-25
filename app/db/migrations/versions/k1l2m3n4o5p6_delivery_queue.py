"""M6 Step 6 delivery queue — reminder, template queue, n8n alert.

Nayi table delivery_queue: booking reminder, 24h window band
hone par queue hua template message, aur n8n owner alert —
teeno ek hi durable queue se, dedupe_key unique (ek booking =
ek reminder, ek booking = ek n8n alert).

Saath me security_events check constraint me reminder_sent aur
n8n_alert audit type jode gaye hain (mcp_* pehle se hain,
j0k1l2m3n4o5).

Revision ID: k1l2m3n4o5p6
Revises: j0k1l2m3n4o5
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "k1l2m3n4o5p6"
down_revision = "j0k1l2m3n4o5"
branch_labels = None
depends_on = None

_OLD_TYPES = (
    "'auth_failure','rate_limit','injection_attempt','grounding_fail',"
    "'window_violation','idempotency_collision','provider_fail',"
    "'price_draft_confirmed','business_type_changed',"
    "'approval_decided','owner_alert',"
    "'mcp_auth_failure','mcp_tool_call','mcp_write'"
)
_NEW_TYPES = _OLD_TYPES + ",'reminder_sent','n8n_alert'"


def upgrade() -> None:
    op.create_table(
        "delivery_queue",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "business_id", sa.BigInteger(),
            sa.ForeignKey("businesses.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("dedupe_key", sa.Text(), nullable=False, unique=True),
        sa.Column(
            "status", sa.Text(), nullable=False, server_default="pending"
        ),
        sa.Column(
            "appointment_id", sa.BigInteger(),
            sa.ForeignKey("appointments.id", ondelete="CASCADE"),
        ),
        sa.Column(
            "customer_id", sa.BigInteger(),
            sa.ForeignKey("customers.id", ondelete="SET NULL"),
        ),
        sa.Column(
            "conversation_id", sa.BigInteger(),
            sa.ForeignKey("conversations.id", ondelete="SET NULL"),
        ),
        sa.Column("body", sa.Text()),
        sa.Column(
            "payload", postgresql.JSONB(), nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "attempts", sa.Integer(), nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "available_at", sa.DateTime(timezone=True), nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("last_error", sa.Text()),
        sa.Column("wa_message_id", sa.Text()),
        sa.Column("sent_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "kind IN ('booking_reminder','template_message','n8n_webhook')",
            name="ck_delivery_queue_kind",
        ),
        sa.CheckConstraint(
            "status IN ('pending','processing','awaiting_template',"
            "'sent','failed','skipped')",
            name="ck_delivery_queue_status",
        ),
        sa.CheckConstraint(
            "attempts >= 0", name="ck_delivery_queue_attempts"
        ),
    )
    op.create_index(
        "idx_delivery_queue_due",
        "delivery_queue",
        ["available_at"],
        postgresql_where=sa.text(
            "status IN ('pending','awaiting_template')"
        ),
    )
    op.create_index(
        "idx_delivery_queue_appointment",
        "delivery_queue",
        ["appointment_id", "kind"],
    )
    op.create_index(
        "idx_delivery_queue_business",
        "delivery_queue",
        ["business_id", sa.text("created_at DESC")],
    )
    op.execute(
        "ALTER TABLE security_events DROP CONSTRAINT ck_security_events_type"
    )
    op.execute(
        "ALTER TABLE security_events ADD CONSTRAINT "
        f"ck_security_events_type CHECK (event_type IN ({_NEW_TYPES}))"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE security_events DROP CONSTRAINT ck_security_events_type"
    )
    op.execute(
        "ALTER TABLE security_events ADD CONSTRAINT "
        f"ck_security_events_type CHECK (event_type IN ({_OLD_TYPES}))"
    )
    op.drop_index("idx_delivery_queue_business", table_name="delivery_queue")
    op.drop_index("idx_delivery_queue_appointment", table_name="delivery_queue")
    op.drop_index("idx_delivery_queue_due", table_name="delivery_queue")
    op.drop_table("delivery_queue")
