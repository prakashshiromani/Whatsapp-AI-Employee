"""PII masking — never log full phone numbers in logs or traces."""
import re

_PHONE_RE = re.compile(r"(\+?\d[\d\s-]{7,}\d)")


def mask_phone(value: str) -> str:
    digits = re.sub(r"\D", "", value)
    if len(digits) < 4:
        return "***"
    return f"***{digits[-4:]}"


def mask_text(text: str) -> str:
    return _PHONE_RE.sub(lambda m: mask_phone(m.group()), text)
