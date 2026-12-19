"""Vector store knowledge base retrieval with mandatory business_id scope and threshold (TRD §10)."""
from dataclasses import dataclass

from qdrant_client import QdrantClient

from app.providers.embeddings import EmbeddingProvider
from app.providers.vector_store import VectorStore
from app.rag.ingest import _resolve_store, collection_name

DEFAULT_SCORE_THRESHOLD = 0.35


@dataclass(frozen=True)
class RetrievedChunk:
    text: str
    score: float
    source: str
    page: int
    doc_id: int
    chunk_id: int


async def search_kb(
    *,
    qdrant: QdrantClient | VectorStore | None = None,
    embedder: EmbeddingProvider,
    business_id: int,
    query: str,
    limit: int = 4,
    score_threshold: float = DEFAULT_SCORE_THRESHOLD,
) -> list[RetrievedChunk]:
    """Search configured vector store scoped strictly to business_id with score threshold."""
    store = _resolve_store(qdrant)
    col = collection_name(embedder.model_name, embedder.dim)
    vec = (await embedder.embed_texts([query]))[0]
    hits = store.search(
        vec,
        business_id,
        top_k=limit,
        collection_name=col,
        score_threshold=score_threshold,
    )
    return [
        RetrievedChunk(
            text=h.text,
            score=h.score,
            source=h.source,
            page=h.page,
            doc_id=h.doc_id,
            chunk_id=h.chunk_id,
        )
        for h in hits
    ]
