"""Resolve open handoffs and resume bot mode for one customer (test/demo utility).

Usage (from project root):
    ..\\.venv\\Scripts\\python.exe scripts\\reset_conversation.py [wa_id]

Default wa_id is the owner's verified test recipient. Only touches
handoffs/conversations belonging to that customer.
"""
import asyncio
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select

from app.db.connection import AsyncSessionLocal
from app.db.models import Conversation, Customer, Handoff

DEFAULT_WA_ID = "917309772423"


async def main() -> None:
    wa_id = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_WA_ID
    async with AsyncSessionLocal() as db:
        customers = (
            await db.execute(select(Customer).where(Customer.wa_id == wa_id))
        ).scalars().all()
        if not customers:
            print(f"No customer found for wa_id={wa_id}")
            return
        for cust in customers:
            convs = (
                await db.execute(
                    select(Conversation).where(Conversation.customer_id == cust.id)
                )
            ).scalars().all()
            for conv in convs:
                open_handoffs = (
                    await db.execute(
                        select(Handoff).where(
                            Handoff.conversation_id == conv.id,
                            Handoff.status == "open",
                        )
                    )
                ).scalars().all()
                for h in open_handoffs:
                    h.status = "resolved"
                    h.resolved_at = datetime.now(timezone.utc)
                    h.resolution_note = "Resolved by scripts/reset_conversation.py (test reset)"
                    print(f"handoff {h.id} (conversation {conv.id}, reason={h.reason}) -> resolved")
                if conv.status != "bot":
                    print(f"conversation {conv.id}: status {conv.status} -> bot")
                    conv.status = "bot"
                else:
                    print(
                        f"conversation {conv.id}: already bot mode "
                        f"({len(open_handoffs)} open handoff(s) resolved)"
                    )
        await db.commit()
    print("Done.")


if __name__ == "__main__":
    asyncio.run(main())
