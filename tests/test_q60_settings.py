"""Q60 Settings (22 Dec 2026): hours switch seedha, WA sach.

Purana haal: hours checkbox 'closed' tha — checked matlab band,
par switch neela dikhta tha (khula jaisa). WA card 'Connected'
kehta tha bina number saboot ke.
"""
from pathlib import Path

from app.api.dashboard_q60 import (
    effective_wa_number_id,
    mask_wa_number_id,
    parse_hours_form,
    wa_display_state,
)


DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def _form(**kw):
    base = {"hours_v2": "1"}
    for day in ("mon", "tue", "wed", "thu", "fri", "sat", "sun"):
        base[f"open_{day}"] = "10:00"
        base[f"close_{day}"] = "21:00"
    base.update(kw)
    return base


def test_open_day_checked_means_open():
    out = parse_hours_form(_form(open_day_mon="1", open_day_sun="1"), DAYS)
    assert out["mon"] == ["10:00", "21:00"]
    assert out["sun"] == ["10:00", "21:00"]
    assert out["tue"] is None  # unchecked = band


def test_old_form_closed_semantics_still_work():
    form = _form()
    del form["hours_v2"]
    form["closed_sun"] = "1"
    out = parse_hours_form(form, DAYS)
    assert out["sun"] is None
    assert out["mon"] == ["10:00", "21:00"]


def test_wa_state_connected_needs_masked_number():
    assert wa_display_state(True, True, "+91 •••• 2423") == "connected"
    assert wa_display_state(True, False, "+91 •••• 2423") == "partial"
    assert wa_display_state(True, True, "") == "partial"
    assert wa_display_state(False, False, "") == "not_connected"


def test_q63_effective_id_biz_digits_win():
    assert effective_wa_number_id("1521069944419846", "9999999999") == "1521069944419846"


def test_q63_effective_id_demo_placeholder_falls_to_env():
    # 22 Dec screenshot wala haal: business par demo placeholder,
    # asal ID server env me — card ko env wali ID sach manni hai.
    assert effective_wa_number_id("demo_salon_phone_id", "1521069944419846") == "1521069944419846"
    assert effective_wa_number_id(None, "1521069944419846") == "1521069944419846"
    assert effective_wa_number_id("", "") == ""
    assert effective_wa_number_id("demo_salon_phone_id", "") == ""
    assert effective_wa_number_id("123", "abc") == ""


def test_q63_mask_shows_only_last_four():
    assert mask_wa_number_id("1521069944419846") == "••••9846"
    assert mask_wa_number_id("") == ""
    assert mask_wa_number_id("demo_salon_phone_id") == ""


def test_q63_status_and_form_share_one_truth():
    # Demo haal: placeholder + env ID + inbound aaya hai.
    eff = effective_wa_number_id("demo_salon_phone_id", "1521069944419846")
    masked = mask_wa_number_id(eff)
    assert wa_display_state(bool(eff), True, masked) == "connected"
    assert masked == "••••9846"  # "Number ID —" kabhi nahi
    # ID hai, inbound nahi: partial, par form band (has_id sach).
    assert wa_display_state(bool(eff), False, masked) == "partial"
    # Kuch nahi: not_connected, form khula.
    eff2 = effective_wa_number_id(None, "")
    assert wa_display_state(bool(eff2), False, mask_wa_number_id(eff2)) == "not_connected"


def test_q63_template_connected_closes_form():
    tpl = (
        Path(__file__).resolve().parents[1] / "app" / "templates" / "settings.html"
    ).read_text(encoding="utf-8")
    # Connected haal: Number badlo + Hatao, form hidden panel me.
    assert "data-wa-change" in tpl
    assert "settings.wa_change_btn" in tpl
    assert "data-wa-change-form hidden" in tpl
    # Hatao sirf connected wali branch me (form khule wale hisse me nahi).
    connected_part, _, open_part = tpl.partition("{% else %}\n    <div class=\"set-row wa-connect-row\">")
    assert "wa-disconnect-form" in connected_part
    assert "wa-disconnect-form" not in open_part.split("{% endif %}")[0]
    # Disconnect confirm ke saath.
    assert 'id="wa-disconnect-form"' in tpl and "data-confirm" in tpl
    assert "settings.wa_disconnect_confirm" in tpl
    # Window line Number ID masked dikhati hai, business phone nahi.
    assert "phone or t('settings.wa_number_id'" not in tpl
    assert "number=t('settings.wa_number_id', masked=wa_number_masked)" in tpl


def test_q63_i18n_keys_three_languages():
    from app.i18n import TRANSLATIONS

    for key in ("settings.wa_change_btn", "settings.wa_disconnect_confirm"):
        assert set(TRANSLATIONS[key]) == {"hinglish", "english", "hindi"}
        assert all(TRANSLATIONS[key].values())


def test_settings_save_redirect_has_time_db():
    import pytest

    pytest.importorskip("fastapi")
    pytest.skip("PC par chalega — VM par DB nahi hai")
