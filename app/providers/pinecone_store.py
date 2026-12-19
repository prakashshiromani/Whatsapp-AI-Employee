"""Pinecone SDK v11 vector store adapter implementing VectorStore (TRD §9, §10)."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pinecone import Pinecone

from app.config import get_settings
from app.providers.vector_store import DEFAULT_VECTOR_COLLECTION, VectorChunk, VectorSearchHit

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.providers.embeddings import EmbeddingProvider

MAX_METADATA_TEXT_BYTES = 35000  # Keep total per-record metadata safely under Pinecone's 40 KB limit


def _truncate_utf8(text: str, max_bytes: int) -> str:
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    return encoded[:max_bytes].decode("utf-8", errors="ignore")


class PineconeVectorStore:
    """Pinecone Serverless (SDK v11 schema-style) implementation of VectorStore."""

    def __init__(
        self,
        client: Any | None = None,
        *,
        index_name: str | None = None,
        dim: int = 768,
    ) -> None:
        settings = get_settings()
        self.client = client or Pinecone(api_key=settings.pinecone_api_key)
        self.index_name = index_name or settings.pinecone_index or DEFAULT_VECTOR_COLLECTION
        self.dim = dim

    def _ensure_index(self, name: str, dim: int = 768) -> None:
        if not self.client.has_index(name):
            self.client.indexes.create(
                name=name,
                schema={
                    "fields": {
                        "values": {
                            "type": "dense_vector",
                            "dimension": dim,
                            "metric": "cosine",
                        }
                    }
                },
                deployment={
                    "deployment_type": "managed",
                    "cloud": "aws",
                    "region": "us-east-1",
                },
            )

    def _get_index(self, name: str) -> Any:
        return self.client.Index(name)

    def upsert(
        self,
        chunks: list[VectorChunk],
        *,
        collection_name: str | None = None,
        dim: int = 768,
    ) -> None:
        idx_name = self.index_name
        self._ensure_index(idx_name, dim=dim or self.dim)
        if not chunks:
            return

        index = self._get_index(idx_name)
        by_ns: dict[str, list[dict[str, Any]]] = {}
        for c in chunks:
            ns = str(c.business_id)
            by_ns.setdefault(ns, []).append(
                {
                    "id": c.id,
                    "values": c.vector,
                    "metadata": {
                        "business_id": c.business_id,
                        "doc_id": c.doc_id,
                        "chunk_id": c.chunk_id,
                        "source": c.source,
                        "page": c.page,
                        "version": c.version,
                        "text": _truncate_utf8(c.text, MAX_METADATA_TEXT_BYTES),
                    },
                }
            )
        for ns, vectors in by_ns.items():
            index.upsert(vectors=vectors, namespace=ns)

    def search(
        self,
        query_vector: list[float],
        business_id: int,
        top_k: int = 4,
        *,
        collection_name: str | None = None,
        score_threshold: float = 0.35,
    ) -> list[VectorSearchHit]:
        idx_name = self.index_name
        if not self.client.has_index(idx_name):
            return []

        index = self._get_index(idx_name)
        resp = index.query(
            vector=query_vector,
            top_k=top_k,
            namespace=str(business_id),
            include_metadata=True,
        )
        matches = getattr(resp, "matches", None)
        if matches is None and isinstance(resp, dict):
            matches = resp.get("matches", [])

        hits: list[VectorSearchHit] = []
        for m in matches or []:
            score = float(getattr(m, "score", None) if not isinstance(m, dict) else m.get("score", 0.0))
            if score < score_threshold:
                continue
            md = getattr(m, "metadata", None) if not isinstance(m, dict) else m.get("metadata", {})
            md = md or {}
            hits.append(
                VectorSearchHit(
                    text=str(md.get("text", "")),
                    score=score,
                    source=str(md.get("source", "unknown")),
                    page=int(md.get("page", 1)),
                    doc_id=int(md.get("doc_id", 0)),
                    chunk_id=int(md.get("chunk_id", 0)),
                )
            )
        return hits

    def delete_by_document(
        self,
        document_id: int,
        business_id: int,
        *,
        collection_name: str | None = None,
    ) -> None:
        idx_name = self.index_name
        if not self.client.has_index(idx_name):
            return
        index = self._get_index(idx_name)
        index.delete(
            filter={"doc_id": {"$eq": document_id}},
            namespace=str(business_id),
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
