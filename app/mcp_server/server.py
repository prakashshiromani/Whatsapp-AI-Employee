"""M6 Step 5 — MCP server entry (stdio, v1).

Kyun stdio pehle: koi public HTTP endpoint nahi khulta, server owner
ke PC par Claude Desktop ke saath chalta hai, ₹0. Remote HTTP Step 7
hardening ka faisla hai (spec-step5.md §8).

Chalana (PC, Step 4 ke baad):
    pip install mcp
    set MCP_TOKEN=wa_mcp_...        (ek baar dikha token)
    set MCP_WRITE_ENABLED=0         (default band)
    python -m app.mcp_server.server

Token env se aata hai, tool arg se kabhi nahi. Token kis business ka
hai ye DB me Business.settings['mcp'] hash se milta hai — client
business_id bhej hi nahi sakta (core rokta hai).

PC par pakka karna hai:
- app.db.connection me async session factory ka asal naam
  (_session_factory me ek jagah bandha hai).
- mcp SDK ka version aur FastMCP API (neeche wala hissa SDK ke
  aam pattern par hai; VM par SDK nahi hai, isliye ye hissa VM par
  chala nahi — daava nahi hai).
"""
from __future__ import annotations

import json
import os
from typing import Any

from app.mcp_server.core import (
    Identity, McpError, RateLimiter, authorize, identity_from_settings,
    validate_args, visible_tools,
)
from app.mcp_server.tools import READ_TOOLS, WRITE_TOOLS, _audit

WRITE_ENABLED = os.environ.get("MCP_WRITE_ENABLED") == "1"
_limiter = RateLimiter(per_minute=60)


def _session_factory():
    # PC par asal naam pakka karo; get_db FastAPI dependency hai,
    # yahan async context manager chahiye.
    from app.db.connection import AsyncSessionLocal  # noqa: F401
    return AsyncSessionLocal


async def resolve_identity(db, token: str) -> Identity:
    """Token -> identity. Saare business ke settings hash milao.

    Business ginati chhoti hai (demo); HTTP aaye to token prefix par
    index wala design spec §4 me hai.
    """
    from sqlalchemy import select
    from app.db.models import Business
    rows = (await db.execute(select(Business))).scalars().all()
    for biz in rows:
        identity = identity_from_settings(biz.id, biz.settings, token)
        if identity is not None:
            return identity
    raise McpError("unauthorized", "Token sahi nahi hai.")


async def dispatch(identity: Identity, tool_name: str,
                   raw_args: dict | None) -> dict[str, Any]:
    """Ek tool call ka poora raasta: gate, safai, rate, DB, audit."""
    spec = authorize(identity, tool_name, WRITE_ENABLED)
    args = validate_args(spec, raw_args)
    if not _limiter.allow(f"{identity.business_id}:{identity.token_label}"):
        raise McpError("rate_limited", "Bahut tez calls aa rahi hain.")
    fn = {**READ_TOOLS, **WRITE_TOOLS}[tool_name]
    factory = _session_factory()
    async with factory() as db:
        try:
            result = await fn(db, identity, args)
            if spec.scope == "read":
                await _audit(db, identity, tool_name, True)
            await db.commit()
            return result
        except McpError:
            await db.rollback()
            raise
        except Exception:
            await db.rollback()
            raise McpError("internal", "Andar kuch gadbad hui.")


def main() -> None:
    token = os.environ.get("MCP_TOKEN", "")
    if not token:
        raise SystemExit("MCP_TOKEN env chahiye (token chat/file me mat rakho).")
    try:
        from mcp.server.fastmcp import FastMCP
    except ImportError:
        raise SystemExit("mcp SDK nahi hai: pip install mcp")

    import asyncio

    async def _identity() -> Identity:
        factory = _session_factory()
        async with factory() as db:
            return await resolve_identity(db, token)

    identity = asyncio.run(_identity())
    server = FastMCP("whatsapp-ai-employee")

    for spec in visible_tools(identity, WRITE_ENABLED):
        def _make(name: str):
            async def _call(arguments: dict | None = None) -> str:
                try:
                    result = await dispatch(identity, name, arguments)
                    return json.dumps(result, ensure_ascii=False)
                except McpError as exc:
                    return json.dumps(
                        {"error": exc.code, "message": exc.message},
                        ensure_ascii=False)
            return _call
        server.tool(name=spec.name, description=spec.description)(
            _make(spec.name))

    server.run(transport="stdio")


if __name__ == "__main__":
    main()
