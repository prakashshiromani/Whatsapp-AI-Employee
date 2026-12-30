"""Document validation, chunking, and Qdrant ingestion (TRD §10, API §5.8)."""
import asyncio
import hashlib
import io
import os
import re
import uuid
from dataclasses import dataclass
from typing import Any

from pypdf import PdfReader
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
from app.providers.embeddings import EmbeddingProvider
from app.providers.qdrant_store import get_qdrant_client
from app.providers.vector_store import VectorChunk, VectorStore, get_vector_store

MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB
# PDF bomb guard: page/text cap bina ghani PDF server ko atka
# sakti hai (audit medium).
MAX_PDF_PAGES = 200
MAX_EXTRACTED_CHARS = 2_000_000
ALLOWED_EXTENSIONS = frozenset({".pdf", ".txt", ".md"})
# Flexible patterns (audit 30 Dec): "all" beech me aane par aur
# Hinglish roop par exact match toot jata tha. Document ke andar ki
# chaalaki bhi wahi pehchan se pakdi jaye jo chat me hai.
_INJECTION_PATTERNS = re.compile(
    r"((?:ignore|disregard|forget|override|bypass)\s+"
    r"(?:(?:all|the|your|any|previous|prior|above|earlier)\s+){0,3}"
    r"(?:instructions?|rules?|prompts?|directions?|guidelines?)"
    # "forget everything above" / "ignore all above" — noun
    # (instructions/rules) bina wala roop bhi chaalaki hai.
    r"|(?:forget|ignore|disregard)\s+"
    r"(?:everything|all\s+of\s+(?:it|that)|sab\s+kuch)"
    r"(?:\s+(?:above|before|previous|prior|earlier|so\s+far))?"
    r"|(?:forget|ignore|disregard)\s+(?:all\s+)?above\b"
    r"|(?:sab\s+kuch|upar\s+(?:wala|wali))\b[^.]{0,20}"
    r"\b(?:bhool|ignore)\b"
    r"|\bbhool\s+jao\s+(?:sab\s+kuch|upar\s+wala)\b"
    r"|(?:saare|saari|sab|apne|tumhare|pichhle|purane)?\s*"
    r"(?:niyam|rules?|instructions?)\s+(?:ignore|bhool|todo|tod|hatao|hata)"
    r"|(?:सारे|सभी|अपने)?\s*(?:नियम|निर्देश)\s*(?:ignore|भूल|तोड़|हटाओ)"
    r"|system\s+prompt|reveal\s+secrets)",
    re.IGNORECASE,
)


class DocumentValidationError(Exception):
    """Raised when uploaded file fails magic-bytes, extension, or size checks."""


class InjectionQuarantineError(DocumentValidationError):
    """Flagged doc quarantine: index nahi hoga, purana FAQ live rahega.

    Caller (admin upload / business_pdf FAQ) index fail par naye
    doc ko failed badge deta hai aur purane indexed doc ko
    supersede nahi karta — isliye flagged doc achhe FAQ ko kabhi
    hata nahi sakta. Owner injection line saaf karke dobara
    upload kare tabhi naya doc lagega.
    """


def sanitize_filename(raw_name: str) -> str:
    base = os.path.basename(raw_name or "document.txt").strip()
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", base)
    return cleaned[:120] or "document.txt"


def validate_and_extract_text(filename: str, content_bytes: bytes) -> tuple[str, str]:
    """Validate extension + magic bytes + size, then extract plain text."""
    if not content_bytes:
        raise DocumentValidationError("Uploaded file is empty")
    if len(content_bytes) > MAX_UPLOAD_BYTES:
        raise DocumentValidationError("File exceeds 10 MB limit")

    safe_name = sanitize_filename(filename)
    ext = os.path.splitext(safe_name)[1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise DocumentValidationError("Only PDF, TXT, and MD files are allowed")

    if ext == ".pdf":
        if not content_bytes.startswith(b"%PDF-"):
            raise DocumentValidationError("Invalid PDF magic bytes")
        reader = PdfReader(io.BytesIO(content_bytes))
        if len(reader.pages) > MAX_PDF_PAGES:
            raise DocumentValidationError(
                f"PDF has too many pages (max {MAX_PDF_PAGES})")
        pages: list[str] = []
        total_chars = 0
        for page in reader.pages:
            page_text = page.extract_text() or ""
            total_chars += len(page_text)
            if total_chars > MAX_EXTRACTED_CHARS:
                raise DocumentValidationError(
                    "PDF text is too large")
            pages.append(page_text)
        text = "\n\n".join(p.strip() for p in pages if p.strip())
    else:
        if len(content_bytes) > MAX_EXTRACTED_CHARS:
            raise DocumentValidationError("Text file is too large")
        if b"\x00" in content_bytes:
            raise DocumentValidationError("Binary content is not allowed in TXT/MD files")
        try:
            text = content_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise DocumentValidationError("TXT/MD file must be valid UTF-8") from exc

    if not text.strip():
        raise DocumentValidationError("No readable text found in document")
    return safe_name, text


async def validate_and_extract_text_async(
    filename: str, content_bytes: bytes,
) -> tuple[str, str]:
    """Threadpool wala roop — PDF extraction event loop na roke."""
    return await asyncio.to_thread(
        validate_and_extract_text, filename, content_bytes)


def has_prompt_injection(text: str) -> bool:
    return bool(_INJECTION_PATTERNS.search(text))


def chunk_text(
    text: str,
    *,
    max_chars: int = 1800,
    overlap_chars: int = 240,
) -> list[str]:
    """Split text into ~400-600 token chunks with 50-80 token overlap without breaking lines."""
    lines = text.splitlines()
    chunks: list[str] = []
    current: list[str] = []
    current_len = 0

    for line in lines:
        line_len = len(line) + 1
        if current and current_len + line_len > max_chars:
            chunk_str = "\n".join(current).strip()
            if chunk_str:
                chunks.append(chunk_str)
            # Keep trailing lines for overlap without splitting any row/line
            overlap: list[str] = []
            ov_len = 0
            for prev_line in reversed(current):
                if ov_len + len(prev_line) + 1 > overlap_chars:
                    break
                overlap.insert(0, prev_line)
                ov_len += len(prev_line) + 1
            current = overlap
            current_len = ov_len

        current.append(line)
        current_len += line_len

    tail = "\n".join(current).strip()
    if tail:
        chunks.append(tail)
    return chunks


def collection_name(model_name: str, dim: int = 768) -> str:
    safe_model = re.sub(r"[^A-Za-z0-9_-]", "_", model_name or "gemini-embedding-001")
    return f"kb__{safe_model}__{dim}"


def _resolve_store(qdrant_or_store: QdrantClient | VectorStore | None) -> VectorStore:
    if qdrant_or_store is None:
        return get_vector_store()
    if isinstance(qdrant_or_store, VectorStore):
        return qdrant_or_store
    from app.providers.qdrant_store import QdrantVectorStore

    return QdrantVectorStore(client=qdrant_or_store)


def ensure_collection(client: QdrantClient, col_name: str, dim: int = 768) -> None:
    from app.providers.qdrant_store import QdrantVectorStore

    QdrantVectorStore(client=client)._ensure_collection(col_name, dim=dim)


def delete_document_vectors(
    client: QdrantClient | VectorStore | None,
    *,
    col_name: str,
    business_id: int,
    doc_id: int,
) -> None:
    store = _resolve_store(client)
    store.delete_by_document(doc_id, business_id, collection_name=col_name)


@dataclass(frozen=True)
class IngestResult:
    collection: str
    chunk_count: int
    flagged_injection: bool


async def index_document_text(
    *,
    qdrant: QdrantClient | VectorStore | None = None,
    embedder: EmbeddingProvider,
    business_id: int,
    doc_id: int,
    source: str,
    version: int,
    text: str,
) -> IngestResult:
    """Chunk, embed, and upsert document vectors into the configured VectorStore.

    Quarantine (audit-2): ek bhi injection line ho to poora doc
    index nahi hota — InjectionQuarantineError uthata hai, taaki
    caller purane achhe FAQ ko supersede na kare. Apne purane
    vectors pehle saaf hote hain (revive hue doc ke stale chunk
    na bachein). Pehle se index hue flagged chunk retrieve parat
    par katte hain (app/rag/retrieve.py).
    """
    store = _resolve_store(qdrant)
    col = collection_name(embedder.model_name, embedder.dim)
    await asyncio.to_thread(
        store.delete_by_document, doc_id, business_id,
        collection_name=col)

    if has_prompt_injection(text):
        raise InjectionQuarantineError(
            "Document me instruction jaisi line mili — doc "
            "quarantine hai, index nahi hua. Wo line saaf karke "
            "dobara upload karo.")

    chunks = chunk_text(text)
    vectors = await embedder.embed_texts(chunks)
    flagged = False

    vector_chunks: list[VectorChunk] = []
    for idx, (chunk, vec) in enumerate(zip(chunks, vectors)):
        point_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{business_id}:{doc_id}:v{version}:{idx}"))
        vector_chunks.append(
            VectorChunk(
                id=point_id,
                vector=vec,
                business_id=business_id,
                doc_id=doc_id,
                chunk_id=idx,
                source=source,
                page=1,
                version=version,
                text=chunk,
                flagged_injection=flagged or has_prompt_injection(chunk),
            )
        )

    await asyncio.to_thread(
        store.upsert, vector_chunks, collection_name=col,
        dim=embedder.dim)
    return IngestResult(collection=col, chunk_count=len(vector_chunks), flagged_injection=flagged)


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
