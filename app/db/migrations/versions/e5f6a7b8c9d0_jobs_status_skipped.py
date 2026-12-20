"""jobs status: add skipped (Resolve-Requeue fix)

Revision ID: e5f6a7b8c9d0
Revises: d4e5f6a7b8c9
Create Date: 2026-12-20

Human-handoff pause / AI band hone par skip hue jobs pehle 'done' mark
ho jate the, isliye owner Resolve kare to bhi customer ka message
kabhi process nahi hota tha (customer ko dobara bhejna padta tha).
Ab skip par status='skipped' rehta hai aur Resolve / AI ON par wahi
jobs requeue hokar khud process hote hain. Constraint me 'skipped'
jodo.
"""
from alembic import op

revision = "e5f6a7b8c9d0"
down_revision = "d4e5f6a7b8c9"
branch_labels = None
depends_on = None

_OLD = "status IN ('pending','processing','done','failed')"
_NEW = "status IN ('pending','processing','done','failed','skipped')"


def upgrade() -> None:
    op.drop_constraint("ck_jobs_status", "jobs", type_="check")
    op.create_check_constraint("ck_jobs_status", "jobs", _NEW)


def downgrade() -> None:
    op.execute("UPDATE jobs SET status = 'done' WHERE status = 'skipped'")
    op.drop_constraint("ck_jobs_status", "jobs", type_="check")
    op.create_check_constraint("ck_jobs_status", "jobs", _OLD)
