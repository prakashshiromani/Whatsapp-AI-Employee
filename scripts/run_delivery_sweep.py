"""Delivery queue ka ek chakkar haath se chalao (M6 Step 6).

PC proof / debug ke liye: reminder due hai to queue+send hoga,
n8n alert retry hoga, template intezaar wali rows jaanchi
jayengi. Asal chalna main.py ke har-minute wale loop se hai;
ye script sirf ek chakkar hai, koi naya usool nahi.

Chalana (project root se, local .env ke saath):
    python scripts/run_delivery_sweep.py
"""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


async def _main() -> None:
    from app.services.delivery import run_sweep_once

    summary = await run_sweep_once()
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(_main())
