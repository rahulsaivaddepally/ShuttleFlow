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
    assert b"transitnexus_up" in c.get("/metrics").data


def test_notifications_crud():
    c = _client()
    n = c.post(
        "/api/notifications",
        json={
            "notification_type": "cancellation",
            "title": "Trip Cancelled",
            "message": "Trip #1 cancelled for test",
            "trip_id": 1,
        },
    )
    assert n.status_code == 201
    nid = n.get_json()["id"]

    r = c.post(f"/api/notifications/{nid}/read")
    assert r.status_code == 200
    assert r.get_json()["is_read"] == 1

    lst = c.get("/api/notifications?type=cancellation")
    assert lst.status_code == 200
    assert any(x["id"] == nid for x in lst.get_json()["notifications"])
