"""Step 5 Degrade Test: when vector store is unreachable, RAG fails safe while booking & prices work."""
from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.agents.graph import run_agent_turn
from app.config import get_settings
from app.db.models import Appointment, Business, Customer, Service, Staff
from app.db.seed import seed_demo_salon
from app.providers.llm import LLMResponse, ToolCallRequest
from app.providers.vector_store import VectorChunk

IST = ZoneInfo("Asia/Kolkata")


class _DownVectorStore:
    def upsert(self, chunks: list[VectorChunk], *, collection_name: str | None = None, dim: int = 768) -> None:
        raise ConnectionError("Vector store unreachable")

    def search(self, query_vector: list[float], business_id: int, top_k: int = 4, **kwargs):
        raise ConnectionError("Vector store unreachable")

    def delete_by_document(self, document_id: int, business_id: int, **kwargs) -> None:
        raise ConnectionError("Vector store unreachable")

    async def reindex(self, db, *, embedder, business_id=None) -> int:
        raise ConnectionError("Vector store unreachable")


class _DummyEmbedder:
    model_name = "gemini-embedding-001"
    dim = 768

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        return [[0.1] * 768 for _ in texts]


class _FakeLLM:
    def __init__(self, responses: list[LLMResponse]) -> None:
        self._responses = list(responses)
        self._idx = 0

    async def generate(self, **kwargs) -> LLMResponse:
        r = self._responses[min(self._idx, len(self._responses) - 1)]
        self._idx += 1
        return r


def test_vector_store_down_rag_fails_safe_while_booking_and_prices_work(monkeypatch):
    import app.agents.graph as graph_mod
    import app.tools.registry as reg
    from langgraph.checkpoint.memory import MemorySaver

    shared_saver = MemorySaver()
    monkeypatch.setattr(graph_mod, "MemorySaver", lambda: shared_saver)
    monkeypatch.setattr(reg, "get_vector_store", lambda provider=None: _DownVectorStore())
    monkeypatch.setattr(reg, "get_embedding_client", lambda: _DummyEmbedder())

    async def _run() -> None:
        settings = get_settings()
        engine = create_async_engine(settings.database_url, poolclass=NullPool)
        Session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        cust_id = None
        try:
            async with Session() as s:
                await seed_demo_salon(s)
                # 21 Dec degradefix: demo business ko uski seed key se
                # chuno. limit(1) koi bhi pehli business utha leta tha —
                # dashboard tests ki banayi test-business pehle aa jaye
                # to us par "Haircut" nahi milta aur scalar_one gir
                # jata tha (NoResultFound, suite order par nirbhar).
                biz = (
                    await s.execute(
                        select(Business).where(
                            Business.wa_phone_number_id == "demo_salon_phone_id"
                        )
                    )
                ).scalar_one()
                svc = (
                    await s.execute(select(Service).where(Service.business_id == biz.id, Service.name == "Haircut"))
                ).scalar_one()
                staff = (await s.execute(select(Staff).where(Staff.business_id == biz.id).limit(1))).scalar_one()

                from app.db.models import Conversation

                cust = Customer(business_id=biz.id, wa_id=f"degrade_{uuid.uuid4().hex[:8]}", name="Degrade Test")
                s.add(cust)
                await s.flush()
                cust_id = cust.id
                convo = Conversation(customer_id=cust.id, status="bot")
                s.add(convo)
                await s.commit()

                # (a) RAG question when vector store is down -> safe fallback/handoff
                rag_llm = _FakeLLM(
                    [
                        LLMResponse(
                            text="",
                            tool_calls=[ToolCallRequest(name="search_kb", arguments={"query": "parking policy"})],
                            provider="fake",
                            model="fake",
                        ),
                        LLMResponse(
                            text="",
                            tool_calls=[
                                ToolCallRequest(
                                    name="request_handoff",
                                    arguments={"reason": "provider_fail", "summary": "Vector store down"},
                                )
                            ],
                            provider="fake",
                            model="fake",
                        ),
                        LLMResponse(
                            text="Hamari team aapko jald hi parking policy ke baare me batayegi.",
                            provider="fake",
                            model="fake",
                        ),
                    ]
                )
                rag_res = await run_agent_turn(
                    s,
                    business=biz,
                    customer_id=cust.id,
                    conversation_id=convo.id,
                    user_message="Parking policy kya hai?",
                    llm=rag_llm,
                    use_postgres_checkpointer=False,
                )
                assert rag_res["handoff"] is True
                rag_tools = [e["tool"] for e in rag_res["tool_events"]]
                assert "search_kb" in rag_tools
                assert "request_handoff" in rag_tools

                # Reset conversation back to bot for booking & price checks
                convo.status = "bot"
                await s.commit()

                # (b) Price answer still comes from services table
                price_llm = _FakeLLM(
                    [
                        LLMResponse(
                            text="",
                            tool_calls=[ToolCallRequest(name="get_live_prices", arguments={})],
                            provider="fake",
                            model="fake",
                        ),
                        LLMResponse(
                            text=f"Haircut ka price ₹{int(svc.price_inr)} hai.",
                            provider="fake",
                            model="fake",
                        ),
                    ]
                )
                price_res = await run_agent_turn(
                    s,
                    business=biz,
                    customer_id=cust.id,
                    conversation_id=convo.id,
                    user_message="Haircut ka price kya hai?",
                    llm=price_llm,
                    use_postgres_checkpointer=False,
                )
                assert str(int(svc.price_inr)) in price_res["reply"]
                assert price_res["handoff"] is False
                # M6 Fix 2: known-service price jawab deterministic guard
                # se services table se aata hai — get_live_prices tool
                # call nahi hota, isliye vector store down hone par bhi
                # price sahi milta hai.
                price_tools = [e["tool"] for e in price_res["tool_events"]]
                assert "get_live_prices" not in price_tools

                # (c) Booking flow still completes end-to-end
                now_ist = datetime(2030, 2, 4, 10, 0, tzinfo=IST)  # Monday
                slot_dt = (now_ist + timedelta(days=1)).replace(hour=14, minute=0)
                booking_llm = _FakeLLM(
                    [
                        LLMResponse(
                            text="",
                            tool_calls=[
                                ToolCallRequest(
                                    name="book_appointment",
                                    arguments={
                                        "service_id": svc.id,
                                        "staff_id": staff.id,
                                        "starts_at": slot_dt.isoformat(),
                                        "idempotency_key": f"degrade-book-{uuid.uuid4().hex}",
                                    },
                                )
                            ],
                            provider="fake",
                            model="fake",
                        ),
                    ]
                )
                t1 = await run_agent_turn(
                    s,
                    business=biz,
                    customer_id=cust.id,
                    conversation_id=convo.id,
                    user_message="kal 2 baje haircut book kar do",
                    llm=booking_llm,
                    use_postgres_checkpointer=False,
                    now=now_ist,
                )
                assert "confirm" in t1["reply"].lower()

                t2 = await run_agent_turn(
                    s,
                    business=biz,
                    customer_id=cust.id,
                    conversation_id=convo.id,
                    user_message="Haan",
                    llm=booking_llm,
                    use_postgres_checkpointer=False,
                    now=now_ist,
                )
                assert "confirm ho gayi" in t2["reply"].lower()
                appts = (
                    await s.execute(select(Appointment).where(Appointment.customer_id == cust.id))
                ).scalars().all()
                assert len(appts) == 1
                assert appts[0].status == "confirmed"
        finally:
            if cust_id is not None:
                async with Session() as s:
                    c = await s.get(Customer, cust_id)
                    if c:
                        await s.delete(c)
                        await s.commit()
            await engine.dispose()

    asyncio.run(_run())
