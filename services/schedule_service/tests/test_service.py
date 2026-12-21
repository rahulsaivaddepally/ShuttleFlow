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


def test_schedule_trip_cancel_reschedule():
    c = _client()
    sc = c.post(
        "/api/schedules",
        json={
            "route_id": 1,
            "schedule_name": "Afternoon 15-min",
            "start_time": "13:00",
            "end_time": "16:00",
            "frequency_minutes": 15,
        },
    )
    assert sc.status_code == 201
    sid = sc.get_json()["id"]

    tr = c.post(
        "/api/trips",
        json={
            "route_id": 1,
            "schedule_id": sid,
            "service_date": "2026-12-22",
            "departure_time": "14:00",
            "arrival_time": "14:30",
        },
    )
    assert tr.status_code == 201
    tid = tr.get_json()["id"]

    rs = c.post(
        f"/api/trips/{tid}/reschedule",
        json={"new_departure_time": "14:15", "new_arrival_time": "14:45", "delay_minutes": 15, "reason": "Traffic"},
    )
    assert rs.status_code == 200
    assert rs.get_json()["status"] == "delayed"

    cn = c.post(f"/api/trips/{tid}/cancel", json={"reason": "Weather"})
    assert cn.status_code == 200
    assert cn.get_json()["status"] == "cancelled"
