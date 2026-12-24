"""Step 5 pure tests — bina DB, bina mcp SDK chalte hain.

Chalana: python -m pytest tests/test_step5_mcp_core.py -q
"""
from __future__ import annotations

import pytest

from app.mcp_server.core import (
    TOOL_SPECS, Identity, McpError, RateLimiter, audit_payload, authorize,
    generate_token, hash_token, identity_from_settings, mask_wa_id,
    validate_args, verify_token, visible_tools,
)

READ_ID = Identity(business_id=1, scopes=frozenset({"read"}))
WRITE_ID = Identity(business_id=1, scopes=frozenset({"read", "write"}))


def test_token_hash_verify():
    token = generate_token()
    assert token.startswith("wa_mcp_")
    assert verify_token(token, hash_token(token))
    assert not verify_token(token + "x", hash_token(token))
    assert not verify_token("galat", hash_token(token))
    assert token not in hash_token(token)


def test_identity_settings_se_revoked_aur_scope():
    token = generate_token()
    settings = {"mcp": {"tokens": [
        {"label": "purana", "hash": hash_token(generate_token()),
         "scopes": ["read"], "revoked": False},
        {"label": "claude-desktop", "hash": hash_token(token),
         "scopes": ["read", "admin"], "revoked": False},
    ]}}
    identity = identity_from_settings(7, settings, token)
    assert identity.business_id == 7
    assert identity.scopes == frozenset({"read"})  # anjaan scope gira
    settings["mcp"]["tokens"][1]["revoked"] = True
    assert identity_from_settings(7, settings, token) is None


def test_write_tool_do_gate():
    names = [s.name for s in visible_tools(READ_ID, write_enabled=True)]
    assert "create_booking" not in names
    names = [s.name for s in visible_tools(WRITE_ID, write_enabled=False)]
    assert "create_booking" not in names
    names = [s.name for s in visible_tools(WRITE_ID, write_enabled=True)]
    assert "create_booking" in names and "list_services" in names
    with pytest.raises(McpError):
        authorize(WRITE_ID, "create_booking", write_enabled=False)
    with pytest.raises(McpError):
        authorize(READ_ID, "cancel_booking", write_enabled=True)
    with pytest.raises(McpError):
        authorize(READ_ID, "delete_everything", write_enabled=True)


def test_business_id_aur_price_client_nahi_bhej_sakta():
    spec = TOOL_SPECS["list_bookings"]
    with pytest.raises(McpError):
        validate_args(spec, {"date_from": "2026-12-23", "business_id": 2})
    spec = TOOL_SPECS["create_booking"]
    base = {"service_id": 1, "staff_id": 1,
            "customer_wa_id": "919876543210",
            "starts_at": "2026-12-24T15:00:00+05:30", "request_id": "r1"}
    with pytest.raises(McpError):
        validate_args(spec, {**base, "price_inr": 1})
    with pytest.raises(McpError):
        validate_args(spec, {**base, "discount": 2000})
    with pytest.raises(McpError):
        validate_args(spec, {**base, "extra": 1})


def test_args_safai_limit_date_timezone():
    spec = TOOL_SPECS["list_bookings"]
    args = validate_args(spec, {"date_from": "2026-12-23", "limit": 9999})
    assert args["limit"] == 100
    with pytest.raises(McpError):
        validate_args(spec, {"date_from": "2026-12-23",
                             "date_to": "2027-02-01"})
    with pytest.raises(McpError):
        validate_args(spec, {"date_from": "23-12-2026"})
    spec = TOOL_SPECS["create_booking"]
    with pytest.raises(McpError):  # timezone bina datetime nahi
        validate_args(spec, {"service_id": 1, "staff_id": 1,
                             "customer_wa_id": "919876543210",
                             "starts_at": "2026-12-24T15:00:00",
                             "request_id": "r1"})
    args = validate_args(spec, {"service_id": 1, "staff_id": 1,
                                "customer_wa_id": "+91 98765-43210",
                                "starts_at": "2026-12-24T15:00:00+05:30",
                                "request_id": "r1",
                                "customer_name": "Prakash\x00\x1b[31m"})
    assert args["customer_wa_id"] == "919876543210"
    assert "\x00" not in args["customer_name"]


def test_mask_aur_audit_me_secret_nahi():
    assert mask_wa_id("919876543210") == "****3210"
    payload = audit_payload(WRITE_ID, "create_booking", True,
                            {"appointment_id": 9, "token": "wa_mcp_x",
                             "customer_wa_id": "919876543210"})
    assert payload["detail"] == {"appointment_id": 9}
    assert "wa_mcp_" not in str(payload)


def test_rate_limiter():
    now = [0.0]
    limiter = RateLimiter(per_minute=2, clock=lambda: now[0])
    assert limiter.allow("k") and limiter.allow("k")
    assert not limiter.allow("k")
    now[0] += 31  # aadha minute -> ek token wapas
    assert limiter.allow("k")
    assert limiter.allow("doosra")  # alag key alag bucket
