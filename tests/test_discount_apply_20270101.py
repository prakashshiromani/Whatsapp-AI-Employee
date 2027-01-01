"""2027-01-01 ID 16 discount-apply regression.

Booking pehle poori price par bani, discount baad me approve
 hua — booking price/collection me discount kata hi nahi tha.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace

from app.services.approval import apply_approved_discount_to_booking

NOW = datetime(2027, 1, 1, 15, 44, tzinfo=timezone.utc)


class _Scalars:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return _Scalars(self._rows)


class _FakeDb:
    def __init__(self, appts):
        self.appts = appts
        self.commits = 0

    async def get(self, model, pk):
        name = model.__name__
        if name == "Conversation":
            return SimpleNamespace(id=pk, customer_id=7)
        if name == "Customer":
            return SimpleNamespace(id=pk, business_id=3)
        return None

    async def execute(self, stmt):
        return _Result(self.appts)

    async def commit(self):
        self.commits += 1

    async def rollback(self):
        pass


def _approval(**over):
    action = {
        "type": "discount", "scope": "service", "service_id": 5,
        "service_name": "Haircut", "price_inr": 500,
        "discount_inr": 250, "final_price_inr": 250,
    }
    action.update(over)
    return SimpleNamespace(
        id=99, conversation_id=11, status="approved",
        action=action, created_at=NOW)


def _appt(**over):
    base = dict(
        id=16, business_id=3, customer_id=7, service_id=5,
        status="completed", price_inr=500, discount_inr=None,
        starts_at=NOW)
    base.update(over)
    return SimpleNamespace(**base)


def test_approved_discount_purani_booking_par_lagta_hai():
    appt = _appt()
    db = _FakeDb([appt])
    out = asyncio.run(apply_approved_discount_to_booking(db, _approval()))
    assert out == 16
    assert appt.price_inr == 250
    assert appt.discount_inr == 250
    assert db.commits == 1


def test_do_candidate_ho_to_kuch_nahi_badalta():
    a1, a2 = _appt(id=16), _appt(id=17)
    db = _FakeDb([a1, a2])
    out = asyncio.run(apply_approved_discount_to_booking(db, _approval()))
    assert out is None
    assert a1.price_inr == 500 and a2.price_inr == 500


def test_discount_pehle_laga_ho_to_dobara_nahi():
    appt = _appt(price_inr=250, discount_inr=250)
    db = _FakeDb([appt])
    out = asyncio.run(apply_approved_discount_to_booking(db, _approval()))
    assert out is None
    assert appt.price_inr == 250


def test_applied_marker_ho_to_wahi_id_wapas():
    db = _FakeDb([])
    out = asyncio.run(apply_approved_discount_to_booking(
        db, _approval(applied_appointment_id=16)))
    assert out == 16
    assert db.commits == 0
