"""Audience + unknown-fact handoff DB tests — PC local DB par.

Migration nahi: audience Business.settings["audience"] JSON me,
handoff reason maujooda "rag_miss". Sync wrappers, async def test_
ek bhi nahi. Cloud/Neon URL par skip.
"""
from __future__ import annotations

import asyncio
import os
import uuid
from datetime import datetime, timezone
from urllib.parse import urlparse

import pytest

pytestmark = pytest.mark.skipif(
    urlparse(os.environ.get("DATABASE_URL", "")).hostname
    not in (None, "localhost", "127.0.0.1"),
    reason="DB tests sirf local DB par",
)

NOW = datetime(2026, 12, 28, 10, 0, tzinfo=timezone.utc)


def _run(scenario):
    async def _main():
        try:
            await scenario()
        finally:
            from app.db.connection import engine

            await engine.dispose()

    asyncio.run(_main())


async def _seed(db):
    from app.db.models import AdminUser, Business, Conversation, Customer

    tag = uuid.uuid4().hex[:8]
    biz = Business(
        name=f"Audience Test {tag}", type="salon",
        timezone="Asia/Kolkata", owner_wa_id="910000000099",
        settings={},
    )
    db.add(biz)
    await db.flush()
    cust = Customer(business_id=biz.id, wa_id=f"9198765{tag[:5]}",
                    name="Test Customer")
    admin = AdminUser(business_id=biz.id, username=f"owner-{tag}",
                      password_hash="x", role="owner")
    db.add_all([cust, admin])
    await db.flush()
    conv = Conversation(customer_id=cust.id, status="bot")
    db.add(conv)
    await db.commit()
    return biz, cust, conv, admin


async def _cleanup(db, biz_id):
    from sqlalchemy import delete

    from app.db.models import Business

    await db.execute(delete(Business).where(Business.id == biz_id))
    await db.commit()


def test_audience_save_unset_invalid_absent():
    _run(_scenario_audience_save)


async def _scenario_audience_save():
    from app.api.admin import BusinessPatch, patch_business
    from app.db.connection import AsyncSessionLocal
    from app.db.models import Business

    async with AsyncSessionLocal() as db:
        biz, cust, conv, admin = await _seed(db)
        try:
            # Unset default: key hi nahi hai.
            assert "audience" not in (biz.settings or {})
            await patch_business(
                payload=BusinessPatch(audience="mens"), admin=admin, db=db
            )
            fresh = await db.get(Business, biz.id, populate_existing=True)
            assert fresh.settings["audience"] == "mens"
            # Field absent (purana cached form): value barkarar.
            await patch_business(
                payload=BusinessPatch(phone="123"), admin=admin, db=db
            )
            fresh = await db.get(Business, biz.id, populate_existing=True)
            assert fresh.settings["audience"] == "mens"
            # Galat value: audit-fix ke baad chup-chaap success
            # nahi, saaf 422 — purani value barkarar, aur saath
            # bheja naam bhi save nahi (aadha save nahi).
            from fastapi import HTTPException

            old_name = biz.name
            try:
                await patch_business(
                    payload=BusinessPatch(
                        audience="sab", name="Galat Naam"),
                    admin=admin, db=db,
                )
                raise AssertionError("422 aana chahiye tha")
            except HTTPException as exc:
                assert exc.status_code == 422
            # Jaanch mutation se pehle hai — rollback ki
            # zaroorat nahi, session saaf hai.
            fresh = await db.get(Business, biz.id, populate_existing=True)
            assert fresh.settings["audience"] == "mens"
            assert fresh.name == old_name
            # Explicit unset: key gayab.
            await patch_business(
                payload=BusinessPatch(audience=""), admin=admin, db=db
            )
            fresh = await db.get(Business, biz.id, populate_existing=True)
            assert "audience" not in (fresh.settings or {})
        finally:
            await _cleanup(db, biz.id)


def test_unknown_fact_handoff_row_conv_pause_nahi_dedup():
    _run(_scenario_unknown_fact)


async def _scenario_unknown_fact():
    from sqlalchemy import select

    from app.agents.nodes import _create_unknown_fact_handoff
    from app.db.connection import AsyncSessionLocal
    from app.db.models import Conversation, Handoff
    from app.tools.registry import ToolContext

    async with AsyncSessionLocal() as db:
        biz, cust, conv, admin = await _seed(db)
        try:
            ctx = ToolContext(
                db=db, business_id=biz.id, business_type="salon",
                customer_id=cust.id, conversation_id=conv.id,
                run_id="aud-test", now=NOW,
            )
            q = "Kya girls ka haircut hota hai app ki shop me"
            assert await _create_unknown_fact_handoff(ctx, q) is True
            await db.commit()
            rows = (
                await db.execute(
                    select(Handoff).where(Handoff.conversation_id == conv.id)
                )
            ).scalars().all()
            assert len(rows) == 1
            assert rows[0].reason == "rag_miss"
            assert rows[0].status == "open"
            assert q in rows[0].summary
            # Conversation pause nahi hui — booking baat chalti rahegi.
            fresh_conv = await db.get(
                Conversation, conv.id, populate_existing=True
            )
            assert fresh_conv.status == "bot"
            # Wahi sawal dobara: naya row nahi (spam guard).
            assert await _create_unknown_fact_handoff(ctx, q) is False
            await db.commit()
        finally:
            await _cleanup(db, biz.id)
