"""Typed-bas proceed tests (27 Dec 2026, Prakash).

User list tap ke bajaye "bas" type kar de to addon loop khud
aage badhe. Function nodes.py se nikaal kar chalaya jata hai —
poora module import nahi (DB/LLM deps bina pure test).
"""
import ast
from pathlib import Path

NODES = (
    Path(__file__).resolve().parents[1] / "app" / "agents" / "nodes.py"
).read_text(encoding="utf-8")


def _done_fn():
    tree = ast.parse(NODES)
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == "_is_addon_done_text":
            code = compile(ast.Module(body=[node], type_ignores=[]), "nodes.py", "exec")
            ns: dict = {}
            exec(code, ns)
            return ns["_is_addon_done_text"]
    raise AssertionError("_is_addon_done_text nahi mila")


def test_typed_bas_variants_proceed():
    f = _done_fn()
    for text in (
        "bas", "Bas", "Bas.", "bas!", "bas aage badho", "Bas, aage badho",
        "itna hi", "bas itna hi", "ho gaya", "bas ho gaya", "ho gya",
        "done", "done hai", "ok bas", "theek hai bas", "bas bhai",
        "bas bas", "nahi bas", "aur nahi", "no more",
    ):
        assert f(text.lower()) is True, text


def test_bas_wale_sawal_proceed_nahi():
    f = _done_fn()
    for text in (
        "bas haircut chahiye", "booking ho gaya kya", "ho gaya kya",
        "haircut", "kal 5 baje", "", "haan",
    ):
        assert f(text.lower()) is False, text


def test_addon_handler_typed_bas_use_karta_hai():
    # Handler aur resume-skip dono yahi function use karte hain.
    assert NODES.count("_is_addon_done_text(") >= 3
