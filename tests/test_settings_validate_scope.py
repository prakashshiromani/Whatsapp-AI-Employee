"""Settings save validation scope — phone proof bug 26 Dec.

WhatsApp Connected haal me hidden "Number badlo" panel ka khali
wa_phone_number_id input settings save rok raha tha ("WhatsApp
Number ID daalo"), Memory toggle save nahi ho raha tha. Wajah:
initValidate form.querySelectorAll se settings-form ke andar
physically baithe saare required input naapta tha, form=
"wa-connect-form" wale bhi.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SETTINGS = (ROOT / "app/templates/settings.html").read_text(encoding="utf-8")
JS = (ROOT / "app/static/dashboard-js.txt").read_text(encoding="utf-8")


def test_validate_sirf_apne_form_ke_field():
    assert "if (inp.form !== form || inp.disabled) return;" in JS


def test_connected_hidden_change_input_required_nahi():
    panel = SETTINGS.split("data-wa-change-form", 1)[1]
    inp = panel.split("wa_phone_number_id", 1)[1].split(">", 1)[0]
    assert "required" not in inp
    assert "data-wa-change-input" in inp


def test_number_badlo_khulne_par_required_lagta_hai():
    assert "if (waInp) waInp.required = true;" in JS
    assert "if (waInp) waInp.required = false;" in JS


def test_not_connected_connect_input_required_rahe():
    # Doosra (not-connected, dikhai dene wala) input required hi rahe;
    # settings save use validate nahi karega (scope test upar hai).
    parts = SETTINGS.split('name="wa_phone_number_id"')
    assert len(parts) == 3
    assert "required" in parts[2].split(">", 1)[0]
