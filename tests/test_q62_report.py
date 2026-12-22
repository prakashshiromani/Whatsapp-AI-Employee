"""Q62 (22 Dec 2026): Report ke number aapas me milein.

Purana haal: Top services cancelled ka paisa jodta tha (₹7,899),
Collection range ke andar ka tha (₹4,899), week chart me kal ka
₹2,000 chhupa tha. Owner ko teen alag kahani dikhti thi.

V3 sudhaar (user, 2026-12-22 02:03 IST): Report bilkul pehle
wala design hai — cards ki context lines ke saath. Sirf ek nayi
cheez: "Aane wali bookings" wali line. Do adrishya data-sach
fix rehte hain: Top services confirmed+completed par, aur
daily-bars ka field sahi.
"""
from datetime import date

from app.api.dashboard_q60 import (
    build_cost_chart,
    delta_class,
    split_week_totals,
    upcoming_expected_total,
)


def test_week_split_so_far_and_expected():
    days = [
        {"amount": 0, "is_future": False},
        {"amount": 899, "is_future": False},
        {"amount": 2000, "is_future": True},
        {"amount": 0, "is_future": True},
    ]
    so_far, expected = split_week_totals(days)
    assert so_far == 899
    assert expected == 2000


def test_upcoming_expected_only_future_active():
    # rows = (snapshot, offer, list) — query sirf future confirmed
    # rows bhejti hai; snapshot pehle, warna offer, warna list.
    rows = [(2000, None, 2500), (None, 500, 800), (None, None, 899)]
    count, total = upcoming_expected_total(rows)
    assert count == 3
    assert total == 3399


def test_upcoming_expected_empty_when_no_future_bookings():
    # Aane wali booking na ho to ginati 0 — template ki line
    # {% if upcoming_expected_count %} se gayab rehti hai.
    count, total = upcoming_expected_total([])
    assert count == 0
    assert total == 0


def test_delta_class_sign_and_colour():
    # Badha to hara (dl-up), ghata to laal (dl-down), barabar to
    # muted (dl-flat) — girawat hara kabhi nahi.
    assert delta_class(7) == "dl-up"
    assert delta_class(-3) == "dl-down"
    assert delta_class(0) == "dl-flat"


def test_report_cards_have_context_lines():
    """V3: Report pehle wala design — 4 cards apni context lines
    ke saath (delta, pending/cancelled, Highest din, hot). Sirf
    nayi cheez cards ke baad "Aane wali bookings" wali line hai.
    Week chart pehle jaisa simple bars wala hai."""
    import pathlib

    root = pathlib.Path(__file__).resolve().parent.parent
    html = (root / "app/templates/report.html").read_text(encoding="utf-8")
    cards = html.split('class="stats stats-2"', 1)[1].split("upcoming-note", 1)[0]
    for kept in (
        "stats.total",
        "stats.completed",
        "stats.collection",
        "stats.leads",
        "stats.delta_label",
        "stats.delta_class",
        "report.remaining_line",
        "report.cancelled_line",
        "stats.best_day_label",
        "report.hot_line",
        'class="dl',
    ):
        assert kept in cards, kept
    # Aane wali bookings wali line cards ke baad, ginati par bandhi.
    assert "{% if upcoming_expected_count %}" in html
    assert "report.upcoming_expected" in html
    assert "report.upcoming_note" in html
    assert html.index('class="stats stats-2"') < html.index("upcoming-note")
    # V2 ke naye visual hisse Report me nahi: expected hatching
    # tag, chart ke neeche scope/best lines, top_scope line.
    for gone in (
        "report.expected_tag",
        "report.collection_scope",
        "report.top_scope",
        "best-line",
        "home.week_scope",
        "report.p95_plain",
    ):
        assert gone not in html, gone
    # Week chart pehle jaisa: simple bar + label, aaj ka col alag.
    assert 'class="col{% if day.is_today %} today{% endif %}"><div class="bar"' in html
    # V2 ki barabar-unchai wali min-height gayi.
    css = (root / "app/static/dashboard.css").read_text(encoding="utf-8")
    assert ".stats-2 .stat { min-height: 92px; }" not in css
    # Delta ka rang disha se pakka hai (card rang se upar).
    assert ".stat .dl.dl-down" in css
    assert ".stat .dl.dl-up" in css


def test_report_ctx_has_card_context_keys():
    """Card context data route se aata hai: prev-period delta,
    remaining/cancelled, hot, Highest din. Data-sach fix rehte
    hain: Top services confirmed+completed, upcoming ctx keys."""
    import pathlib

    src = (pathlib.Path(__file__).resolve().parent.parent / "app/api/dashboard.py").read_text(encoding="utf-8")
    for kept in (
        "prev_bookings",
        '"delta_label": delta_label',
        '"delta_class": delta_class',
        '"remaining": total_confirmed',
        '"cancelled": total_cancelled',
        '"hot": total_hot',
        "report.best_day_named",
        '"upcoming_expected_count": _up_count',
        '"upcoming_expected_amount"',
    ):
        assert kept in src, kept
    # Top services Collection wale basis par — cancelled nahi.
    assert 'Appointment.status.in_(["confirmed", "completed"])' in src
    # Highest purane format me — amount wala v2 roop gaya.
    assert "best_day_named_amt" not in src


def test_report_i18n_keys_restored_all_languages():
    """Context-line wali i18n keys teeno bhashao me maujood hain."""
    from app.i18n import TRANSLATIONS as MESSAGES

    for key in (
        "report.remaining_line",
        "report.cancelled_line",
        "report.hot_line",
        "report.best_day_named",
        "report.delta_prev_week",
        "report.delta_prev_month",
        "report.delta_prev_range",
        "report.delta_same",
        "report.upcoming_expected",
        "report.upcoming_note",
    ):
        entry = MESSAGES[key]
        for lang in ("hinglish", "english", "hindi"):
            assert entry[lang], (key, lang)
    # English roop user ki purani screenshot se milta hai.
    assert MESSAGES["report.remaining_line"]["english"] == "{n} still pending"
    assert MESSAGES["report.cancelled_line"]["english"] == "{n} cancelled"
    assert MESSAGES["report.hot_line"]["english"] == "{n} hot"
    assert MESSAGES["report.best_day_named"]["english"] == "Highest: {day}"
    assert MESSAGES["report.delta_prev_week"]["english"] == "{delta} vs previous 7 days"


def test_week_card_has_no_expected_line_or_marks():
    """User faisla 2026-12-22 02:05 IST: week collection card ki
    "Mon–Sun · aane wale din expected…" wali line Home aur Report
    dono se gayi; expected hatching aur "expected" labels bhi
    nahi. Chart pehle jaisa simple — bars aam, aaj ka alag rang.
    Report ki "Aane wali bookings" line waisi hi rehti hai."""
    import pathlib

    root = pathlib.Path(__file__).resolve().parent.parent
    for tpl in ("home.html", "report.html"):
        html = (root / "app/templates" / tpl).read_text(encoding="utf-8")
        for gone in (
            "home.week_scope",
            "home.week_so_far",
            "home.week_expected",
            "report.expected_tag",
            "report.week_sr",
            "exp-tag",
            "is_future",
        ):
            assert gone not in html, (tpl, gone)
        # Simple chart: aaj ka col alag, bar seedha pct par.
        # Q66: bar bar-wrap me hai, upar rakam ka label hai.
        assert 'class="col{% if day.is_today %} today{% endif %}">' in html, tpl
        assert '<div class="bar-wrap"><div class="bar{% if not day.amount %} zero{% endif %}"' in html, tpl
    css = (root / "app/static/dashboard.css").read_text(encoding="utf-8")
    assert ".col.future" not in css
    assert ".exp-tag" not in css
    # i18n keys bhi saaf — teeno bhashao me completeness bani rehti
    # hai kyunki keys hi gayi, aadhi key nahi bachi.
    from app.i18n import TRANSLATIONS

    for gone in (
        "home.week_scope",
        "home.week_so_far",
        "home.week_expected",
        "report.expected_tag",
        "report.week_sr",
    ):
        assert gone not in TRANSLATIONS, gone
    # Route bhi ab ye ctx keys nahi bhejta.
    src = (root / "app/api/dashboard.py").read_text(encoding="utf-8")
    assert '"week_so_far"' not in src
    assert '"week_expected"' not in src
    # Report ki upcoming line waisi hi hai.
    report = (root / "app/templates/report.html").read_text(encoding="utf-8")
    assert "report.upcoming_expected" in report
    assert "report.upcoming_note" in report


def test_ai_cost_chart_seven_bars_today_rightmost():
    labels = ["Wed", "Thu", "Fri", "Sat", "Sun", "Mon", "Aaj"]
    bars = build_cost_chart([55, 0, 0, 0, 0, 0, 0], labels)
    assert len(bars) == 7
    assert [b["label"] for b in bars] == labels
    assert bars[-1]["is_today"] is True
    assert all(b["is_today"] is False for b in bars[:-1])
    assert bars[0]["pct"] == 100
    assert all(b["pct"] == 4 for b in bars[1:])  # 0 kharcha = stub


def test_ai_cost_chart_all_zero_stubs():
    bars = build_cost_chart([0] * 7, ["Wed", "Thu", "Fri", "Sat", "Sun", "Mon", "Aaj"])
    assert [b["pct"] for b in bars] == [4] * 7


def test_ai_cost_card_structure_like_screenshot():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    report = (root / "app/templates/report.html").read_text(encoding="utf-8")
    order = [
        report.index("report.ai_cost"),
        report.index("report.ai_today_line"),
        report.index("report.avg_reply"),
        report.index("cost_chart"),
        report.index("report.cost_measured"),
    ]
    assert order == sorted(order)  # header, 2 lines, bars, footer
    assert "hourly_bars" not in report  # screenshot me ghante wala hissa nahi
    src = (root / "app/api/dashboard.py").read_text(encoding="utf-8")
    for key in ('"ai_cost"', '"ai_conversations"', '"per_conversation"', '"avg_s"', '"p95_s"', '"cost_chart"', '"cost_week"'):
        assert key in src, key
    # Conversation 0 ho to per-conversation par — (₹—/conversation).
    assert 'if conv_ids else "—"' in src
    # Kharcha usage_log se hi (DB read), koi invented ginati nahi.
    assert "UsageLog.est_cost_inr" in src


def test_ai_cost_i18n_three_languages():
    from app.i18n import TRANSLATIONS

    for key in ("report.ai_cost", "report.ai_today_line", "report.avg_reply", "report.cost_measured", "report.today_short"):
        assert set(TRANSLATIONS[key]) == {"hinglish", "english", "hindi"}, key
        assert all(TRANSLATIONS[key].values()), key
    assert TRANSLATIONS["report.ai_today_line"]["english"].startswith("Today's AI cost")
    assert TRANSLATIONS["report.avg_reply"]["english"].startswith("Avg reply time")
    assert TRANSLATIONS["report.ai_today_line"]["hinglish"].startswith("Aaj ka AI kharcha")
    assert TRANSLATIONS["report.cost_measured"]["hinglish"].startswith("usage_log se measure kiya gaya")
    assert "report.hourly" not in TRANSLATIONS


def test_top_services_excludes_cancelled_db():
    """PC DB test: cancelled booking Top services me na jude."""
    import pytest

    pytest.importorskip("fastapi")
    pytest.skip("PC par chalega — VM par DB nahi hai")
