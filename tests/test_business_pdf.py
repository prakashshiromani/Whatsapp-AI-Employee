"""Ek-PDF onboarding tests (morefix3) — pure + local DB.

    python -m pytest tests/test_business_pdf.py -q

Pure tests kahin bhi chalte hain. DB tests sirf local DB par
(cloud/Neon URL dikhe to skip — locked niyam); pehle local par
alembic upgrade head.
"""
from __future__ import annotations

import asyncio
import os
import uuid
from types import SimpleNamespace
from urllib.parse import urlparse

import pytest

from app.services.business_pdf import (
    BusinessPdfError, build_template_pdf, extract_business_draft,
    normalize_draft, parse_llm_json, template_lines,
)

LOCAL_DB = urlparse(os.environ.get("DATABASE_URL", "")).hostname in (
    None, "localhost", "127.0.0.1")
db_only = pytest.mark.skipif(
    not LOCAL_DB, reason="DB tests sirf local DB par")


# ---------------------------------------------------------------- pure

def test_normalize_contract_shape_and_synonyms():
    draft = normalize_draft({
        "business": {"name": "Glow Studio", "type": "salon",
                     "audience": "Men only", "phone": "99999",
                     "address": "Kanpur"},
        "services": [{"name": "Haircut", "price": "Rs. 300",
                      "duration_min": "30 min"}],
        "staff": [{"name": "Ravi", "services": "Haircut, Beard",
                   "start": "10 AM", "end": "7 PM",
                   "break_start": "13:00", "break_end": "14:00",
                   "weekly_off": ["Monday"]}],
        "hours": {"mon_fri": ["10:00", "19:00"], "sun": None},
        "closed_dates": [{"date": "2026-12-25", "label": "Christmas"}],
        "faqs": [{"q": "Home service?", "a": "Yes, 3 km tak."}],
    }, biz_type="salon")
    assert draft["business"]["audience"] == "mens"
    assert draft["services"] == [
        {"name": "Haircut", "price": 300, "duration_min": 30}]
    assert draft["staff"][0]["start"] == "10:00"
    assert draft["staff"][0]["end"] == "19:00"
    assert draft["staff"][0]["weekly_off"] == ["mon"]
    assert draft["hours"]["mon"] == ["10:00", "19:00"]
    assert draft["hours"]["fri"] == ["10:00", "19:00"]
    assert draft["hours"]["sun"] is None
    assert draft["closed_dates"] == [
        {"date": "2026-12-25", "label": "Christmas"}]
    assert draft["faqs"][0]["q"] == "Home service?"


def test_normalize_drops_bad_rows_with_warnings_not_silently():
    draft = normalize_draft({
        "services": [
            {"name": "Haircut", "price": "free"},
            {"name": "Beard", "price": 150},
            {"name": "Beard", "price": 200},
        ],
        "closed_dates": [{"date": "25-12-2026", "label": "Christmas"}],
    }, biz_type="salon")
    assert [s["name"] for s in draft["services"]] == ["Beard"]
    assert draft["closed_dates"] == []
    assert len(draft["warnings"]) >= 3


def test_normalize_strict_apply_rejects_bad_price():
    with pytest.raises(BusinessPdfError):
        normalize_draft(
            {"services": [{"name": "Haircut", "price": -50}]},
            biz_type="salon", strict=True)


def test_parse_llm_json_fenced_and_junk():
    assert parse_llm_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_llm_json('ye raha {"a": 2} bas') == {"a": 2}
    with pytest.raises(BusinessPdfError):
        parse_llm_json("koi json nahi hai")


@pytest.mark.parametrize("biz_type,item_label", [
    ("salon", "Services & Price"),
    ("kirana", "Items & Price"),
    ("clinic", "Services & Price"),
    ("coaching", "Courses & Fees"),
])
def test_template_pdf_bytes_and_headings(biz_type, item_label):
    pdf = build_template_pdf(biz_type)
    assert pdf.startswith(b"%PDF-")
    assert pdf.rstrip().endswith(b"%%EOF")
    text = pdf.decode("latin-1")
    for heading in ("Business details", item_label, "Working Hours",
                    "Holidays", "Common Questions", "Example:"):
        assert heading in text, heading
    # Generic template hai — kisi asal business ka data nahi.
    assert "Glow Studio Salon" not in text or biz_type == "salon"
    assert template_lines(biz_type)


class _FakeLLM:
    def __init__(self, text):
        self.text = text
        self.seen_prompt = ""

    async def generate(self, *, system_prompt, messages, tools=None):
        self.seen_prompt = system_prompt + messages[0]["content"]
        return SimpleNamespace(text=self.text)


def test_extract_with_mock_llm_and_injection_is_data_only():
    pdf = build_template_pdf("salon")
    llm = _FakeLLM(
        '{"business":{"name":"Test Salon","type":"salon",'
        '"audience":"both","phone":"","address":""},'
        '"services":[{"name":"Haircut","price":300,'
        '"duration_min":30}],"staff":[],"hours":{},'
        '"closed_dates":[],"faqs":[],"warnings":[]}')
    draft = asyncio.run(extract_business_draft(
        "setup.pdf", pdf, biz_type="salon", llm=llm))
    assert draft["business"]["name"] == "Test Salon"
    assert draft["services"][0]["price"] == 300
    # Prompt injection guard system prompt me pakka hai.
    assert "DATA ONLY" in llm.seen_prompt


def test_extract_rejects_non_pdf_and_oversize():
    with pytest.raises(BusinessPdfError):
        asyncio.run(extract_business_draft(
            "setup.txt", b"hello", biz_type="salon", llm=_FakeLLM("{}")))
    with pytest.raises(BusinessPdfError):
        asyncio.run(extract_business_draft(
            "setup.pdf", b"%PDF-" + b"x" * (10 * 1024 * 1024),
            biz_type="salon", llm=_FakeLLM("{}")))


def test_extract_llm_failure_falls_back_to_price_rows():
    class _Boom:
        async def generate(self, **kwargs):
            raise RuntimeError("provider down")

    # Template PDF me example price line hai; fallback use uthayega
    # ya khaali draft + saaf warning dega — chupchaap fail nahi.
    draft = asyncio.run(extract_business_draft(
        "setup.pdf", build_template_pdf("salon"),
        biz_type="salon", llm=_Boom()))
    assert any("AI abhi PDF poora nahi padh paya" in w
               for w in draft["warnings"])


# ---------------------------------------------------------------- DB

def _db():
    from sqlalchemy.ext.asyncio import (
        AsyncSession, async_sessionmaker, create_async_engine,
    )
    from sqlalchemy.pool import NullPool

    from app.config import get_settings

    engine = create_async_engine(
        get_settings().database_url, poolclass=NullPool)
    session = async_sessionmaker(
        bind=engine, class_=AsyncSession, expire_on_commit=False)
    return engine, session


def _seed():
    tag = uuid.uuid4().hex[:8]
    ids: dict = {}

    async def _main():
        from decimal import Decimal

        from pwdlib import PasswordHash

        from app.db.models import AdminUser, Business, Service, Staff

        engine, session_local = _db()
        async with session_local() as db:
            biz = Business(
                name=f"PDF Test {tag}", type="salon",
                owner_wa_id=f"91{tag}", opening_hours={},
                settings={}, onboarding_status="pending")
            db.add(biz)
            await db.flush()
            admin = AdminUser(
                business_id=biz.id, username=f"pdf-{tag}",
                password_hash=PasswordHash.recommended().hash("x"),
                role="owner")
            db.add(admin)
            db.add(Service(
                business_id=biz.id, name="Purana Haircut",
                price_inr=Decimal("200"), status="live", active=True))
            member = Staff(
                business_id=biz.id, name="Band Ravi",
                working_hours={}, active=False)
            db.add(member)
            await db.commit()
            ids.update(biz_id=biz.id, admin_id=admin.id,
                       staff_id=member.id)
        await engine.dispose()

    asyncio.run(_main())
    return ids


def _cleanup(ids):
    async def _main():
        from sqlalchemy import delete

        from app.db.models import Business

        engine, session_local = _db()
        async with session_local() as db:
            await db.execute(delete(Business).where(
                Business.id == ids["biz_id"]))
            await db.commit()
        await engine.dispose()

    asyncio.run(_main())


@db_only
def test_apply_one_transaction_and_holiday_label():
    from sqlalchemy import select

    from app.db.models import (
        Business, Document, SecurityEvent, Service, Staff,
    )
    from app.services.business_pdf import apply_business_draft

    ids = _seed()
    try:
        async def _main():
            engine, session_local = _db()
            async with session_local() as db:
                biz = await db.get(Business, ids["biz_id"])
                summary = await apply_business_draft(
                    db, biz, ids["admin_id"], {
                        "business": {
                            "name": "Naya Salon", "type": "salon",
                            "audience": "mens", "phone": "99999",
                            "address": "Kanpur"},
                        "services": [
                            {"name": "Haircut", "price": 300,
                             "duration_min": 30},
                            {"name": "Beard", "price": 150,
                             "duration_min": 15}],
                        "staff": [{
                            "name": "Band Ravi",
                            "services": ["Haircut"],
                            "start": "10:00", "end": "19:00",
                            "break_start": "13:00",
                            "break_end": "14:00",
                            "weekly_off": ["mon"]}],
                        "hours": {"mon": ["10:00", "19:00"],
                                  "sun": None},
                        "closed_dates": [{
                            "date": "2026-12-25",
                            "label": "Christmas"}],
                        "faqs": [{"q": "Home service?",
                                  "a": "Yes, 3 km tak."}],
                    })
                await db.commit()
                assert summary["services"] == 2
                assert summary["staff"] == 1
                assert summary["faq_doc_id"]
                live = (await db.execute(select(Service).where(
                    Service.business_id == ids["biz_id"],
                    Service.status == "live"))).scalars().all()
                assert {s.name for s in live} == {"Haircut", "Beard"}
                member = await db.get(Staff, ids["staff_id"])
                assert member.active is True  # band staff phir chalu
                assert member.working_hours["mon"] is None
                assert member.working_hours["breaks"] == [
                    ["13:00", "14:00"]]
                biz = await db.get(Business, ids["biz_id"])
                assert biz.name == "Naya Salon"
                assert biz.settings["audience"] == "mens"
                booking = biz.settings["booking"]
                assert booking["closed_dates"] == ["2026-12-25"]
                assert booking["closed_date_labels"] == {
                    "2026-12-25": "Christmas"}
                doc = await db.get(Document, summary["faq_doc_id"])
                assert doc.kind == "faq"
                assert "Home service?" in doc.content
                # Audit event ck_security_events_type ke andar ka
                # maujooda type use kare (naya naam = IntegrityError).
                events = (await db.execute(select(SecurityEvent).where(
                    SecurityEvent.business_id == ids["biz_id"]))).scalars().all()
                assert [e.event_type for e in events] == [
                    "price_draft_confirmed"]
                assert events[0].details["action"] == "business_pdf_apply"
            await engine.dispose()

        asyncio.run(_main())
    finally:
        _cleanup(ids)


@db_only
def test_apply_bad_draft_changes_nothing():
    from sqlalchemy import select

    from app.db.models import Business, Service
    from app.services.business_pdf import apply_business_draft

    ids = _seed()
    try:
        async def _main():
            engine, session_local = _db()
            async with session_local() as db:
                biz = await db.get(Business, ids["biz_id"])
                with pytest.raises(BusinessPdfError):
                    await apply_business_draft(
                        db, biz, ids["admin_id"], {
                            "business": {"name": "Badla Naam"},
                            "services": [{"name": "Haircut",
                                          "price": "free"}],
                        })
                await db.rollback()
                biz = await db.get(Business, ids["biz_id"])
                assert not biz.name.startswith("Badla")
                live = (await db.execute(select(Service).where(
                    Service.business_id == ids["biz_id"],
                    Service.status == "live"))).scalars().all()
                assert [s.name for s in live] == ["Purana Haircut"]
            await engine.dispose()

        asyncio.run(_main())
    finally:
        _cleanup(ids)


@db_only
def test_mobile_staff_activate_and_other_business_404():
    from app.api.mobile import (
        MobileError, mobile_settings_staff_activate,
    )
    from app.db.models import AdminUser, Business, Staff

    ids = _seed()
    try:
        async def _main():
            engine, session_local = _db()
            async with session_local() as db:
                biz = await db.get(Business, ids["biz_id"])
                admin = await db.get(AdminUser, ids["admin_id"])
                ctx = SimpleNamespace(admin=admin, biz=biz, session=None)
                result = await mobile_settings_staff_activate(
                    ids["staff_id"], ctx=ctx, db=db)
                assert result["ok"] is True
                member = await db.get(Staff, ids["staff_id"])
                assert member.active is True
                with pytest.raises(MobileError) as exc:
                    await mobile_settings_staff_activate(
                        999999999, ctx=ctx, db=db)
                assert exc.value.status_code == 404
            await engine.dispose()

        asyncio.run(_main())
    finally:
        _cleanup(ids)
