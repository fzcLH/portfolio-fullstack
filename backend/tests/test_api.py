"""API tests. Each test runs against a fresh temp database so they're
independent and deterministic."""
import importlib
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "test-token")
    import db as db_module
    importlib.reload(db_module)
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "test.db")
    import app as app_module
    importlib.reload(app_module)
    with TestClient(app_module.app) as c:
        yield c


def test_health(client):
    assert client.get("/api/health").json() == {"status": "ok"}


def test_projects_have_like_counts(client):
    data = client.get("/api/projects").json()
    assert len(data) == 15
    assert all("likes" in p and p["likes"] == 0 for p in data)
    assert any(p["id"] == "microexchange" for p in data)


def test_like_is_idempotent_per_visitor(client):
    r = client.post("/api/projects/weave/like")
    assert r.status_code == 200
    assert r.json()["likes"] == 1
    # Repeated requests from the same visitor do not inflate the count.
    again = client.post("/api/projects/weave/like").json()
    assert again["likes"] == 1 and again["liked"] is False
    # reflected in the projects list
    weave = next(p for p in client.get("/api/projects").json() if p["id"] == "weave")
    assert weave["likes"] == 1


def test_like_unknown_project_404(client):
    assert client.post("/api/projects/not-a-real-id/like").status_code == 404


def test_contact_stores_message(client):
    r = client.post(
        "/api/contact",
        json={"name": "Ada", "email": "ada@example.com", "message": "Hello!"},
    )
    assert r.status_code == 201 and r.json()["ok"] is True
    # visible to admin, hidden without the token
    assert client.get("/api/messages").status_code == 401
    msgs = client.get("/api/messages", headers={"x-admin-token": "test-token"}).json()
    assert len(msgs) == 1 and msgs[0]["name"] == "Ada"


def test_contact_does_not_store_raw_ip(client):
    client.post(
        "/api/contact",
        headers={"x-forwarded-for": "203.0.113.42"},
        json={"name": "Ada", "email": "ada@example.com", "message": "Hello!"},
    )
    import db
    with db.connect() as conn:
        stored = conn.execute("SELECT ip FROM messages").fetchone()["ip"]
    assert stored != "203.0.113.42" and len(stored) == 64


def test_security_headers_and_request_size(client):
    response = client.get("/api/health")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    oversized = client.post(
        "/api/contact",
        content=b"x" * (16 * 1024 + 1),
        headers={"content-type": "application/json"},
    )
    assert oversized.status_code == 413


def test_contact_rejects_bad_email(client):
    r = client.post(
        "/api/contact",
        json={"name": "x", "email": "not-an-email", "message": "hi"},
    )
    assert r.status_code == 422


def test_contact_honeypot_blocks_bots(client):
    # bots fill the hidden 'website' field; max_length=0 rejects it
    r = client.post(
        "/api/contact",
        json={"name": "bot", "email": "b@b.com", "message": "spam", "website": "http://spam"},
    )
    assert r.status_code == 422


def test_contact_rate_limited(client):
    payload = {"name": "n", "email": "n@n.com", "message": "hi"}
    codes = [client.post("/api/contact", json=payload).status_code for _ in range(7)]
    assert codes[:5] == [201] * 5
    assert 429 in codes[5:]


def test_view_counter_and_stats(client):
    assert client.post("/api/view").json()["views"] == 1
    client.post("/api/projects/gobook/like")
    stats = client.get("/api/stats").json()
    assert stats["views"] >= 1
    assert stats["top_liked"][0]["project_id"] == "gobook"
