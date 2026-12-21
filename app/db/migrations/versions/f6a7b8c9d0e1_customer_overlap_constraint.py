"""customer overlap exclusion constraint (engine pack #1)

Ek customer ke do confirmed appointments overlap nahi kar sakte
(half-open tstzrange: ek ke ends_at par dusra shuru ho sakta hai).
btree_gist extension initial migration me ban chuka hai, isliye
yahan sirf constraint jodna hai.

NOTE: PC write par revision chain verify hoga — down_revision
"e5f6a7b8c9d0" us samay ki head honi chahiye. Agar DB me pehle se
overlapping confirmed appointments hain to constraint add fail
hoga; pehle un rows ko theek karna padega.

Revision ID: f6a7b8c9d0e1
Revises: e5f6a7b8c9d0
Create Date: 2026-12-21

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "f6a7b8c9d0e1"
down_revision: Union[str, None] = "e5f6a7b8c9d0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # Alembic ka create_exclude_constraint elements ko *elements
    # (alag-alag positional tuples) leta hai — list dene par
    # SQLAlchemy ko tuple hi column ki jagah milta hai aur
    # ArgumentError aata hai (21 Dec PC run me pakda gaya).
    op.create_exclude_constraint(
        "excl_no_customer_overlap",
        "appointments",
        (sa.column("customer_id"), "="),
        (
            sa.func.tstzrange(sa.column("starts_at"), sa.column("ends_at")),
            "&&",
        ),
        where="status = 'confirmed'",
        using="gist",
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint(
        "excl_no_customer_overlap", "appointments", type_="exclude"
    )
