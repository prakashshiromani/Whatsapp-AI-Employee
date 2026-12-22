"""_resolve_discount_ask_reply regression (22 Dec 2026, matrix variant).

Bug: clarify ke baad ("1900 final price hai ya discount?") customer ne
"Keratin par kuch kam karo" bola -> "kam" ko choice maan kar 1900 DISCOUNT
(final Rs 600) ki approval request ban jati thi. Generic maang clarify ka
jawab nahi hai; clarify dobara hona chahiye. Pure test, DB nahi chahiye.
"""
import pytest

from app.agents.supervisor import _resolve_discount_ask_reply as resolve

PREV = {"ambiguous_inr": 1900}
PRICE = 2500


@pytest.mark.parametrize("msg", [
    "Keratin par kuch kam karo", "Keratin par discount do",
    "thoda sasta karo", "kuch kam kardo", "discount chahiye",
])
def test_generic_request_re_asks(msg):
    assert resolve(msg, PRICE, PREV) == (None, 1900)


@pytest.mark.parametrize("msg,expected", [
    ("discount", (1900, None)), ("discount wala", (1900, None)),
    ("final price", (600, None)), ("1900 final", (600, None)),
])
def test_real_clarify_answers_still_work(msg, expected):
    assert resolve(msg, PRICE, PREV) == expected
