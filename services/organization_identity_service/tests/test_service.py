import os
import sys
import tempfile

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from app import create_app


def _client():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    app = create_app(db_path=path, seed=True)
    app.config["TESTING"] = True
    return app.test_client()


def test_health_ready_metrics():
    c = _client()
    assert c.get("/health").status_code == 200
    assert c.get("/ready").status_code == 200
    m = c.get("/metrics")
    assert m.status_code == 200
    assert b"transitnexus_up" in m.data


def test_org_user_auth_flow():
    c = _client()
    r = c.post("/api/organizations", json={"name": "Test College", "org_type": "College"})
    assert r.status_code == 201
    org_id = r.get_json()["id"]

    u = c.post(
        "/api/users",
        json={
            "org_id": org_id,
            "full_name": "Alice Test",
            "email": "alice@test.edu",
            "password": "Password123",
            "role": "Student",
        },
    )
    assert u.status_code == 201

    bad = c.post("/api/auth/login", json={"email": "alice@test.edu", "password": "wrong"})
    assert bad.status_code == 401

    ok = c.post("/api/auth/login", json={"email": "alice@test.edu", "password": "Password123"})
    assert ok.status_code == 200
    token = ok.get_json()["token"]

    v = c.get(f"/api/auth/verify?token={token}")
    assert v.status_code == 200
    assert v.get_json()["valid"] is True

    out = c.post("/api/auth/logout", json={"token": token})
    assert out.status_code == 200
    assert c.get(f"/api/auth/verify?token={token}").status_code == 401


def test_invalid_role_rejected():
    c = _client()
    r = c.post(
        "/api/users",
        json={"org_id": 1, "full_name": "Bad Role", "email": "b@test.edu", "password": "Password123", "role": "Hacker"},
    )
    assert r.status_code == 400
