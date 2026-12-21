import os
import sys
import tempfile

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from app import create_app


def _client(monkeypatch):
    monkeypatch.setenv("REQUEST_TIMEOUT_SECONDS", "0.2")
    monkeypatch.setattr("app.rest_call", lambda *args, **kwargs: (503, {"error": "mock_offline"}))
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


def test_report_recommendations_and_ai_fallback(monkeypatch):
    c = _client(monkeypatch)
    rep = c.get("/api/analytics/report")
    assert rep.status_code == 200
    assert "recommendations" in rep.get_json()

    recs = c.get("/api/analytics/recommendations")
    assert recs.status_code == 200

    ai = c.post("/api/ai/assistant", json={"prompt": "How do I check Kubernetes pods?"})
    assert ai.status_code == 200
    assert ai.get_json()["mode"] == "rule_based_fallback"
    assert c.get("/api/analytics/snapshots").status_code == 200
