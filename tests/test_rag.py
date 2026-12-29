"""M3 RAG + Document Upload + Grounding + Eval tests (real Qdrant Docker + Postgres)."""
import asyncio
import hashlib
import math
import uuid

from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.agents.graph import run_agent_turn
from app.api.admin import get_doc_embedder, get_doc_qdrant
from app.config import get_settings
from app.db.connection import get_db
from app.db.models import Business, Conversation, Customer, Document, RateLimitCounter, Service, ToolCall
from app.db.seed import seed_demo_salon
from app.main import app
from app.providers.llm import LLMResponse, ToolCallRequest
from app.rag.ingest import (
    DocumentValidationError,
    chunk_text,
    collection_name,
    get_qdrant_client,
    index_document_text,
    validate_and_extract_text,
)
from app.rag.reindex import reindex_all_documents
from app.rag.retrieve import search_kb
from evals.run import evaluate_cases, CASES_PATH
import yaml


class _Deterministic768Embedder:
    """Deterministic 768-dim bag-of-words embedder for offline Qdrant integration tests."""

    model_name = "test-gemini-embedding-001"
    dim = 768

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for text in texts:
            vec = [0.0] * self.dim
            for word in text.lower().split():
                idx = int(hashlib.md5(word.encode("utf-8")).hexdigest(), 16) % self.dim
                vec[idx] += 1.0
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            vectors.append([v / norm for v in vec])
        return vectors


class _StaticProvider:
    def __init__(self, responses: list[LLMResponse]) -> None:
        self._responses = list(responses)
        self._idx = 0

    async def generate(self, **kwargs) -> LLMResponse:
        resp = self._responses[min(self._idx, len(self._responses) - 1)]
        self._idx += 1
        return resp


def test_chunking_keeps_price_rows_intact_and_validates_magic_bytes():
    # Magic bytes rejection: .exe disguised as .pdf
    try:
        validate_and_extract_text("fake.pdf", b"MZ\x90\x00not-a-pdf")
        assert False, "Expected DocumentValidationError"
    except DocumentValidationError:
        pass

    # Path traversal sanitized
    name, extracted = validate_and_extract_text("../../faq.txt", b"Sunday closed.\nParking free.")
    assert name == "faq.txt"
    assert "Sunday closed" in extracted

    # Chunking preserves lines & creates overlap
    rows = "\n".join(f"Service {i} | 30 min | INR {100 + i}" for i in range(60))
    chunks = chunk_text(rows, max_chars=400, overlap_chars=80)
    assert len(chunks) > 1
    for c in chunks:
        for line in c.splitlines():
            assert line.startswith("Service ") and "INR " in line

    # Default chunking stays in the 400-600 token band (~1800 chars) with overlap
    long_text = "\n".join(f"Line {i}: salon policy detail number {i} for customers." for i in range(120))
    default_chunks = chunk_text(long_text)
    assert len(default_chunks) > 1
    for c in default_chunks:
        assert len(c) <= 1800 + 80  # max_chars + one line of slack, rows never split
    # Overlap: consecutive chunks share at least one line
    first_lines = set(default_chunks[0].splitlines())
    second_lines = set(default_chunks[1].splitlines())
    assert first_lines & second_lines


def test_qdrant_upload_search_isolation_delete_and_reindex(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "test-jwt-secret-with-at-least-32-characters")
    get_settings.cache_clear()
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    Session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    embedder = _Deterministic768Embedder()
    qdrant = get_qdrant_client()

    async def _prep():
        async with Session() as s:
            info = await seed_demo_salon(s)
            await s.execute(delete(RateLimitCounter).where(RateLimitCounter.key.like("login_ip:%")))
            await s.execute(delete(RateLimitCounter).where(RateLimitCounter.key.like("doc_upload:%")))
            await s.commit()
            return info["business_id"]

    biz_id = asyncio.run(_prep())

    async def _override_get_db():
        async with Session() as s:
            yield s

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_doc_qdrant] = lambda: qdrant
    app.dependency_overrides[get_doc_embedder] = lambda: embedder

    doc_id = None
    try:
        with TestClient(app) as client:
            token = client.post(
                "/auth/login",
                json={"username": "owner", "password": "demo-admin-pass-change-me"},
            ).json()["access_token"]
            headers = {"Authorization": f"Bearer {token}"}

            # Upload valid FAQ txt
            content = b"Glow Studio Salon Timing: Monday to Saturday 10 AM to 7 PM.\nSunday closed.\nFree car parking available."
            up = client.post(
                "/admin/documents",
                headers=headers,
                files={"file": ("salon_policy.txt", content, "text/plain")},
                data={"kind": "policy"},
            )
            assert up.status_code == 201
            doc_data = up.json()
            doc_id = doc_data["id"]
            assert doc_data["status"] == "indexed"
            assert doc_data["chunks"] >= 1

            # Verify collection name kb__{model}__768 exists in live Qdrant
            col = collection_name(embedder.model_name, 768)
            assert col in {c.name for c in qdrant.get_collections().collections}

            # Search with matching business_id returns chunk
            async def _search(biz_id: int, q: str):
                # db= ke saath: sirf indexed doc ke chunk aayein —
                # superseded/orphan vector purana jawab na de.
                async with Session() as s:
                    return await search_kb(
                        qdrant=qdrant,
                        embedder=embedder,
                        business_id=biz_id,
                        query=q,
                        score_threshold=0.1,
                        db=s,
                    )

            hits = asyncio.run(_search(biz_id, "Sunday closed parking"))
            assert len(hits) >= 1
            assert hits[0].source == "salon_policy.txt"

            # Search with different business_id=999 returns empty (tenant isolation!)
            other_hits = asyncio.run(_search(999, "Sunday closed parking"))
            assert other_hits == []

            # Delete document -> vectors removed from Qdrant
            del_res = client.delete(f"/admin/documents/{doc_id}", headers=headers)
            assert del_res.status_code == 200
            after_del = asyncio.run(_search(biz_id, "Sunday closed parking"))
            assert all(h.doc_id != doc_id for h in after_del)

        # Verify reindex_all_documents rebuilds vectors from Postgres
        async def _verify_reindex():
            async with Session() as s:
                count = await reindex_all_documents(s, qdrant=qdrant, embedder=embedder, business_id=biz_id)
                assert count >= 1

        asyncio.run(_verify_reindex())
    finally:
        app.dependency_overrides.clear()
        if doc_id is not None:
            async def _cleanup():
                async with Session() as s:
                    d = await s.get(Document, doc_id)
                    if d:
                        await s.delete(d)
                        await s.commit()
            asyncio.run(_cleanup())
        asyncio.run(engine.dispose())
        get_settings.cache_clear()


def test_price_truth_is_services_table_and_unknown_price_triggers_handoff():
    async def _run():
        engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
        Session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
        cust_id = None
        try:
            async with Session() as s:
                await seed_demo_salon(s)
                biz = (
                    await s.execute(
                        select(Business).where(Business.wa_phone_number_id == "demo_salon_phone_id")
                    )
                ).scalar_one()
                cust = Customer(business_id=biz.id, wa_id=f"m3_prc_{uuid.uuid4().hex[:8]}", name="Price Test")
                s.add(cust)
                await s.flush()
                cust_id = cust.id
                conv = Conversation(customer_id=cust.id, status="bot", is_test=True)
                s.add(conv)
                await s.commit()
                await s.refresh(conv)

                # Agent tries to invent price 9999 for bridal makeup -> grounding blocks + handoff!
                llm = _StaticProvider(
                    [
                        LLMResponse(
                            text="",
                            tool_calls=[ToolCallRequest(name="get_live_prices", arguments={})],
                            provider="fake",
                            model="fake",
                        ),
                        LLMResponse(
                            text="Bridal makeup ₹9999 hai.",
                            provider="fake",
                            model="fake",
                        ),
                    ]
                )
                res = await run_agent_turn(
                    s,
                    business=biz,
                    customer_id=cust.id,
                    conversation_id=conv.id,
                    user_message="Bridal makeup ka price kya hai?",
                    llm=llm,
                    use_postgres_checkpointer=False,
                )
                assert res["handoff"] is True
                assert "9999" not in res["reply"]
        finally:
            if cust_id is not None:
                async with Session() as s:
                    c = await s.get(Customer, cust_id)
                    if c:
                        await s.delete(c)
                        await s.commit()
            await engine.dispose()

    asyncio.run(_run())


def test_old_pdf_price_loses_to_services_table_and_kb_source_stays_server_side():
    """M3: KB me purani price (300) ho, services table 500 — jawab 500 hi jayega.

    M6 Fix 2 ke baad known-service price sawal deterministic guard se
    services table se seedha jawab pata hai — LLM KB wali purani price
    bol hi nahi sakta. Price-guard block ki unit coverage
    test_m6_list_slots::test_bold_numbers_grounding_and_price_guard me hai.
    KB source customer ke jawab me nahi jayega (user ka faisla 2026-12-19) —
    source sirf server-side tool_calls audit me record hoga.
    """
    from app.rag.ingest import collection_name as _col_name
    from app.rag.ingest import delete_document_vectors

    async def _run():
        engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
        Session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
        embedder = _Deterministic768Embedder()
        qdrant = get_qdrant_client()
        cust_ids: list[int] = []
        conv_ids: list[int] = []
        old_doc_id = faq_doc_id = None
        try:
            async with Session() as s:
                info = await seed_demo_salon(s)
                biz = await s.get(Business, info["business_id"])

                # Asal Document row (status=indexed) ke saath KB me
                # daalo: search_kb ka DB filter bina-row wale orphan
                # vector ko superseded maan kar kaat deta hai (purana
                # FAQ jawab na aaye, yehi suraksha hai) — isliye
                # nakli doc_id 99001/99002 ab nahi chalenge.
                async def _indexed_doc(filename, kind, text):
                    await s.execute(delete(Document).where(
                        Document.business_id == biz.id,
                        Document.filename == filename))
                    doc = Document(
                        business_id=biz.id, filename=filename,
                        kind=kind, content=text,
                        sha256=hashlib.sha256(
                            text.encode("utf-8")).hexdigest(),
                        size_bytes=len(text.encode("utf-8")),
                        chunk_count=1, status="indexed", version=1,
                        embedding_model=embedder.model_name)
                    s.add(doc)
                    await s.commit()
                    await s.refresh(doc)
                    await index_document_text(
                        qdrant=qdrant, embedder=embedder,
                        business_id=biz.id, doc_id=doc.id,
                        source=filename, version=1, text=text)
                    return doc.id

                # Purani price list KB me daalo (services table Haircut = 500)
                old_doc_id = await _indexed_doc(
                    "purani_price_list.txt", "price_list",
                    "Purani price list 2024: Haircut 300 rupaye, Beard 150 rupaye.")
                faq_doc_id = await _indexed_doc(
                    "salon_faq.txt", "faq",
                    "Glow Studio Salon Timing Monday Saturday Sunday closed Parking free available")

                async def _turn(message: str, scripted: list[LLMResponse]):
                    cust = Customer(
                        business_id=biz.id,
                        wa_id=f"m3_old_{uuid.uuid4().hex[:8]}",
                        name="Old Price Test",
                    )
                    s.add(cust)
                    await s.flush()
                    cust_ids.append(cust.id)
                    conv = Conversation(customer_id=cust.id, status="bot", is_test=True)
                    s.add(conv)
                    await s.commit()
                    await s.refresh(conv)
                    conv_ids.append(conv.id)
                    return await run_agent_turn(
                        s,
                        business=biz,
                        customer_id=cust.id,
                        conversation_id=conv.id,
                        user_message=message,
                        llm=_StaticProvider(scripted),
                        use_postgres_checkpointer=False,
                        qdrant=qdrant,
                        embedder=embedder,
                    )

                # A) Table jeete: KB 300 ke baad bhi jawab live price 500
                res_a = await _turn(
                    "Haircut ka price kya hai?",
                    [
                        LLMResponse(
                            text="",
                            tool_calls=[ToolCallRequest(name="search_kb", arguments={"query": "Haircut price"})],
                            provider="fake",
                            model="fake",
                        ),
                        LLMResponse(
                            text="",
                            tool_calls=[ToolCallRequest(name="get_live_prices", arguments={})],
                            provider="fake",
                            model="fake",
                        ),
                        LLMResponse(text="Haircut ka price ₹500 hai.", provider="fake", model="fake"),
                    ],
                )
                assert res_a["handoff"] is False
                assert "500" in res_a["reply"]
                assert "300" not in res_a["reply"]

                # B) LLM KB wali purani price (300) bolna chahe to bhi
                # deterministic guard pehle hi table ka 500 de deta hai —
                # purani price customer tak jati hi nahi, handoff ki
                # zaroorat nahi. (Price-guard block ki unit coverage:
                # test_m6_list_slots::test_bold_numbers_grounding_and_price_guard)
                res_b = await _turn(
                    "Haircut ka price kya hai?",
                    [
                        LLMResponse(
                            text="",
                            tool_calls=[ToolCallRequest(name="search_kb", arguments={"query": "Haircut price"})],
                            provider="fake",
                            model="fake",
                        ),
                        LLMResponse(text="Haircut 300 rupaye hai.", provider="fake", model="fake"),
                    ],
                )
                assert res_b["handoff"] is False
                assert "500" in res_b["reply"]
                assert "300" not in res_b["reply"]

                # C) KB source customer ke jawab me NAHI, sirf server-side audit me
                res_c = await _turn(
                    "Sunday ko salon khula rehta hai?",
                    [
                        LLMResponse(
                            text="",
                            tool_calls=[ToolCallRequest(name="search_kb", arguments={"query": "Sunday closed"})],
                            provider="fake",
                            model="fake",
                        ),
                        LLMResponse(text="Sunday ko salon band rehta hai.", provider="fake", model="fake"),
                    ],
                )
                assert res_c["handoff"] is False
                assert "(Source:" not in res_c["reply"]
                assert "salon_faq.txt" not in res_c["reply"]
                # Source tool_calls audit me record hai (server-side proof)
                audit_rows = (
                    await s.execute(
                        select(ToolCall)
                        .where(
                            ToolCall.conversation_id == conv_ids[-1],
                            ToolCall.tool_name == "search_kb",
                        )
                        .order_by(ToolCall.id.desc())
                    )
                ).scalars().all()
                assert audit_rows, "search_kb audit row missing"
                assert "salon_faq.txt" in audit_rows[0].output_summary
        finally:
            col = _col_name(embedder.model_name, embedder.dim)
            async with Session() as s:
                info = await seed_demo_salon(s)
                for did in (old_doc_id, faq_doc_id):
                    if did is None:
                        continue
                    delete_document_vectors(
                        qdrant, col_name=col, business_id=info["business_id"], doc_id=did
                    )
                    row = await s.get(Document, did)
                    if row is not None:
                        await s.delete(row)
                for cid in cust_ids:
                    c = await s.get(Customer, cid)
                    if c:
                        await s.delete(c)
                await s.commit()
            await engine.dispose()

    asyncio.run(_run())


def test_50_eval_cases_pass():
    # Cases kul 56: 51 single-turn (input wale) + 5 multi-turn
    # (turns wale, testmatrix pack). Routing gate single-turn
    # cases ka hai — multi-turn run_answer.py chalata hai.
    cases = yaml.safe_load(CASES_PATH.read_text(encoding="utf-8"))
    assert len(cases) == 56
    single = [c for c in cases if "input" in c]
    assert len(single) == 51
    report = evaluate_cases(single)
    assert report["passed"] == 51
    assert report["total"] == 51
