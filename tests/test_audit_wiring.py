"""Audit-fix wiring tests (28 Dec, Agent F follow-up).

Do wiring jo dusre agents ki file-seema ke bahar reh gayi thi:
1. search_kb DB status filter — graph ka ctx.db asal session
   registry ke rag_search_kb tak db= ban kar pahunche, taaki
   superseded FAQ ka purana jawab kabhi na aaye.
2. Google OAuth session-bound state — web dashboard state ko
   access_token cookie se bandhta hai (callback wahi cookie
   padhta hai, match pakka); mobile jaan-bujh kar bind nahi
   karta kyunki callback browser me mobile session hota hi
   nahi — bind karne par connect hamesha tootega.

Pure tests, DB/Google call nahi:
    python -m pytest tests/test_audit_wiring.py -q
"""
from __future__ import annotations

import asyncio
import inspect
from types import SimpleNamespace

import pytest


def _settings():
    return SimpleNamespace(
        jwt_secret="test-jwt-secret-for-audit-wiring",
        google_client_id="test-client-id",
        google_client_secret="test-client-secret",
        google_redirect_uri=(
            "https://whatsapp-ai-employee.onrender.com/api/google/callback"),
        google_token_encryption_key="",
    )


# ------------------------------------------------- search_kb db wiring

def test_search_kb_wrapper_injects_ctx_db():
    """Node ke andar (contextvar set) db= asal session jaye."""
    from app.agents import graph

    seen = {}

    async def fake_original(**kwargs):
        seen.update(kwargs)
        return ["chunk"]

    wrapped = graph._wrap_search_kb(fake_original)
    fake_session = object()
    ctx = SimpleNamespace(db=fake_session)

    async def run():
        return await graph._with_kb_db(
            ctx,
            lambda: wrapped(
                qdrant=object(), embedder=object(),
                business_id=7, query="timing kya hai"))

    assert asyncio.run(run()) == ["chunk"]
    assert seen["db"] is fake_session
    assert seen["business_id"] == 7
    # Node khatam hote hi contextvar saaf — agla turn/session
    # purana session galti se nahi uthayega.
    assert graph._KB_DB.get() is None


def test_search_kb_wrapper_explicit_db_wins():
    """Registry kabhi khud db=ctx.db de to wrapper override na kare."""
    from app.agents import graph

    seen = {}

    async def fake_original(**kwargs):
        seen.update(kwargs)
        return []

    wrapped = graph._wrap_search_kb(fake_original)
    explicit = object()
    ctx = SimpleNamespace(db=object())

    async def run():
        return await graph._with_kb_db(
            ctx,
            lambda: wrapped(
                qdrant=object(), embedder=object(), business_id=7,
                query="price", db=explicit))

    asyncio.run(run())
    assert seen["db"] is explicit


def test_search_kb_wrapper_outside_graph_no_fake_db():
    """Graph ke bahar seedha call ho to nakli session na bane."""
    from app.agents import graph

    seen = {}

    async def fake_original(**kwargs):
        seen.update(kwargs)
        return []

    wrapped = graph._wrap_search_kb(fake_original)
    asyncio.run(wrapped(
        qdrant=object(), embedder=object(), business_id=7,
        query="timing"))
    assert "db" not in seen


def test_registry_search_kb_is_wrapped_by_graph_import():
    """Graph import hote hi registry ka rag_search_kb wrapped ho."""
    from app.agents import graph  # noqa: F401  (import = wiring)
    from app.tools import registry

    assert getattr(
        registry.rag_search_kb, "_audit_wiring_db", False) is True


# ------------------------------------------- Google OAuth state wiring

def test_web_state_bound_to_cookie_session():
    """Dashboard: wahi cookie verify pass, doosri/koi-na cookie fail."""
    from app.services.google_connect import (
        GoogleError, make_oauth_state, verify_oauth_state)

    def fresh_state():
        return make_oauth_state(
            business_id=7, admin_id=3, return_to="web",
            service="sheet", settings=_settings(),
            session_fingerprint="web-cookie-value")

    payload = verify_oauth_state(
        fresh_state(), settings=_settings(),
        session_fingerprint="web-cookie-value")
    assert payload["business_id"] == 7
    # Asal cookie value state me kahin nahi, sirf hash (sfp).
    assert "web-cookie-value" not in fresh_state()

    with pytest.raises(GoogleError):
        verify_oauth_state(
            fresh_state(), settings=_settings(),
            session_fingerprint="doosri-cookie-value")
    with pytest.raises(GoogleError):
        verify_oauth_state(
            fresh_state(), settings=_settings(),
            session_fingerprint=None)


def test_mobile_state_callback_compatible_without_cookie():
    """Mobile: bind nahi, isliye bina cookie wala callback pass ho.

    Yahi wajah hai mobile endpoint session_fingerprint=None
    deta hai — callback phone browser me khulta hai, wahan
    mobile Bearer session milta hi nahi.
    """
    from app.services.google_connect import (
        make_oauth_state, verify_oauth_state)

    state = make_oauth_state(
        business_id=7, admin_id=3, return_to="mobile",
        service="calendar", settings=_settings(),
        session_fingerprint=None)
    payload = verify_oauth_state(
        state, settings=_settings(), session_fingerprint=None)
    assert payload["return_to"] == "mobile"
    assert "sfp" not in payload


def test_connect_endpoints_pass_expected_fingerprint():
    """Source guard: dashboard cookie de, mobile jaan-bujh kar None."""
    from app.api import dashboard, mobile

    dash_src = inspect.getsource(dashboard.settings_google_connect)
    assert "session_fingerprint=access_token" in dash_src

    mobile_src = inspect.getsource(mobile.mobile_google_connect_url)
    assert "session_fingerprint=None" in mobile_src


# ------------------------------------------ Test Chat Clear endpoint

def test_test_chat_clear_route_owner_only_and_scoped():
    """Clear endpoint hai, owner-only hai, scope teen taale wala hai."""
    from app.api import mobile

    paths = {getattr(r, "path", "") for r in mobile.router.routes}
    assert "/api/mobile/v1/test-chat/clear" in paths

    src = inspect.getsource(mobile.mobile_test_chat_clear)
    # Owner gate (staff login khulne par bhi staff clear nahi karega).
    assert "require_mobile_owner" in src
    # business_id/admin token se, client id se kabhi nahi.
    assert "Customer.business_id == ctx.biz.id" in src
    assert "test_wa_id(ctx.admin.id)" in src
    # Asal customer conversation kabhi scope me nahi aayegi.
    assert "Conversation.is_test.is_(True)" in src
