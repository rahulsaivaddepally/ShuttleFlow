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


def test_static_pages_and_css_no_js(monkeypatch):
    c = _client(monkeypatch)
    login = c.get("/login")
    assert login.status_code == 200
    assert b"<script" not in login.data.lower()
    assert c.get("/css/style.css").status_code == 200
    assert c.get("/css/dashboard.css").status_code == 200
    search = c.get("/journey-search")
    assert search.status_code == 200
    assert b"<script" not in search.data.lower()
