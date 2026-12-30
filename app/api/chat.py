"""Test Chat SSE endpoint: POST /chat/stream (api.md §5.10)."""
import json
from collections.abc import AsyncGenerator
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.graph import run_agent_turn
from app.api.admin import get_current_admin
from app.db.connection import get_db
from app.db.models import AdminUser, Business, Conversation, Customer
from app.providers.llm import LLMProvider
from app.services.testchat import test_wa_id

router = APIRouter(tags=["chat"])

CHAT_RATE_LIMIT = 30
CHAT_WINDOW = timedelta(hours=1)


class ChatStreamRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=2000)
    conversation_id: int | None = Field(default=None, gt=0)
    simulate_voice: bool = False


def get_chat_llm() -> LLMProvider | None:
    """Dependency hook so tests can inject a FakeLLMProvider."""
    return None


async def _check_chat_rate_limit(db: AsyncSession, admin_id: int) -> bool:
    now = datetime.now(timezone.utc)
    key = f"chat_admin:{admin_id}"
    count = (
        await db.execute(
            text(
                """
                INSERT INTO rate_limit_counters (key, window_start, count, updated_at)
                VALUES (:key, :now, 1, :now)
                ON CONFLICT (key) DO UPDATE SET
                    count = CASE
                        WHEN rate_limit_counters.window_start < :cutoff THEN 1
                        ELSE rate_limit_counters.count + 1
                    END,
                    window_start = CASE
                        WHEN rate_limit_counters.window_start < :cutoff THEN :now
                        ELSE rate_limit_counters.window_start
                    END,
                    updated_at = :now
                RETURNING count
                """
            ),
            {"key": key, "now": now, "cutoff": now - CHAT_WINDOW},
        )
    ).scalar_one()
    await db.commit()
    return count <= CHAT_RATE_LIMIT


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.post("/chat/stream")
async def chat_stream(
    payload: ChatStreamRequest,
    admin: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
    llm: LLMProvider | None = Depends(get_chat_llm),
) -> StreamingResponse:
    if not await _check_chat_rate_limit(db, admin.id):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Test chat rate limit exceeded (30/hour)",
        )

    business = await db.get(Business, admin.business_id)
    if business is None:
        raise HTTPException(status_code=404, detail="Business not found")

    if payload.conversation_id is not None:
        conv = await db.get(Conversation, payload.conversation_id)
        if conv is None or not conv.is_test:
            raise HTTPException(status_code=404, detail="Test conversation not found")
        cust = await db.get(Customer, conv.customer_id)
        # Audit-3: sirf APNI test conversation — ek hi business
        # ka staff owner ki test chat nahi khol sakta. Marker
        # test_wa_id(admin.id) hai, cust.wa_id usi se mile.
        if cust is None or cust.business_id != business.id \
                or cust.wa_id != test_wa_id(admin.id):
            raise HTTPException(status_code=404, detail="Test conversation not found")
    else:
        # F-5: test customer ka marker ek hi jagah (services/testchat.py)
        # se aata hai — dashboard ke filters bhi wahi prefix use karte
        # hain, isliye test booking asal numbers me nahi ginti.
        tw = test_wa_id(admin.id)
        cust = (
            await db.execute(
                select(Customer).where(
                    Customer.business_id == business.id,
                    Customer.wa_id == tw,
                )
            )
        ).scalar_one_or_none()
        if cust is None:
            cust = Customer(
                business_id=business.id,
                wa_id=tw,
                name="Admin Test Chat",
            )
            db.add(cust)
            await db.flush()
        conv = Conversation(customer_id=cust.id, status="bot", is_test=True)
        db.add(conv)
        await db.commit()
        await db.refresh(conv)

    conv_id = conv.id
    cust_id = cust.id
    result = await run_agent_turn(
        db,
        business=business,
        customer_id=cust_id,
        conversation_id=conv_id,
        user_message=payload.message,
        llm=llm,
    )

    async def _event_gen() -> AsyncGenerator[str, None]:
        for ev in result.get("tool_events", []):
            yield _sse("tool_call", ev)
        reply_text = result.get("reply", "")
        if reply_text:
            yield _sse("token", {"text": reply_text})
        yield _sse(
            "final",
            {
                "conversation_id": conv_id,
                "reply": reply_text,
                "handoff": result.get("handoff", False),
            },
        )

    return StreamingResponse(_event_gen(), media_type="text/event-stream")
