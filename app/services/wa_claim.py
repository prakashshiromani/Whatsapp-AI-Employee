"""WhatsApp Number ID ownership proof (Audit-2, Medium 5).

Pehle naya business Number ID claim karta tha, pending_approval
me atak jata tha — approve karne wala code hi nahi tha, isliye
naya business WhatsApp connect kar hi nahi sakta tha.

Proof wala raasta: claim par 6-ank ka code banta hai (30 minute).
Owner apne personal WhatsApp se business number par wo code
bhejta hai. Webhook par message usi pending Number ID par aana
hi proof hai ki number hamare Meta app se juda hai, aur code
sirf owner ko pata hai. Tabhi approve hota hai — bina proof
auto-approve kabhi nahi, owner khud apna claim approve nahi
kar sakta.

Suraksha (audit follow-up):
- Expiry na ho (None) to proof fail — bina samay-seema wala
  code kabhi approve nahi karega.
- Galat guess ki seema: MAX_CLAIM_ATTEMPTS galat 6-ank code
  ke baad sahi code bhi nahi chalega; owner ko naya claim
  (naya code) karna hoga. Count Business.settings JSON me
  rehta hai ("wa_claim_attempts") — naya column/migration
  nahi chahiye. Aam message (6 ank nahi) attempt nahi ginta,
  warna customer ke message owner ka code jala dete.
- Hash me business id salt hai — ek business ka hash doosre
  par nahi chalega, aur 6-ank ki chhoti jagah par pehle se
  bani rainbow table kaam nahi karegi.
"""
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

CLAIM_CODE_TTL = timedelta(minutes=30)
MAX_CLAIM_ATTEMPTS = 5
_ATTEMPTS_KEY = "wa_claim_attempts"


def make_claim_code() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


def claim_code_hash(code: str, business_id=None) -> str:
    salt = "" if business_id is None else str(business_id)
    return hashlib.sha256(
        f"{salt}:{code.strip()}".encode("utf-8")).hexdigest()


def _attempts(biz) -> int:
    settings = getattr(biz, "settings", None)
    if isinstance(settings, dict):
        try:
            return max(0, int(settings.get(_ATTEMPTS_KEY) or 0))
        except (TypeError, ValueError):
            return 0
    return 0


def _set_attempts(biz, count: int) -> None:
    # Nayi dict assign karo — JSONB column par in-place badlav
    # SQLAlchemy ko dirty nahi dikhta, count DB tak nahi jayega.
    settings = dict(getattr(biz, "settings", None) or {})
    if count:
        settings[_ATTEMPTS_KEY] = count
    else:
        settings.pop(_ATTEMPTS_KEY, None)
    biz.settings = settings


def set_claim(biz, number_id: str) -> str:
    """Pending claim + code lagao; code owner ko dikhana hai."""
    code = make_claim_code()
    biz.wa_pending_phone_number_id = number_id
    biz.wa_claim_status = "pending_approval"
    biz.wa_claim_code_hash = claim_code_hash(
        code, getattr(biz, "id", None))
    biz.wa_claim_code_expires_at = (
        datetime.now(timezone.utc) + CLAIM_CODE_TTL)
    _set_attempts(biz, 0)
    return code


def clear_claim(biz) -> None:
    biz.wa_pending_phone_number_id = None
    biz.wa_claim_status = None
    biz.wa_claim_code_hash = None
    biz.wa_claim_code_expires_at = None
    _set_attempts(biz, 0)


def proof_matches(biz, body: str | None) -> bool:
    """Message body me sahi, taaza code hai ya nahi.

    Galat 6-ank guess attempt ginta hai (caller ko commit
    karna hai taaki count DB me bache — webhook har haal me
    commit karta hai). Seema paar ho to sahi code bhi fail.
    """
    stored = getattr(biz, "wa_claim_code_hash", None)
    expires = getattr(biz, "wa_claim_code_expires_at", None)
    if not stored or not body:
        return False
    if expires is None:
        # Bina expiry wala code purana/adhoora hai — fail.
        return False
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    if datetime.now(timezone.utc) > expires:
        return False
    if _attempts(biz) >= MAX_CLAIM_ATTEMPTS:
        return False
    digits = "".join(ch for ch in body if ch.isdigit())
    if len(digits) != 6:
        return False
    if hmac.compare_digest(
            claim_code_hash(digits, getattr(biz, "id", None)),
            stored):
        return True
    _set_attempts(biz, _attempts(biz) + 1)
    return False


def approve_claim(biz) -> None:
    """Proof mil gaya — pending number live karo."""
    biz.wa_phone_number_id = biz.wa_pending_phone_number_id
    biz.wa_pending_phone_number_id = None
    biz.wa_claim_status = "approved"
    biz.wa_claim_code_hash = None
    biz.wa_claim_code_expires_at = None
    _set_attempts(biz, 0)
