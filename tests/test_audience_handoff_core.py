"""Audience + unknown-fact handoff pure tests (26 Dec 2026 incident).

Incident case band hai: "Kya girls ka haircut hota hai app ki shop
me" par audience unset ho to jawab data me nahi hai -> handoff,
invented haan kabhi nahi. DB wale test alag file me hain
(test_audience_handoff_db.py, PC par local DB se chalenge).
"""
from pathlib import Path

from app.services.audience_core import (
    audience_from_settings,
    audience_reply_key,
    detect_audience_question,
    is_availability_question,
)

ROOT = Path(__file__).resolve().parents[1]


def test_incident_question_detected_female():
    assert detect_audience_question(
        "Kya girls ka haircut hota hai app ki shop me"
    ) == "female"


def test_unset_audience_never_answers():
    # Demo salon ka audience Prakash ne decide nahi kiya — unset par
    # har side ka jawab handoff hai, haan/na nahi.
    for settings in ({}, None, {"audience": ""}, {"audience": "sab"}):
        assert audience_from_settings(settings) is None
        assert audience_reply_key(audience_from_settings(settings), "female") is None


def test_mens_only_answers_no_to_girls():
    assert audience_from_settings({"audience": "mens"}) == "mens"
    assert audience_reply_key("mens", "female") == "audience_mens_only"
    assert audience_reply_key("mens", "male") == "audience_mens_yes"


def test_womens_and_both_answer_from_data():
    assert audience_reply_key("womens", "female") == "audience_womens_yes"
    assert audience_reply_key("womens", "male") == "audience_womens_only"
    assert audience_reply_key("both", "female") == "audience_both"
    assert audience_reply_key("both", "male") == "audience_both"
    assert audience_reply_key("mens", "both") == "audience_mens_only"


def test_detect_sides_hinglish_english_hindi():
    assert detect_audience_question("ladies ke liye hai kya ye salon") == "female"
    assert detect_audience_question("gents only hai kya") == "male"
    assert detect_audience_question("महिला के लिए है क्या") == "female"
    assert detect_audience_question("ladies aur gents dono ke liye") == "both"
    assert detect_audience_question("haircut ka price kya hai") is None
    # substring trap: "men" doosre shabdon ke andar na pakde
    assert detect_audience_question("payment kaise karna hai") is None


def test_unknown_facility_availability_shape():
    assert is_availability_question("bridal makeup hota hai kya")
    assert is_availability_question("wifi hai kya shop me")
    assert is_availability_question("parking milti hai kya")
    # timing/list/price sawal is raaste ke nahi hain
    assert not is_availability_question("shop kab khulta hai")
    assert not is_availability_question("price list hai kya")
    assert not is_availability_question("kal 5 baje slot hai kya")


def test_lang_templates_all_three_languages_bold():
    src = (ROOT / "app/services/lang.py").read_text(encoding="utf-8")
    for key in (
        "audience_mens_only", "audience_mens_yes",
        "audience_womens_only", "audience_womens_yes",
        "audience_both", "unknown_fact_text",
    ):
        assert src.count(f'"{key}"') == 3, key
    # unknown-fact reply chhota hai, lambi bakwaas nahi (27 Dec 2026)
    assert "Is sawal ka jawab mere paas nahi hai, main ise *team* ko bhej raha hoon." in src
    assert "andaze se nahi bolunga" not in src
    assert "Tab tak booking" not in src


def test_nodes_guard_before_llm_and_partial_handoff():
    src = (ROOT / "app/agents/nodes.py").read_text(encoding="utf-8")
    guard = src.index("audience_reply_key")
    llm_loop = src.index("for _ in range(MAX_TOOL_LOOPS):")
    assert guard < llm_loop
    # partial handoff: row banta hai, conversation pause nahi hoti
    assert "_create_unknown_fact_handoff" in src
    assert 'reason="rag_miss"' in src


def test_supervisor_routes_audience_to_support():
    src = (ROOT / "app/agents/supervisor.py").read_text(encoding="utf-8")
    assert "detect_audience_question" in src
    assert "is_availability_question" in src


def test_settings_and_onboarding_have_audience_chips():
    settings = (ROOT / "app/templates/settings.html").read_text(encoding="utf-8")
    onboarding = (ROOT / "app/templates/onboarding.html").read_text(encoding="utf-8")
    for html in (settings, onboarding):
        assert 'name="audience"' in html
        for value in ("mens", "womens", "both"):
            assert f'value="{value}"' in html
        # chaar chip: mens/womens/both + Not set (Prakash 27 Dec 2026 wapas)
        assert html.count('name="audience"') == 4
        # unset valid hai — required kabhi nahi
        assert 'name="audience" required' not in html
    # onboarding me audience radio type wala JS trigger na kare
    assert "data-type-radio" not in onboarding.split('name="audience"')[1].split(">")[0]


def test_dashboard_and_admin_save_audience_without_migration():
    dashboard = (ROOT / "app/api/dashboard.py").read_text(encoding="utf-8")
    admin = (ROOT / "app/api/admin.py").read_text(encoding="utf-8")
    assert "audience" in dashboard and "audience" in admin
    # settings JSON me jata hai, naya column nahi
    assert 'settings["audience"]' in admin or "settings['audience']" in admin
