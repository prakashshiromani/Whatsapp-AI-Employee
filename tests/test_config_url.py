"""DATABASE_URL normalization tests (Neon sslmode wala fix).

Neon ka copy-paste URL sslmode + channel_binding ke saath aata hai;
asyncpg dono ko reject karta hai (TypeError). Settings ko URL ko
asyncpg-ready banana hai taaki Alembic aur app engine dono bina
haath se edit kiye chal sakein. Local URL bilkul nahi badalna
chahiye.
"""
from app.config import Settings


def _url(raw: str) -> str:
    return Settings(database_url=raw).database_url


def test_neon_url_sslmode_becomes_ssl_and_channel_binding_drops() -> None:
    got = _url(
        "postgresql://neondb_owner:secret@ep-example.aws.neon.tech"
        "/neondb?sslmode=require&channel_binding=require"
    )
    assert got == (
        "postgresql+asyncpg://neondb_owner:secret"
        "@ep-example.aws.neon.tech/neondb?ssl=require"
    )


def test_asyncpg_url_with_ssl_stays_same() -> None:
    raw = (
        "postgresql+asyncpg://neondb_owner:secret"
        "@ep-example.aws.neon.tech/neondb?ssl=require"
    )
    assert _url(raw) == raw


def test_local_url_unchanged() -> None:
    raw = "postgresql+asyncpg://wa_user:mera123@localhost:5432/whatsapp_ai"
    assert _url(raw) == raw


def test_postgres_scheme_gets_asyncpg_driver() -> None:
    got = _url("postgres://wa_user:mera123@localhost:5432/whatsapp_ai")
    assert got == (
        "postgresql+asyncpg://wa_user:mera123@localhost:5432/whatsapp_ai"
    )


def test_sslmode_disable_maps_to_ssl_disable() -> None:
    got = _url(
        "postgresql+asyncpg://wa_user:mera123@localhost:5432"
        "/whatsapp_ai?sslmode=disable"
    )
    assert got.endswith("?ssl=disable")
    assert "sslmode" not in got


def test_explicit_ssl_wins_over_sslmode() -> None:
    got = _url(
        "postgresql+asyncpg://u:p@ep-example.aws.neon.tech/db"
        "?sslmode=require&ssl=verify-full"
    )
    assert "ssl=verify-full" in got
    assert "sslmode" not in got
    assert got.count("ssl=") == 1
