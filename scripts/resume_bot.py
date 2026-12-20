import asyncio, os
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy import text
async def main():
    e = create_async_engine(os.environ["DATABASE_URL"])
    async with e.begin() as c:
        r = await c.execute(text("UPDATE conversations SET status='bot' WHERE status='human'"))
        await c.execute(text("UPDATE handoffs SET status='resolved', resolved_at=now(), resolution_note='deploy test reset' WHERE status='open'"))
        print("resumed conversations:", r.rowcount)
asyncio.run(main())
