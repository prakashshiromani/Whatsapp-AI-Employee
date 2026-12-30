"""Done/Nahi-aaya + proof taiyaari (31 Dec 2026).

Pure-logic test — DB nahi chahiye. Phone proof alag se hoga:
booking samay khatam -> notification -> Done/Nahi-aaya tap.
"""
from datetime import datetime, timedelta, timezone

from app.services.done_noshow import (
    collection_counts,
    day_end_due,
    done_check_due,
    done_check_link,
    done_day_link,
)
from app.services.vision_gate import read_photo, read_scanned_pdf

NOW = datetime(2026, 12, 31, 15, 0, tzinfo=timezone.utc)


def test_samay_khatam_par_done_check():
    assert done_check_due(
        status="confirmed", ends_at=NOW - timedelta(minutes=1), now=NOW)
    assert not done_check_due(
        status="confirmed", ends_at=NOW + timedelta(minutes=30), now=NOW)
    assert not done_check_due(
        status="completed", ends_at=NOW - timedelta(minutes=1), now=NOW)
    # Purani booking ka bomb nahi
    assert not done_check_due(
        status="confirmed", ends_at=NOW - timedelta(days=3), now=NOW)


def test_no_show_paisa_collection_me_nahi():
    assert collection_counts("completed")
    assert not collection_counts("no_show")
    assert not collection_counts("cancelled")


def test_din_aakhir_list_raat_9_baad():
    # 15:00 UTC = 20:30 IST — abhi nahi
    assert day_end_due(now=NOW, tz_name="Asia/Kolkata") is None
    # 16:00 UTC = 21:30 IST — haan, aaj ki date
    assert day_end_due(
        now=NOW + timedelta(hours=1),
        tz_name="Asia/Kolkata") == "2026-12-31"


def test_dedupe_link_ek_booking_ek_baar():
    assert done_check_link(14) == "/dashboard/bookings?done_check=14"
    assert done_day_link("2026-12-31") == \
        "/dashboard/bookings?done_day=2026-12-31"


def test_photo_scanned_bina_provider_jhooth_nahi(monkeypatch):
    monkeypatch.delenv("VISION_PROVIDER", raising=False)
    monkeypatch.delenv("OCR_PROVIDER", raising=False)
    out = read_photo(b"fake", caption="Haircut 300")
    assert out["ok"] is False
    assert out["text"] == "Haircut 300"
    assert read_scanned_pdf(b"fake")["ok"] is False
