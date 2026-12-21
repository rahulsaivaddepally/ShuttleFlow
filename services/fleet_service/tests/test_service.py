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


def test_bus_and_driver_crud():
    c = _client()
    d = c.post("/api/drivers", json={"full_name": "Test Driver", "license_number": "DL-9999", "phone": "555-0199"})
    assert d.status_code == 201
    did = d.get_json()["id"]

    b = c.post("/api/buses", json={"bus_number": "TN-999", "model": "Volvo Test", "capacity": 45})
    assert b.status_code == 201
    bid = b.get_json()["id"]

    assign = c.post(f"/api/buses/{bid}/assign-driver", json={"driver_id": did})
    assert assign.status_code == 200
    assert assign.get_json()["assigned_driver_id"] == did

    upd = c.put(f"/api/buses/{bid}", json={"status": "maintenance", "maintenance_notes": "Oil change"})
    assert upd.status_code == 200
    assert upd.get_json()["status"] == "maintenance"

    deact = c.delete(f"/api/buses/{bid}")
    assert deact.status_code == 200
    assert c.get(f"/api/buses/{bid}").get_json()["status"] == "inactive"
    assert c.get("/api/fleet/summary").status_code == 200
