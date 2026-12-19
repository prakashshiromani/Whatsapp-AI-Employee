"""Vector store provider abstraction (TRD §9, §10): Qdrant (local) | Pinecone (cloud)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from app.config import get_settings

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.providers.embeddings import EmbeddingProvider

DEFAULT_VECTOR_COLLECTION = "kb__gemini-embedding-001__768"


@dataclass(frozen=True)
class VectorChunk:
    id: str
    vector: list[float]
    business_id: int
    doc_id: int
    chunk_id: int
    source: str
    page: int
    version: int
    text: str
    flagged_injection: bool = False


@dataclass(frozen=True)
class VectorSearchHit:
    text: str
    score: float
    source: str
    page: int
    doc_id: int
    chunk_id: int


@runtime_checkable
class VectorStore(Protocol):
    def upsert(
        self,
        chunks: list[VectorChunk],
        *,
        collection_name: str | None = None,
        dim: int = 768,
    ) -> None: ...

    def search(
        self,
        query_vector: list[float],
        business_id: int,
        top_k: int = 4,
        *,
        collection_name: str | None = None,
        score_threshold: float = 0.35,
    ) -> list[VectorSearchHit]: ...

    def delete_by_document(
        self,
        document_id: int,
        business_id: int,
        *,
        collection_name: str | None = None,
    ) -> None: ...

    async def reindex(
        self,
        db: AsyncSession,
        *,
        embedder: EmbeddingProvider,
        business_id: int | None = None,
    ) -> int: ...


def get_vector_store(provider: str | None = None) -> VectorStore:
    """Return configured VectorStore adapter ('qdrant' default or 'pinecone')."""
    selected = (provider or get_settings().vector_store or "qdrant").strip().lower()
    if selected == "pinecone":
        from app.providers.pinecone_store import PineconeVectorStore

        return PineconeVectorStore()
    if selected == "qdrant":
        from app.providers.qdrant_store import QdrantVectorStore

        return QdrantVectorStore()
    raise ValueError(f"Unsupported VECTOR_STORE provider: {selected}")
