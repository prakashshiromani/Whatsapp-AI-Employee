"""Audit-fix Agent C tests — Help Bot + Google + PDF/RAG.

Pure tests (DB nahi, asal Google/LLM call nahi):
    python -m pytest tests/test_audit_helpbot.py -q
"""
from __future__ import annotations

import asyncio
from decimal import Decimal
from types import SimpleNamespace

import pytest


def _biz(**over):
    base = dict(
        id=1, type="salon", timezone="Asia/Kolkata",
        name="Glow Studio",
        opening_hours={day: ["10:00", "19:00"] for day in
                       ("mon", "tue", "wed", "thu", "fri")},
        settings={"audience": "mens", "phone": "111",
                  "address": "Old Road"})
    base.update(over)
    return SimpleNamespace(**base)


# ------------------------------------------------------------- Q&A
def test_kb_ek_chhota_keyword_pakka_jawab_nahi():
    from app.services.help_bot import _kb_answer

    # Ek chhota keyword = pakka jawab nahi, unknown wala raasta.
    assert _kb_answer(_biz(), "google ka price kya hai?",
                      "hinglish") is None
    assert _kb_answer(_biz(), "bell kahan hai?", "hinglish") is None
    assert _kb_answer(_biz(), "today kya hai?", "hinglish") is None
    # Saaf topic par jawab milta hai.
    answer = _kb_answer(
        _biz(), "google sheet connect kaise karun?", "hinglish")
    assert answer and "Settings" in answer
    answer = _kb_answer(
        _biz(), "reminder kaise chalu karun?", "english")
    assert answer and "Settings" in answer


def test_price_warning_zero_ek_aur_badi_girawat():
    from app.services.help_bot import _price_warning

    assert _price_warning("Haircut", 300, 0, "english")
    assert _price_warning("Haircut", 300, 1, "hinglish")
    assert _price_warning("Haircut", 600, 200, "english")
    assert _price_warning("Haircut", 300, 350, "english") is None


# ------------------------------------------------- onboarding card
class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return SimpleNamespace(all=lambda: list(self._rows))

    def first(self):
        return self._rows[0] if self._rows else None


class _FakeDb:
    """_live_services + existing-FAQ query ke liye nakli DB."""

    def __init__(self, services):
        self._services = services
        self.calls = 0

    async def execute(self, _query):
        self.calls += 1
        if self.calls == 1:
            return _FakeResult(self._services)
        return _FakeResult([])


def test_onboarding_card_poora_sach():
    from app.services.help_bot import _onboarding_card

    live = [
        SimpleNamespace(name="Haircut", price_inr=Decimal("300")),
        SimpleNamespace(name="Beard", price_inr=Decimal("150")),
    ]
    draft = {
        "business": {"name": "New Glow", "type": "salon",
                     "audience": None, "phone": "222",
                     "address": ""},
        "services": [{"name": "Haircut", "price": 350,
                      "duration_min": 30}],
        "staff": [],
        "hours": {"mon": ["10:00", "20:00"]},
        "closed_dates": [],
        "faqs": [{"q": "Home service?", "a": "Haan, 3 km tak."}],
        "warnings": [],
    }
    card = asyncio.run(_onboarding_card(
        _FakeDb(live), _biz(), draft, "english"))
    # Gayab hone wali service card par saaf hai.
    assert [r["name"] for r in card["removed_services"]] == ["Beard"]
    # Profile purana -> naya.
    fields = {c["field"]: c for c in card["profile_changes"]}
    assert fields["name"]["old"] == "Glow Studio"
    assert fields["name"]["new"] == "New Glow"
    assert fields["phone"]["new"] == "222"
    # Audience khaali: purani bachi rahegi, chetaavni ke saath.
    assert card["audience_change"]["old"] == "mens"
    assert card["audience_change"]["new"] == "mens"
    assert card["audience_change"]["warning"]
    # FAQ jawab bhi payload me hai.
    assert card["faqs"][0]["answer"] == "Haan, 3 km tak."
    assert card["faqs"][0]["a"] == "Haan, 3 km tak."
    # Ek din timing: baaki din band card par saaf.
    assert {r["day"] for r in card["closed_days"]} == {
        "tue", "wed", "thu", "fri"}
    assert any("closed" in w for w in card["warnings"])


def test_effective_hours_merge_marker_baaki_din_band_nahi():
    from app.services.help_bot import _effective_hours

    draft = {"hours": {"mon": ["09:00", "20:00"]},
             "_merge_missing_hours": True,
             "_hours_explicit_closed": ["sun"]}
    hours = _effective_hours(_biz(), draft)
    assert hours["mon"] == ["09:00", "20:00"]
    assert hours["tue"] == ["10:00", "19:00"]  # purana bacha
    assert hours["sun"] is None  # explicit band


def test_draft_shape_contract_keys_aur_meta_chhupa():
    from app.services.help_bot import draft_shape

    draft = SimpleNamespace(
        id=5, title="Setup", status="pending",
        changes=[{"label": "Haircut", "old": "₹300", "new": "₹350"},
                 {"_meta": {"base_hash": "abc", "card": {
                     "removed_services": [{"name": "Beard"}],
                     "profile_changes": [],
                     "audience_change": {"old": "mens",
                                         "new": "mens"},
                     "faqs": [{"q": "Q", "a": "A", "answer": "A"}],
                     "hours": [], "closed_days": [],
                     "warnings": ["w"]}}}])
    shape = draft_shape(draft)
    assert shape["changes"] == [
        {"label": "Haircut", "old": "₹300", "new": "₹350"}]
    assert shape["removed_services"][0]["name"] == "Beard"
    assert shape["audience_change"]["old"] == "mens"
    assert shape["faqs"][0]["answer"] == "A"
    assert shape["warnings"] == ["w"]


# ------------------------------------------------------------- Undo
def _snap(price="300", settings=None, services=None):
    return {
        "business": {"name": "Glow", "type": "salon",
                     "opening_hours": {},
                     "settings": settings or {},
                     "onboarding_status": "completed"},
        "services": services if services is not None else [{
            "id": 1, "name": "Haircut", "price_inr": price,
            "offer_price_inr": None, "duration_min": 30,
            "unit_label": None, "status": "live", "active": True,
            "source_document_id": None}],
        "staff": [], "faq_docs": [],
    }


def test_undo_blockers_beech_ka_change():
    from app.services.help_bot import _undo_blockers, _snapshot_hash

    before, after = _snap("300"), _snap("600")
    # Haalat after jaisi hai: Undo chal sakta hai.
    assert _undo_blockers(before, after, _snap("600")) == []
    # Beech me manual price change: Undo rukega.
    assert _undo_blockers(before, after, _snap("700"))
    # Unrelated setting badli: Undo nahi rukta.
    current = _snap("600", settings={"reminder": True})
    assert _undo_blockers(before, after, current) == []
    # Naya live service baad me bana: Undo use udata, isliye ruke.
    current = _snap("600", services=[
        _snap("600")["services"][0],
        {"id": 2, "name": "Facial", "price_inr": "800",
         "offer_price_inr": None, "duration_min": 45,
         "unit_label": None, "status": "live", "active": True,
         "source_document_id": None}])
    assert _undo_blockers(before, after, current)
    # FAQ status badalna (index) stale nahi mana jata.
    a = _snap(); a["faq_docs"] = [{"id": 9, "content": "Q",
                                   "status": "pending_index",
                                   "chunk_count": 0}]
    b = _snap(); b["faq_docs"] = [{"id": 9, "content": "Q",
                                   "status": "indexed",
                                   "chunk_count": 3}]
    assert _snapshot_hash(a) == _snapshot_hash(b)


# ------------------------------------------------------- business_pdf
def test_normalize_price_warning_audience_none_marker():
    from app.services.business_pdf import normalize_draft

    draft = normalize_draft({
        "business": {"name": "", "type": "salon",
                     "audience": None, "phone": "", "address": ""},
        "services": [{"name": "Haircut", "price": 1}],
        "staff": [], "hours": {"mon": ["10:00", "19:00"]},
        "closed_dates": [], "faqs": [], "warnings": [],
        "_merge_missing_hours": True,
        "_hours_explicit_closed": ["sun"],
    }, biz_type="salon", lang="english")
    assert draft["business"]["audience"] is None
    assert draft["_merge_missing_hours"] is True
    assert draft["_hours_explicit_closed"] == ["sun"]
    assert any("Warning" in w and "Haircut" in w
               for w in draft["warnings"])


# ------------------------------------------------------------- Google
def _google_settings(**over):
    base = dict(jwt_secret="test-jwt-secret-0123456789",
                google_token_encryption_key="",
                google_client_id="cid", google_client_secret="cs",
                google_redirect_uri="https://example.com/cb")
    base.update(over)
    return SimpleNamespace(**base)


def test_google_state_nonce_single_use_aur_session_bound():
    from app.services.google_connect import (
        GoogleError, make_oauth_state, verify_oauth_state)

    cfg = _google_settings()
    state = make_oauth_state(
        business_id=1, admin_id=2, return_to="web",
        service="sheet", settings=cfg,
        session_fingerprint="cookie-value-1")
    # Galat session se callback nahi chalega.
    with pytest.raises(GoogleError):
        verify_oauth_state(state, settings=cfg,
                           session_fingerprint="doosra-cookie")
    payload = verify_oauth_state(
        state, settings=cfg, session_fingerprint="cookie-value-1")
    assert payload["business_id"] == 1
    # Wahi link dobara (replay) nahi chalega.
    with pytest.raises(GoogleError):
        verify_oauth_state(
            state, settings=cfg,
            session_fingerprint="cookie-value-1")


def test_google_encryption_env_key_baad_me_purana_token_khule():
    from cryptography.fernet import Fernet

    from app.services.google_connect import (
        decrypt_refresh_token, encrypt_refresh_token)

    old_cfg = _google_settings()
    cipher = encrypt_refresh_token("refresh-xyz", settings=old_cfg)
    assert "refresh-xyz" not in cipher
    # Env key baad me set ho: purana (derived) token phir bhi khule.
    new_cfg = _google_settings(
        google_token_encryption_key=Fernet.generate_key().decode())
    assert decrypt_refresh_token(cipher, settings=new_cfg) == \
        "refresh-xyz"
    cipher2 = encrypt_refresh_token("refresh-abc", settings=new_cfg)
    assert decrypt_refresh_token(cipher2, settings=new_cfg) == \
        "refresh-abc"


def test_google_scope_kam_se_kam():
    from app.services.google_connect import GOOGLE_SCOPES

    assert "auth/spreadsheets" not in GOOGLE_SCOPES
    assert "drive.file" in GOOGLE_SCOPES
    assert "calendar.events" in GOOGLE_SCOPES


def test_google_403_needs_reconnect_quota_nahi():
    import httpx

    from app.services.google_connect import GoogleClient, GoogleError

    def handler(request):
        return httpx.Response(403, json={"error": {
            "status": "PERMISSION_DENIED",
            "message": "The caller does not have permission"}})

    client = GoogleClient(_google_settings(),
                          transport=httpx.MockTransport(handler))
    with pytest.raises(GoogleError) as exc:
        asyncio.run(client.sheet_find_row("tok", "sheet1", 42))
    assert exc.value.needs_reconnect is True

    def quota_handler(request):
        return httpx.Response(403, json={"error": {
            "status": "RESOURCE_EXHAUSTED",
            "message": "Quota exceeded"}})

    client = GoogleClient(
        _google_settings(),
        transport=httpx.MockTransport(quota_handler))
    with pytest.raises(GoogleError) as exc:
        asyncio.run(client.sheet_find_row("tok", "sheet1", 42))
    assert exc.value.needs_reconnect is False


def test_google_sheet_find_row_9999_se_aage():
    import httpx

    from app.services.google_connect import GoogleClient

    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        values = [["x"]] * 10003 + [["42"]]
        return httpx.Response(200, json={"values": values})

    client = GoogleClient(_google_settings(),
                          transport=httpx.MockTransport(handler))
    row = asyncio.run(client.sheet_find_row("tok", "sheet1", 42))
    assert row == 10005
    assert "10000" not in seen["url"]


def test_google_settings_unavailable_jhootha_not_connected_nahi():
    from app.services.google_connect import google_settings_payload

    class _BoomDb:
        async def execute(self, _q):
            raise RuntimeError("table missing")

        async def rollback(self):
            return None

    payload = asyncio.run(google_settings_payload(
        _BoomDb(), 1, _google_settings()))
    assert payload["unavailable"] is True
    assert payload["status"] == "unavailable"
    assert payload["connected"] is False


def test_google_reauth_marker_payload_me_nahi_dikhta():
    from app.services.google_connect import (
        _reauth_services, connection_payload)

    conn = SimpleNamespace(
        sheet_enabled=False, calendar_enabled=True,
        google_email="a@example.com", status="connected",
        last_error="reauth_required:sheet")
    assert _reauth_services(conn) == {"sheet"}
    payload = connection_payload(conn, configured=True)
    assert payload["last_error"] == ""
    assert payload["calendar_enabled"] is True


# ---------------------------------------------------------- voice/PDF
def test_audio_mime_asal_bytes_se_aur_duration():
    import app.api.help_bot as api_hb

    assert api_hb._audio_mime(b"OggS....") == "audio/ogg"
    assert api_hb._audio_mime(
        b"\x00\x00\x00\x18ftypM4A rest") == "audio/mp4"
    assert api_hb._audio_mime(b"fake-audio-bytes") is None
    wav = (b"RIFF" + b"\x00" * 4 + b"WAVE" + b"\x00" * 16
           + (16000).to_bytes(4, "little") + b"\x00" * 12
           + b"\x00" * 16000)
    duration = api_hb._audio_duration_seconds(wav, "audio/wav")
    assert duration is not None and 0.9 < duration < 1.1


def test_pdf_truncation_sach_batata_hai(monkeypatch):
    import app.api.help_bot as api_hb

    monkeypatch.setattr(
        api_hb, "extract_pdf_text",
        lambda data, name, lang: "Haircut - 300\n" * 1000)

    async def _fake_handle(db, biz, admin_id, text, language=None):
        assert len(text) <= api_hb.hb.MAX_TEXT_CHARS
        return {"ok": True, "kind": "draft", "reply": "Draft.",
                "draft": {"id": 1}}

    monkeypatch.setattr(api_hb.hb, "handle_message", _fake_handle)

    class _FakeFile:
        filename = "list.pdf"

        async def read(self, n=-1):
            return b"%PDF-fake"

    out = asyncio.run(api_hb._handle_pdf(
        None, _biz(), 1, _FakeFile(), "", "english"))
    assert out["truncated"] is True
    assert "was not read" in out["reply"]
    assert "I have read the PDF" not in out["reply"]


# ---------------------------------------------------------------- RAG
def test_retrieve_db_status_filter_allowed_ids():
    from app.rag.retrieve import _filter_indexed_docs

    hits = [SimpleNamespace(doc_id=1), SimpleNamespace(doc_id=2),
            SimpleNamespace(doc_id=3)]
    out = asyncio.run(_filter_indexed_docs(
        hits, business_id=1, allowed_doc_ids={1, 3}))
    assert [h.doc_id for h in out] == [1, 3]


def test_ingest_text_cap():
    from app.rag.ingest import (
        DocumentValidationError, validate_and_extract_text)

    with pytest.raises(DocumentValidationError):
        validate_and_extract_text(
            "big.txt", b"x" * 2_000_001)
    name, text = validate_and_extract_text("a.txt", b"hello")
    assert text == "hello"
