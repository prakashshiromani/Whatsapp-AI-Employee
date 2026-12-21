"""Neon par customer-overlap pre-check (sirf read-only SELECT).

Usage (project root se):
    $env:DATABASE_URL = "<Neon URL Notepad se>"
    ..\\.venv\\Scripts\\python.exe scripts\\neon_overlap_check.py
    Remove-Item Env:DATABASE_URL

URL kabhi print nahi hota; sirf overlap count aur appointment IDs dikhte hain.
Migration f6a7b8c9d0e1 se pehle chalana hai - overlap ho to constraint fail hogi.
"""

import asyncio
import os
import sys

import asyncpg

QUERY = """
SELECT a.id AS pehla, b.id AS dusra, a.customer_id
FROM appointments a
JOIN appointments b
  ON a.customer_id = b.customer_id
 AND a.id < b.id
 AND a.status = 'confirmed'
 AND b.status = 'confirmed'
 AND a.starts_at < b.ends_at
 AND b.starts_at < a.ends_at
ORDER BY a.id, b.id;
"""


async def main() -> int:
    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        print("DATABASE_URL set nahi hai. Pehle terminal me set karo.")
        return 1
    if "neon.tech" not in url:
        print("CHETAAVNI: URL me neon.tech nahi hai - ye local DB lagta hai. Ruk gaya.")
        return 1
    dsn = url.replace("postgresql+asyncpg://", "postgresql://", 1)
    conn = await asyncpg.connect(dsn)
    try:
        rows = await conn.fetch(QUERY)
    finally:
        await conn.close()
    if not rows:
        print("Overlap: 0 rows. Migration ke liye saaf hai.")
        return 0
    print(f"Overlap: {len(rows)} jodi mili:")
    for r in rows:
        print(f"  appointment {r['pehla']} aur {r['dusra']} (customer {r['customer_id']})")
    print("Migration se pehle inme se ek-ek cancel karna hoga.")
    return 2


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
