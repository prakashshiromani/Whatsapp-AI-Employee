"""Step 4 tests — price draft parse (pure) + draft/confirm/rollback (DB).

Pure tests bina DB chalte hain. DB tests PC ke local DB par chalte
hain (harness test_m6_dashboard.py wala pattern: apna business banao,
aakhir me cascade delete). Cloud/Neon URL dikhe to DB tests skip —
tests sirf local DB par (pakka niyam).

Chalana (PC, local DB):
    python -m pytest tests/test_step4_draft.py tests/test_price_draft_checks.py -q
"""
from __future__ import annotations

import asyncio
import uuid
from decimal import Decimal
from types import SimpleNamespace
from urllib.parse import urlparse

import pytest

from app.services.price_draft import format_price, parse_price_rows

# ------------------------------------------------------------ pure parse


def test_parse_currency_comma_decimal_duration():
    rows = parse_price_rows(
        "Keratin Treatment ₹2,500 120 min\n"
        "Hair Spa - Rs. 899 (45 mint)\n"
        "Facial INR 1,499.50 60 mins\n"
        "Hair Colour 1 hour ₹1,999\n"
    )
    assert [(r.name, r.price_inr, r.duration_min) for r in rows] == [
        ("Keratin Treatment", Decimal("2500"), 120),
        ("Hair Spa", Decimal("899"), 45),
        ("Facial", Decimal("1499.50"), 60),
        ("Hair Colour", Decimal("1999"), 60),
    ]


def test_parse_bare_price_and_suffix():
    rows = parse_price_rows("Haircut: 300\nBeard Trim 199/-\nAtta 10kg 450\n")
    assert [(r.name, r.price_inr) for r in rows] == [
        ("Haircut", Decimal("300")),
        ("Beard Trim", Decimal("199")),
        ("Atta 10kg", Decimal("450")),
    ]


def test_parse_header_footer_bina_price_chhodo():
    rows = parse_price_rows(
        "Glow Studio Price List\n"
        "Service Price Duration\n"
        "Haircut ₹300\n"
        "Total ₹300\n"
        "Page 2\n"
        "Contact 9876543210\n"
        "Thank you for visiting\n"
        "Random line bina price\n"
    )
    assert [r.name for r in rows] == ["Haircut"]


def test_parse_duplicate_rakho_checks_pakdega():
    rows = parse_price_rows("Keratin ₹2,000\nKeratin ₹2,200\n")
    assert len(rows) == 2


def test_parse_separator_dash_negative_nahi_par_chipka_sign_hai():
    rows = parse_price_rows("Hair Spa - Rs. 899\nSpa Day -₹500\n")
    assert rows[0].price_inr == Decimal("899")
    assert rows[1].price_inr == Decimal("-500")


def test_format_price():
    assert format_price(Decimal("2500")) == "₹2,500"
    assert format_price(Decimal("899.50")) == "₹899.50"
    assert format_price(None) is None


# ------------------------------------------------------------ DB harness


class _FakeEmbedder:
    model_name = "fake-embed"
    dim = 8

    async def embed_texts(self, texts):
        return [[0.1] * self.dim for _ in texts]


class _FakeUpload:
    """Asal UploadFile jaisa chunk-read: read(size) utne hi byte
    deta hai, aakhir me khaali b'' (EOF) — audit-fix ke baad
    upload code size dekar baar-baar padhta hai."""

    def __init__(self, filename: str, content: bytes):
        self.filename = filename
        self._content = content
        self._pos = 0
        self.read_sizes: list[int] = []

    async def read(self, size: int = -1) -> bytes:
        self.read_sizes.append(size)
        if size is None or size < 0:
            chunk = self._content[self._pos:]
            self._pos = len(self._content)
            return chunk
        chunk = self._content[self._pos:self._pos + size]
        self._pos += len(chunk)
        return chunk


def _make_session(monkeypatch):
    from sqlalchemy.ext.asyncio import (
        AsyncSession,
        async_sessionmaker,
        create_async_engine,
    )
    from sqlalchemy.pool import NullPool

    from app.config import get_settings

    monkeypatch.setenv("JWT_SECRET", "test-jwt-secret-with-at-least-32-characters")
    get_settings.cache_clear()
    url = get_settings().database_url
    host = urlparse(url).hostname or ""
    if host not in ("localhost", "127.0.0.1", "host.docker.internal",
                    "db", "postgres"):
        pytest.skip(f"DB test sirf local DB par — host {host!r} local nahi")
    engine = create_async_engine(url, poolclass=NullPool)
    session = async_sessionmaker(
        bind=engine, class_=AsyncSession, expire_on_commit=False
    )
    return engine, session


async def _seed(session, onboarding_status="price_list_uploaded") -> dict:
    from app.db.models import AdminUser, Business, Service, Staff, StaffService

    tag = uuid.uuid4().hex[:8]
    async with session() as s:
        biz = Business(
            name=f"Step4 Test Salon {tag}",
            type="salon",
            timezone="Asia/Kolkata",
            wa_phone_number_id=f"92{int(tag, 16) % 10**10:010d}",
            owner_wa_id=f"step4_owner_{tag}",
            opening_hours={},
            settings={},
            onboarding_status=onboarding_status,
        )
        s.add(biz)
        await s.flush()
        admin = AdminUser(
            business_id=biz.id,
            username=f"step4-owner-{tag}",
            password_hash="x",
            role="owner",
        )
        keratin = Service(business_id=biz.id, name="Keratin",
                          duration_min=120, price_inr=Decimal("2500"),
                          status="live", active=True)
        spa = Service(business_id=biz.id, name="Hair Spa",
                      duration_min=45, price_inr=Decimal("899"),
                      status="live", active=True)
        staff = Staff(business_id=biz.id, name="Ravi", working_hours={},
                      active=True)
        s.add_all([admin, keratin, spa, staff])
        await s.flush()
        s.add(StaffService(staff_id=staff.id, service_id=keratin.id))
        await s.commit()
        return {
            "business_id": biz.id,
            "admin_id": admin.id,
            "keratin_id": keratin.id,
            "spa_id": spa.id,
            "staff_id": staff.id,
        }


async def _cleanup(session, business_id: int) -> None:
    from sqlalchemy import delete

    from app.db.models import Business, RateLimitCounter, SecurityEvent

    async with session() as s:
        await s.execute(delete(SecurityEvent).where(
            SecurityEvent.business_id == business_id))
        await s.execute(delete(RateLimitCounter).where(
            RateLimitCounter.key == f"doc_upload:{business_id}"))
        biz = await s.get(Business, business_id)
        if biz is not None:
            await s.delete(biz)  # cascade: admin/services/docs/staff
        await s.commit()


def _run_db_test(monkeypatch, scenario, onboarding_status="price_list_uploaded"):
    from app.config import get_settings

    engine, session = _make_session(monkeypatch)
    ids: dict = {}
    try:
        ids = asyncio.run(_seed(session, onboarding_status))
        asyncio.run(scenario(session, ids))
    finally:
        if ids:
            asyncio.run(_cleanup(session, ids["business_id"]))
        asyncio.run(engine.dispose())
        get_settings.cache_clear()


async def _upload(session, ids, monkeypatch, *, filename, text, kind,
                  index_impl=None):
    """upload_document asal function, fake embedder/index ke saath."""
    from app.api import admin as admin_api
    from app.db.models import AdminUser

    if index_impl is not None:
        monkeypatch.setattr(admin_api, "index_document_text", index_impl)
    async with session() as s:
        admin = await s.get(AdminUser, ids["admin_id"])
        return await admin_api.upload_document(
            file=_FakeUpload(filename, text.encode("utf-8")),
            kind=kind,
            admin=admin,
            db=s,
            qdrant=object(),
            embedder=_FakeEmbedder(),
        )


async def _live_price(session, business_id, name):
    from sqlalchemy import select

    from app.db.models import Service

    async with session() as s:
        row = (
            await s.execute(select(Service).where(
                Service.business_id == business_id,
                Service.name == name,
                Service.status == "live",
            ))
        ).scalar_one_or_none()
        return (row.id, Decimal(row.price_inr)) if row else None


# ------------------------------------------------------------ DB tests


def test_draft_banta_hai_live_nahi_badalt(monkeypatch):
    async def scenario(session, ids):
        from sqlalchemy import select

        from app.db.models import Business, Document, Service
        from app.services.price_draft import draft_panel_data

        async def _index_mana(**kwargs):
            raise AssertionError("price_list RAG index nahi hona chahiye")

        result = await _upload(
            session, ids, monkeypatch, filename="price.txt", kind="price_list",
            text="Keratin ₹2,000\nHair Spa ₹899\n", index_impl=_index_mana,
        )
        assert result["status"] == "pending_index"
        assert result["draft_rows"] == 2
        assert result["chunks"] == 0
        # Bot wala live price abhi purana hai.
        assert await _live_price(session, ids["business_id"], "Keratin") == (
            ids["keratin_id"], Decimal("2500"))

        async with session() as s:
            biz = await s.get(Business, ids["business_id"])
            doc = await s.get(Document, result["id"])
            panel = await draft_panel_data(s, biz, doc)
        assert set(panel) == {"doc_id", "rows", "summary", "issues",
                              "can_confirm", "confirmed", "can_rollback"}
        # Keratin 2500→2000 (matched net −500), Hair Spa wahi price.
        assert panel["summary"] == {"total": 2, "changed": 1,
                                     "new": 0, "same": 1,
                                     "net_label": "−₹500",
                                     "net_kind": "down"}
        keratin_row = next(r for r in panel["rows"] if r["name"] == "Keratin")
        assert keratin_row["price"] == "₹2,000"
        assert keratin_row["live_price"] == "₹2,500"
        assert keratin_row["diff_label"] == "₹500 kam"
        assert keratin_row["duration_min"] == 120  # live se inherit
        assert panel["can_confirm"] is True
        assert panel["confirmed"] is False

        # Wahi file dobara: draft phir se nahi banta, edit reset nahi.
        async with session() as s:
            draft = (
                await s.execute(select(Service).where(
                    Service.business_id == ids["business_id"],
                    Service.status == "draft",
                    Service.name == "Keratin",
                ))
            ).scalar_one()
            draft.price_inr = Decimal("2100")
            await s.commit()
        again = await _upload(
            session, ids, monkeypatch, filename="price.txt", kind="price_list",
            text="Keratin ₹2,000\nHair Spa ₹899\n", index_impl=_index_mana,
        )
        assert again["id"] == result["id"]
        async with session() as s:
            drafts = (
                await s.execute(select(Service).where(
                    Service.business_id == ids["business_id"],
                    Service.status == "draft",
                ))
            ).scalars().all()
        assert len(drafts) == 2
        assert Decimal(next(d for d in drafts
                            if d.name == "Keratin").price_inr) == Decimal("2100")

    _run_db_test(monkeypatch, scenario)


def test_confirm_staff_mapping_aur_rollback(monkeypatch):
    async def scenario(session, ids):
        from sqlalchemy import select

        from app.db.models import (
            Business,
            Document,
            SecurityEvent,
            Service,
            StaffService,
        )
        from app.services.price_draft import (
            confirm_draft,
            draft_panel_data,
            rollback_draft,
        )

        result = await _upload(
            session, ids, monkeypatch, filename="price2.txt", kind="price_list",
            text="Keratin ₹2,000\nHair Spa ₹899\n",
        )
        async with session() as s:
            biz = await s.get(Business, ids["business_id"])
            doc = await s.get(Document, result["id"])
            await confirm_draft(s, biz, doc, ids["admin_id"])
            await s.commit()

        live_id, live_price = await _live_price(
            session, ids["business_id"], "Keratin")
        assert live_price == Decimal("2000")
        assert live_id != ids["keratin_id"]
        async with session() as s:
            old = await s.get(Service, ids["keratin_id"])
            assert old.status == "superseded"
            biz = await s.get(Business, ids["business_id"])
            doc = await s.get(Document, result["id"])
            assert doc.status == "indexed" and doc.chunk_count == 0
            assert biz.onboarding_status == "draft_confirmed"
            assert biz.settings["price_rollback"]["doc_id"] == result["id"]
            mapping = (
                await s.execute(select(StaffService).where(
                    StaffService.staff_id == ids["staff_id"],
                    StaffService.service_id == live_id,
                ))
            ).scalar_one_or_none()
            assert mapping is not None  # Ravi nayi Keratin par copy hua
            panel = await draft_panel_data(s, biz, doc)
            assert panel["confirmed"] is True
            assert panel["can_rollback"] is True
            events = (
                await s.execute(select(SecurityEvent).where(
                    SecurityEvent.business_id == ids["business_id"],
                    SecurityEvent.event_type == "price_draft_confirmed",
                ))
            ).scalars().all()
            assert [e.details["action"] for e in events] == ["confirm"]

            await rollback_draft(s, biz, admin_id=ids["admin_id"])
            await s.commit()

        assert await _live_price(session, ids["business_id"], "Keratin") == (
            ids["keratin_id"], Decimal("2500"))
        async with session() as s:
            biz = await s.get(Business, ids["business_id"])
            doc = await s.get(Document, result["id"])
            assert doc.status == "superseded"
            assert "price_rollback" not in (biz.settings or {})
            with pytest.raises(ValueError):
                await rollback_draft(s, biz)

    _run_db_test(monkeypatch, scenario)


def test_block_par_confirm_rukta_hai(monkeypatch):
    async def scenario(session, ids):
        from app.db.models import Business, Document
        from app.services.price_draft import confirm_draft, draft_panel_data

        result = await _upload(
            session, ids, monkeypatch, filename="dup.txt", kind="price_list",
            text="Keratin ₹2,000\nKeratin ₹2,200\nHair Spa ₹899\n",
        )
        async with session() as s:
            biz = await s.get(Business, ids["business_id"])
            doc = await s.get(Document, result["id"])
            panel = await draft_panel_data(s, biz, doc)
            assert panel["can_confirm"] is False
            assert "duplicate_name" in {i["code"] for i in panel["issues"]}
            with pytest.raises(ValueError):
                await confirm_draft(s, biz, doc, ids["admin_id"])
            await s.rollback()
        assert await _live_price(session, ids["business_id"], "Keratin") == (
            ids["keratin_id"], Decimal("2500"))

    _run_db_test(monkeypatch, scenario)


def test_delete_par_draft_band_live_safe(monkeypatch):
    async def scenario(session, ids):
        from sqlalchemy import select

        from app.api import admin as admin_api
        from app.db.models import AdminUser, Document, Service

        monkeypatch.setattr(admin_api, "delete_document_vectors",
                            lambda *a, **k: None)
        result = await _upload(
            session, ids, monkeypatch, filename="price3.txt", kind="price_list",
            text="Keratin ₹2,000\nHair Spa ₹899\n",
        )
        async with session() as s:
            admin = await s.get(AdminUser, ids["admin_id"])
            await admin_api.delete_document(
                result["id"], admin=admin, db=s, qdrant=object())
            drafts = (
                await s.execute(select(Service).where(
                    Service.business_id == ids["business_id"],
                    Service.status == "draft",
                ))
            ).scalars().all()
            doc = await s.get(Document, result["id"])
        assert drafts == []
        assert doc.status == "deleted"
        assert await _live_price(session, ids["business_id"], "Keratin") == (
            ids["keratin_id"], Decimal("2500"))

        # Wahi file phir dalo to doc revive hokar draft phir banta hai
        # (unique sha ki wajah se nayi row ban hi nahi sakti thi).
        revived = await _upload(
            session, ids, monkeypatch, filename="price3.txt", kind="price_list",
            text="Keratin ₹2,000\nHair Spa ₹899\n",
        )
        assert revived["id"] == result["id"]
        assert revived["status"] == "pending_index"
        assert revived["draft_rows"] == 2

    _run_db_test(monkeypatch, scenario)


def test_non_price_supersede_sirf_safal_index_par(monkeypatch):
    async def scenario(session, ids):
        from app.db.models import Document

        async def _index_ok(**kwargs):
            return SimpleNamespace(chunk_count=3, flagged_injection=False)

        async def _index_fail(**kwargs):
            raise RuntimeError("embedder down")

        v1 = await _upload(
            session, ids, monkeypatch, filename="policy.txt", kind="policy",
            text="Cancellation policy version ek.", index_impl=_index_ok,
        )
        assert v1["status"] == "indexed"

        v2 = await _upload(
            session, ids, monkeypatch, filename="policy.txt", kind="policy",
            text="Cancellation policy version do, badli hui.",
            index_impl=_index_fail,
        )
        assert v2["status"] == "failed"
        async with session() as s:
            doc1 = await s.get(Document, v1["id"])
        assert doc1.status == "indexed"  # purana live raha

        v3 = await _upload(
            session, ids, monkeypatch, filename="policy.txt", kind="policy",
            text="Cancellation policy version teen, aur badli.",
            index_impl=_index_ok,
        )
        assert v3["status"] == "indexed"
        async with session() as s:
            doc1 = await s.get(Document, v1["id"])
        assert doc1.status == "superseded"
        assert doc1.superseded_by == v3["id"]

    _run_db_test(monkeypatch, scenario)


def test_khali_draft_panel_block_dikhata_hai(monkeypatch):
    async def scenario(session, ids):
        from app.db.models import Business, Document
        from app.services.price_draft import draft_panel_data

        result = await _upload(
            session, ids, monkeypatch, filename="khali.txt", kind="price_list",
            text="Hello duniya\nIsme koi price nahi hai\n",
        )
        assert result["draft_rows"] == 0
        async with session() as s:
            biz = await s.get(Business, ids["business_id"])
            doc = await s.get(Document, result["id"])
            panel = await draft_panel_data(s, biz, doc)
        assert panel["rows"] == []
        assert panel["can_confirm"] is False
        assert {i["code"] for i in panel["issues"]} == {"empty_draft"}

    _run_db_test(monkeypatch, scenario)


def test_confirm_completed_onboarding_nahi_chhuta(monkeypatch):
    async def scenario(session, ids):
        from app.db.models import Business, Document
        from app.services.price_draft import confirm_draft

        result = await _upload(
            session, ids, monkeypatch, filename="price4.txt", kind="price_list",
            text="Keratin ₹2,000\nHair Spa ₹899\n",
        )
        async with session() as s:
            biz = await s.get(Business, ids["business_id"])
            doc = await s.get(Document, result["id"])
            await confirm_draft(s, biz, doc, ids["admin_id"])
            await s.commit()
            biz = await s.get(Business, ids["business_id"])
        assert biz.onboarding_status == "completed"

    _run_db_test(monkeypatch, scenario, onboarding_status="completed")


def test_milta_julta_naam_panel_aur_staff_mapping(monkeypatch):
    """24 Dec phone proof: PDF 'Keratin Treatment', live 'Keratin' —
    nayi service nahi, live price mile, Confirm par staff mapping copy."""
    async def scenario(session, ids):
        from sqlalchemy import select

        from app.db.models import Business, Document, StaffService
        from app.services.price_draft import confirm_draft, draft_panel_data

        result = await _upload(
            session, ids, monkeypatch, filename="price3.txt",
            kind="price_list",
            text="Keratin Treatment ₹2,000\nHair Spa ₹899\n",
        )
        async with session() as s:
            biz = await s.get(Business, ids["business_id"])
            doc = await s.get(Document, result["id"])
            panel = await draft_panel_data(s, biz, doc)
        codes = {i["code"] for i in panel["issues"]}
        assert "new_service" not in codes
        assert "missing_service" not in codes
        assert codes == {"name_matched"}
        row = next(r for r in panel["rows"]
                   if r["name"] == "Keratin Treatment")
        assert row["live_price"] == "₹2,500"
        assert row["live_name"] == "Keratin"
        assert row["diff_kind"] == "down"
        assert row["duration_min"] == 120  # live se inherit

        async with session() as s:
            biz = await s.get(Business, ids["business_id"])
            doc = await s.get(Document, result["id"])
            await confirm_draft(s, biz, doc, ids["admin_id"])
            await s.commit()
        live_id, live_price = await _live_price(
            session, ids["business_id"], "Keratin Treatment")
        assert live_price == Decimal("2000")
        async with session() as s:
            mapping = (
                await s.execute(select(StaffService).where(
                    StaffService.staff_id == ids["staff_id"],
                    StaffService.service_id == live_id,
                ))
            ).scalar_one_or_none()
            assert mapping is not None  # Ravi nayi row par copy hua

    _run_db_test(monkeypatch, scenario)


def test_confirm_asal_phone_haalat_beard_trim_keratin(monkeypatch):
    """24 Dec phone proof asal haalat: live Haircut/Beard/Facial/
    Keratin 2500/Hair Spa, draft Beard Trim + Keratin 2000.
    Confirm safal, naam Beard Trim live, staff mapping copy,
    dobara Confirm idempotent (500/err nahi), rollback purana wapas."""
    async def scenario(session, ids):
        from sqlalchemy import select

        from app.db.models import (
            Business, Document, Service, Staff, StaffService,
        )
        from app.services.price_draft import confirm_draft, rollback_draft

        async with session() as s:
            extra = [
                Service(business_id=ids["business_id"], name="Haircut",
                        duration_min=30, price_inr=Decimal("500"),
                        status="live", active=True),
                Service(business_id=ids["business_id"], name="Beard",
                        duration_min=15, price_inr=Decimal("200"),
                        status="live", active=True),
                Service(business_id=ids["business_id"], name="Facial",
                        duration_min=45, price_inr=Decimal("800"),
                        status="live", active=True),
            ]
            sana = Staff(business_id=ids["business_id"], name="Sana",
                         working_hours={}, active=True)
            s.add_all(extra + [sana])
            await s.flush()
            s.add_all([
                StaffService(staff_id=ids["staff_id"],
                             service_id=extra[1].id),   # Ravi -> Beard
                StaffService(staff_id=sana.id,
                             service_id=extra[1].id),   # Sana -> Beard
                StaffService(staff_id=sana.id,
                             service_id=ids["keratin_id"]),
            ])
            await s.commit()
            sana_id = sana.id

        result = await _upload(
            session, ids, monkeypatch, filename="price-list.txt",
            kind="price_list",
            text=("Haircut - Rs 500 - 30 min\n"
                  "Beard Trim - Rs 200 - 15 min\n"
                  "Facial - Rs 800 - 60 min\n"
                  "Keratin - Rs 2000 - 120 min\n"
                  "Hair Spa - Rs 899 - 45 min\n"),
        )
        async with session() as s:
            biz = await s.get(Business, ids["business_id"])
            doc = await s.get(Document, result["id"])
            out = await confirm_draft(s, biz, doc, ids["admin_id"])
            await s.commit()
            assert out["new_ids"]
        beard = await _live_price(session, ids["business_id"], "Beard Trim")
        keratin = await _live_price(session, ids["business_id"], "Keratin")
        assert beard is not None and beard[1] == Decimal("200")
        assert keratin is not None and keratin[1] == Decimal("2000")
        assert await _live_price(session, ids["business_id"], "Beard") is None
        async with session() as s:
            maps = {
                (m.staff_id, m.service_id)
                for m in (await s.execute(select(StaffService))).scalars()
            }
        assert (ids["staff_id"], beard[0]) in maps
        assert (sana_id, beard[0]) in maps
        assert (sana_id, keratin[0]) in maps

        # Dobara Confirm (double-click): err/500 nahi, kuch nahi badla.
        async with session() as s:
            biz = await s.get(Business, ids["business_id"])
            doc = await s.get(Document, result["id"])
            out2 = await confirm_draft(s, biz, doc, ids["admin_id"])
            await s.commit()
            assert out2.get("already_confirmed") is True
        assert (await _live_price(
            session, ids["business_id"], "Keratin"))[1] == Decimal("2000")

        async with session() as s:
            biz = await s.get(Business, ids["business_id"])
            await rollback_draft(s, biz, admin_id=ids["admin_id"])
            await s.commit()
        assert (await _live_price(
            session, ids["business_id"], "Keratin"))[1] == Decimal("2500")
        assert await _live_price(
            session, ids["business_id"], "Beard") is not None

    _run_db_test(monkeypatch, scenario)


def test_confirm_route_db_error_par_500_nahi(monkeypatch):
    """Confirm route: DB error aaye to Internal Server Error page
    nahi — rollback + saaf err redirect (24 Dec phone proof)."""
    from types import SimpleNamespace

    from sqlalchemy.exc import IntegrityError

    from app.api import dashboard as dash

    class _FakeDB:
        def __init__(self):
            self.rollbacks = 0
            self.commits = 0

        async def rollback(self):
            self.rollbacks += 1

        async def commit(self):
            self.commits += 1

    admin = SimpleNamespace(id=1, role="owner", language="hinglish")
    biz = SimpleNamespace(id=1, settings={})
    doc = SimpleNamespace(id=7, kind="price_list", status="pending_index")
    fake_db = _FakeDB()

    async def _admin(db, token):
        return admin, biz

    async def _gate(db, request, admin_, biz_, endpoint):
        return None

    async def _doc(db, biz_, doc_id):
        return doc

    async def _confirm(db, biz_, doc_, admin_id):
        raise IntegrityError("INSERT", {}, Exception("duplicate key"))

    monkeypatch.setattr(dash, "_get_dashboard_admin", _admin)
    monkeypatch.setattr(dash, "_owner_gate", _gate)
    monkeypatch.setattr(dash, "_get_price_list_doc", _doc)
    monkeypatch.setattr(dash, "confirm_draft", _confirm)

    resp = asyncio.run(dash.documents_draft_confirm(
        request=SimpleNamespace(), doc_id=7, next="",
        access_token="x", db=fake_db))
    assert resp.status_code == 303
    assert "err=" in resp.headers["location"]
    assert fake_db.rollbacks == 1 and fake_db.commits == 0
