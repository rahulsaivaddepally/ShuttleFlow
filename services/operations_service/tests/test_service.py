import os
import sys
import tempfile

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from app import create_app


def _client(monkeypatch):
    monkeypatch.setattr("app.rest_call", lambda *args, **kwargs: (201, {"status": "mocked"}))
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    app = create_app(db_path=path, seed=True)
    app.config["TESTING"] = True
    return app.test_client()


def test_health_ready_metrics(monkeypatch):
    c = _client(monkeypatch)
    assert c.get("/health").status_code == 200
    assert c.get("/ready").status_code == 200
    assert b"transitnexus_up" in c.get("/metrics").data


def test_operations_history_and_incidents(monkeypatch):
    c = _client(monkeypatch)
    h = c.get("/api/operations/history")
    assert h.status_code == 200
    assert len(h.get_json()["history"]) >= 1

    bad = c.post("/api/incidents", json={})
    assert bad.status_code == 400

    inc = c.post("/api/incidents", json={"incident_type": "delay", "severity": "low", "description": "Minor detour"})
    assert inc.status_code == 201
    assert c.get("/api/incidents").status_code == 200
