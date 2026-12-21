"""Neon overlap fix: duplicate confirmed bookings cancel karo (ek rakho).

Usage (project root se):
    $env:DATABASE_URL = "<Neon URL Notepad se>"
    ..\\.venv\\Scripts\\python.exe scripts\\neon_overlap_fix.py           # dry-run: sirf plan
    ..\\.venv\\Scripts\\python.exe scripts\\neon_overlap_fix.py --apply   # asal me cancel
    Remove-Item Env:DATABASE_URL

Har overlapping cluster me sabse pehli booking (sabse chhota id) rehti hai,
baaki 'cancelled' ho jati hain. URL kabhi print nahi hota.
"""

import asyncio
import os
import sys

import asyncpg

PAIRS_QUERY = """
SELECT a.id AS pehla, b.id AS dusra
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

DETAIL_QUERY = """
SELECT ap.id, s.name AS service, ap.starts_at, ap.ends_at, ap.customer_id
FROM appointments ap
LEFT JOIN services s ON s.id = ap.service_id
WHERE ap.id = ANY($1::bigint[])
ORDER BY ap.id;
"""


def clusters(pairs):
    parent = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for a, b in pairs:
        union(a, b)
    groups = {}
    for x in list(parent):
        groups.setdefault(find(x), []).append(x)
    return [sorted(v) for v in groups.values()]


async def main() -> int:
    apply = "--apply" in sys.argv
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
        pair_rows = await conn.fetch(PAIRS_QUERY)
        if not pair_rows:
            print("Overlap: 0 rows. Kuch cancel karne ki zaroorat nahi.")
            return 0
        pairs = [(r["pehla"], r["dusra"]) for r in pair_rows]
        groups = clusters(pairs)
        all_ids = sorted({i for g in groups for i in g})
        details = {r["id"]: r for r in await conn.fetch(DETAIL_QUERY, all_ids)}
        to_cancel = []
        for g in groups:
            keep = g[0]
            print(f"Cluster: {g} -> rakho {keep}, cancel {g[1:]}")
            for i in g:
                d = details[i]
                print(
                    f"  id {i}: {d['service']} | {d['starts_at']} -> {d['ends_at']}"
                    f" | customer {d['customer_id']}"
                )
            to_cancel.extend(g[1:])
        if not apply:
            print(f"\nDry-run: {len(to_cancel)} booking(s) cancel hongi: {to_cancel}")
            print("Pakka karne ke liye --apply ke saath dobara chalao.")
            return 0
        await conn.execute(
            "UPDATE appointments SET status = 'cancelled'"
            " WHERE id = ANY($1::bigint[]) AND status = 'confirmed'",
            to_cancel,
        )
        print(f"\nCancel ho gaya: {to_cancel}")
        left = await conn.fetch(PAIRS_QUERY)
        print(f"Ab overlap: {len(left)} rows.")
        return 0 if not left else 2
    finally:
        await conn.close()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
