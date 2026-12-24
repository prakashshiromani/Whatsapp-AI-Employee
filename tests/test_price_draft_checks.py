"""Step 4 pure tests — price draft checks (DB nahi chahiye)."""
from decimal import Decimal

from app.services.price_draft_checks import (
    DraftRow, check_price_draft, draft_can_confirm,
)

LIVE = [DraftRow("Keratin", Decimal("2500"), 120),
        DraftRow("Hair Spa", Decimal("899"), 45)]


def codes(issues):
    return {i.code for i in issues}


def test_empty_draft_blocks():
    issues = check_price_draft([], LIVE)
    assert codes(issues) == {"empty_draft"}
    assert not draft_can_confirm(issues)


def test_same_prices_no_issue():
    assert check_price_draft(list(LIVE), LIVE) == []


def test_duplicate_and_negative_block():
    draft = [DraftRow("Keratin", Decimal("2500")),
             DraftRow(" keratin ", Decimal("-5")),
             DraftRow("Hair Spa", Decimal("899"))]
    issues = check_price_draft(draft, LIVE)
    assert {"duplicate_name", "negative_price"} <= codes(issues)
    assert not draft_can_confirm(issues)


def test_zero_and_big_change_and_missing_warn_only():
    draft = [DraftRow("Keratin", Decimal("250"))]  # ek zero kam + Hair Spa gayab
    issues = check_price_draft(draft, LIVE)
    assert {"big_price_change", "missing_service"} <= codes(issues)
    assert draft_can_confirm(issues)  # warn hai, block nahi


def test_new_service_warns():
    draft = list(LIVE) + [DraftRow("Facial", Decimal("800"))]
    assert codes(check_price_draft(draft, LIVE)) == {"new_service"}
