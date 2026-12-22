"""_choice_from_text regression: samay/tareekh ka ank list-option number nahi.

Bug (matrix, 22 Dec 2026): booking list khuli ho aur customer bole
"dopahar 1 baje" -> "1" pehla option ban jata tha, aur galat booking par
cancel confirm aata tha. Ye pure-logic test hai (DB nahi chahiye).
"""
import pytest

from app.agents.nodes import _choice_from_text

OPTS = [
    {"appointment_id": 554, "service_name": "Keratin", "label": "Keratin 4 Jan 3 PM"},
    {"appointment_id": 555, "service_name": "Keratin", "label": "Keratin 4 Jan 5 PM"},
]


@pytest.mark.parametrize("text", [
    "dopahar 1 baje", "agle hafte mangalwar dopahar 1 baje", "2 baje",
    "3:30 PM", "shaam 5 baje", "4 jan", "1 Jan ko", "5 tarikh",
])
def test_time_or_date_is_not_a_choice(text):
    assert _choice_from_text(text, OPTS) is None


@pytest.mark.parametrize("text,expected", [
    ("1", 554), ("2", 555), ("muje 2 chahiye", 555),
    ("pehla wala", 554), ("aakhri wali", 555), ("Appointment ID 555", 555),
])
def test_real_choice_still_works(text, expected):
    assert _choice_from_text(text, OPTS)["appointment_id"] == expected
