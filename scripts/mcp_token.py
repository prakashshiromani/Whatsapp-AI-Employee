"""MCP token banao / band karo (owner PC par chalaye).

    python scripts/mcp_token.py create --business-id 1 --label claude-desktop
    python scripts/mcp_token.py create --business-id 1 --label claude-desktop --write
    python scripts/mcp_token.py revoke --business-id 1 --label claude-desktop

Token sirf ek baar screen par dikhta hai; DB me sirf sha256 hash
jata hai (Business.settings['mcp']). Token chat, screenshot ya repo
me kabhi mat rakho. Write scope tabhi do jab Prakash ka faisla ho
(spec-step5.md §8) — aur server par MCP_WRITE_ENABLED=1 alag se
chahiye, dono gate lazmi hain.

PC par pakka karna hai: app.db.connection session factory ka naam.
"""
from __future__ import annotations

import argparse
import asyncio
import copy

from app.mcp_server.core import generate_token, hash_token


async def _run(args: argparse.Namespace) -> None:
    from app.db.connection import AsyncSessionLocal
    from app.db.models import Business

    async with AsyncSessionLocal() as db:
        biz = await db.get(Business, args.business_id)
        if biz is None:
            raise SystemExit("Business nahi mila.")
        settings = copy.deepcopy(biz.settings or {})
        mcp = settings.setdefault("mcp", {})
        tokens = mcp.setdefault("tokens", [])
        if args.action == "create":
            token = generate_token()
            tokens.append({
                "label": args.label, "hash": hash_token(token),
                "scopes": ["read", "write"] if args.write else ["read"],
                "revoked": False,
            })
            biz.settings = settings
            await db.commit()
            print("Token (sirf ek baar dikh raha hai, sambhal kar rakho):")
            print(token)
        else:  # revoke
            hit = 0
            for entry in tokens:
                if entry.get("label") == args.label and not entry.get("revoked"):
                    entry["revoked"] = True
                    hit += 1
            biz.settings = settings
            await db.commit()
            print(f"{hit} token band ho gaye.")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["create", "revoke"])
    parser.add_argument("--business-id", type=int, required=True)
    parser.add_argument("--label", default="claude-desktop")
    parser.add_argument("--write", action="store_true")
    asyncio.run(_run(parser.parse_args()))


if __name__ == "__main__":
    main()
