"""Q60/Q61 (22 Dec 2026): kal ki booking dikhe, nayi booking dikhe.

ID 9 wala case: booking kal ki thi, Home par koi nishan nahi tha,
Bookings page aaj par khulta tha, chip par sirf chhota count tha,
toast me booking kholne ka raasta nahi tha. Ye tests pure helpers
ko pakadte hain (VM par chalte hain); DB wala hissa PC par.
"""
from datetime import date, datetime, timezone

from app.api.dashboard_q60 import (
    active_booking_count,
    appt_price_breakdown,
    booking_dates_from_links,
    cancelled_booking_count,
    delta_class,
    group_booking_sections,
)


def _appt(status, is_past=False, id=1):
    return {"id": id, "status": status, "is_past": is_past}


def test_cancelled_future_booking_goes_to_cancelled_section():
    """Screenshot wala case: ID 8 (2:30 PM, time aage ka) cancelled
    tha par 'Earlier' me dikha. Cancelled apne section me jayega."""
    items = [_appt("confirmed", False, 7), _appt("cancelled", False, 8)]
    sections = group_booking_sections(items, is_today=True)
    by_key = {s["key"]: [a["id"] for a in s["items"]] for s in sections}
    assert by_key["upcoming"] == [7]
    assert by_key["cancelled"] == [8]
    assert "earlier" not in by_key


def test_completed_stays_in_earlier_and_cancelled_last():
    items = [_appt("completed", True, 5), _appt("no_show", True, 6), _appt("confirmed", False, 7)]
    sections = group_booking_sections(items, is_today=True)
    keys = [s["key"] for s in sections]
    assert keys == ["upcoming", "earlier", "cancelled"]


def test_non_today_single_section_has_heading():
    sections = group_booking_sections([_appt("confirmed", False, 9)], is_today=False)
    assert len(sections) == 1
    assert sections[0]["title_key"] == "bookings.day_list"


def test_active_count_excludes_cancelled():
    items = [_appt("confirmed"), _appt("cancelled"), _appt("completed"), _appt("no_show")]
    assert active_booking_count(items) == 2
    assert cancelled_booking_count(items) == 2  # cancelled + no_show


def test_price_breakdown_discount():
    out = appt_price_breakdown(2000, 2500)
    assert out["has_discount"] is True
    assert out["discount"] == 500
    assert out["list_price"] == 2500
    assert out["final_price"] == 2000


def test_price_breakdown_no_discount():
    out = appt_price_breakdown(899, 899)
    assert out["has_discount"] is False
    assert out["discount"] == 0


def test_price_breakdown_offer_price_is_not_discount():
    """Offer price par booking: list == effective, discount nahi."""
    out = appt_price_breakdown(2000, 2000)
    assert out["has_discount"] is False


def test_booking_dates_from_links():
    links = [
        "/dashboard/bookings?date_q=2026-12-23&hl=9",
        "/dashboard/bookings?date_q=2026-12-23&hl=10",
        "/dashboard/leads",
        None,
    ]
    assert booking_dates_from_links(links) == {"2026-12-23"}


def test_delta_class_decline_is_never_green():
    assert delta_class(-3) == "dl-down"
    assert delta_class(2) == "dl-up"
    assert delta_class(0) == "dl-flat"


def test_notification_link_shape():
    """Notification link ka shape: date_q + hl (models listener)."""
    link = "/dashboard/bookings?date_q=2026-12-23&hl=9"
    assert booking_dates_from_links([link]) == {"2026-12-23"}


def test_home_has_no_removed_strips():
    """User faisla 2026-12-22: Home par briefing line, waiting-customer
    line, setup banner aur Kal ki bookings strip nahi honge."""
    import pathlib

    home = (pathlib.Path(__file__).resolve().parent.parent / "app/templates/home.html").read_text(encoding="utf-8")
    for gone in (
        "home.briefing", "briefing-strip", "setup_pending", "setup-banner",
        "home.tomorrow", "tomorrow.count", "alert_handoff", "handoff_note", "tmr-strip",
    ):
        assert gone not in home, gone
    # Home ka asal kaam waisa hi hai: stat cards, week collection, aaj ki list.
    for kept in ("home.week_collection", "home.today_action_list", "home.cost_today"):
        assert kept in home, kept


def test_home_ctx_has_no_removed_keys():
    """Home route ab briefing/tomorrow/setup data nahi bhejta (dead code nahi)."""
    import pathlib

    src = (pathlib.Path(__file__).resolve().parent.parent / "app/api/dashboard.py").read_text(encoding="utf-8")
    for gone in ('"tomorrow":', '"briefing":', '"setup_pending":', "_brief_since", "_tmr_rows"):
        assert gone not in src, gone


def test_catchup_toast_removed_but_poll_stays():
    """Tab-return catch-up summary gaya; poll + nayi booking toast rehta hai."""
    import pathlib

    js = (pathlib.Path(__file__).resolve().parent.parent / "app/static/dashboard-js.txt").read_text(encoding="utf-8")
    assert "catchup" not in js
    assert "hiddenBaseline" not in js
    assert "visibilitychange" in js
    assert "view-booking" in js


def test_q60_signal_paths_still_present():
    """Home strip ke bina Q60 signal: bell badge, chip new-dot,
    upcoming banner, notification date_q link, header Live chip."""
    import pathlib

    root = pathlib.Path(__file__).resolve().parent.parent
    base = (root / "app/templates/base.html").read_text(encoding="utf-8")
    bookings = (root / "app/templates/bookings.html").read_text(encoding="utf-8")
    models = (root / "app/db/models.py").read_text(encoding="utf-8")
    assert "bell-badge" in base
    assert "fresh-chip" in base
    assert "bk-chip-newdot" in bookings
    assert "upcoming-banner" in bookings
    assert "?date_q=" in models
