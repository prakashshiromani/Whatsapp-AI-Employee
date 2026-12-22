"""Q67/Q68 (22 Dec 2026): Approvals par poori rakam, naam ek roop me.

Q67: live check (03:07 IST) me decided approval entry sirf
"Discount ₹600 — Keratin / Approve" dikhati thi — list price aur
final price nahi, owner rakam mila nahi sakta tha. Record
(`approvals.action`) me approval ke samay ki rakam hoti hai
(price_inr/final_price_inr/discount_inr); ek hissa gayab ho to
baaki do se hisaab banta hai, mel na khaye to line hi nahi
(aadhi rakam imaandaar nahi). Koi migration nahi.

Q68: booking card par "Prakash" (CSS capitalize) aur detail
dialog me "prakash" (raw ctx naam) — do roop. Ab har customer
naam display site `_title_name` se jaata hai; card, detail, list,
toast, notification text sab ek roop. DB nahi badalta.
"""
from pathlib import Path

from app.api.dashboard_q60 import approval_price_parts

ROOT = Path(__file__).resolve().parents[1]


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


# ---------------- Q67: approval rakam ----------------

def test_q67_parts_from_full_record():
    parts = approval_price_parts(
        {"type": "discount", "price_inr": 2500, "final_price_inr": 1900,
         "discount_inr": 600, "service_name": "Keratin"})
    assert parts == {"list_inr": 2500, "final_inr": 1900, "discount_inr": 600}


def test_q67_parts_derives_missing_one_from_record():
    # List gayab: final + discount se banta hai (record ka hisaab).
    assert approval_price_parts(
        {"type": "discount", "final_price_inr": 1900, "discount_inr": 600}
    )["list_inr"] == 2500
    # Final gayab: list − discount.
    assert approval_price_parts(
        {"type": "discount", "price_inr": 2500, "discount_inr": 600}
    )["final_inr"] == 1900
    # Discount gayab: list − final.
    assert approval_price_parts(
        {"type": "discount", "price_inr": 2500, "final_price_inr": 1900}
    )["discount_inr"] == 600


def test_q67_parts_refuses_inconsistent_or_thin_record():
    # Mel nahi khata (2500 − 600 ≠ 1800): aadhi rakam nahi dikhegi.
    assert approval_price_parts(
        {"type": "discount", "price_inr": 2500, "final_price_inr": 1800,
         "discount_inr": 600}) is None
    # Sirf discount: list/final invent nahi honge.
    assert approval_price_parts(
        {"type": "discount", "discount_inr": 600}) is None
    # Discount type nahi: price line nahi.
    assert approval_price_parts(
        {"type": "refund", "amount_inr": 500}) is None
    assert approval_price_parts(None) is None
    assert approval_price_parts({}) is None


def test_q67_decided_entry_shows_price_line():
    tpl = _read("app/templates/approvals.html")
    assert "d.price_line" in tpl and "appr-price-line" in tpl
    dash = _read("app/api/dashboard.py")
    assert "approvals.decided_price_line" in dash
    assert "_q67_price_parts" in dash
    # Pending card ki rakam bhi wahi record-hisaab se aati hai.
    assert '_parts["list_inr"]' in dash and '_parts["final_inr"]' in dash
    css = _read("app/static/dashboard.css")
    assert ".appr-price-line" in css


def test_q67_i18n_three_languages():
    from app.i18n import TRANSLATIONS as MESSAGES

    entry = MESSAGES["approvals.decided_price_line"]
    for lang in ("hinglish", "english", "hindi"):
        text = entry[lang]
        for ph in ("{service}", "{list}", "{amt}", "{less}"):
            assert ph in text, (lang, ph)
    assert "₹{list} → ₹{amt}" in entry["hinglish"]


# ---------------- Q68: naam ek roop me ----------------

def test_q68_title_name_display_only():
    import ast

    src = _read("app/api/dashboard.py")
    tree = ast.parse(src)
    fn = next(n for n in tree.body
              if isinstance(n, ast.FunctionDef) and n.name == "_title_name")
    ns: dict = {}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), "dashboard.py", "exec"), ns)
    title = ns["_title_name"]
    assert title("prakash") == "Prakash"
    assert title("prakash kumar") == "Prakash Kumar"
    assert title("Prakash") == "Prakash"
    assert title("917309772423") == "917309772423"  # number waisa hi
    assert title("") == ""
    assert title(None) == ""


def test_q68_every_customer_name_site_title_cased():
    dash = _read("app/api/dashboard.py")
    # Raw naam display par kahin nahi jaana chahiye.
    assert '"customer_name": c.name or c.wa_id' not in dash
    assert '"customer_name": cust.name or cust.wa_id' not in dash
    assert '"customer": _lc.name or _lc.wa_id' not in dash
    # Card (bookings/home rows), leads, orders, handoffs, failed
    # messages, toast — sab _title_name se.
    assert dash.count('_title_name(c.name or c.wa_id)') >= 6
    assert dash.count('_title_name(cust.name or cust.wa_id)') == 2
    assert '_title_name(_lc.name or _lc.wa_id)' in dash
    assert '_title_name(latest_message[1] or "")' in dash


def test_q68_card_and_detail_share_one_name_source():
    # Card aur sheet dono a.customer_name padhte hain — ctx me ek
    # hi _title_name wala roop hai, isliye dono ek jaise dikhenge.
    tpl = _read("app/templates/bookings.html")
    assert tpl.count("a.customer_name") >= 3
    dash = _read("app/api/dashboard.py")
    assert '"customer_name": _title_name(c.name or c.wa_id),' in dash


def test_q68_notification_text_title_cased():
    models = _read("app/db/models.py")
    assert "def _title_case_name" in models
    assert models.count("_title_case_name(row[1])") >= 4
    assert 'row[1] or "Customer"' not in models
