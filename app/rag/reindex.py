"""Reindex selected vector store (qdrant or pinecone) from Postgres documents table (TRD §10).

Audit3 hissa D — reindex draft band: pehle status != deleted wale
SARE doc index ho jate the, matlab price_list draft (owner ke
Confirm ka intezaar) aur superseded/failed doc bhi vector me
chale jate the. Confirm se pehle naya price bot bol sakta tha.
Ab sirf status == indexed doc reindex hoga; draft/failed/
superseded/deleted/pending kabhi nahi.
"""
import argparse
import asyncio

from qdrant_client import QdrantClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.connection import AsyncSessionLocal, engine
from app.db.models import Document
from app.providers.embeddings import EmbeddingProvider, get_embedding_client
from app.providers.vector_store import VectorStore, get_vector_store
from app.rag.ingest import _resolve_store, index_document_text


def reindex_eligible(status: str, kind: str) -> bool:
    """Pure faisla: sirf indexed doc. price_list indexed ka matlab
    draft confirm ho gaya hai, par uske vector bante hi nahi
    (price truth services table hai) — isliye kind bhi band."""
    return status == "indexed" and kind != "price_list"


async def reindex_all_documents(
    db: AsyncSession,
    *,
    qdrant: QdrantClient | None = None,
    store: VectorStore | None = None,
    embedder: EmbeddingProvider,
    business_id: int | None = None,
) -> int:
    """Rebuild configured vector store index for indexed documents in Postgres."""
    target_store = store or _resolve_store(qdrant)
    stmt = select(Document).where(
        Document.status == "indexed",
        Document.kind != "price_list",
    )
    if business_id is not None:
        stmt = stmt.where(Document.business_id == business_id)
    docs = (await db.execute(stmt.order_by(Document.id))).scalars().all()

    indexed_count = 0
    for doc in docs:
        if not reindex_eligible(doc.status, doc.kind):
            continue
        res = await index_document_text(
            qdrant=target_store,
            embedder=embedder,
            business_id=doc.business_id,
            doc_id=doc.id,
            source=doc.filename,
            version=doc.version,
            text=doc.content,
        )
        doc.chunk_count = res.chunk_count
        doc.status = "indexed"
        doc.embedding_model = embedder.model_name
        indexed_count += 1

    await db.commit()
    return indexed_count


async def _main(provider: str | None = None, business_id: int | None = None) -> None:
    store = get_vector_store(provider)
    embedder = get_embedding_client()
    async with AsyncSessionLocal() as session:
        count = await store.reindex(session, embedder=embedder, business_id=business_id)
        print(f"Reindexed {count} documents using provider={type(store).__name__}.")
    await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Reindex KB documents from Postgres.")
    parser.add_argument(
        "--provider",
        choices=["qdrant", "pinecone"],
        default=None,
        help="Vector store provider (defaults to VECTOR_STORE env var).",
    )
    parser.add_argument(
        "--business-id",
        type=int,
        default=None,
        help="Optional business_id to reindex.",
    )
    args = parser.parse_args()
    asyncio.run(_main(provider=args.provider, business_id=args.business_id))
