"""UI fix pack (21 Dec 2026) — Q1-Q11 tests.

Grouping/badge/name helpers pure hain (DB nahi chahiye); template aur
i18n asserts file-read se hain. PC par: pytest tests/test_ui_fix_bookings.py
"""
from pathlib import Path

from app.api.dashboard import _bold_parts, _booking_badge, _group_bookings, _title_name
from app.i18n import TRANSLATIONS

ROOT = Path(__file__).resolve().parents[1]


def _item(status: str, is_past: bool, i: int) -> dict:
    return {"id": i, "status": status, "is_past": is_past}


# ---------- Q4: grouping ----------
def test_group_today_needs_update_first():
    items = [
        _item("completed", True, 1),
        _item("confirmed", True, 2),
        _item("confirmed", False, 3),
        _item("cancelled", True, 4),
        _item("confirmed", True, 5),
        _item("no_show", True, 6),
    ]
    sections = _group_bookings(items, is_today=True)
    # 2026-12-22 update: cancelled/no-show apne "Cancel hui" section
    # me sabse neeche (delta-q60 spec-q60.md §5 — ID 8 cancelled
    # "Earlier" me galat baitha tha); earlier sirf completed.
    assert [s["key"] for s in sections] == [
        "needs_update", "upcoming", "earlier", "cancelled",
    ]
    assert [a["id"] for a in sections[0]["items"]] == [2, 5]
    assert [a["id"] for a in sections[1]["items"]] == [3]
    assert [a["id"] for a in sections[2]["items"]] == [1]
    assert [a["id"] for a in sections[3]["items"]] == [4, 6]
    assert sections[3]["title_key"] == "bookings.cancelled_group"


def test_group_today_no_needs_update_hides_section():
    sections = _group_bookings([_item("confirmed", False, 1)], is_today=True)
    assert [s["key"] for s in sections] == ["upcoming"]


def test_group_other_day_single_list():
    items = [_item("confirmed", True, 1), _item("completed", True, 2)]
    sections = _group_bookings(items, is_today=False)
    assert len(sections) == 1 and sections[0]["key"] == "all"
    # 2026-12-22 update: section heading hamesha dikhta hai, ek
    # section ho tab bhi (delta-q60 spec-q60.md §5) — isliye
    # title_key None nahi, "bookings.day_list" hai.
    assert sections[0]["title_key"] == "bookings.day_list"
    assert [a["id"] for a in sections[0]["items"]] == [1, 2]


def test_group_empty():
    assert _group_bookings([], is_today=True) == []
    assert _group_bookings([], is_today=False) == []


# ---------- Q5: status badge rang + label ----------
def test_booking_badge_variants_and_labels():
    assert _booking_badge("confirmed", "english") == ("info", "Confirmed")
    assert _booking_badge("completed", "english") == ("done", "Completed")
    assert _booking_badge("cancelled", "english") == ("cancel", "Cancelled")
    assert _booking_badge("no_show", "english") == ("noshow", "No-show")
    assert _booking_badge("completed", "hindi")[1] == "पूरा हुआ"
    # Booking ke alawa status purane _badge par girta hai
    assert _booking_badge("pending", "english")[0] == "pend"


# ---------- Q10: naam Title Case + bold tukde ----------
def test_title_name():
    assert _title_name("prakash") == "Prakash"
    assert _title_name("prakash kumar") == "Prakash Kumar"
    assert _title_name("917309772423") == "917309772423"
    assert _title_name("") == ""
    assert _title_name(None) == ""


def test_bold_parts_quote_numbers():
    parts = _bold_parts("Keratin 1200 me kar do, 52% discount", r"₹?\d[\d,]*(?:\.\d+)?%?")
    bold = [p["text"] for p in parts if p["bold"]]
    assert bold == ["1200", "52%"]
    assert "".join(p["text"] for p in parts) == "Keratin 1200 me kar do, 52% discount"


def test_bold_parts_expiry_duration():
    parts = _bold_parts("This request expires in 23 hours", r"\d+\s*\S+")
    assert [p["text"] for p in parts if p["bold"]] == ["23 hours"]


# ---------- i18n: nayi keys teeno bhashaon me ----------
NEW_KEYS = [
    "bookings.confirm_cancel_q", "bookings.confirm_noshow_q", "bookings.done",
    "bookings.earlier", "bookings.empty_big", "bookings.empty_sub",
    "bookings.more_actions", "bookings.needs_update", "bookings.needs_update_sub",
    "bookings.open_details", "bookings.status_cancelled", "bookings.status_completed",
    "bookings.status_confirmed", "bookings.status_no_show", "bookings.today_count",
    "bookings.upcoming", "login.footer",
    "approvals.high_discount_warn_pre", "approvals.high_discount_warn_post",
]


def test_new_i18n_keys_all_languages():
    for key in NEW_KEYS:
        entry = TRANSLATIONS.get(key)
        assert entry, f"key missing: {key}"
        for lang in ("hinglish", "english", "hindi"):
            assert entry.get(lang), f"{key} me {lang} khaali hai"


# ---------- Template asserts: routes/fields wahi, purani cheezein gayi ----------
def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def test_login_fields_unchanged():
    html = _read("app/templates/login.html")
    assert 'action="/dashboard/login"' in html
    for field in ('name="username"', 'name="password"', 'name="remember"', 'name="next"'):
        assert field in html, field
    assert "login-card" in html
    assert "t('login.hint')" in html  # hardcoded hint gaya


def test_bookings_routes_unchanged_and_new_ui():
    html = _read("app/templates/bookings.html")
    assert "/dashboard/bookings/{{ a.id }}/status" in html
    assert "/dashboard/bookings/{{ a.id }}/reschedule" in html
    for field in ('name="status"', 'name="date_q"', 'name="new_date"', 'name="new_time"'):
        assert field in html, field
    assert 'value="completed"' in html and 'value="cancelled"' in html and 'value="no_show"' in html
    # Q1-Q3 nayi pehchan
    assert "data-open-sheet" in html and "bk-sheet-backdrop" in html
    assert "bk-strip" in html and "data-bk-cal-form" in html
    assert "data-bk-menu" in html
    # Purana range-form + dikhai dene wala View button gaya
    assert "range-form" not in html


def test_approvals_warning_i18n_and_bold():
    html = _read("app/templates/approvals.html")
    assert "Dhyaan dein: ye" not in html  # hardcoded Hinglish warning gaya
    assert "approvals.high_discount_warn_pre" in html
    assert "customer_message_parts" in html and "expires_parts" in html
    assert 'name="confirm_high_discount"' in html


def test_bell_badge_no_pending_fallback():
    base = _read("app/templates/base.html")
    # Q11/Q13b: bell badge ka fallback 0 hai, pending_approvals
    # nahi (P19 separation). Pending badges (sidebar/bottom nav)
    # me "else pending_approvals" jaayaz hai — isliye assert
    # bell-specific hai, poori file par nahi.
    assert "{% set _notif_badge = notif_unseen if notif_unseen is defined else 0 %}" in base
    bell_lines = [ln for ln in base.splitlines() if "data-notif-badge" in ln]
    assert bell_lines, "bell badge span nahi mila"
    for ln in bell_lines:
        assert "_notif_badge" in ln, ln
        assert "pending_approvals" not in ln, ln
    assert "99+" in base


def test_css_q9_q11_fixes_present():
    css = _read("app/static/dashboard.css")
    assert ".bell { overflow: visible; }" in css
    assert 'input[type="checkbox"], input[type="radio"]' in css
    assert "min-height: 0" in css
    assert ".badge.done" in css and ".badge.noshow" in css and ".badge.info" in css


def test_sw_cache_bumped():
    assert "wa-admin-v5" in _read("app/static/sw-js.txt")
