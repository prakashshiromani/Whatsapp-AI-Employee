"""WhatsApp Number ID ownership proof (Audit-3 hissa A, High).

Purana raasta proof NAHI tha: code claim karne wale ko hi dikhta
tha, aur wo kisi bhi unclaimed Number ID (platform/demo samet)
claim karke apne phone se us number PAR code bhej deta tha —
webhook approve kar deta tha. Code bhejna sirf ye dikhata hai ki
bhejne wala code jaanta hai, number uska hai ye nahi.

Asal Meta-side proof ab do hisso me hai, dono lazmi:
1. Claim ke samay server Meta Graph API se us Number ID ka
   display_phone_number laata hai (platform token se). Number
   hamare Meta app/WABA se juda hi na ho to display nahi milega
   aur claim pending rahega — approve kabhi nahi hoga.
2. Owner apne BUSINESS WhatsApp number (wahi display number)
   se hamare platform number par 6-ank code bhejta hai. Webhook
   par Meta HMAC ke saath sender (msg.wa_id) aata hai; sender
   display number se match kare aur code sahi/taaza ho tabhi
   approve. Doosre ka number claim karne wala us number se
   bhej hi nahi sakta, isliye hijack band hai.

Business number par code BHEJNA (purana raasta) ab proof nahi
hai — aisa message approve nahi karega, attempt bhi nahi
ginega (koi bahar wala galat code bhej-bhej kar owner ka code
jala nahi sakta). Guess count sirf sahi sender ke galat code
par, webhook me atomic jsonb_set se badhta hai.

Platform/demo Number ID claim hi band hai (claim endpoint par
rok + webhook approve par dobara jaanch).

Seema (sach): business number WhatsApp app par na ho (sirf
Cloud API wala alag SIM, coexistence nahi) to owner us number
se code bhej nahi payega — claim pending rahega, manual/
support approval alag raasta hai, auto-approve kabhi nahi.
"""
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

CLAIM_CODE_TTL = timedelta(minutes=30)
MAX_CLAIM_ATTEMPTS = 5
_ATTEMPTS_KEY = "wa_claim_attempts"
_DISPLAY_KEY = "wa_claim_display_number"
DEMO_PHONE_NUMBER_ID = "demo_salon_phone_id"
GRAPH_BASE = "https://graph.facebook.com/v21.0"


def make_claim_code() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


def claim_code_hash(code: str, business_id=None) -> str:
    salt = "" if business_id is None else str(business_id)
    return hashlib.sha256(
        f"{salt}:{code.strip()}".encode("utf-8")).hexdigest()


def normalize_phone(value) -> str:
    """Sirf ank; +91/space/dash wala display roop ek jaisa bane."""
    return "".join(ch for ch in str(value or "") if ch.isdigit())


def sender_matches_display(sender_wa_id, display_number) -> bool:
    """Webhook sender wahi number hai jo Meta ne display bataya?

    Poora ank-match, ya ek taraf country code na ho to aakhri
    10 ank (Indian number). Display khaali ho to kabhi match
    nahi — bina Meta-side display ke proof ho hi nahi sakta.
    """
    sender = normalize_phone(sender_wa_id)
    display = normalize_phone(display_number)
    if not sender or not display:
        return False
    if sender == display:
        return True
    return (
        len(sender) >= 10 and len(display) >= 10
        and sender[-10:] == display[-10:]
        and (len(sender) == 10 or len(display) == 10
             or sender[:-10] == display[:-10])
    )


def claim_display_number(biz) -> str:
    settings = getattr(biz, "settings", None)
    if isinstance(settings, dict):
        return normalize_phone(settings.get(_DISPLAY_KEY))
    return ""


def is_platform_number_id(number_id, settings=None) -> bool:
    """Platform/demo Number ID kisi tenant ko claim nahi hogi."""
    nid = str(number_id or "").strip()
    if not nid:
        return False
    if nid == DEMO_PHONE_NUMBER_ID:
        return True
    platform = str(
        getattr(settings, "wa_phone_number_id", "") or "").strip()
    return bool(platform) and nid == platform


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


def _set_display(biz, display_number) -> None:
    settings = dict(getattr(biz, "settings", None) or {})
    display = normalize_phone(display_number)
    if display:
        settings[_DISPLAY_KEY] = display
    else:
        settings.pop(_DISPLAY_KEY, None)
    biz.settings = settings


def set_claim(biz, number_id: str, display_number=None) -> str:
    """Pending claim + code lagao; code owner ko dikhana hai.

    display_number sirf Meta Graph se aaya hua ho — user ke diye
    number par bharosa kabhi nahi (attacker apna number dekar
    sender-match khud bana lega). Display na mile to claim
    pending rahega aur approve nahi hoga.
    """
    code = make_claim_code()
    biz.wa_pending_phone_number_id = number_id
    biz.wa_claim_status = "pending_approval"
    biz.wa_claim_code_hash = claim_code_hash(
        code, getattr(biz, "id", None))
    biz.wa_claim_code_expires_at = (
        datetime.now(timezone.utc) + CLAIM_CODE_TTL)
    _set_attempts(biz, 0)
    _set_display(biz, display_number)
    return code


def clear_claim(biz) -> None:
    biz.wa_pending_phone_number_id = None
    biz.wa_claim_status = None
    biz.wa_claim_code_hash = None
    biz.wa_claim_code_expires_at = None
    _set_attempts(biz, 0)
    _set_display(biz, None)


def proof_matches(biz, body: str | None,
                  *, record_attempt: bool = True) -> bool:
    """Message body me sahi, taaza code hai ya nahi (sirf code).

    Ye akela ownership proof NAHI hai — caller ko sender bhi
    display number se milana hai (sender_proof_matches dekho).
    Galat 6-ank guess attempt ginta hai; webhook record_attempt
    False dekar count atomic jsonb_set se badhata hai, taaki
    parallel guess ek doosre ka count overwrite na karein.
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
    if record_attempt:
        _set_attempts(biz, _attempts(biz) + 1)
    return False


def sender_proof_matches(biz, sender_wa_id, body: str | None,
                         *, record_attempt: bool = True) -> bool:
    """Asal proof: sender = Meta display number AND code sahi."""
    if not sender_matches_display(
            sender_wa_id, claim_display_number(biz)):
        return False
    return proof_matches(biz, body, record_attempt=record_attempt)


def approve_claim(biz) -> None:
    """Proof mil gaya — pending number live karo."""
    biz.wa_phone_number_id = biz.wa_pending_phone_number_id
    biz.wa_pending_phone_number_id = None
    biz.wa_claim_status = "approved"
    biz.wa_claim_code_hash = None
    biz.wa_claim_code_expires_at = None
    _set_attempts(biz, 0)
    _set_display(biz, None)


async def fetch_display_number(number_id: str, settings) -> str:
    """Meta Graph se Number ID ka display number; fail par "".

    Token platform ka hai (env) — number hamare Meta app/WABA
    se juda ho tabhi Graph jawab dega. Koi bhi fail (token
    khaali, number doosre WABA ka, network) par khaali string:
    claim pending rahega, approve band rahega, jhootha proof
    kabhi nahi banega. Token/error detail bahar kabhi nahi.
    """
    token = str(getattr(settings, "wa_access_token", "") or "").strip()
    nid = str(number_id or "").strip()
    if not token or not nid.isdigit():
        return ""
    try:
        import httpx

        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(
                f"{GRAPH_BASE}/{nid}",
                params={"fields": "display_phone_number"},
                headers={"Authorization": f"Bearer {token}"},
            )
        if resp.status_code != 200:
            return ""
        data = resp.json()
    except Exception:
        return ""
    if not isinstance(data, dict):
        return ""
    return normalize_phone(data.get("display_phone_number"))
