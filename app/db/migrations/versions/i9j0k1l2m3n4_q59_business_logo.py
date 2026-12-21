"""Q59 business logo (21 Dec): businesses.logo_data + logo_mime

Owner apna logo upload kar sakta hai; logo DB me rehta hai taaki
Render redeploy par file gayab na ho. 1 MB cap aur image-type
jaanch route par hai (app/api/dashboard.py settings logo routes).

Revision ID: i9j0k1l2m3n4
Revises: h8i9j0k1l2m3
Create Date: 2026-12-21

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "i9j0k1l2m3n4"
down_revision: Union[str, None] = "h8i9j0k1l2m3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("businesses", sa.Column("logo_data", sa.LargeBinary(), nullable=True))
    op.add_column("businesses", sa.Column("logo_mime", sa.Text(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("businesses", "logo_mime")
    op.drop_column("businesses", "logo_data")
