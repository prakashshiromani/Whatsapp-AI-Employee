"""Audit merges (22 Dec 2026): full-app audit §5 q60 list.

Pure checks jo VM par chalte hain: i18n keys teeno bhasha me,
manifest sahi JSON + icons maujood, template keys maujood.
DB wale hisse (onboarding completion, Done Undo)
PC par chalenge — yahan skip ke saath likhe hain.
"""
import json
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _translations():
    import sys

    sys.path.insert(0, str(ROOT))
    from app.i18n import TRANSLATIONS

    return TRANSLATIONS


def test_every_i18n_key_has_three_languages():
    bad = [
        k
        for k, v in _translations().items()
        if not all(v.get(lang) for lang in ("hinglish", "english", "hindi"))
    ]
    assert bad == []


def test_template_i18n_keys_exist():
    translations = _translations()
    missing = set()
    for f in (ROOT / "app/templates").glob("*.html"):
        text = f.read_text(encoding="utf-8")
        # Sirf static t('key') / t('key', ...) — dynamic
        # t('leads.score_' + word) ka prefix asal key nahi hai,
        # uske asal roop neeche alag se pakde hain.
        for key in re.findall(r"\bt\('([a-z0-9_.]+)'\s*[,)]", text):
            if "." in key and key not in translations:
                missing.add(key)
    assert missing == set()
    # Dynamic keys ke saare asal roop teeno bhasha me hon:
    # leads.html score_word hot/warm/cold, onboarding.html
    # type_<key>_meta chaaro category ke liye.
    dynamic = [f"leads.score_{w}" for w in ("hot", "warm", "cold")]
    dynamic += [
        f"onboarding.type_{k}_meta"
        for k in ("salon", "clinic", "kirana", "coaching")
    ]
    for key in dynamic:
        assert key in translations, key
        assert all(
            translations[key].get(lang)
            for lang in ("hinglish", "english", "hindi")
        ), key


def test_manifest_is_valid_and_icons_exist():
    manifest = json.loads((ROOT / "app/static/manifest.webmanifest").read_text(encoding="utf-8"))
    assert manifest["display"] == "standalone"
    assert manifest["start_url"] == "/dashboard"
    for icon in manifest["icons"]:
        name = icon["src"].rsplit("/", 1)[-1]
        path = ROOT / "app/static/icons" / name
        assert path.is_file() and path.stat().st_size > 0, name


def test_onboarding_finish_writes_completed_db():
    import pytest

    pytest.importorskip("fastapi")
    pytest.skip("PC par chalega — VM par DB nahi hai")


def test_done_undo_window_db():
    import pytest

    pytest.importorskip("fastapi")
    pytest.skip("PC par chalega — VM par DB nahi hai")


def test_onboarding_completion_write_stays_home_banner_gone():
    """User faisla 2026-12-22: Home setup banner gaya, par A-OB1 ka
    onboarding completion DB write waisa hi rehta hai."""
    src = (ROOT / "app/api/dashboard.py").read_text(encoding="utf-8")
    assert 'onboarding_status = "completed"' in src
    home = (ROOT / "app/templates/home.html").read_text(encoding="utf-8")
    assert "setup-banner" not in home
    assert "home.setup_banner" not in home


def test_report_daily_bars_use_count_not_amount():
    html = (ROOT / "app/templates/report.html").read_text(encoding="utf-8")
    daily_section = html.split("daily-chart", 1)[1]
    assert "day.count" in daily_section
    assert "day.amount" not in daily_section


def test_bottom_nav_fixed_at_bottom_padding_from_nav_h():
    """User faisla 2026-12-22: bottom nav hamesha screen ke bottom par
    fixed rahe; content ka bottom padding --nav-h (safe-area samet)
    se bane, taaki aakhri card nav ke peeche kabhi na kate."""
    css = (ROOT / "app/static/dashboard.css").read_text(encoding="utf-8")
    nav_block = css.split("nav.bottom-nav {", 1)[1].split("}", 1)[0]
    assert "position: fixed" in nav_block
    assert "bottom: 0" in nav_block
    assert "height: var(--nav-h)" in nav_block
    assert "--nav-h: calc(77px + env(safe-area-inset-bottom, 0px))" in css
    assert "body { padding-bottom: calc(var(--nav-h) + 24px); }" in css
    assert "calc(108px + env(safe-area-inset-bottom))" not in css
    # Save-bar aur toast bhi nav ki unchai se bandhe hain, hardcoded nahi.
    assert ".save-bar { position: sticky; bottom: calc(var(--nav-h) + 8px)" in css
    assert "calc(96px + env(safe-area-inset-bottom))" not in css


def test_hidden_attribute_always_hides():
    css = (ROOT / "app/static/dashboard.css").read_text(encoding="utf-8")
    assert "[hidden] { display: none !important; }" in css


def test_offline_guard_reenables_only_its_own_buttons():
    js = (ROOT / "app/static/dashboard-js.txt").read_text(encoding="utf-8")
    assert "offlineDisabled" in js
    assert "b.dataset.wasDisabled" not in js


def test_upload_button_needs_valid_pdf():
    js = (ROOT / "app/static/dashboard-js.txt").read_text(encoding="utf-8")
    assert "syncUploadState" in js
    assert "uploadBtn.disabled = !ok" in js


def test_dashboard_dates_are_localized():
    src = (ROOT / "app/api/dashboard.py").read_text(encoding="utf-8")
    assert "_date_label(admin" in src
    for pat in ('strftime("%A', 'strftime("%a', 'strftime("%d %b', 'strftime("%d %B'):
        assert pat not in src, pat
    translations = _translations()
    for key in ("month.dec", "monthshort.dec", "time.minutes_ago"):
        assert key in translations
