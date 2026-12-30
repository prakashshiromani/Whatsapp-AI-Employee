"""Atke document haath se dobara queue karo (Audit3 D).

    python scripts/requeue_stuck_docs.py [--minutes 10] [--limit 20]

price_list draft ko ye kabhi nahi chhuta (Confirm ka intezaar
atka hua nahi hota). Worker sweep me judne tak ye haath wala
raasta hai.
"""
import argparse
import asyncio

from app.db.connection import AsyncSessionLocal, engine
from app.services.doc_requeue import requeue_stuck_documents


async def _main(minutes: int, limit: int) -> None:
    async with AsyncSessionLocal() as db:
        result = await requeue_stuck_documents(
            db, stuck_after_minutes=minutes, limit=limit)
    await engine.dispose()
    print(f"checked={result['checked']} indexed={result['indexed']} "
          f"failed={result['failed']}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Requeue stuck documents")
    parser.add_argument("--minutes", type=int, default=10)
    parser.add_argument("--limit", type=int, default=20)
    args = parser.parse_args()
    asyncio.run(_main(args.minutes, args.limit))
