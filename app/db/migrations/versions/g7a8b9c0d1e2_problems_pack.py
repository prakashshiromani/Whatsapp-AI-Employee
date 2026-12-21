"""problems pack (21 Dec): staff unique naam, staff_services,
notifications, admin ui_language

P2: staff par (business_id, lower(name)) unique index jahan
active=true — ek business me ek naam ke do active staff nahi.
Dhyaan: Neon par purana duplicate (Mohan x2) pehle saaf karna
hoga (Lane D ki cleanup-duplicate-staff.sql), warna index
banega hi nahi aur upgrade ruk jayega — ye jaan-bujh kar hai,
data chup-chaap nahi badla jata.

P7: staff_services join table (kaun staff kaun si service).
P10: notifications table (har owner admin ke liye alag row).
P14: admin_users.ui_language (dashboard ki bhasha, default
hinglish).

Revision ID: g7a8b9c0d1e2
Revises: f6a7b8c9d0e1
Create Date: 2026-12-21

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "g7a8b9c0d1e2"
down_revision: Union[str, None] = "f6a7b8c9d0e1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # P2: active staff ka naam business ke andar unique (case
    # alag ho tab bhi nahi chalega — lower(name)).
    op.create_index(
        "uq_staff_business_name_active",
        "staff",
        ["business_id", sa.func.lower(sa.column("name"))],
        unique=True,
        postgresql_where=sa.text("active = true"),
    )

    # P7: staff-service mapping.
    op.create_table(
        "staff_services",
        sa.Column(
            "staff_id",
            sa.BigInteger(),
            sa.ForeignKey("staff.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "service_id",
            sa.BigInteger(),
            sa.ForeignKey("services.id", ondelete="CASCADE"),
            primary_key=True,
        ),
    )
    op.create_index(
        "idx_staff_services_service", "staff_services", ["service_id"]
    )

    # P10: notifications (seen_at = badge saaf, read_at = padha).
    op.create_table(
        "notifications",
        sa.Column("id", sa.BigInteger(), autoincrement=True, primary_key=True),
        sa.Column(
            "business_id",
            sa.BigInteger(),
            sa.ForeignKey("businesses.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "admin_user_id",
            sa.BigInteger(),
            sa.ForeignKey("admin_users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False, server_default=""),
        sa.Column("link", sa.Text(), nullable=False, server_default=""),
        sa.Column("seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "type IN ('approval','handoff','lead','booking','job','delivery')",
            name="ck_notifications_type",
        ),
    )
    op.create_index(
        "idx_notifications_admin_unseen",
        "notifications",
        ["admin_user_id"],
        postgresql_where=sa.text("seen_at IS NULL"),
    )
    op.create_index(
        "idx_notifications_admin_created",
        "notifications",
        ["admin_user_id", sa.text("created_at DESC")],
    )

    # P19 backfill: pehle se pending approvals aur khule handoffs ki
    # notification rows banao, warna bell badge 0 dikhega jabki kaam
    # baki hai. Producer wala hi roop (test chat chhod kar, F-5).
    op.execute(
        """
        INSERT INTO notifications
            (business_id, admin_user_id, type, title, body, link, created_at)
        SELECT cu.business_id, au.id, 'approval',
            CASE WHEN a.action->>'type' = 'discount'
                 THEN COALESCE(cu.name, 'Customer') || ' ke liye discount approval chahiye'
                 ELSE 'Naya approval aaya hai' END,
            CASE WHEN a.action->>'type' = 'discount'
                 THEN COALESCE(a.action->>'detail', '')
                 ELSE COALESCE(cu.name, 'Customer') || ' ke liye faisla chahiye' END,
            '/dashboard/approvals', a.created_at
        FROM approvals a
        JOIN conversations conv ON conv.id = a.conversation_id
        JOIN customers cu ON cu.id = conv.customer_id
        JOIN admin_users au ON au.business_id = cu.business_id AND au.role = 'owner'
        WHERE a.status = 'pending' AND conv.is_test IS NOT TRUE
        """
    )
    op.execute(
        """
        INSERT INTO notifications
            (business_id, admin_user_id, type, title, body, link, created_at)
        SELECT cu.business_id, au.id, 'handoff',
            'Handoff aaya hai — customer ko madad chahiye',
            COALESCE(h.summary, COALESCE(cu.name, 'Customer') || ' ka case khula hai'),
            '/dashboard/handoffs', h.created_at
        FROM handoffs h
        JOIN conversations conv ON conv.id = h.conversation_id
        JOIN customers cu ON cu.id = conv.customer_id
        JOIN admin_users au ON au.business_id = cu.business_id AND au.role = 'owner'
        WHERE h.status = 'open' AND conv.is_test IS NOT TRUE
        """
    )

    # P14: dashboard ki bhasha har admin ki apni.
    op.add_column(
        "admin_users",
        sa.Column(
            "ui_language",
            sa.Text(),
            nullable=False,
            server_default="hinglish",
        ),
    )
    op.create_check_constraint(
        "ck_admin_users_ui_language",
        "admin_users",
        "ui_language IN ('hinglish','english','hindi')",
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint(
        "ck_admin_users_ui_language", "admin_users", type_="check"
    )
    op.drop_column("admin_users", "ui_language")
    op.drop_index("idx_notifications_admin_created", table_name="notifications")
    op.drop_index("idx_notifications_admin_unseen", table_name="notifications")
    op.drop_table("notifications")
    op.drop_index("idx_staff_services_service", table_name="staff_services")
    op.drop_table("staff_services")
    op.drop_index("uq_staff_business_name_active", table_name="staff")
