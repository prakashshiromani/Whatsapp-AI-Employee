"""Photo padhna (vision) + scanned PDF OCR — raasta taiyaar,
provider faisla baki (Shivam, 31 Dec 2026).

Jhootha claim kabhi nahi: provider set na ho to saaf
"abhi nahi padh sakta, caption likho / typed PDF bhejo" wala
jawab. Provider chune jaane par sirf yahi file badlegi —
caller (Help Bot photo/PDF) ka contract waisa hi rahega:
{"ok": bool, "text": str, "reason": str}
"""
from __future__ import annotations

import os
from typing import Any


def vision_provider() -> str:
    return (os.environ.get("VISION_PROVIDER") or "").strip().lower()


def ocr_provider() -> str:
    return (os.environ.get("OCR_PROVIDER") or "").strip().lower()


def read_photo(image_bytes: bytes, *, caption: str = "") -> dict[str, Any]:
    """Photo se text. Provider bina honest manaai, caption hi sach."""
    if not vision_provider():
        return {
            "ok": False,
            "text": (caption or "").strip(),
            "reason": "vision_not_configured",
        }
    # Provider judne par yahan asal call aayegi; tab tak upar
    # wala raasta hi chalega kyunki env khaali hai.
    return {"ok": False, "text": (caption or "").strip(),
            "reason": "vision_provider_not_wired"}


def read_scanned_pdf(pdf_bytes: bytes) -> dict[str, Any]:
    """Scanned PDF OCR. Provider bina honest manaai."""
    if not ocr_provider():
        return {"ok": False, "text": "", "reason": "ocr_not_configured"}
    return {"ok": False, "text": "", "reason": "ocr_provider_not_wired"}
