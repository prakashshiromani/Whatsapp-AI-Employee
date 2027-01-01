"""Discount queue (Shivam faisla 1 Jan 2027) — PC par chalega.

Live screenshot: Haircut ₹250 pending rehte "Kya kreatine 1600 mai
ho jaega" par sirf waiting jawab, "Hair spa 450 mai ho jayega" par
'discount cancel' type karne ko kaha gaya.

Niyam: 3 request tak admin ko jayengi, chauthi par cap message,
duplicate same service+amount par nayi request nahi.
"""
from app.agents.supervisor import match_services
from app.services.approval import MAX_PENDING_DISCOUNT_APPROVALS

SERVICES = [(1, "Haircut"), (2, "Keratin"), (3, "Hair Spa"), (4, "Beard")]


def test_kreatine_spelling_keratin_match():
    assert match_services("Kya kreatine 1600 mai ho jaega", SERVICES) == [
        (2, "Keratin")
    ]


def test_queue_cap_teen():
    assert MAX_PENDING_DISCOUNT_APPROVALS == 3


# Worker golden (PC DB): Haircut pending ke baad
# 1. "Kya kreatine 1600 mai ho jaega" -> Keratin request admin ko,
#    jawab me "bhej di hai (2/3)", 'discount cancel' kahin nahi.
# 2. Wahi dobara -> duplicate nahi, "pehle se pending hai".
# 3. "Hair spa 450 mai ho jayega" -> teesri request (3/3).
# 4. Chauthi alag service -> "already 3 request bheji hui hain",
#    nayi Approval row nahi banti.
# 5. Ek solve (approve/reject/expire) ke baad nayi request jaati hai.
