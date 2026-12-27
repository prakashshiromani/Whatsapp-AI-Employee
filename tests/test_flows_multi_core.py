"""Flows multi-service select core tests (27 Dec 2026).

Pure tests: Flow JSON, signed flow_token, whitelist/cap,
nfm_reply parse, send payload shape, endpoint encryption
roundtrip. DB/agent turn asal proof PC matrix + phone par hai.
"""
import asyncio
import importlib.util
import json
import sys
import types
from pathlib import Path

import pytest


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


core = _load("flows_core", "app/services/flows_core.py")
FLOW_JSON = json.loads(Path("flows/service-select-flow.json").read_text(encoding="utf-8"))
WHATSAPP = Path("app/channels/whatsapp.py").read_text(encoding="utf-8")
JOBS = Path("app/worker/jobs.py").read_text(encoding="utf-8")
NODES = Path("app/agents/nodes.py").read_text(encoding="utf-8")
GRAPH = Path("app/agents/graph.py").read_text(encoding="utf-8")
CONFIG = Path("app/config.py").read_text(encoding="utf-8")
MAIN = Path("app/main.py").read_text(encoding="utf-8")
ENDPOINT = Path("app/api/flows.py").read_text(encoding="utf-8")

SECRET = "test-app-secret"
NOW = 1_800_000_000


def _whatsapp_module():
    # httpx/pydantic bina bhi parser + payload shape test ho:
    # halke stub lagao, asal module file hi load hoti hai.
    if "httpx" not in sys.modules:
        httpx = types.ModuleType("httpx")
        httpx.AsyncBaseTransport = object
        httpx.AsyncClient = object
        sys.modules["httpx"] = httpx
    if "pydantic" not in sys.modules:
        pydantic = types.ModuleType("pydantic")

        class BaseModel:
            def __init__(self, **kw):
                for k, v in kw.items():
                    setattr(self, k, v)

        pydantic.BaseModel = BaseModel
        pydantic.Field = lambda default_factory=None, **kw: (
            default_factory() if default_factory else None
        )
        sys.modules["pydantic"] = pydantic
    return _load("whatsapp_flows_test", "app/channels/whatsapp.py")


# --- Flow JSON ---

def test_flow_json_structure():
    assert FLOW_JSON["version"] == "7.3"
    assert "data_api_version" not in FLOW_JSON  # static, endpoint wired nahi
    screens = FLOW_JSON["screens"]
    assert len(screens) == 1
    screen = screens[0]
    assert screen["id"] == "SERVICES"
    assert screen["terminal"] is True
    assert FLOW_JSON["routing_model"] == {"SERVICES": []}
    services = screen["data"]["services"]
    assert services["type"] == "array"
    props = services["items"]["properties"]
    assert set(props) == {"id", "title", "description"}
    assert services["__example__"][0]["id"].startswith("service_")
    assert screen["data"]["flow_token"]["__example__"]


def test_flow_json_checkbox_max3_and_complete_payload():
    children = FLOW_JSON["screens"][0]["layout"]["children"]
    checkbox = next(c for c in children if c["type"] == "CheckboxGroup")
    assert checkbox["name"] == "selected_services"
    assert checkbox["required"] is True
    assert checkbox["min-selected-items"] == 1
    assert checkbox["max-selected-items"] == 3
    assert checkbox["data-source"] == "${data.services}"
    footer = next(c for c in children if c["type"] == "Footer")
    action = footer["on-click-action"]
    assert action["name"] == "complete"
    assert action["payload"]["selected_services"] == "${form.selected_services}"
    assert action["payload"]["flow_token"] == "${data.flow_token}"


# --- flow_token ---

def test_token_sign_verify_roundtrip():
    token = core.make_flow_token(
        SECRET, business_id=7, customer_id=42,
        date_iso="2026-12-28", time_cand={"hour12": 5, "minute": 0, "ampm": "pm"},
        now_ts=NOW, nonce="abc123",
    )
    assert token.startswith("flow1.")
    payload = core.verify_flow_token(
        SECRET, token, business_id=7, customer_id=42, now_ts=NOW + 60
    )
    assert payload["d"] == "2026-12-28"
    assert payload["t"]["hour12"] == 5


def test_token_tamper_expiry_and_identity_bandhan():
    token = core.make_flow_token(
        SECRET, business_id=7, customer_id=42, now_ts=NOW, nonce="abc123"
    )
    body, sig = token[len("flow1."):].split(".")
    tampered = "flow1." + ("A" if body[0] != "A" else "B") + body[1:] + "." + sig
    assert core.verify_flow_token(SECRET, tampered, business_id=7, customer_id=42, now_ts=NOW) is None
    assert core.verify_flow_token("galat-secret", token, business_id=7, customer_id=42, now_ts=NOW) is None
    assert core.verify_flow_token(SECRET, token, business_id=8, customer_id=42, now_ts=NOW) is None
    assert core.verify_flow_token(SECRET, token, business_id=7, customer_id=43, now_ts=NOW) is None
    expired = core.make_flow_token(
        SECRET, business_id=7, customer_id=42, now_ts=NOW, ttl_seconds=10, nonce="x"
    )
    assert core.verify_flow_token(SECRET, expired, business_id=7, customer_id=42, now_ts=NOW + 11) is None
    assert core.make_flow_token("", business_id=7, customer_id=42) is None
    assert core.verify_flow_token(SECRET, "flow_invalid", business_id=7, customer_id=42) is None
    assert core.verify_flow_token(SECRET, None, business_id=7, customer_id=42) is None


def test_token_replay_rok():
    token = core.make_flow_token(SECRET, business_id=7, customer_id=42, now_ts=NOW)
    prefs = core.mark_flow_token_used({}, token, exp=NOW + 3600, now_ts=NOW)
    assert core.is_flow_token_used(prefs, token, now_ts=NOW + 10) is True
    assert core.is_flow_token_used(prefs, token + "x", now_ts=NOW + 10) is False
    assert core.is_flow_token_used({}, token, now_ts=NOW) is False


# --- ids whitelist ---

def test_parse_and_whitelist_cap_dedupe():
    raw = ["service_3", "service_5", "service_3", "service_99", "junk", 7, "service_8"]
    selected = core.parse_selected_service_ids(raw)
    assert selected == [3, 5, 99, 7, 8]
    # 99 live nahi; cap 3 — 8 chauthi valid hai, kategi.
    assert core.whitelist_service_ids(selected, [3, 5, 7, 8]) == [3, 5, 7]
    assert core.parse_selected_service_ids("service_3") == []
    assert core.parse_selected_service_ids(None) == []
    assert core.whitelist_service_ids([1], []) == []


def test_build_flow_services_data_cap20_no_addon_row():
    items = [
        {"id": f"service_{i}", "title": f"S{i}", "description": "₹100 · 30 min"}
        for i in range(1, 26)
    ]
    items.append({"id": "service_0", "title": "Bas, aage badho", "description": ""})
    data = core.build_flow_services_data(items)
    assert len(data) == 20
    assert all(d["id"] != "service_0" for d in data)


# --- nfm_reply parse + send payload ---

def test_nfm_reply_parse():
    wa = _whatsapp_module()
    token, ids = wa.parse_flow_response(
        json.dumps({"flow_token": "flow1.abc.def", "selected_services": ["service_3", "service_5"]})
    )
    assert token == "flow1.abc.def"
    assert ids == ["service_3", "service_5"]
    assert wa.parse_flow_response("not-json") == (None, [])
    assert wa.parse_flow_response(None) == (None, [])
    assert wa.parse_flow_response({"selected_services": "service_3"}) == (None, [])


def test_nfm_reply_webhook_event_shape():
    wa = _whatsapp_module()
    payload = wa.WebhookPayload(entry=[{
        "changes": [{"value": {
            "metadata": {"phone_number_id": "123"},
            "contacts": [{"wa_id": "919999999999", "profile": {"name": "Test"}}],
            "messages": [{
                "from": "919999999999", "id": "wamid.1", "type": "interactive",
                "timestamp": "1800000000",
                "interactive": {
                    "type": "nfm_reply",
                    "nfm_reply": {
                        "name": "flow", "body": "Sent",
                        "response_json": json.dumps({
                            "flow_token": "flow1.abc.def",
                            "selected_services": ["service_3", "service_5"],
                        }),
                    },
                },
            }],
        }}],
    }])
    inbound, _statuses = wa.parse_webhook_events(payload)
    assert len(inbound) == 1
    assert inbound[0].reply_kind == "flow"
    assert inbound[0].reply_id == "flow1.abc.def"
    assert inbound[0].body == "flow_selected:service_3,service_5"


def test_send_flow_payload_shape():
    wa = _whatsapp_module()
    client = wa.MetaWhatsAppClient("", "")  # dry-run payload
    result = asyncio.run(client.send_flow_message(
        "919999999999", "Services chunein",
        flow_id="123456", flow_cta="Services chunein",
        flow_token="flow1.abc.def",
        services_data=[{"id": "service_3", "title": "Haircut", "description": "₹500 · 30 min"}],
        mode="draft",
    ))
    assert result["ok"] is True
    interactive = result["payload"]["interactive"]
    assert interactive["type"] == "flow"
    params = interactive["action"]["parameters"]
    assert params["flow_message_version"] == "3"
    assert params["flow_id"] == "123456"
    assert params["flow_token"] == "flow1.abc.def"
    assert params["mode"] == "draft"
    assert params["flow_action"] == "navigate"
    assert params["flow_action_payload"]["screen"] == "SERVICES"
    assert params["flow_action_payload"]["data"]["services"][0]["id"] == "service_3"
    # Khaali flow_id par fail — caller list par girega.
    bad = asyncio.run(client.send_flow_message(
        "919999999999", "x", flow_id="", flow_cta="x",
        flow_token="flow1.a.b", services_data=[{"id": "service_1", "title": "A"}],
    ))
    assert bad["ok"] is False


# --- endpoint encryption roundtrip ---

def test_endpoint_encryption_roundtrip():
    pytest.importorskip("cryptography")
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_pem = private_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode("utf-8")
    public_pem = private_key.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("utf-8")
    request_payload = {"version": "3.0", "action": "ping", "flow_token": "flow1.a.b"}
    encrypted = core.encrypt_flow_request_for_test(public_pem, request_payload)
    payload, aes_key, iv = core.decrypt_flow_request(
        private_pem,
        encrypted_flow_data_b64=encrypted["encrypted_flow_data"],
        encrypted_aes_key_b64=encrypted["encrypted_aes_key"],
        initial_vector_b64=encrypted["initial_vector"],
    )
    assert payload == request_payload
    # Jawab ulta IV se encrypt hota hai — wahi ulta karke khulta hai.
    import base64
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    response_b64 = core.encrypt_flow_response(aes_key, iv, {"data": {"status": "active"}})
    flipped = bytes(b ^ 0xFF for b in iv)
    plain = AESGCM(aes_key).decrypt(flipped, base64.b64decode(response_b64), None)
    assert json.loads(plain.decode("utf-8")) == {"data": {"status": "active"}}


def test_hub_signature():
    import hashlib
    import hmac as hmac_mod

    body = b'{"encrypted_flow_data":"x"}'
    sig = "sha256=" + hmac_mod.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    assert core.verify_hub_signature(SECRET, body, sig) is True
    assert core.verify_hub_signature(SECRET, body, "sha256=galat") is False
    assert core.verify_hub_signature("", body, sig) is False


# --- wiring source guards ---

def test_wiring_guards():
    # Config default band; mode draft/published hi.
    assert "wa_flow_enabled: bool = False" in CONFIG
    assert 'wa_flow_mode: str = "draft"' in CONFIG
    assert "wa_flow_private_key_pem" in CONFIG
    # Jobs: picker par hi Flow, fail par list, token verify + whitelist.
    assert '_pctx_send.get("kind") == "service_picker"' in JOBS
    assert "send service flow fail -> list fallback" in JOBS
    assert "verify_flow_token(" in JOBS
    assert "whitelist_service_ids(" in JOBS
    assert "is_flow_token_used(" in JOBS
    assert "flow_service_ids=_flow_ids or None" in JOBS
    # Graph: context merge, naya state key nahi.
    assert '"kind": "flow_selected"' in GRAPH
    # Nodes: flow single par add-on loop nahi.
    assert NODES.count('_pctx.get("kind") != "flow_selected"') == 2
    # Endpoint dormant sach + codes; main me router.
    assert "status_code=427" in ENDPOINT
    assert "status_code=432" in ENDPOINT
    assert "status_code=421" in ENDPOINT
    assert "include_router(flows_router)" in MAIN
    # WhatsApp: nfm_reply + flow send.
    assert '"nfm_reply"' in WHATSAPP
    assert '"flow_message_version": "3"' in WHATSAPP
