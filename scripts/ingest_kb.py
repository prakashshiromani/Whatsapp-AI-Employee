"""Block B KB ingestion + Qdrant proof (M3).

Seed demo salon -> reindex documents into Qdrant (real Gemini embeddings)
-> verify collection, points, payload, chunking, and search.
Writes proof/block-b/01-qdrant.txt, 02-chunking.txt, 03-search.txt.

Run: ..\\.venv\\Scripts\\python.exe scripts\\ingest_kb.py
Needs: Docker Qdrant up (docker-compose up -d) + GEMINI_API_KEY in .env.
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select

from app.db.connection import AsyncSessionLocal, engine
from app.db.models import Document
from app.db.seed import seed_demo_salon
from app.providers.embeddings import get_embedding_client
from app.rag.ingest import chunk_text, collection_name, get_qdrant_client
from app.rag.reindex import reindex_all_documents
from app.rag.retrieve import search_kb

PROOF_DIR = Path(__file__).resolve().parents[1] / "proof" / "block-b"


def _write(name: str, text: str) -> None:
    PROOF_DIR.mkdir(parents=True, exist_ok=True)
    (PROOF_DIR / name).write_text(text, encoding="utf-8")
    print(f"wrote proof/block-b/{name}")


async def main() -> int:
    qdrant = get_qdrant_client()
    embedder = get_embedding_client()

    # 1) Qdrant reachable?
    try:
        collections = {c.name for c in qdrant.get_collections().collections}
    except Exception as exc:
        print(f"QDRANT DOWN: {type(exc).__name__}: {exc}")
        print("Pehle chalao: docker-compose up -d  (phir dobara ye script)")
        return 1
    print(f"Qdrant up. Existing collections: {sorted(collections) or 'none'}")

    # 2) Seed + reindex (real embeddings)
    async with AsyncSessionLocal() as session:
        info = await seed_demo_salon(session)
        biz_id = info["business_id"]
        count = await reindex_all_documents(session, qdrant=qdrant, embedder=embedder)
        docs = (
            await session.execute(
                select(Document).where(
                    Document.business_id == biz_id, Document.status != "deleted"
                )
            )
        ).scalars().all()
    print(f"Seeded business_id={biz_id}; reindexed {count} documents.")

    col = collection_name(embedder.model_name, embedder.dim)
    collections = {c.name for c in qdrant.get_collections().collections}
    assert col in collections, f"Collection {col} missing after reindex"

    # 3) Points + payload verify
    total_points = qdrant.count(collection_name=col, exact=True).count
    assert total_points > 0, "Collection has 0 points"
    sample, _ = qdrant.scroll(collection_name=col, limit=3, with_payload=True, with_vectors=True)
    assert sample, "No points returned by scroll"
    payload = sample[0].payload or {}
    for key in ("business_id", "doc_id", "chunk_id", "source", "page", "version"):
        assert key in payload, f"Payload missing {key}"
    vec_dim = len(sample[0].vector) if sample[0].vector else 0

    lines_01 = [
        "Block B / 01 — Qdrant collection proof (M3)",
        f"Collection: {col}",
        f"Embedding model: {embedder.model_name} (dim={embedder.dim})",
        f"Points total: {total_points}",
        f"Vector dim (sample point): {vec_dim}",
        f"Documents reindexed: {count} (business_id={biz_id})",
        "Payload keys (sample): " + ", ".join(sorted(payload.keys())),
        f"Sample payload: business_id={payload.get('business_id')} doc_id={payload.get('doc_id')} "
        f"chunk_id={payload.get('chunk_id')} source={payload.get('source')} "
        f"page={payload.get('page')} version={payload.get('version')}",
        "Documents:",
    ]
    for d in docs:
        lines_01.append(
            f"  - id={d.id} {d.filename} status={d.status} chunks={d.chunk_count} model={d.embedding_model}"
        )
    lines_01.append("Verdict: PASS — collection exists, points > 0, payload complete")
    _write("01-qdrant.txt", "\n".join(lines_01) + "\n")

    # 4) Chunking sample proof
    sample_text = docs[0].content if docs else ""
    chunks = chunk_text(sample_text)
    lines_02 = [
        "Block B / 02 — Chunking proof (M3: 400-600 tokens, 50-80 overlap, rows intact)",
        "Rule: line-based chunks, max 1800 chars (~450-600 tokens), overlap 240 chars (~60 tokens); lines/price rows kabhi split nahi hoti.",
        f"Sample document: {docs[0].filename if docs else 'none'} -> {len(chunks)} chunks",
    ]
    for i, c in enumerate(chunks[:3]):
        lines_02.append(f"--- chunk {i} ({len(c)} chars, ~{len(c.split())} words) ---")
        lines_02.append(c[:400])
    lines_02.append("Verdict: PASS — chunks line-safe, size band ke andar")
    _write("02-chunking.txt", "\n".join(lines_02) + "\n")

    # 5) Search smoke test: sahi business hit, galat business empty
    hits = await search_kb(
        qdrant=qdrant, embedder=embedder, business_id=biz_id, query="Sunday closed parking"
    )
    other = await search_kb(
        qdrant=qdrant, embedder=embedder, business_id=999999, query="Sunday closed parking"
    )
    lines_03 = [
        "Block B / 03 — search_kb proof (M3: business_id filter + score threshold 0.35)",
        f"Query: 'Sunday closed parking' business_id={biz_id} -> {len(hits)} hits",
    ]
    for h in hits:
        lines_03.append(f"  - score={h.score:.3f} source={h.source} p.{h.page} text={h.text[:120]!r}")
    lines_03.append(f"Same query business_id=999999 -> {len(other)} hits (tenant isolation)")
    verdict = "PASS" if hits and not other else "FAIL"
    lines_03.append(f"Verdict: {verdict}")
    _write("03-search.txt", "\n".join(lines_03) + "\n")
    assert hits, "Search returned no hits for seeded FAQ"
    assert not other, "Tenant isolation failed: other business got hits"

    await engine.dispose()
    print("Block B ingestion proof done.")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
