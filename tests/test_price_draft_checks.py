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


# --- 24 Dec phone proof: Beard Trim (PDF) vs Beard (live) ---
LIVE_SALON = [DraftRow("Haircut", Decimal("500"), 30),
              DraftRow("Beard", Decimal("200"), 15),
              DraftRow("Keratin", Decimal("2500"), 120)]


def test_beard_trim_beard_se_milta_hai():
    draft = [DraftRow("Haircut", Decimal("500"), 30),
             DraftRow("Beard Trim", Decimal("200"), 15),
             DraftRow("Keratin", Decimal("2000"), 120)]
    issues = check_price_draft(draft, LIVE_SALON)
    # Nayi service / band hone wali galat warning nahi; sirf saaf
    # name_matched note ki Confirm par naam badal jayega.
    assert codes(issues) == {"name_matched"}
    assert draft_can_confirm(issues)


def test_hair_cut_haircut_se_milta_hai():
    draft = [DraftRow("Hair Cut", Decimal("500")),
             DraftRow("Beard", Decimal("200")),
             DraftRow("Keratin", Decimal("2500"))]
    assert codes(check_price_draft(draft, LIVE_SALON)) == {"name_matched"}


def test_milte_julte_naam_par_big_change_bhi_pakda():
    draft = [DraftRow("Beard Trim", Decimal("20"))]  # ek zero kam
    issues = check_price_draft(draft, LIVE_SALON)
    assert "big_price_change" in codes(issues)
    assert "new_service" not in codes(issues)


def test_beard_aur_beard_trim_dono_duplicate_block():
    draft = [DraftRow("Beard", Decimal("200")),
             DraftRow("Beard Trim", Decimal("250"))]
    issues = check_price_draft(draft, LIVE_SALON)
    assert "duplicate_name" in codes(issues)
    assert not draft_can_confirm(issues)


def test_exact_naam_fuzzy_se_pehle():
    live = [DraftRow("Beard", Decimal("200")),
            DraftRow("Beard Trim", Decimal("300"))]
    draft = [DraftRow("Beard Trim", Decimal("300")),
             DraftRow("Beard", Decimal("200"))]
    assert check_price_draft(draft, live) == []


def test_ambiguous_milta_julta_guess_nahi():
    # Live me do milte-julte candidate: system guess nahi karega,
    # nayi service ki warning degi taaki owner khud dekhe.
    live = [DraftRow("Hair Spa", Decimal("899")),
            DraftRow("Hair Color", Decimal("1500"))]
    draft = [DraftRow("Hair", Decimal("500"))]
    assert "new_service" in codes(check_price_draft(draft, live))
