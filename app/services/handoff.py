"""Human handoff service (TRD §7, database.md §3.10)."""
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Business, Conversation, Customer, Handoff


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
    await db.flush()
    # M6 Step 3: handoff bante hi owner alert (notifications toggle gate
    # karega — band ho to alert record nahi banta).
    if conv is not None:
        cust = await db.get(Customer, conv.customer_id)
        if cust is not None:
            biz = await db.get(Business, cust.business_id)
            if biz is not None:
                from app.services.approval import record_owner_alert

                await record_owner_alert(
                    db,
                    business=biz,
                    kind="handoff",
                    details={"handoff_id": handoff.id, "reason": reason},
                    customer_id=cust.id,
                )
    await db.commit()
    await db.refresh(handoff)
    return handoff
