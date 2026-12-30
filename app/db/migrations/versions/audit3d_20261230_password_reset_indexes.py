"""Audit3 hissa D: recovery email + reset token + perf index.

- admin_users.email (nullable): bina email set kiye self-reset
  nahi chalega, purane owner par koi asar nahi.
- password_reset_tokens: sirf hash, expiry, used_at.
- Index: approvals par koi index hi nahi tha (pending list har
  baar seq scan), documents stuck sweep, appointments
  business+status+time. CONCURRENTLY nahi (alembic transaction
  ke andar hai) — chhoti table par theek, badi ho to alag se.
"""
from alembic import op
import sqlalchemy as sa

revision = "audit3d_20261230"
down_revision = "audit3c_20261230"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("admin_users", sa.Column("email", sa.Text(), nullable=True))
    op.create_index(
        "uq_admin_users_email_lower", "admin_users",
        [sa.text("lower(email)")], unique=True,
        postgresql_where=sa.text("email IS NOT NULL"))
    op.create_table(
        "password_reset_tokens",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "admin_user_id", sa.BigInteger(),
            sa.ForeignKey("admin_users.id", ondelete="CASCADE"),
            nullable=False),
        sa.Column("token_hash", sa.Text(), nullable=False, unique=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False,
            server_default=sa.func.now()),
    )
    op.create_index(
        "idx_password_reset_admin", "password_reset_tokens",
        ["admin_user_id"])
    op.create_index(
        "idx_approvals_status_created", "approvals",
        ["status", sa.text("created_at DESC")])
    op.create_index(
        "idx_documents_status_created", "documents",
        ["status", sa.text("created_at")])
    op.create_index(
        "idx_appointments_business_status_starts", "appointments",
        ["business_id", "status", "starts_at"])
    # Audit3 merge: offline queue idempotency (models.py wala hi
    # roop). scope_hash me asal token/key nahi rehta.
    op.create_table(
        "mobile_idempotency_keys",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("scope_hash", sa.Text(), nullable=False, unique=True),
        sa.Column("status_code", sa.Integer(), nullable=False),
        sa.Column("response_body", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False,
            server_default=sa.func.now()),
    )
    op.create_index(
        "idx_mobile_idempotency_created", "mobile_idempotency_keys",
        ["created_at"])


def downgrade() -> None:
    op.drop_index("idx_mobile_idempotency_created",
                  table_name="mobile_idempotency_keys")
    op.drop_table("mobile_idempotency_keys")
    op.drop_index("idx_appointments_business_status_starts",
                  table_name="appointments")
    op.drop_index("idx_documents_status_created", table_name="documents")
    op.drop_index("idx_approvals_status_created", table_name="approvals")
    op.drop_index("idx_password_reset_admin",
                  table_name="password_reset_tokens")
    op.drop_table("password_reset_tokens")
    op.drop_index("uq_admin_users_email_lower", table_name="admin_users")
    op.drop_column("admin_users", "email")
