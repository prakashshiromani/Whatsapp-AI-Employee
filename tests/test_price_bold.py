"""Price reply bold + faltu team line regression (25 Dec 2026).

Prakash ka screenshot: "Keratin ka price kya hai?" par reply me
"team se poochh kar bata deta hoon" faltu line aayi, kyunki
info_ask ke "kya hai" ne price sawal ko info sawal samajh liya.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_price_template_bold_hai():
    lang = (ROOT / "app" / "services" / "lang.py").read_text(encoding="utf-8")
    assert '"price_reply": "*{name}* ka price *{price}* hai."' in lang


def test_price_sawal_par_team_line_nahi():
    nodes = (ROOT / "app" / "agents" / "nodes.py").read_text(encoding="utf-8")
    assert "if info_ask and not price_word:" in nodes
