"""WhatsApp Flows data endpoint — DORMANT (27 Dec 2026).

Sach saaf hai: abhi wala service-select Flow STATIC hai.
Services har send par flow_action_payload.data se jati hain,
endpoint ki zaroorat nahi, aur Flow JSON me endpoint wired
NAHI hai (publish aasan rahe). Ye module future slot-screen
ke liye ready rakha hai — jab Flow me endpoint URL lagega tab
ye chalega. Tab tak:
- WA_FLOW_PRIVATE_KEY_PEM set na ho / cryptography lib na ho
  to 427 (endpoint ready nahi) — jhootha "active" kabhi nahi.
- Key sirf env se, chat/dashboard se kabhi nahi, log kabhi nahi.

Meta error code matlab (Manager health-check se confirm karna):
- 432: X-Hub-Signature-256 match nahi hua
- 421: encrypted payload khula nahi / flow_token sahi nahi
- 427: endpoint ready nahi (key/lib gayab)
"""
import json
from typing import Any

from fastapi import APIRouter, Request, Response

from app.config import get_settings
from app.services.flows_core import (
    FLOW_SCREEN_ID,
    decrypt_flow_request,
    encrypt_flow_response,
    verify_hub_signature,
)

router = APIRouter(tags=["flows"])


def _flow_response(payload: dict[str, Any]) -> dict[str, Any]:
    """Endpoint action ka jawab (dormant minimal sach).

    ping -> active. INIT/data_exchange/BACK par wahi SERVICES
    screen khaali data ke saath — asal services/slots wiring
    future kaam hai, yahan koi number/price invent nahi hota.
    """
    action = str(payload.get("action") or "")
    if action == "ping":
        return {"data": {"status": "active"}}
    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    return {
        "screen": FLOW_SCREEN_ID,
        "data": {
            "services": [],
            "flow_token": str(payload.get("flow_token") or data.get("flow_token") or ""),
        },
    }


@router.post("/flows/endpoint")
async def flows_endpoint(request: Request) -> Response:
    settings = get_settings()
    private_key_pem = str(getattr(settings, "wa_flow_private_key_pem", "") or "")
    if not private_key_pem.strip():
        # Dormant sach: key hi nahi to endpoint ready nahi hai.
        return Response(status_code=427)
    raw_body = await request.body()
    if not verify_hub_signature(
        settings.wa_app_secret, raw_body, request.headers.get("X-Hub-Signature-256")
    ):
        return Response(status_code=432)
    try:
        body = json.loads(raw_body.decode("utf-8"))
        payload, aes_key, iv = decrypt_flow_request(
            private_key_pem,
            encrypted_flow_data_b64=str(body.get("encrypted_flow_data") or ""),
            encrypted_aes_key_b64=str(body.get("encrypted_aes_key") or ""),
            initial_vector_b64=str(body.get("initial_vector") or ""),
        )
    except ImportError:
        # cryptography lib installed nahi — endpoint ready nahi.
        return Response(status_code=427)
    except Exception:
        # Payload khula nahi: galat key/token/tamper — 421.
        # Plaintext/key kabhi log nahi hota.
        return Response(status_code=421)
    try:
        encrypted = encrypt_flow_response(aes_key, iv, _flow_response(payload))
    except ImportError:
        return Response(status_code=427)
    except Exception:
        return Response(status_code=421)
    return Response(content=encrypted, media_type="text/plain", status_code=200)
