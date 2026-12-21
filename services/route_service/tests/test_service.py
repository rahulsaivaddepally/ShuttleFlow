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


def test_route_and_stop_crud():
    c = _client()
    r = c.post(
        "/api/routes",
        json={
            "route_code": "R-900",
            "name": "Lab Express",
            "origin": "South Gate",
            "destination": "AI Center",
            "distance_km": 9.5,
            "estimated_duration_min": 22,
        },
    )
    assert r.status_code == 201
    rid = r.get_json()["id"]

    s1 = c.post(f"/api/routes/{rid}/stops", json={"stop_name": "South Gate", "stop_sequence": 1, "stop_type": "pickup"})
    s2 = c.post(f"/api/routes/{rid}/stops", json={"stop_name": "AI Center", "stop_sequence": 2, "stop_type": "dropoff"})
    assert s1.status_code == 201
    assert s2.status_code == 201

    search = c.get("/api/routes?origin=South Gate&destination=AI Center")
    assert search.status_code == 200
    assert any(rt["route_code"] == "R-900" for rt in search.get_json()["routes"])
