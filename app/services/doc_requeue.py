"""Atka hua document dobara queue — Audit3 hissa D.

Upload ke beech server restart/deploy ho jaye to document
pending_index me atka rehta tha — owner ko "Padh raha hai" dikhta
rehta, kabhi taiyaar nahi hota. Ye sweep purane pending doc ko
dobara index karta hai.

Shartein (draft band wala niyam):
- price_list pending = owner ke draft Confirm ka intezaar hai,
  atka hua NAHI hai — use kabhi requeue/index mat karo, warna
  Confirm se pehle price vector me chala jayega.
- Sirf pending_index, umar seema (default 10 min) se purana.
- Ek doc par timeout; fail ho to failed badge (purana indexed
  doc live rehta hai, supersede sirf safal index par).
- Ek sweep me seemit doc (default 20) taaki worker na atke.
- Injection-flagged doc index_document_text khud rokta hai;
  yahan bhi flagged par failed, indexed kabhi nahi.

Wiring: worker sweep (app/worker/jobs.py, hissa A wala) se har
kuch minute me requeue_stuck_documents(db) bulao, ya haath se
scripts/requeue_stuck_docs.py chalao. Yahan se khud schedule
nahi hota — sach CHANGES.md me likha hai.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Document

logger = logging.getLogger(__name__)

STUCK_AFTER_MINUTES = 10
REQUEUE_LIMIT = 20
INDEX_TIMEOUT_SECONDS = 120


def is_stuck_doc(status: str, kind: str, created_at: datetime | None,
                 now: datetime | None = None,
                 stuck_after_minutes: int = STUCK_AFTER_MINUTES) -> bool:
    """Pure faisla — test yahi jaanchta hai."""
    if status != "pending_index" or kind == "price_list":
        return False
    if created_at is None:
        return False
    moment = now or datetime.now(timezone.utc)
    created = created_at
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    return created <= moment - timedelta(minutes=stuck_after_minutes)


async def requeue_stuck_documents(
    db: AsyncSession,
    *,
    stuck_after_minutes: int = STUCK_AFTER_MINUTES,
    limit: int = REQUEUE_LIMIT,
    timeout_seconds: int = INDEX_TIMEOUT_SECONDS,
) -> dict[str, int]:
    """Atke doc dobara index karo. Wapas {checked, indexed, failed}."""
    from app.providers.embeddings import get_embedding_client
    from app.rag.ingest import _resolve_store, index_document_text

    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(minutes=stuck_after_minutes)
    docs = (
        await db.execute(
            select(Document)
            .where(
                Document.status == "pending_index",
                Document.kind != "price_list",
                Document.created_at <= cutoff,
            )
            .order_by(Document.created_at)
            .limit(max(1, limit))
        )
    ).scalars().all()
    result = {"checked": len(docs), "indexed": 0, "failed": 0}
    if not docs:
        return result
    embedder = get_embedding_client()
    store = _resolve_store(None)
    for doc in docs:
        doc_id = doc.id
        try:
            res = await asyncio.wait_for(
                index_document_text(
                    qdrant=store,
                    embedder=embedder,
                    business_id=doc.business_id,
                    doc_id=doc.id,
                    source=doc.filename,
                    version=doc.version,
                    text=doc.content,
                ),
                timeout=timeout_seconds,
            )
            fresh = await db.get(Document, doc_id)
            if fresh is None or fresh.status != "pending_index":
                continue  # beech me owner ne kuch kar diya, chhodo
            if getattr(res, "flagged_injection", False):
                fresh.status = "failed"
                fresh.chunk_count = 0
                result["failed"] += 1
            else:
                fresh.chunk_count = res.chunk_count
                fresh.status = "indexed"
                fresh.embedding_model = embedder.model_name
                result["indexed"] += 1
            await db.commit()
        except Exception:
            logger.exception("stuck doc requeue fail doc_id=%s", doc_id)
            await db.rollback()
            fresh = await db.get(Document, doc_id)
            if fresh is not None and fresh.status == "pending_index":
                fresh.status = "failed"
                fresh.chunk_count = 0
                await db.commit()
            result["failed"] += 1
    return result
