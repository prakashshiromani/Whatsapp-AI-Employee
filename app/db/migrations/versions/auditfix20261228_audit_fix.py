"""Audit-fix 28 Dec 2026 (Agent B backend).

- businesses: wa_pending_phone_number_id + wa_claim_status
  (Number ID claim pending/manual-approval, live ID proof ke
  baad hi milegi — maujooda connected business untouched).
- messages: status check me 'superseded'/'resent' (failed
  resend duplicate rokne ki marking).
- admin_users: username lowercase + lower(username) unique
  index (case-variant duplicate aur login 500 band). Pehle se
  maujood case-duplicate ho to baad wali row ka username
  lower_<id> ho jayega taaki migration fail na ho aur dono
  login chal sakein.
- services: price/duration upper bound check.
- eval_runs: business_id (eval business-scoped).

Revision ID: auditfix20261228
Revises: p6q7r8s9t0u1
"""
import sqlalchemy as sa
from alembic import op

revision = "auditfix20261228"
down_revision = "p6q7r8s9t0u1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "businesses",
        sa.Column("wa_pending_phone_number_id", sa.Text(), nullable=True),
    )
    op.add_column(
        "businesses",
        sa.Column("wa_claim_status", sa.Text(), nullable=True),
    )
    op.create_check_constraint(
        "ck_businesses_wa_claim_status",
        "businesses",
        "wa_claim_status IS NULL OR wa_claim_status IN "
        "('pending_approval','approved','rejected')",
    )

    op.drop_constraint("ck_messages_status", "messages", type_="check")
    op.create_check_constraint(
        "ck_messages_status",
        "messages",
        "status IN ('sent','delivered','read','failed',"
        "'superseded','resent')",
    )

    # Case-duplicate pehle saaf karo: sabse purani row asal
    # username rakhegi, baad wali lower_<id> banegi.
    op.execute(
        """
        UPDATE admin_users a
        SET username = lower(a.username) || '_' || a.id
        WHERE EXISTS (
            SELECT 1 FROM admin_users b
            WHERE lower(b.username) = lower(a.username)
              AND b.id < a.id
        )
        """
    )
    op.execute("UPDATE admin_users SET username = lower(username)")
    op.create_index(
        "uq_admin_users_username_lower",
        "admin_users",
        [sa.text("lower(username)")],
        unique=True,
    )

    op.drop_constraint("ck_services_duration", "services", type_="check")
    op.create_check_constraint(
        "ck_services_duration",
        "services",
        "duration_min IS NULL OR "
        "(duration_min > 0 AND duration_min <= 1440)",
    )
    op.drop_constraint("ck_services_price", "services", type_="check")
    op.create_check_constraint(
        "ck_services_price",
        "services",
        "price_inr >= 0 AND price_inr <= 10000000",
    )

    op.add_column(
        "eval_runs",
        sa.Column("business_id", sa.BigInteger(), nullable=True),
    )
    op.create_foreign_key(
        "fk_eval_runs_business",
        "eval_runs",
        "businesses",
        ["business_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "idx_eval_runs_business", "eval_runs", ["business_id"])


def downgrade() -> None:
    op.drop_index("idx_eval_runs_business", table_name="eval_runs")
    op.drop_constraint(
        "fk_eval_runs_business", "eval_runs", type_="foreignkey")
    op.drop_column("eval_runs", "business_id")

    op.drop_constraint("ck_services_price", "services", type_="check")
    op.create_check_constraint(
        "ck_services_price", "services", "price_inr >= 0")
    op.drop_constraint("ck_services_duration", "services", type_="check")
    op.create_check_constraint(
        "ck_services_duration",
        "services",
        "duration_min IS NULL OR duration_min > 0",
    )

    op.drop_index(
        "uq_admin_users_username_lower", table_name="admin_users")
    # Username lowercase hi rahega (wapas bada karna sahi nahi).

    op.execute(
        "UPDATE messages SET status = 'failed' "
        "WHERE status IN ('superseded','resent')"
    )
    op.drop_constraint("ck_messages_status", "messages", type_="check")
    op.create_check_constraint(
        "ck_messages_status",
        "messages",
        "status IN ('sent','delivered','read','failed')",
    )

    op.drop_constraint(
        "ck_businesses_wa_claim_status", "businesses", type_="check")
    op.drop_column("businesses", "wa_claim_status")
    op.drop_column("businesses", "wa_pending_phone_number_id")
