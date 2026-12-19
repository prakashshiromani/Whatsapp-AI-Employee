"""Human handoff service (TRD §7, database.md §3.10)."""
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Conversation, Handoff


async def request_handoff(
    db: AsyncSession,
    *,
    conversation_id: int,
    reason: str,
    summary: str,
) -> Handoff:
    """Create a handoff ticket and pause bot on the conversation."""
    handoff = Handoff(
        conversation_id=conversation_id,
        reason=reason,
        summary=summary,
        status="open",
    )
    db.add(handoff)
    conv = await db.get(Conversation, conversation_id)
    if conv is not None:
        conv.status = "human"
    await db.commit()
    await db.refresh(handoff)
    return handoff
