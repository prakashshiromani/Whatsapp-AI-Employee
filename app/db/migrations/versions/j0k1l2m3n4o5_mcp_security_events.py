"""MCP security event types — security_events check constraint.

security_events.event_type check constraint me MCP wale type jodo,
warna audit insert DB par girega:
  mcp_auth_failure, mcp_tool_call, mcp_write

Revision ID: j0k1l2m3n4o5
Revises: i9j0k1l2m3n4
"""
from alembic import op

revision = "j0k1l2m3n4o5"
down_revision = "i9j0k1l2m3n4"
branch_labels = None
depends_on = None

_OLD = ("'auth_failure','rate_limit','injection_attempt','grounding_fail',"
        "'window_violation','idempotency_collision','provider_fail',"
        "'price_draft_confirmed','business_type_changed',"
        "'approval_decided','owner_alert'")
_NEW = _OLD + ",'mcp_auth_failure','mcp_tool_call','mcp_write'"


def upgrade() -> None:
    op.execute("ALTER TABLE security_events "
               "DROP CONSTRAINT ck_security_events_type")
    op.execute("ALTER TABLE security_events ADD CONSTRAINT "
               f"ck_security_events_type CHECK (event_type IN ({_NEW}))")


def downgrade() -> None:
    op.execute("ALTER TABLE security_events "
               "DROP CONSTRAINT ck_security_events_type")
    op.execute("ALTER TABLE security_events ADD CONSTRAINT "
               f"ck_security_events_type CHECK (event_type IN ({_OLD}))")
