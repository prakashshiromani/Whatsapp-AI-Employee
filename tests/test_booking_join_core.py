"""Booking JOIN + error_class guard pure tests — bina DB.

26 Dec 2026 latency2 matrix crash ki do jad:
1. book_appointment ka select(Service, Staff, Business) bina
   select_from ke — ON clause sirf constants se compare karta hai,
   SQLAlchemy ko left FROM nahi milta -> InvalidRequestError.
2. _log_tool_call error_class='db_error' (aur horizon_exceeded /
   past_date) seedha tool_calls me likhta tha — DB check constraint
   ck_tool_calls_error_class in naamo ko reject karta hai, log insert
   crash karke poora turn gira deta tha.

Sync tests, utf-8. DB proof test_booking_join_db.py me hai (PC).
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BOOKING = (ROOT / "app" / "services" / "booking.py").read_text(encoding="utf-8")
REGISTRY = (ROOT / "app" / "tools" / "registry.py").read_text(encoding="utf-8")


def _load_log_error_class():
    """Registry import kiye bina sirf guard helper chalao.

    Registry app ke bhaari imports khinchta hai; pure test ko sirf
    _LOG_ERROR_CLASSES / _LOG_ERROR_CLASS_MAP / _log_error_class
    chahiye, isliye AST se wahi teen cheezein nikaal kar exec karo.
    """
    tree = ast.parse(REGISTRY)
    keep = []
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name)
            and t.id in ("_LOG_ERROR_CLASSES", "_LOG_ERROR_CLASS_MAP")
            for t in node.targets
        ):
            keep.append(node)
        elif isinstance(node, ast.FunctionDef) and node.name == "_log_error_class":
            keep.append(node)
    assert len(keep) == 3, "guard helper registry me nahi mila"
    namespace: dict = {}
    exec(compile(ast.Module(body=keep, type_ignores=[]), "registry-guard", "exec"), namespace)
    return namespace["_log_error_class"]


# --- 1. JOIN shape ----------------------------------------------------

def test_book_appointment_join_select_from_service():
    fn = BOOKING.split("async def book_appointment(", 1)[1].split(
        "async def book_multi_appointment(", 1
    )[0]
    assert "select(Service, Staff, Business)\n            .select_from(Service)" in fn


def test_join_shape_compile_hota_hai():
    """Wahi shape dummy tables par compile — asal crash yahin tha."""
    sa = pytest.importorskip("sqlalchemy")
    from sqlalchemy.orm import DeclarativeBase

    class Base(DeclarativeBase):
        pass

    class Business(Base):
        __tablename__ = "businesses"
        id = sa.Column(sa.Integer, primary_key=True)

    class Service(Base):
        __tablename__ = "services"
        id = sa.Column(sa.Integer, primary_key=True)

    class Staff(Base):
        __tablename__ = "staff"
        id = sa.Column(sa.Integer, primary_key=True)

    # Bina select_from: wahi InvalidRequestError jo matrix me aaya.
    bad = (
        sa.select(Service, Staff, Business)
        .join(Staff, Staff.id == 1)
        .join(Business, Business.id == 2)
        .where(Service.id == 3)
    )
    with pytest.raises(sa.exc.InvalidRequestError):
        str(bad.compile())

    # Fix wala shape compile hota hai, FROM services se shuru.
    good = (
        sa.select(Service, Staff, Business)
        .select_from(Service)
        .join(Staff, Staff.id == 1)
        .join(Business, Business.id == 2)
        .where(Service.id == 3)
    )
    sql = str(good.compile())
    assert "FROM services JOIN staff" in sql
    assert "JOIN businesses" in sql


def test_check_slots_do_entity_join_waisa_hi():
    """select(Business, Service) 2-entity hai — left FROM ek hi bachta
    hai, ambiguous nahi. Bina wajah chheda nahi; shape band rakho."""
    assert "select(Business, Service)" in BOOKING


# --- 2. error_class guard ----------------------------------------------

def test_log_error_class_mapping():
    guard = _load_log_error_class()
    # Latent crash wale naam
    assert guard("db_error") == "unknown"
    assert guard("horizon_exceeded") == "validation"
    assert guard("past_date") == "validation"
    # Allowed naam waisa hi
    for allowed in (
        "timeout", "provider_5xx", "validation", "slot_taken",
        "grounding_block", "rate_limited", "unknown",
    ):
        assert guard(allowed) == allowed
    # status ok par None rehta hai; ajnabee naam unknown
    assert guard(None) is None
    assert guard("kuch_bhi_naya") == "unknown"


def test_guard_sirf_log_me_lagta_hai_return_nahi_badla():
    """Nodes horizon_exceeded/past_date/db_error return par branch
    karte hain — return dict ke naam waisi hi rehne chahiye."""
    assert '"error_class": "horizon_exceeded"' in REGISTRY
    assert '"error_class": "past_date"' in REGISTRY
    assert '"error_class": "db_error"' in REGISTRY
    # Guard _log_tool_call ke andar, row banne se pehle.
    log_fn = REGISTRY.split("async def _log_tool_call(", 1)[1]
    assert log_fn.index("error_class = _log_error_class(error_class)") < log_fn.index(
        "row = ToolCall("
    )
