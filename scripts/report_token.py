"""Subah report token banao / band karo (owner PC par chalaye).

    python scripts/report_token.py create --business-id 1
    python scripts/report_token.py revoke --business-id 1

Token sirf ek baar screen par dikhta hai; use n8n ke Header Auth
credential (X-Report-Token) me rakho. DB me sirf sha256 hash jata
hai (Business.settings['report']). Token chat, screenshot ya repo
me kabhi mat rakho. Local DB par chalao to token local business
ka hoga; live report ke liye cloud-migrate wale raaste se Neon par
chalana hoga (spec-step6-part2.md §5).
"""
from __future__ import annotations

import argparse
import asyncio
import copy

from app.services.report_core import generate_token, hash_token


async def _run(args: argparse.Namespace) -> None:
    from app.db.connection import AsyncSessionLocal
    from app.db.models import Business

    async with AsyncSessionLocal() as db:
        biz = await db.get(Business, args.business_id)
        if biz is None:
            raise SystemExit("Business nahi mila.")
        settings = copy.deepcopy(biz.settings or {})
        report = settings.setdefault("report", {})
        tokens = report.setdefault("tokens", [])
        if args.action == "create":
            token = generate_token()
            tokens.append({
                "label": args.label, "hash": hash_token(token),
                "revoked": False,
            })
            biz.settings = settings
            await db.commit()
            print("Token (sirf ek baar dikh raha hai, n8n credential "
                  "me rakho):")
            print(token)
        else:  # revoke
            hit = 0
            for entry in tokens:
                if entry.get("label") == args.label and not entry.get(
                        "revoked"):
                    entry["revoked"] = True
                    hit += 1
            biz.settings = settings
            await db.commit()
            print(f"{hit} token band ho gaye.")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["create", "revoke"])
    parser.add_argument("--business-id", type=int, required=True)
    parser.add_argument("--label", default="n8n-subah-report")
    asyncio.run(_run(parser.parse_args()))


if __name__ == "__main__":
    main()
