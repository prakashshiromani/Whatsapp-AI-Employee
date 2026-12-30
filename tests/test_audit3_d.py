"""Audit3 hissa D ke pure test — DB/net nahi chahiye.

PC combined run me chalenge. Backup script import ke liye scripts
path joda gaya hai; asal pg_dump yahan nahi chalta.
"""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import db_backup  # noqa: E402
from app.rag.reindex import reindex_eligible  # noqa: E402
from app.services.day_bounds import business_today, day_bounds_utc  # noqa: E402
from app.services.doc_requeue import is_stuck_doc  # noqa: E402
from app.services.password_reset import (  # noqa: E402
    email_provider_status,
    hash_token,
    make_token,
    reset_link,
    token_expired,
    valid_email,
)
from app.services.pdf_guard import body_too_large  # noqa: E402

NOW = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)


def test_backup_url_env_me_tutta_hai_password_argv_me_nahi():
    env = db_backup.pg_env_from_url(
        "postgresql+asyncpg://user:p%40ss@db.example.com:5433/mydb"
        "?sslmode=require")
    assert env["PGHOST"] == "db.example.com"
    assert env["PGPORT"] == "5433"
    assert env["PGDATABASE"] == "mydb"
    assert env["PGPASSWORD"] == "p@ss"
    assert env["PGSSLMODE"] == "require"


def test_backup_manifest_verify_aur_retention(tmp_path):
    dump = tmp_path / db_backup.backup_filename(NOW)
    dump.write_bytes(b"fake-dump")
    db_backup.write_manifest(dump)
    assert db_backup.verify_manifest(dump)
    dump.write_bytes(b"badla-hua")
    assert not db_backup.verify_manifest(dump)

    for day in range(1, 6):
        name = f"wa-backup-2026120{day}-000000.dump"
        (tmp_path / name).write_bytes(b"x")
    (tmp_path / "haath-wali-file.dump").write_bytes(b"x")
    removed = db_backup.prune_old(tmp_path, keep=2)
    # Upar wala NOW dump bhi backup hai: kul 6, keep 2, removed 4.
    assert len(removed) == 4
    assert dump.exists()
    assert (tmp_path / "haath-wali-file.dump").exists()


def test_reset_token_hash_expiry_email():
    token, token_hash = make_token()
    assert token_hash == hash_token(token)
    assert token not in token_hash
    assert token_expired(NOW - timedelta(minutes=1), NOW)
    assert not token_expired(NOW + timedelta(minutes=29), NOW)
    assert valid_email(" Owner@Example.COM ") == "owner@example.com"
    assert valid_email("galat") is None
    assert reset_link("abc", {"APP_BASE_URL": "https://x.test/"}) == (
        "https://x.test/dashboard/reset-password?token=abc")


def test_email_provider_config_check_saaf():
    ready, why = email_provider_status({})
    assert not ready and "EMAIL_PROVIDER" in why
    ready, why = email_provider_status(
        {"EMAIL_PROVIDER": "resend", "EMAIL_FROM": "a@b.c"})
    assert not ready and "RESEND_API_KEY" in why
    ready, _ = email_provider_status(
        {"EMAIL_PROVIDER": "resend", "EMAIL_FROM": "a@b.c",
         "RESEND_API_KEY": "x"})
    assert ready


def test_stuck_doc_draft_kabhi_nahi():
    old = NOW - timedelta(minutes=30)
    assert is_stuck_doc("pending_index", "policy", old, NOW)
    assert not is_stuck_doc("pending_index", "price_list", old, NOW)
    assert not is_stuck_doc("indexed", "policy", old, NOW)
    assert not is_stuck_doc(
        "pending_index", "policy", NOW - timedelta(minutes=2), NOW)


def test_reindex_draft_band():
    assert reindex_eligible("indexed", "policy")
    assert not reindex_eligible("pending_index", "price_list")
    assert not reindex_eligible("indexed", "price_list")
    assert not reindex_eligible("superseded", "faq")
    assert not reindex_eligible("failed", "faq")


def test_pdf_body_limit_header_se():
    assert body_too_large(str(50 * 1024 * 1024))
    assert not body_too_large("1024")
    assert not body_too_large(None)
    assert not body_too_large("galat")


def test_midnight_timezone_aaj_business_ka_din():
    # Raat 12:30 IST = UTC me pichhla din 19:00. Aaj IST wala din.
    moment = datetime(2026, 12, 30, 19, 0, tzinfo=timezone.utc)
    assert business_today("Asia/Kolkata", moment).isoformat() == "2026-12-31"
    start, end = day_bounds_utc(
        "Asia/Kolkata", business_today("Asia/Kolkata", moment))
    assert start <= moment < end
    assert (end - start) == timedelta(hours=24)
    # Galat timezone par crash nahi, IST fallback.
    assert business_today("Galat/Zone", moment).isoformat() == "2026-12-31"
