"""L12 (22 Dec 2026): staff-service mapping ka sach.

Code trace: engine mapping padhta hai (booking.py staff_eligible_
for_service slot/booking/reschedule par). Par jis service ki koi
mapping row nahi, us par saare staff eligible hain — isliye ID 9
Keratin Ravi ko gaya jabki Ravi tick nahi tha (Keratin ki mapping
khali thi). UI ab ye sach dikhata hai: Services par staff chips,
Settings me unmapped warning. Engine fallback badalna risky hai
(har purani business ki booking ruk jayegi), isliye nahi badla.
"""
from app.api.dashboard_q60 import mapping_state


def test_mapping_state_unmapped_means_all_staff():
    assert mapping_state([]) == "all"


def test_mapping_state_mapped_lists_staff():
    assert mapping_state([2]) == "mapped"


def test_engine_enforces_mapping_db():
    """PC DB test: mapped service par unmapped staff ko slot/booking
    nahi milta; unmapped service par sab eligible (fallback contract)."""
    import pytest

    pytest.importorskip("fastapi")
    pytest.skip("PC par chalega — VM par DB nahi hai")
