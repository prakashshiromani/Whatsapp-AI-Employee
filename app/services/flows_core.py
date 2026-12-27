"""WhatsApp Flows multi-service select — pure core (27 Dec 2026).

Static Flow (endpoint bina) ka sach:
- Service picker par interactive list ki jagah Flow khulta hai,
  CheckboxGroup se customer 1-3 services ek saath chunta hai.
- Webhook me nfm_reply aata hai; usme flow_id NAHI hota, sirf
  flow_token + chuni hui ids aati hain. Isliye flow_token hi
  pehchan hai — yahan token HMAC-signed hai (wa_app_secret se,
  koi naya secret nahi): business/customer/date/time/expiry
  token ke andar bandhe hain, client badal nahi sakta.
- Chuni ids kabhi bharosa nahi: worker live services DB se
  whitelist + cap 3 + dedupe karke hi aage bhejta hai.

Ye module pure hai (stdlib only, cryptography sirf endpoint
encryption helpers me import-guard ke saath) taaki bina DB ke
test ho sake. Endpoint wala hissa abhi dormant hai — Flow JSON
me endpoint wired nahi hai (publish aasan rahe), slot-screen
ke liye ready rakha hai.
"""
import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any

FLOW_TOKEN_PREFIX = "flow1."
FLOW_MAX_SERVICES = 3
FLOW_MAX_OPTIONS = 20  # CheckboxGroup cap (Meta)
FLOW_TOKEN_TTL_SECONDS = 24 * 3600
FLOW_SCREEN_ID = "SERVICES"
FLOW_CTA_TEXT = "Services chunein"


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64url_decode(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def make_flow_token(
    secret: str,
    *,
    business_id: int,
    customer_id: int,
    date_iso: str | None = None,
    time_cand: dict[str, Any] | None = None,
    now_ts: int | None = None,
    ttl_seconds: int = FLOW_TOKEN_TTL_SECONDS,
    nonce: str | None = None,
) -> str | None:
    """Signed flow_token banao; secret khaali ho to None (fail-closed).

    Payload me sirf server sach hai: business, customer, picker
    wala din/samay (ho to), expiry, nonce. Price/service list
    token me nahi — wo DB se taaza padhi jati hai.
    """
    if not (secret or "").strip():
        return None
    now = int(now_ts if now_ts is not None else time.time())
    payload = {
        "b": int(business_id),
        "c": int(customer_id),
        "d": str(date_iso)[:10] if date_iso else None,
        "t": time_cand if isinstance(time_cand, dict) else None,
        "exp": now + int(ttl_seconds),
        "n": nonce or secrets.token_hex(8),
    }
    body = _b64url_encode(
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    sig = hmac.new(
        secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256
    ).digest()
    return f"{FLOW_TOKEN_PREFIX}{body}.{_b64url_encode(sig)}"


def verify_flow_token(
    secret: str,
    token: str | None,
    *,
    business_id: int,
    customer_id: int,
    now_ts: int | None = None,
) -> dict[str, Any] | None:
    """Token jaancho: signature + expiry + business/customer bandhan.

    Koi bhi jaanch fail = None. Dusre customer/business ka token
    yahan kabhi pass nahi hoga (server-injected identity).
    """
    if not (secret or "").strip() or not token:
        return None
    text = str(token).strip()
    if not text.startswith(FLOW_TOKEN_PREFIX):
        return None
    rest = text[len(FLOW_TOKEN_PREFIX):]
    if rest.count(".") != 1:
        return None
    body, sig_text = rest.split(".", 1)
    try:
        sig = _b64url_decode(sig_text)
        payload = json.loads(_b64url_decode(body).decode("utf-8"))
    except Exception:
        return None
    expected = hmac.new(
        secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256
    ).digest()
    if not hmac.compare_digest(sig, expected):
        return None
    if not isinstance(payload, dict):
        return None
    now = int(now_ts if now_ts is not None else time.time())
    try:
        if int(payload.get("exp") or 0) < now:
            return None
        if int(payload.get("b") or 0) != int(business_id):
            return None
        if int(payload.get("c") or 0) != int(customer_id):
            return None
    except (TypeError, ValueError):
        return None
    return payload


def parse_selected_service_ids(raw: Any) -> list[int]:
    """Flow se aayi ids saaf karo: 'service_3' / 3 / '3' -> [3].

    Galat shape par khaali list — crash kabhi nahi. Dedupe kram
    ke saath. Cap yahan nahi, whitelist ke baad lagta hai.
    """
    out: list[int] = []
    if not isinstance(raw, (list, tuple)):
        return out
    for value in raw:
        sid: int | None = None
        if isinstance(value, bool):
            continue
        if isinstance(value, int):
            sid = value
        elif isinstance(value, str):
            text = value.strip()
            if text.startswith("service_"):
                text = text[len("service_"):]
            if text.isdigit():
                sid = int(text)
        if sid is not None and sid > 0 and sid not in out:
            out.append(sid)
    return out


def whitelist_service_ids(
    selected: list[int],
    live_ids: Any,
    *,
    cap: int = FLOW_MAX_SERVICES,
) -> list[int]:
    """Sirf live/active/business services, cap ke andar.

    Client ne jo bheja wo sirf ishara hai; sach DB ki live list
    hai. Cap se zyada aaye (tamper/purana Flow) to pehli cap hi
    chalengi — booking kabhi 3 se zyada services ki nahi banti.
    """
    live = {int(i) for i in (live_ids or [])}
    out: list[int] = []
    for sid in selected or []:
        if int(sid) in live and int(sid) not in out:
            out.append(int(sid))
        if len(out) >= int(cap):
            break
    return out


def build_flow_services_data(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Worker ke service items se Flow data-source banao (max 20).

    items wahi hain jo list rows bante (id service_<id>, title,
    description price/duration server data se). Add-on pseudo
    row (service_0) Flow me kabhi nahi jati.
    """
    out: list[dict[str, Any]] = []
    for item in items or []:
        rid = str(item.get("id") or "")
        if not rid.startswith("service_") or rid == "service_0":
            continue
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        out.append(
            {
                "id": rid,
                "title": title[:40],
                "description": str(item.get("description") or "")[:72],
            }
        )
        if len(out) >= FLOW_MAX_OPTIONS:
            break
    return out


def flow_body_text(reply_text: str) -> str:
    """Picker text ko Flow ke hisaab se badlo (list shabd hatao)."""
    text = str(reply_text or "")
    text = text.replace(
        "Neeche list se chunein — ek se zyada chahiye to ek-ek karke add kar sakte hain",
        "Neeche button dabakar chunein — ek saath 3 tak services chun sakte hain",
    )
    text = text.replace("Neeche list se chunein", "Neeche button dabakar chunein")
    return text


def flow_token_hash(token: str) -> str:
    return hashlib.sha256(str(token or "").encode("utf-8")).hexdigest()[:32]


def is_flow_token_used(
    preferences: dict[str, Any] | None, token: str, *, now_ts: int | None = None
) -> bool:
    """Ye token pehle chal chuka hai kya (replay rok).

    wa_message_id idempotency duplicate webhook rokta hai, par
    wahi Flow dobara submit karne par naya message banta hai —
    isliye chala hua token hash customer preferences me rakha
    jata hai (JSONB, migration nahi).
    """
    now = int(now_ts if now_ts is not None else time.time())
    used = (preferences or {}).get("flow_used_tokens") or []
    if not isinstance(used, list):
        return False
    digest = flow_token_hash(token)
    for entry in used:
        if isinstance(entry, dict) and entry.get("h") == digest:
            try:
                return int(entry.get("exp") or 0) >= now
            except (TypeError, ValueError):
                return True
    return False


def mark_flow_token_used(
    preferences: dict[str, Any] | None,
    token: str,
    *,
    exp: int,
    now_ts: int | None = None,
) -> dict[str, Any]:
    """Token used nishan lagao; purane/expire hue saaf, zyada se zyada 5."""
    now = int(now_ts if now_ts is not None else time.time())
    prefs = dict(preferences or {})
    used = prefs.get("flow_used_tokens") or []
    kept: list[dict[str, Any]] = []
    if isinstance(used, list):
        for entry in used:
            if not isinstance(entry, dict):
                continue
            try:
                if int(entry.get("exp") or 0) >= now:
                    kept.append({"h": str(entry.get("h") or ""), "exp": int(entry["exp"])})
            except (TypeError, ValueError):
                continue
    digest = flow_token_hash(token)
    kept = [e for e in kept if e["h"] != digest]
    kept.append({"h": digest, "exp": int(exp)})
    prefs["flow_used_tokens"] = kept[-5:]
    return prefs


def verify_hub_signature(secret: str, raw_body: bytes, header: str | None) -> bool:
    """X-Hub-Signature-256 jaanch (webhook wala hi niyam)."""
    if not (secret or "").strip() or not header:
        return False
    text = str(header).strip()
    if text.startswith("sha256="):
        text = text[len("sha256="):]
    expected = hmac.new(
        secret.encode("utf-8"), raw_body or b"", hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(text, expected)


# --- Endpoint encryption (dormant, future slot-screen) ---
# Meta niyam: AES key RSA-2048 OAEP SHA256 se bandhi aati hai,
# data AES-GCM se; jawab wahi AES key + ulta (bit-flip) IV se
# encrypt hota hai. cryptography lib abhi requirements me nahi
# hai — import guard hai, lib na ho to endpoint 427 dega aur
# static Flow par koi asar nahi padega.


def _load_private_key(pem: str):
    from cryptography.hazmat.primitives import serialization

    text = str(pem or "").strip().replace("\\n", "\n")
    if not text:
        raise ValueError("private key khaali")
    return serialization.load_pem_private_key(text.encode("utf-8"), password=None)


def decrypt_flow_request(
    private_key_pem: str,
    *,
    encrypted_flow_data_b64: str,
    encrypted_aes_key_b64: str,
    initial_vector_b64: str,
) -> tuple[dict[str, Any], bytes, bytes]:
    """Meta ka encrypted endpoint request kholo.

    Return (payload, aes_key, iv) — jawab encrypt karne ke liye
    wahi key/iv chahiye. Key/plaintext kabhi log nahi hota.
    """
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    private_key = _load_private_key(private_key_pem)
    aes_key = private_key.decrypt(
        base64.b64decode(encrypted_aes_key_b64),
        padding.OAEP(
            mgf=padding.MGF1(algorithm=hashes.SHA256()),
            algorithm=hashes.SHA256(),
            label=None,
        ),
    )
    iv = base64.b64decode(initial_vector_b64)
    plain = AESGCM(aes_key).decrypt(
        iv, base64.b64decode(encrypted_flow_data_b64), None
    )
    payload = json.loads(plain.decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("flow payload dict nahi")
    return payload, aes_key, iv


def encrypt_flow_response(aes_key: bytes, iv: bytes, response: dict[str, Any]) -> str:
    """Endpoint jawab encrypt karo: wahi AES key, IV bit-flip (Meta niyam)."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    flipped_iv = bytes(b ^ 0xFF for b in iv)
    cipher = AESGCM(aes_key).encrypt(
        flipped_iv, json.dumps(response).encode("utf-8"), None
    )
    return base64.b64encode(cipher).decode("ascii")


def encrypt_flow_request_for_test(
    public_key_pem: str, payload: dict[str, Any]
) -> dict[str, str]:
    """Test helper: Meta ki taraf wala encryption nakal karo.

    Sirf roundtrip test ke liye hai — asal Meta request hamesha
    Meta hi encrypt karta hai, hum sirf kholte hain.
    """
    import os

    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    public_key = serialization.load_pem_public_key(public_key_pem.encode("utf-8"))
    aes_key = os.urandom(16)
    iv = os.urandom(16)
    encrypted_data = AESGCM(aes_key).encrypt(
        iv, json.dumps(payload).encode("utf-8"), None
    )
    encrypted_key = public_key.encrypt(
        aes_key,
        padding.OAEP(
            mgf=padding.MGF1(algorithm=hashes.SHA256()),
            algorithm=hashes.SHA256(),
            label=None,
        ),
    )
    return {
        "encrypted_flow_data": base64.b64encode(encrypted_data).decode("ascii"),
        "encrypted_aes_key": base64.b64encode(encrypted_key).decode("ascii"),
        "initial_vector": base64.b64encode(iv).decode("ascii"),
    }
