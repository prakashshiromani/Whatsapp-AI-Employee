"""Lead ka sahi matlab (Shivam, 2027-01-01).

Lead = user aaya, service/price dekha, iraada dikhaya, par
booking/order confirm kiye bina chala gaya. Owner ko usi ko
follow up karna hai.

- Iraada dikha (slot dekha, confirm card aaya, order summary
  bani, discount manga) aur booking nahi hui -> lead bane.
- Booking/order confirm ho gaya -> lead converted, list se
  hate. Confirm wala customer hai, lead nahi.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Lead

OPEN_STAGES = ("new", "contacted")
_SCORE_RANK = {"cold": 0, "warm": 1, "hot": 2}


def lead_intent_from_result(result: dict[str, Any]) -> tuple[str, str] | None:
    """Agent turn ke result se (interest, score) nikalo.

    Booking confirm ho chuki ho to pending_* khaali hota hai,
    isliye yahan lead nahi banega — wahi sahi hai.
    """
    pending_offer = result.get("pending_offer") or {}
    pending_action = result.get("pending_action") or {}
    pending_order = result.get("pending_order") or {}
    discount_context = result.get("discount_context") or {}
    booking_context = result.get("pending_booking_context") or {}
    tool_name = str(pending_action.get("tool_name") or "")
    interest = str(
        pending_offer.get("service_name")
        or discount_context.get("service_name")
        or booking_context.get("service_name")
        or ""
    ).strip()
    if pending_order:
        items = pending_order.get("items") or []
        names = [
            str(it.get("name") or "").strip()
            for it in items if isinstance(it, dict)
        ]
        names = [n for n in names if n]
        return (" + ".join(names) or interest or "Order", "hot")
    if tool_name in ("book_appointment", "book_multi_appointment"):
        return (interest or "Booking", "hot")
    if pending_offer.get("slots"):
        return (interest or "Booking", "hot")
    if discount_context.get("service_name"):
        return (interest, "warm")
    return None


async def record_lead_intent(
    db: AsyncSession, *, customer_id: int, interest: str, score: str,
) -> Lead:
    """Khula lead ho to wahi taaza karo, warna naya banao.

    Ek customer ke ek interest par duplicate lead nahi banege;
    score sirf upar jayega (warm -> hot), neeche kabhi nahi.
    """
    interest = (interest or "Booking").strip()[:200]
    if score not in _SCORE_RANK:
        score = "warm"
    rows = (
        await db.execute(
            select(Lead)
            .where(
                Lead.customer_id == customer_id,
                Lead.stage.in_(OPEN_STAGES),
            )
            .order_by(Lead.id.desc())
        )
    ).scalars().all()
    for lead in rows:
        if (lead.interest or "").strip().lower() == interest.lower():
            if _SCORE_RANK[score] > _SCORE_RANK.get(lead.score or "warm", 1):
                lead.score = score
            lead.updated_at = datetime.now(timezone.utc)
            await db.commit()
            return lead
    lead = Lead(
        customer_id=customer_id, interest=interest,
        score=score, stage="new",
    )
    db.add(lead)
    await db.commit()
    await db.refresh(lead)
    return lead


async def convert_open_leads(
    db: AsyncSession, *, customer_id: int,
) -> int:
    """Booking/order confirm — khule lead converted ho jayein."""
    result = await db.execute(
        update(Lead)
        .where(
            Lead.customer_id == customer_id,
            Lead.stage.in_(OPEN_STAGES),
        )
        .values(stage="converted", updated_at=datetime.now(timezone.utc))
        .execution_options(synchronize_session=False)
    )
    await db.commit()
    return int(result.rowcount or 0)
