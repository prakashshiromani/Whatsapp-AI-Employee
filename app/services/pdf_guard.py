"""Bhaari PDF / body limit guard — Audit3 hissa D.

Pehle: upload stream par 10 MB cap tha (admin.py), par
- Content-Length pehle nahi jaancha jata tha (badi body poori
  aane tak server busy),
- PDF text extraction synchronous tha — ghani/bhaari PDF event
  loop rok deti thi, baaki customer ke jawab bhi rukte the,
- extraction par koi timeout nahi tha.

Ab upload route ye teen helper use kare (wiring CHANGES.md me):
1. body_too_large(content_length) — header se pehle hi 413.
2. read_upload_limited(file) — stream gin kar, cap paar hote hi
   rok, poora padhne ka timeout.
3. extract_text_guarded(filename, raw) — extraction thread me +
   timeout; page/char cap ingest.validate_and_extract_text ke
   andar pehle se hai (200 page / 20 lakh akshar).
"""
from __future__ import annotations

import asyncio

MAX_BODY_BYTES = 10 * 1024 * 1024 + 64 * 1024  # file 10MB + form hissa
MAX_FILE_BYTES = 10 * 1024 * 1024
READ_TIMEOUT_SECONDS = 60
EXTRACT_TIMEOUT_SECONDS = 30


class UploadTooLarge(Exception):
    pass


class UploadTimeout(Exception):
    pass


def body_too_large(content_length: str | int | None,
                   max_bytes: int = MAX_BODY_BYTES) -> bool:
    """Content-Length header se pehle jaanch. Header na ho/galat
    ho to False — asal cap stream ginne par lagega, andaza nahi."""
    try:
        size = int(content_length)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False
    return size > max_bytes


async def read_upload_limited(
    file,
    *,
    max_bytes: int = MAX_FILE_BYTES,
    timeout_seconds: int = READ_TIMEOUT_SECONDS,
) -> bytes:
    """UploadFile ko stream me padho; cap paar = turant rok,
    dheere-dheere body bhejne wala timeout par rukega."""
    async def _read() -> bytes:
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = await file.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise UploadTooLarge(
                    "File 10 MB se badi hai, chhoti file dalo")
            chunks.append(chunk)
        return b"".join(chunks)

    try:
        return await asyncio.wait_for(_read(), timeout=timeout_seconds)
    except asyncio.TimeoutError as exc:
        raise UploadTimeout(
            "File upload me bahut der lagi, dobara try karo") from exc


async def extract_text_guarded(
    filename: str,
    raw: bytes,
    *,
    timeout_seconds: int = EXTRACT_TIMEOUT_SECONDS,
) -> tuple[str, str]:
    """PDF/TXT extraction thread me, timeout ke saath — bhaari PDF
    event loop nahi rokegi. DocumentValidationError waisa hi
    upar jayega jaisa ingest deta hai."""
    from app.rag.ingest import validate_and_extract_text

    try:
        return await asyncio.wait_for(
            asyncio.to_thread(validate_and_extract_text, filename, raw),
            timeout=timeout_seconds,
        )
    except asyncio.TimeoutError as exc:
        raise UploadTimeout(
            "PDF padhne me bahut der lagi — file bahut bhaari hai, "
            "chhoti/halki PDF dalo") from exc
