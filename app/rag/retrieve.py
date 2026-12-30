"""Vector store knowledge base retrieval with mandatory business_id scope and threshold (TRD §10).

Step 7 hybrid: vector store se chauda pool (limit x POOL_MULTIPLIER) aata
hai, phir app/rag/hybrid_core.py ka BM25 keyword score vector score ke
saath milkar kram tay karta hai. Threshold aur business_id scope bilkul
waisa hi hai jaisa vector-only me tha — keyword kisi below-threshold ya
doosre business ke chunk ko andar nahi la sakta (hybrid_core ke niyam
dekho). Price/policy web se kabhi nahi aati; ye sirf KB chunks rank karta
hai, price ka sach services table hi rehta hai.
"""
import asyncio
import logging
from dataclasses import dataclass
from typing import Any

from qdrant_client import QdrantClient

from app.providers.embeddings import EmbeddingProvider
from app.providers.vector_store import VectorStore
from app.rag.hybrid_core import HybridCandidate, hybrid_rank
from app.rag.ingest import (
    _resolve_store, collection_name, has_prompt_injection)

log = logging.getLogger(__name__)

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


async def _filter_indexed_docs(hits, *, business_id: int,
                               db: Any = None,
                               allowed_doc_ids=None):
    """DB status filter: sirf indexed doc ke chunk jawab me jayein.

    Superseded/deleted/failed FAQ ke vectors Qdrant me reh bhi
    jayein (delete fail) to bot purana jawab nahi dega. db
    session caller de to wahi use hota hai; allowed_doc_ids
    seedha set bhi chalega (tests/callers ke liye).
    """
    if allowed_doc_ids is not None:
        allowed = {int(d) for d in allowed_doc_ids}
        return [h for h in hits if int(h.doc_id) in allowed]
    if db is None:
        return hits
    from sqlalchemy import select

    from app.db.models import Document

    doc_ids = {int(h.doc_id) for h in hits}
    if not doc_ids:
        return hits
    rows = (await db.execute(
        select(Document.id).where(
            Document.business_id == int(business_id),
            Document.id.in_(doc_ids),
            Document.status == "indexed"))).scalars().all()
    allowed = {int(r) for r in rows}
    dropped = doc_ids - allowed
    if dropped:
        log.info("search_kb: non-indexed doc chunks dropped "
                 "biz=%s docs=%s", business_id, sorted(dropped))
    return [h for h in hits if int(h.doc_id) in allowed]


async def search_kb(
    *,
    qdrant: QdrantClient | VectorStore | None = None,
    embedder: EmbeddingProvider,
    business_id: int,
    query: str,
    limit: int = 4,
    score_threshold: float = DEFAULT_SCORE_THRESHOLD,
    db: Any = None,
    allowed_doc_ids=None,
) -> list[RetrievedChunk]:
    """Search configured vector store scoped strictly to business_id with score threshold.

    Vector pool chauda aata hai, hybrid_rank kram tay karke top-limit deta
    hai. Grounding check aage jaisa tha waisa hi chalta hai — chunk wahi
    hain jo threshold paar karte hain, sirf kram behtar hai.

    db session mile to DB status filter bhi lagta hai (sirf
    indexed doc) — superseded FAQ ka purana jawab kabhi nahi.
    Caller ke paas session ho to db= zaroor pass kare.
    """
    store = _resolve_store(qdrant)
    col = collection_name(embedder.model_name, embedder.dim)
    vec = (await embedder.embed_texts([query]))[0]
    hits = await asyncio.to_thread(
        store.search,
        vec,
        business_id,
        top_k=max(limit * POOL_MULTIPLIER, limit),
        collection_name=col,
        score_threshold=score_threshold,
    )
    hits = await _filter_indexed_docs(
        hits, business_id=business_id, db=db,
        allowed_doc_ids=allowed_doc_ids)
    # Quarantine doosri deewar (audit-2): pehle se index hua
    # flagged chunk (purana doc, delete fail, ya quarantine se
    # pehle ka index) jawab me kabhi nahi jayega. Vector hit par
    # flagged field har store se nahi aata, isliye chunk text
    # dobara jaancha jata hai — wahi pehchan jo ingest par hai.
    clean_hits = [
        h for h in hits
        if not getattr(h, "flagged_injection", False)
        and not has_prompt_injection(h.text)]
    if len(clean_hits) != len(hits):
        log.info("search_kb: flagged injection chunks dropped "
                 "biz=%s count=%s", business_id,
                 len(hits) - len(clean_hits))
    hits = clean_hits
    # chunk_id har doc me 0 se shuru hota hai (ingest idx), isliye
    # alag doc ke chunk ka chunk_id takra sakta hai. Ranking ke
    # liye har hit ko asthaayi unique id do, warna by_chunk_id
    # dict dusre doc se overwrite hokar source/doc_id ulta
    # (salon_faq vs salon_policy) de deta tha. Asal chunk_id
    # jawab me hit se hi jata hai.
    by_candidate_id = {i: h for i, h in enumerate(hits)}
    ranked = hybrid_rank(
        query,
        [
            HybridCandidate(
                chunk_id=i,
                # Vector store pehle hi business_id scope se laaya hai;
                # hit par apna business_id field nahi hai, isliye wahi
                # scope yahan bandha jata hai jo maanga gaya tha.
                business_id=business_id,
                text=h.text,
                vector_score=h.score,
            )
            for i, h in enumerate(hits)
        ],
        business_id=business_id,
        limit=limit,
        score_threshold=score_threshold,
    )
    return [
        RetrievedChunk(
            text=r.text,
            score=r.vector_score,
            source=by_candidate_id[r.chunk_id].source,
            page=by_candidate_id[r.chunk_id].page,
            doc_id=by_candidate_id[r.chunk_id].doc_id,
            chunk_id=by_candidate_id[r.chunk_id].chunk_id,
            business_id=business_id,
            final_score=r.final_score,
        )
        for r in ranked
    ]
