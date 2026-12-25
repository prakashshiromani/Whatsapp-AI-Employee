"""M6 Step 6 part 2 — owner_whatsapp delivery kind (IN-02).

Subah owner report aur naya lead alert owner ko WhatsApp par
jayege (Prakash ka faisla 25 Dec 2026). Iske liye delivery_queue
ke kind check constraint me 'owner_whatsapp' joda gaya hai.
Koi nayi table/column nahi; purani rows waise hi chalegi.

Revision ID: l2m3n4o5p6q7
Revises: k1l2m3n4o5p6
"""
from alembic import op

revision = "l2m3n4o5p6q7"
down_revision = "k1l2m3n4o5p6"
branch_labels = None
depends_on = None

_OLD_KINDS = "'booking_reminder','template_message','n8n_webhook'"
_NEW_KINDS = _OLD_KINDS + ",'owner_whatsapp'"


def upgrade() -> None:
    op.execute(
        "ALTER TABLE delivery_queue DROP CONSTRAINT ck_delivery_queue_kind"
    )
    op.execute(
        "ALTER TABLE delivery_queue ADD CONSTRAINT "
        f"ck_delivery_queue_kind CHECK (kind IN ({_NEW_KINDS}))"
    )


def downgrade() -> None:
    # owner_whatsapp rows pehle hatao, warna purana constraint
    # lagte samay fail hoga.
    op.execute(
        "DELETE FROM delivery_queue WHERE kind = 'owner_whatsapp'"
    )
    op.execute(
        "ALTER TABLE delivery_queue DROP CONSTRAINT ck_delivery_queue_kind"
    )
    op.execute(
        "ALTER TABLE delivery_queue ADD CONSTRAINT "
        f"ck_delivery_queue_kind CHECK (kind IN ({_OLD_KINDS}))"
    )
