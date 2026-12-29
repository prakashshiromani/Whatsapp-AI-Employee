"""Audit-fix core tests (28 Dec 2026) — Agent A hissa.

Seed/reseed, X-Forwarded-For spoof, stale price, pending TTL,
webhook flood/size. Sab pure unit / file-assert hain — DB nahi
chahiye, isliye ye test kahin bhi tez chalte hain. Asal DB wala
proof Prakash ke combined test run me aayega.
"""
import ast
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


# ---------------------------------------------------------- seed

def test_seed_me_default_credential_nahi():
    src = _read("app/db/seed.py")
    # getenv ka dusra argument (default password) kabhi nahi hoga.
    assert not re.search(r'getenv\(\s*"SEED_ADMIN_PASSWORD"\s*,', src)
    # Env na mile to saaf error wala raasta maujood hai.
    assert "SEED_ADMIN_PASSWORD env set nahi hai" in src


def test_reseed_live_price_nahi_badlega():
    src = _read("app/db/seed.py")
    # Maujooda service par price/duration/offer/active likhne wala
    # purana reset raasta gaya.
    assert "row.price_inr = price_inr" not in src
    assert "row.offer_price_inr = None" not in src
    assert "row.duration_min = duration_min" not in src
    # Sirf gayab service insert hoti hai.
    assert "if row is None:" in src


def test_seed_price_finite_upper_check():
    from app.db.seed import MAX_SEED_PRICE_INR, _validate_seed_services

    _validate_seed_services()  # asal seed data pass hona chahiye
    assert float(MAX_SEED_PRICE_INR) == 1_000_000


# ---------------------------------------------------------- XFF spoof

def _fake_request(xff: str | None, peer: str = "10.0.0.1"):
    headers = {}
    if xff is not None:
        headers["x-forwarded-for"] = xff
    return SimpleNamespace(
        headers=headers,
        client=SimpleNamespace(host=peer),
    )


def test_xff_spoof_bypass_band():
    from app.api.auth import _client_ip

    # Direct (hops=0): nakli XFF poori tarah ignore.
    assert _client_ip(_fake_request("1.2.3.4"), trusted_hops=0) == "10.0.0.1"
    # Render (hops=1): aakhri entry asal client, pehla nakli hai.
    assert (
        _client_ip(_fake_request("1.2.3.4, 203.0.113.9"), trusted_hops=1)
        == "203.0.113.9"
    )
    # Har attempt me alag nakli prefix — IP phir bhi wahi, isliye
    # rate-limit counter ek hi rahega, bypass nahi hoga.
    ips = {
        _client_ip(_fake_request(f"9.9.9.{i}, 203.0.113.9"), trusted_hops=1)
        for i in range(10)
    }
    assert ips == {"203.0.113.9"}
    # Galat IP / khaali XFF par socket peer.
    assert _client_ip(_fake_request("not-an-ip"), trusted_hops=1) == "10.0.0.1"
    assert _client_ip(_fake_request(None), trusted_hops=1) == "10.0.0.1"
    assert _client_ip(_fake_request(""), trusted_hops=1) == "10.0.0.1"


# ---------------------------------------------------------- pending TTL

def test_pending_ttl():
    from app.agents.state import pending_expired, stamp_pending

    now = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)
    fresh = stamp_pending({"service_id": 1, "price_inr": "500"}, now)
    assert fresh["_created_at"]
    assert pending_expired(fresh, now + timedelta(hours=1), 24) is False
    # Hafto purana offer "haan" par resume nahi hoga.
    assert pending_expired(fresh, now + timedelta(days=14), 24) is True
    # Stamp pehle se ho to umar wahi se — dobara stamp nahi hoga.
    again = stamp_pending(fresh, now + timedelta(hours=5))
    assert again["_created_at"] == fresh["_created_at"]
    # Bina stamp wala (purana checkpoint) turant expired nahi —
    # graph use stamp karega, umar wahan se chalegi.
    assert pending_expired({"service_id": 1}, now, 24) is False
    assert pending_expired(None, now, 24) is False


# ---------------------------------------------------------- stale price

def test_stale_pending_price_pakda_jata_hai():
    from app.agents.graph import _pending_price_stale

    live_by_id = {1: 600.0, 2: 200.0}
    live_by_name = {"haircut": 600.0, "beard": 200.0}
    # Price badal gayi (500 -> 600): purana offer stale hai.
    assert _pending_price_stale(
        {"service_id": 1, "service_name": "Haircut", "price_inr": "500"},
        live_by_id, live_by_name,
    ) is True
    # Price wahi hai: stale nahi.
    assert _pending_price_stale(
        {"service_id": 1, "service_name": "Haircut", "price_inr": "600"},
        live_by_id, live_by_name,
    ) is False
    # Service band/gayab (live me nahi): stale.
    assert _pending_price_stale(
        {"service_id": 99, "service_name": "Keratin", "price_inr": "2500"},
        live_by_id, live_by_name,
    ) is True
    # Order items me ek bhi stale price ho to poora order stale.
    assert _pending_price_stale(
        {"items": [
            {"service_id": 1, "name": "Haircut", "price_inr": "600"},
            {"service_id": 2, "name": "Beard", "price_inr": "150"},
        ]},
        live_by_id, live_by_name,
    ) is True
    # Price hi na ho to stale nahi (dusre guard sambhalenge).
    assert _pending_price_stale({"service_id": 1}, live_by_id, live_by_name) is False
    assert _pending_price_stale(None, live_by_id, live_by_name) is False


def test_price_outputs_turn_ke_paar_carry_nahi():
    src = _read("app/agents/graph.py")
    # Har customer turn price_outputs fresh verified sources se
    # shuru hota hai, checkpoint carry se nahi.
    assert '"price_outputs": list(_fresh_price_sources)' in src
    assert "carry across turns" not in src


# ---------------------------------------------------------- webhook

def test_webhook_body_size_cap():
    from app.api.webhook import _body_too_large

    assert _body_too_large("999999", 262144) is True
    assert _body_too_large("1024", 262144) is False
    assert _body_too_large(None, 262144) is False
    assert _body_too_large("garbage", 262144) is False
    src = _read("app/api/webhook.py")
    assert "request.stream()" in src  # poori body memory me nahi
    assert "status_code=413" in src


def test_webhook_hmac_flood_cap():
    import app.api.webhook as wh

    wh._hmac_fail_by_ip.clear()
    wh._hmac_fail_log_seen.clear()
    wh._hmac_fail_log_times.clear()
    now = time.monotonic()
    # Ek IP se limit paar fail -> rate limited.
    results = [
        wh._hmac_fail_rate_limited("203.0.113.1", now + i * 0.01, 3)
        for i in range(5)
    ]
    assert results[:3] == [False, False, False]
    assert results[3] is True
    # Dusra IP isse nahi rukta.
    assert wh._hmac_fail_rate_limited("203.0.113.2", now, 3) is False
    # security_events dedupe: wahi payload dobara nahi likha jayega.
    assert wh._should_log_auth_failure("abc123", now) is True
    assert wh._should_log_auth_failure("abc123", now + 1) is False
    # Kul cap: alag-alag payload bhi seema ke baad nahi likhe jayenge.
    for i in range(30):
        wh._should_log_auth_failure(f"hash{i}", now + 2)
    assert len(wh._hmac_fail_log_times) <= wh._HMAC_FAIL_LOG_MAX_PER_MINUTE


# ---------------------------------------------------------- duplicate reply

def test_reply_sent_marking_atomic():
    src = _read("app/worker/jobs.py")
    assert "_mark_job_reply_sent" in src
    assert "reply_already_sent" in src  # sweep guard
    # Done-marked job ko fail handler failed nahi karega.
    assert "AND status = 'processing'" in src


# ---------------------------------------------------------- env / files

def test_render_yaml_config_se_milta_hai():
    tree = ast.parse(_read("app/config.py"))
    fields = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "Settings":
            for item in node.body:
                if isinstance(item, ast.AnnAssign) and isinstance(
                    item.target, ast.Name
                ):
                    fields.append(item.target.id.upper())
    render = _read("render.yaml")
    keys = set(re.findall(r"- key: (\w+)", render))
    missing = [f for f in fields if f not in keys]
    assert missing == [], f"render.yaml me gayab env: {missing}"
    assert "SEED_ADMIN_PASSWORD" in keys
    assert "WA_FLOW_ENABLED" in keys
    assert "OWNER_WHATSAPP_NUMBER" in keys


def test_docker_aur_gitignore_secrets():
    compose = _read("docker-compose.yml")
    assert "${POSTGRES_PASSWORD:?" in compose
    assert not re.search(r"POSTGRES_PASSWORD:\s*(?!\$\{)[A-Za-z0-9]", compose)
    gitignore = _read(".gitignore")
    assert "*.pem" in gitignore
    assert "*.key" in gitignore
    # Asal suraksha seed.py me hai (.ps1 sirf note tha, device
    # policy se likha nahi ja sakta): naya owner sirf env se,
    # default credential kahin nahi. .env.example me sirf
    # placeholder hoga, asal value kabhi repo me nahi.
    seed = _read("app/db/seed.py")
    assert 'os.getenv("SEED_ADMIN_PASSWORD")' in seed
    assert "SEED_ADMIN_PASSWORD env set nahi hai" in seed
    env_example = _read(".env.example")
    assert "SEED_ADMIN_PASSWORD=change-me" in env_example
    assert "POSTGRES_PASSWORD=change-me" in env_example
