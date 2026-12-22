"""Q66 (22 Dec 2026): hafte ke collection chart par rakam dikhe.

User ki shikayat: "Is hafte ka collection ka graph real nahi
hard coded hai kya, money or booking ke hisab se change nahi ho
raha." Chart asal DB query tha, par baron par rakam chhapi nahi
thi — Mon ₹4,000 aur Wed ₹3,900 ki unchai barabar lagti thi aur
zero dinon ki 4% stub bar data jaisi lagti thi.

Fix: har bar ke upar us din ki rakam (amount_display, wahi DB
ginati), zero din par unchai 0 + koi label nahi (sirf baseline),
peak din 100%. Koi nayi query/migration nahi — label pure UI hai.
"""
from decimal import Decimal

from app.api.dashboard_q60 import build_week_chart


def _money(val):
    d = Decimal(val)
    return f"{d:,.0f}" if d == d.to_integral_value() else f"{d:,.2f}"


LABELS = ["Mon", "Aaj", "Wed", "Thu", "Fri", "Sat", "Sun"]
DAY_LABELS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
# Live wala haal (22 Dec 2026): total ₹8,799.
LIVE_TOTALS = [Decimal("4000"), Decimal("899"), Decimal("3900"),
               Decimal("0"), Decimal("0"), Decimal("0"), Decimal("0")]


def test_week_chart_labels_match_total():
    chart = build_week_chart(LIVE_TOTALS, LABELS, DAY_LABELS, 1, _money)
    assert [c["amount_display"] for c in chart] == [
        "4,000", "899", "3,900", "0", "0", "0", "0",
    ]
    # Baron par chhapi rakam ka jod week total ke barabar hai.
    assert sum(c["amount"] for c in chart) == Decimal("8799")
    assert sum(Decimal(c["amount_display"].replace(",", "")) for c in chart) == Decimal("8799")


def test_week_chart_zero_day_no_stub_no_label_amount():
    chart = build_week_chart(LIVE_TOTALS, LABELS, DAY_LABELS, 1, _money)
    for c in chart[3:]:
        assert c["amount"] == 0
        assert c["pct"] == 0  # stub bar nahi — template .bar.zero baseline dikhata hai


def test_week_chart_peak_is_100_and_today_marked():
    chart = build_week_chart(LIVE_TOTALS, LABELS, DAY_LABELS, 1, _money)
    assert chart[0]["pct"] == 100  # Mon ₹4,000 sabse bada
    assert chart[2]["pct"] == 98   # Wed ₹3,900 — unchai se farak chhota, rakam se saaf
    assert chart[1]["pct"] == 22   # Aaj ₹899
    assert chart[1]["is_today"] is True
    assert all(c["is_today"] is False for i, c in enumerate(chart) if i != 1)
    assert [c["is_future"] for c in chart] == [False, False, True, True, True, True, True]


def test_week_chart_small_amount_still_visible():
    totals = [Decimal("10000"), Decimal("50")] + [Decimal("0")] * 5
    chart = build_week_chart(totals, LABELS, DAY_LABELS, 0, _money)
    assert chart[1]["pct"] == 4  # rakam wala din kam se kam 4%
    assert chart[1]["amount_display"] == "50"


def test_week_chart_all_zero():
    chart = build_week_chart([Decimal("0")] * 7, LABELS, DAY_LABELS, 3, _money)
    assert [c["pct"] for c in chart] == [0] * 7
    assert sum(c["amount"] for c in chart) == 0


def test_week_chart_markup_shows_amount_and_zero_baseline():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    for tpl in ("home.html", "report.html"):
        html = (root / "app/templates" / tpl).read_text(encoding="utf-8")
        assert 'class="chart week-chart"' in html, tpl
        # Rakam sirf rakam wale din par chhapti hai.
        assert '{% if day.amount %}₹{{ day.amount_display }}{% endif %}' in html, tpl
        # Zero din par .bar.zero (baseline), stub nahi.
        assert 'class="bar{% if not day.amount %} zero{% endif %}"' in html, tpl
    css = (root / "app/static/dashboard.css").read_text(encoding="utf-8")
    assert ".week-chart .col .val" in css
    assert ".chart .bar.zero" in css
    # Route pure helper se chart banata hai; DB query waisi hi.
    src = (root / "app/api/dashboard.py").read_text(encoding="utf-8")
    assert "_q60_week_chart(totals, labels, day_labels, today.weekday(), _money)" in src
    assert 'Appointment.status.in_(["confirmed", "completed"])' in src
