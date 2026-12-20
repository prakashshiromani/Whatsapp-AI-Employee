"""/health commit hash tests: deploy verify karne ke liye live commit dikhe.

/health DB-free hai, isliye yahan koi DB setup nahi — sirf TestClient.
Render RENDER_GIT_COMMIT khud set karta hai; local par "local" aata hai.
"""
from fastapi.testclient import TestClient

from app.main import app


def test_health_ok_with_commit_key(monkeypatch):
    monkeypatch.delenv("RENDER_GIT_COMMIT", raising=False)
    with TestClient(app) as client:
        resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["version"] == "1.1"
    assert isinstance(body["uptime_sec"], int)
    assert body["commit"] == "local"


def test_health_commit_from_render_env_truncated(monkeypatch):
    monkeypatch.setenv("RENDER_GIT_COMMIT", "35964a5deadbeefcafe1234567890abcdef1234")
    with TestClient(app) as client:
        resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["commit"] == "35964a5deadb"  # pehle 12 chars
    assert len(body["commit"]) == 12
