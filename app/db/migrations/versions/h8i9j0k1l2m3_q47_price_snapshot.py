"""Q49 price snapshot (21 Dec): appointments.price_inr + discount_inr

Booking ke samay asal charged price appointment row par snapshot
hoga — discount wali booking dashboard/report me ₹1,900 dikhegi,
service ka live ₹2,500 nahi. Purani rows backfill: price_inr =
COALESCE(services.offer_price_inr, services.price_inr),
discount_inr = 0 (purani discount jaankari DB me thi hi nahi,
isliye andaza nahi lagaya gaya).

Revision ID: h8i9j0k1l2m3
Revises: g7a8b9c0d1e2
Create Date: 2026-12-21

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "h8i9j0k1l2m3"
down_revision: Union[str, None] = "g7a8b9c0d1e2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "appointments",
        sa.Column("price_inr", sa.BigInteger(), nullable=True),
    )
    op.add_column(
        "appointments",
        sa.Column(
            "discount_inr",
            sa.BigInteger(),
            nullable=False,
            server_default="0",
        ),
    )
    op.create_check_constraint(
        "ck_appointments_price_nonneg",
        "appointments",
        "price_inr IS NULL OR price_inr >= 0",
    )
    op.create_check_constraint(
        "ck_appointments_discount_nonneg",
        "appointments",
        "discount_inr >= 0",
    )
    # Backfill: purani bookings ka snapshot live service price
    # (offer ho to offer) — yahi woh keemat hai jo dashboard
    # ab tak dikhata tha, isliye report ke purane total nahi
    # badlenge.
    op.execute(
        """
        UPDATE appointments AS a
        SET price_inr = CAST(COALESCE(s.offer_price_inr, s.price_inr) AS BIGINT)
        FROM services AS s
        WHERE s.id = a.service_id AND a.price_inr IS NULL
        """
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint(
        "ck_appointments_discount_nonneg", "appointments", type_="check"
    )
    op.drop_constraint(
        "ck_appointments_price_nonneg", "appointments", type_="check"
    )
    op.drop_column("appointments", "discount_inr")
    op.drop_column("appointments", "price_inr")
