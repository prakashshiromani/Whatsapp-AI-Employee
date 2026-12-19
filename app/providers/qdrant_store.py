"""Qdrant vector store adapter implementing VectorStore (TRD §9, §10)."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    MatchValue,
    PointStruct,
    VectorParams,
)

from app.config import get_settings
from app.providers.vector_store import DEFAULT_VECTOR_COLLECTION, VectorChunk, VectorSearchHit

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.providers.embeddings import EmbeddingProvider


def get_qdrant_client() -> QdrantClient:
    settings = get_settings()
    url = settings.qdrant_url or "http://localhost:6333"
    return QdrantClient(url=url, api_key=settings.qdrant_api_key or None)


class QdrantVectorStore:
    """Local/self-hosted Qdrant implementation of VectorStore."""

    def __init__(self, client: QdrantClient | None = None) -> None:
        self.client = client or get_qdrant_client()

    def _ensure_collection(self, col_name: str, dim: int = 768) -> None:
        existing = {c.name for c in self.client.get_collections().collections}
        if col_name not in existing:
            self.client.create_collection(
                collection_name=col_name,
                vectors_config=VectorParams(size=dim, distance=Distance.COSINE),
            )

    def upsert(
        self,
        chunks: list[VectorChunk],
        *,
        collection_name: str | None = None,
        dim: int = 768,
    ) -> None:
        col = collection_name or DEFAULT_VECTOR_COLLECTION
        self._ensure_collection(col, dim=dim)
        if not chunks:
            return
        points = [
            PointStruct(
                id=c.id,
                vector=c.vector,
                payload={
                    "business_id": c.business_id,
                    "doc_id": c.doc_id,
                    "chunk_id": c.chunk_id,
                    "source": c.source,
                    "page": c.page,
                    "version": c.version,
                    "text": c.text,
                    "flagged_injection": c.flagged_injection,
                },
            )
            for c in chunks
        ]
        self.client.upsert(collection_name=col, points=points)

    def search(
        self,
        query_vector: list[float],
        business_id: int,
        top_k: int = 4,
        *,
        collection_name: str | None = None,
        score_threshold: float = 0.35,
    ) -> list[VectorSearchHit]:
        col = collection_name or DEFAULT_VECTOR_COLLECTION
        existing = {c.name for c in self.client.get_collections().collections}
        if col not in existing:
            return []

        response = self.client.query_points(
            collection_name=col,
            query=query_vector,
            query_filter=Filter(
                must=[FieldCondition(key="business_id", match=MatchValue(value=business_id))]
            ),
            limit=top_k,
            score_threshold=score_threshold,
        )

        results: list[VectorSearchHit] = []
        for pt in response.points:
            payload: dict[str, Any] = pt.payload or {}
            results.append(
                VectorSearchHit(
                    text=str(payload.get("text", "")),
                    score=float(pt.score),
                    source=str(payload.get("source", "unknown")),
                    page=int(payload.get("page", 1)),
                    doc_id=int(payload.get("doc_id", 0)),
                    chunk_id=int(payload.get("chunk_id", 0)),
                )
            )
        return results

    def delete_by_document(
        self,
        document_id: int,
        business_id: int,
        *,
        collection_name: str | None = None,
    ) -> None:
        col = collection_name or DEFAULT_VECTOR_COLLECTION
        existing = {c.name for c in self.client.get_collections().collections}
        if col not in existing:
            return
        self.client.delete(
            collection_name=col,
            points_selector=Filter(
                must=[
                    FieldCondition(key="business_id", match=MatchValue(value=business_id)),
                    FieldCondition(key="doc_id", match=MatchValue(value=document_id)),
                ]
            ),
        )

    async def reindex(
        self,
        db: AsyncSession,
        *,
        embedder: EmbeddingProvider,
        business_id: int | None = None,
    ) -> int:
        from app.rag.reindex import reindex_all_documents

        return await reindex_all_documents(
            db,
            store=self,
            embedder=embedder,
            business_id=business_id,
        )
