"""Audit-2 30 Dec 2026: ek customer, ek khuli conversation.

Parallel webhook par ek hi customer ki kai open conversations ban
jati thi (proof: 8 message, 7 conversation). Pehle purani duplicate
open conversations surakshit merge hongi — keeper wo hai jiska
status 'human' hai (handoff na toote), warna sabse nayi; baaki ke
messages/handoffs/approvals/usage/tool-calls/delivery keeper me
jayenge, phir duplicate 'closed' hogi. History kuch nahi mita.
Phir partial unique index lagega.

Revision ID: audit2_20261230
Revises: auditfix20261228
"""
import sqlalchemy as sa
from alembic import op

revision = "audit2_20261230"
down_revision = "auditfix20261228"
branch_labels = None
depends_on = None

_MERGE_TABLES = (
    "messages", "handoffs", "approvals", "usage_log",
    "tool_calls", "delivery_queue",
)


def upgrade() -> None:
    # Keeper chunno: human pehle, phir sabse nayi id.
    op.execute(
        """
        CREATE TEMP TABLE _conv_keeper ON COMMIT DROP AS
        SELECT DISTINCT ON (customer_id)
               customer_id, id AS keeper_id
        FROM conversations
        WHERE is_test = false AND status <> 'closed'
        ORDER BY customer_id,
                 CASE WHEN status = 'human' THEN 0 ELSE 1 END,
                 id DESC
        """
    )
    for table in _MERGE_TABLES:
        op.execute(
            f"""
            UPDATE {table} t
            SET conversation_id = k.keeper_id
            FROM conversations dup
            JOIN _conv_keeper k ON k.customer_id = dup.customer_id
            WHERE t.conversation_id = dup.id
              AND dup.id <> k.keeper_id
              AND dup.is_test = false AND dup.status <> 'closed'
            """
        )
    # Keeper par sabse taaza last_inbound_at + human status bache.
    op.execute(
        """
        UPDATE conversations keep
        SET last_inbound_at = agg.max_inbound,
            status = CASE WHEN agg.any_human THEN 'human'
                          ELSE keep.status END
        FROM (
            SELECT k.keeper_id,
                   MAX(c.last_inbound_at) AS max_inbound,
                   BOOL_OR(c.status = 'human') AS any_human
            FROM _conv_keeper k
            JOIN conversations c ON c.customer_id = k.customer_id
            WHERE c.is_test = false AND c.status <> 'closed'
            GROUP BY k.keeper_id
        ) agg
        WHERE keep.id = agg.keeper_id
        """
    )
    op.execute(
        """
        UPDATE conversations dup
        SET status = 'closed'
        FROM _conv_keeper k
        WHERE dup.customer_id = k.customer_id
          AND dup.id <> k.keeper_id
          AND dup.is_test = false AND dup.status <> 'closed'
        """
    )
    op.add_column(
        "admin_users",
        sa.Column("token_version", sa.Integer(), nullable=False,
                  server_default="0"))
    op.add_column(
        "businesses",
        sa.Column("wa_claim_code_hash", sa.Text(), nullable=True))
    op.add_column(
        "businesses",
        sa.Column("wa_claim_code_expires_at",
                  sa.DateTime(timezone=True), nullable=True))
    # Audit-2 WA claim squatting: expired claim (purane bina-code
    # wale NULL expiry bhi) number ko hamesha band nahi rakhega —
    # saaf karo. Taaza duplicate pending me sabse taaza expiry
    # wala keeper rahega, baaki saaf; tabhi unique index lagega.
    op.execute(
        """
        UPDATE businesses
        SET wa_pending_phone_number_id = NULL,
            wa_claim_status = NULL,
            wa_claim_code_hash = NULL,
            wa_claim_code_expires_at = NULL
        WHERE wa_pending_phone_number_id IS NOT NULL
          AND (wa_claim_code_expires_at IS NULL
               OR wa_claim_code_expires_at <= now())
        """
    )
    op.execute(
        """
        UPDATE businesses b
        SET wa_pending_phone_number_id = NULL,
            wa_claim_status = NULL,
            wa_claim_code_hash = NULL,
            wa_claim_code_expires_at = NULL
        FROM (
            SELECT id,
                   ROW_NUMBER() OVER (
                       PARTITION BY wa_pending_phone_number_id
                       ORDER BY wa_claim_code_expires_at DESC, id ASC
                   ) AS rn
            FROM businesses
            WHERE wa_pending_phone_number_id IS NOT NULL
        ) dup
        WHERE b.id = dup.id AND dup.rn > 1
        """
    )
    op.create_index(
        "uq_businesses_wa_pending_phone_number_id",
        "businesses",
        ["wa_pending_phone_number_id"],
        unique=True,
        postgresql_where=sa.text(
            "wa_pending_phone_number_id IS NOT NULL"),
    )
    # Audit2-19: duplicate live service (Massage/massage, aur
    # "Hair  Spa"/"hair spa" double-space wala bhi) — collapsed
    # whitespace norm: regexp_replace(lower(trim(name)), '\s+',
    # ' ', 'g'). Sabse purani live keeper rahe, baaki superseded,
    # phir wahi norm par unique index.
    # Supersede se pehle duplicate ki staff-mapping keeper par
    # copy ho — warna staff us service se chupchaap hat jata.
    # Appointment history duplicate par hi rehti hai (purani
    # booking ka sach nahi badalta).
    op.execute(
        r"""
        WITH ranked AS (
            SELECT id,
                   ROW_NUMBER() OVER (
                       PARTITION BY business_id,
                           regexp_replace(lower(trim(name)),
                                          '\s+', ' ', 'g')
                       ORDER BY id ASC) AS rn,
                   FIRST_VALUE(id) OVER (
                       PARTITION BY business_id,
                           regexp_replace(lower(trim(name)),
                                          '\s+', ' ', 'g')
                       ORDER BY id ASC) AS keeper_id
            FROM services WHERE status = 'live'
        )
        INSERT INTO staff_services (staff_id, service_id)
        SELECT ss.staff_id, r.keeper_id
        FROM staff_services ss
        JOIN ranked r ON r.id = ss.service_id
        WHERE r.rn > 1
        ON CONFLICT (staff_id, service_id) DO NOTHING
        """
    )
    op.execute(
        r"""
        UPDATE services s SET status = 'superseded'
        FROM (
            SELECT id, ROW_NUMBER() OVER (
                PARTITION BY business_id,
                    regexp_replace(lower(trim(name)), '\s+', ' ', 'g')
                ORDER BY id ASC) AS rn
            FROM services WHERE status = 'live'
        ) dup
        WHERE s.id = dup.id AND dup.rn > 1
        """
    )
    op.create_index(
        "uq_services_business_name_live",
        "services",
        ["business_id",
         sa.text(r"regexp_replace(lower(trim(name)), '\s+', ' ', 'g')")],
        unique=True,
        postgresql_where=sa.text("status = 'live'"),
    )
    op.create_index(
        "uq_conversations_open_customer",
        "conversations",
        ["customer_id"],
        unique=True,
        postgresql_where=sa.text(
            "is_test = false AND status <> 'closed'"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_services_business_name_live",
        table_name="services",
        postgresql_where=sa.text("status = 'live'"),
    )
    op.drop_index(
        "uq_businesses_wa_pending_phone_number_id",
        table_name="businesses",
        postgresql_where=sa.text(
            "wa_pending_phone_number_id IS NOT NULL"),
    )
    op.drop_column("admin_users", "token_version")
    op.drop_column("businesses", "wa_claim_code_expires_at")
    op.drop_column("businesses", "wa_claim_code_hash")
    op.drop_index(
        "uq_conversations_open_customer",
        table_name="conversations",
        postgresql_where=sa.text(
            "is_test = false AND status <> 'closed'"),
    )
