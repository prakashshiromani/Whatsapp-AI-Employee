"""Lead ka sahi matlab (Shivam, 2027-01-01).

Lead = iraada dikhaya, booking confirm nahi ki.
Booking confirm = converted, lead nahi.
"""
from app.services.leads import lead_intent_from_result


def test_slot_dekha_booking_nahi_hot_lead():
    result = {
        "pending_offer": {
            "service_name": "Keratin + Hair Spa",
            "slots": ["2027-01-02T14:00:00+05:30"],
        },
        "pending_action": None,
    }
    assert lead_intent_from_result(result) == (
        "Keratin + Hair Spa", "hot")


def test_confirm_card_aaya_confirm_nahi_hot_lead():
    result = {
        "pending_action": {"tool_name": "book_appointment"},
        "pending_offer": {"service_name": "Haircut"},
    }
    assert lead_intent_from_result(result) == ("Haircut", "hot")


def test_discount_manga_warm_lead():
    result = {
        "discount_context": {"service_name": "Keratin"},
    }
    assert lead_intent_from_result(result) == ("Keratin", "warm")


def test_booking_ho_gayi_lead_nahi():
    result = {
        "reply": "Booking confirm ho gayi hai. Appointment ID: 20",
        "pending_action": None,
        "pending_offer": None,
        "pending_order": None,
        "discount_context": None,
    }
    assert lead_intent_from_result(result) is None


def test_order_summary_confirm_nahi_hot_lead():
    result = {
        "pending_order": {
            "items": [{"name": "Keratin"}, {"name": "Hair Spa"}],
        },
    }
    assert lead_intent_from_result(result) == (
        "Keratin + Hair Spa", "hot")
