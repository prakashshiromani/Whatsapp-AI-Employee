"""Vector store knowledge base retrieval with mandatory business_id scope and threshold (TRD §10).

Step 7 hybrid: vector store se chauda pool (limit x POOL_MULTIPLIER) aata
hai, phir app/rag/hybrid_core.py ka BM25 keyword score vector score ke
saath milkar kram tay karta hai. Threshold aur business_id scope bilkul
waisa hi hai jaisa vector-only me tha — keyword kisi below-threshold ya
doosre business ke chunk ko andar nahi la sakta (hybrid_core ke niyam
dekho). Price/policy web se kabhi nahi aati; ye sirf KB chunks rank karta
hai, price ka sach services table hi rehta hai.
"""
from dataclasses import dataclass

from qdrant_client import QdrantClient

from app.providers.embeddings import EmbeddingProvider
from app.providers.vector_store import VectorStore
from app.rag.hybrid_core import HybridCandidate, hybrid_rank
from app.rag.ingest import _resolve_store, collection_name

DEFAULT_SCORE_THRESHOLD = 0.35
# Rerank ke liye pool: top-limit se zyada candidate, taaki exact-shabd wala
# chunk jo vector kram me 5th-8th par tha, keyword se upar aa sake.
POOL_MULTIPLIER = 3


@dataclass(frozen=True)
class RetrievedChunk:
    text: str
    # score = vector score hi rehta hai (threshold/grounding ka matlab
    # na badle); hybrid final_score alag field me hai, sirf jaankari ke liye.
    score: float
    source: str
    page: int
    doc_id: int
    chunk_id: int
    business_id: int = 0
    final_score: float = 0.0


async def search_kb(
    *,
    qdrant: QdrantClient | VectorStore | None = None,
    embedder: EmbeddingProvider,
    business_id: int,
    query: str,
    limit: int = 4,
    score_threshold: float = DEFAULT_SCORE_THRESHOLD,
) -> list[RetrievedChunk]:
    """Search configured vector store scoped strictly to business_id with score threshold.

    Vector pool chauda aata hai, hybrid_rank kram tay karke top-limit deta
    hai. Grounding check aage jaisa tha waisa hi chalta hai — chunk wahi
    hain jo threshold paar karte hain, sirf kram behtar hai.
    """
    store = _resolve_store(qdrant)
    col = collection_name(embedder.model_name, embedder.dim)
    vec = (await embedder.embed_texts([query]))[0]
    hits = store.search(
        vec,
        business_id,
        top_k=max(limit * POOL_MULTIPLIER, limit),
        collection_name=col,
        score_threshold=score_threshold,
    )
    by_chunk_id = {h.chunk_id: h for h in hits}
    ranked = hybrid_rank(
        query,
        [
            HybridCandidate(
                chunk_id=h.chunk_id,
                # Vector store pehle hi business_id scope se laaya hai;
                # hit par apna business_id field nahi hai, isliye wahi
                # scope yahan bandha jata hai jo maanga gaya tha.
                business_id=business_id,
                text=h.text,
                vector_score=h.score,
            )
            for h in hits
        ],
        business_id=business_id,
        limit=limit,
        score_threshold=score_threshold,
    )
    return [
        RetrievedChunk(
            text=r.text,
            score=r.vector_score,
            source=by_chunk_id[r.chunk_id].source,
            page=by_chunk_id[r.chunk_id].page,
            doc_id=by_chunk_id[r.chunk_id].doc_id,
            chunk_id=r.chunk_id,
            business_id=business_id,
            final_score=r.final_score,
        )
        for r in ranked
    ]
