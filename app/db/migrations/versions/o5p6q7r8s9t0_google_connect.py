"""M7 Step 7 Google connect — connection + booking sync tables.

google_connections: ek business = ek connection, refresh token
Fernet-encrypted. google_booking_syncs: ek booking = ek mapping
(Sheet row + Calendar event) + retry queue. Push par
cloud-migrate chalana hoga, warna live backend Google connect
save nahi kar payega.

Revision ID: o5p6q7r8s9t0
Revises: n4o5p6q7r8s9
"""
import sqlalchemy as sa
from alembic import op

revision = "o5p6q7r8s9t0"
down_revision = "n4o5p6q7r8s9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "google_connections",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "business_id", sa.BigInteger(),
            sa.ForeignKey("businesses.id", ondelete="CASCADE"),
            nullable=False, unique=True,
        ),
        sa.Column("google_email", sa.Text()),
        sa.Column("refresh_token_encrypted", sa.Text()),
        sa.Column("spreadsheet_id", sa.Text()),
        sa.Column("calendar_id", sa.Text()),
        sa.Column("sheet_enabled", sa.Boolean(), nullable=False,
                  server_default=sa.text("false")),
        sa.Column("calendar_enabled", sa.Boolean(), nullable=False,
                  server_default=sa.text("false")),
        sa.Column("status", sa.Text(), nullable=False,
                  server_default="connected"),
        sa.Column("last_error", sa.Text()),
        sa.Column("connected_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True),
                  nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "status IN ('connected','needs_reconnect','disconnected')",
            name="ck_google_connections_status",
        ),
    )
    op.create_table(
        "google_booking_syncs",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "business_id", sa.BigInteger(),
            sa.ForeignKey("businesses.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "appointment_id", sa.BigInteger(),
            sa.ForeignKey("appointments.id", ondelete="CASCADE"),
            nullable=False, unique=True,
        ),
        sa.Column("calendar_event_id", sa.Text()),
        sa.Column("sheet_row", sa.Integer()),
        sa.Column("sheet_status", sa.Text()),
        sa.Column("status", sa.Text(), nullable=False,
                  server_default="pending"),
        sa.Column("attempts", sa.Integer(), nullable=False,
                  server_default=sa.text("0")),
        sa.Column("next_retry_at", sa.DateTime(timezone=True)),
        sa.Column("last_error", sa.Text()),
        sa.Column("last_synced_status", sa.Text()),
        sa.Column("last_synced_starts_at", sa.DateTime(timezone=True)),
        sa.Column("synced_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True),
                  nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "status IN ('pending','processing','synced','failed',"
            "'skipped')",
            name="ck_google_booking_syncs_status",
        ),
        sa.CheckConstraint(
            "attempts >= 0", name="ck_google_booking_syncs_attempts"),
    )
    op.create_index(
        "idx_google_sync_due", "google_booking_syncs", ["next_retry_at"],
        postgresql_where=sa.text("status IN ('pending','failed')"),
    )
    op.create_index(
        "idx_google_sync_business", "google_booking_syncs",
        ["business_id", "status"],
    )


def downgrade() -> None:
    op.drop_index("idx_google_sync_business",
                  table_name="google_booking_syncs")
    op.drop_index("idx_google_sync_due",
                  table_name="google_booking_syncs")
    op.drop_table("google_booking_syncs")
    op.drop_table("google_connections")
