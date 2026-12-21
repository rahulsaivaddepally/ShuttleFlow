"""End-to-end workflow test covering all 8 TransitNexus microservices over real HTTP REST calls.

Validates the full 14-step workflow:
1. Register organization
2. Register user
3. Login
4. Register bus
5. Register driver
6. Create route
7. Create stops
8. Create schedule
9. Create trip
10. Assign bus and driver
11. Search journey
12. Cancel trip
13. Verify notification sent
14. Generate analytics report
"""

from __future__ import annotations

import importlib.util
import json
import os
import socket
import sys
import tempfile
import threading
import time
import urllib.request
from typing import Any

from werkzeug.serving import make_server

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SERVICES_DIR = os.path.join(ROOT, "services")


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _load_service_module(service_folder: str):
    svc_path = os.path.join(SERVICES_DIR, service_folder)
    # Remove any cached service_utils/app modules so each service loads cleanly in isolation
    for mod in ("app", "service_utils"):
        sys.modules.pop(mod, None)
    sys.path.insert(0, svc_path)
    try:
        spec = importlib.util.spec_from_file_location(f"svc_{service_folder}_app", os.path.join(svc_path, "app.py"))
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        if sys.path and sys.path[0] == svc_path:
            sys.path.pop(0)


def _http_json(method: str, url: str, payload: dict[str, Any] | None = None) -> tuple[int, Any]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=5) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def test_complete_14_step_transitnexus_workflow(monkeypatch):
    service_map = [
        ("org", "organization_identity_service", "ORG_IDENTITY_URL"),
        ("fleet", "fleet_service", "FLEET_URL"),
        ("route", "route_service", "ROUTE_URL"),
        ("schedule", "schedule_service", "SCHEDULE_URL"),
        ("journey", "journey_service", "JOURNEY_URL"),
        ("ops", "operations_service", "OPERATIONS_URL"),
        ("notif", "notification_service", "NOTIFICATION_URL"),
        ("analytics", "analytics_ai_service", "ANALYTICS_URL"),
    ]

    ports = {key: _free_port() for key, _, _ in service_map}
    urls = {key: f"http://127.0.0.1:{ports[key]}" for key, _, _ in service_map}
    for key, _, env_var in service_map:
        monkeypatch.setenv(env_var, urls[key])

    tmpdir = tempfile.mkdtemp(prefix="tn_e2e_")
    servers = []
    threads = []

    try:
        for key, folder, _ in service_map:
            mod = _load_service_module(folder)
            flask_app = mod.create_app(db_path=os.path.join(tmpdir, f"{key}.db"), seed=True)
            srv = make_server("127.0.0.1", ports[key], flask_app, threaded=True)
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            servers.append(srv)
            threads.append(t)

        # Wait until all 8 services respond /health
        for key in urls:
            for _ in range(30):
                try:
                    code, _ = _http_json("GET", f"{urls[key]}/health")
                    if code == 200:
                        break
                except Exception:
                    time.sleep(0.1)

        # 1. Register organization
        code, org = _http_json(
            "POST",
            f"{urls['org']}/api/organizations",
            {"name": "E2E Engineering Institute", "org_type": "University"},
        )
        assert code == 201
        org_id = org["id"]

        # 2. Register user
        code, user = _http_json(
            "POST",
            f"{urls['org']}/api/users",
            {
                "org_id": org_id,
                "full_name": "E2E Admin",
                "email": "e2e@institute.edu",
                "password": "StrongPassword1!",
                "role": "Transport Admin",
            },
        )
        assert code == 201

        # 3. Login
        code, auth = _http_json(
            "POST",
            f"{urls['org']}/api/auth/login",
            {"email": "e2e@institute.edu", "password": "StrongPassword1!"},
        )
        assert code == 200 and auth["token"]

        # 4. Register bus
        code, bus = _http_json(
            "POST",
            f"{urls['fleet']}/api/buses",
            {"bus_number": "TN-E2E-01", "model": "Volvo E2E", "capacity": 50, "status": "available"},
        )
        assert code == 201

        # 5. Register driver
        code, driver = _http_json(
            "POST",
            f"{urls['fleet']}/api/drivers",
            {"full_name": "E2E Driver", "license_number": "DL-E2E-01", "phone": "555-9999"},
        )
        assert code == 201

        # 6. Create route
        code, route = _http_json(
            "POST",
            f"{urls['route']}/api/routes",
            {
                "route_code": "R-E2E",
                "name": "Innovation Corridor",
                "origin": "Alpha Gate",
                "destination": "Omega Hall",
                "distance_km": 11.0,
                "estimated_duration_min": 25,
            },
        )
        assert code == 201

        # 7. Create stops
        code, _ = _http_json(
            "POST",
            f"{urls['route']}/api/routes/{route['id']}/stops",
            {"stop_name": "Alpha Gate", "stop_sequence": 1, "stop_type": "pickup"},
        )
        assert code == 201
        code, _ = _http_json(
            "POST",
            f"{urls['route']}/api/routes/{route['id']}/stops",
            {"stop_name": "Omega Hall", "stop_sequence": 2, "stop_type": "dropoff"},
        )
        assert code == 201

        # 8. Create schedule
        code, sched = _http_json(
            "POST",
            f"{urls['schedule']}/api/schedules",
            {
                "route_id": route["id"],
                "schedule_name": "E2E Morning",
                "start_time": "08:00",
                "end_time": "10:00",
                "frequency_minutes": 15,
            },
        )
        assert code == 201

        # 9. Create trip
        code, trip = _http_json(
            "POST",
            f"{urls['schedule']}/api/trips",
            {
                "route_id": route["id"],
                "schedule_id": sched["id"],
                "service_date": "2026-12-25",
                "departure_time": "09:00",
                "arrival_time": "09:25",
            },
        )
        assert code == 201

        # 10. Assign bus and driver via Operations Service
        code, assign = _http_json(
            "POST",
            f"{urls['ops']}/api/operations/assign",
            {"trip_id": trip["id"], "bus_id": bus["id"], "driver_id": driver["id"]},
        )
        assert code == 200 and assign["status"] == "assigned"

        # 11. Search journey via Journey Planner Service
        code, search = _http_json(
            "GET",
            f"{urls['journey']}/api/journeys/search?origin=Alpha%20Gate&destination=Omega%20Hall",
        )
        assert code == 200
        assert len(search["direct_journeys"]) == 1
        assert search["direct_journeys"][0]["trips"][0]["bus_number"] == "TN-E2E-01"

        # 12. Cancel trip via Operations Service
        code, cancel = _http_json(
            "POST",
            f"{urls['ops']}/api/operations/cancel-trip",
            {"trip_id": trip["id"], "reason": "E2E drill"},
        )
        assert code == 200 and cancel["trip"]["status"] == "cancelled"

        # 13. Verify cancellation notification stored in Notification Service
        code, notifs = _http_json("GET", f"{urls['notif']}/api/notifications?type=cancellation")
        assert code == 200
        assert any(f"Trip #{trip['id']}" in n["title"] for n in notifs["notifications"])

        # 14. Generate report via Analytics and AI Service
        code, report = _http_json("GET", f"{urls['analytics']}/api/analytics/report")
        assert code == 200
        assert report["trip_statistics"]["cancelled_trips"] >= 1
        assert report["fleet_summary"]["total_buses"] >= 5
        assert len(report["recommendations"]) >= 1
    finally:
        for srv in servers:
            srv.shutdown()
