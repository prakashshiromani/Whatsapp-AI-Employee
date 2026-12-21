"""Test-chat isolation (audit C-23 / fix F-5).

/chat/stream har admin ka synthetic customer banata hai
(wa_id = test_admin_<id>, conversation.is_test=True). Engine wahi hai,
isliye test booking/order/lead ASAL tables me banti hai — dashboard ke
business numbers me inhe ginna nahi chahiye.

Marker sirf yahan defined hai; chat.py aur dashboard.py dono isi se
import karte hain taaki prefix kabhi drift na kare.

Kharcha (usage_log) jaan-bujh kar filter nahi hota — test chat ka LLM
kharcha asli kharcha hai, cost strip use dikhata rahega.
"""
from sqlalchemy import select

from app.db.models import Customer

TEST_WA_PREFIX = "test_admin_"


def test_wa_id(admin_id: int) -> str:
    """chat.py wala synthetic customer wa_id."""
    return f"{TEST_WA_PREFIX}{admin_id}"


def real_customer():
    """Query me Customer join ho to ye condition WHERE me add karo."""
    return Customer.wa_id.notlike(f"{TEST_WA_PREFIX}%")


def test_customer_ids():
    """Customer join na ho to: <Table>.customer_id.notin_(test_customer_ids())."""
    return select(Customer.id).where(Customer.wa_id.like(f"{TEST_WA_PREFIX}%"))
