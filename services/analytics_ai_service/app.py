"""TransitNexus - Service 8: Analytics and AI Service (Port 5008)."""

from __future__ import annotations

import json
import os
import urllib.request
from typing import Any

from flask import Flask, Response, jsonify, request

from service_utils import (
    get_db_connection,
    register_observability,
    rest_call,
    setup_logger,
    utc_now_iso,
)

SERVICE_NAME = "analytics-ai-service"


def _optional_llm_response(prompt: str, context: dict[str, Any]) -> str | None:
    api_url = os.getenv("LLM_API_URL", "").strip()
    api_key = os.getenv("LLM_API_KEY", "").strip()
    model = os.getenv("LLM_MODEL", "gpt-4o-mini").strip()
    if not api_url or not api_key:
        return None
    body = json.dumps(
        {
            "model": model,
            "messages": [
                {
                    "role": "system",
                    "content": "You are the TransitNexus institutional transit and DevOps assistant. Be concise and practical.",
                },
                {
                    "role": "user",
                    "content": f"Context: {json.dumps(context)}\n\nQuestion: {prompt}",
                },
            ],
            "max_tokens": 250,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        api_url,
        data=body,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            choices = data.get("choices") or []
            if choices:
                return str(choices[0].get("message", {}).get("content", "")).strip()
    except Exception:
        return None
    return None


def create_app(db_path: str | None = None, seed: bool = True) -> Flask:
    app = Flask(__name__)
    app.config["DB_PATH"] = db_path or os.getenv("DB_PATH", "./data/analytics.db")
    logger = setup_logger(SERVICE_NAME)
    register_observability(app, SERVICE_NAME, logger)
    init_db(app.config["DB_PATH"])

    def db() -> Any:
        return get_db_connection(app.config["DB_PATH"])

    def _collect_data() -> dict[str, Any]:
        fleet_url = os.getenv("FLEET_URL", "http://localhost:5002").rstrip("/")
        route_url = os.getenv("ROUTE_URL", "http://localhost:5003").rstrip("/")
        schedule_url = os.getenv("SCHEDULE_URL", "http://localhost:5004").rstrip("/")
        ops_url = os.getenv("OPERATIONS_URL", "http://localhost:5006").rstrip("/")

        _, buses_data = rest_call("GET", f"{fleet_url}/api/buses")
        _, drivers_data = rest_call("GET", f"{fleet_url}/api/drivers")
        _, routes_data = rest_call("GET", f"{route_url}/api/routes")
        _, trips_data = rest_call("GET", f"{schedule_url}/api/trips")
        _, incidents_data = rest_call("GET", f"{ops_url}/api/incidents")

        buses = buses_data.get("buses", []) if isinstance(buses_data, dict) else []
        drivers = drivers_data.get("drivers", []) if isinstance(drivers_data, dict) else []
        routes = routes_data.get("routes", []) if isinstance(routes_data, dict) else []
        trips = trips_data.get("trips", []) if isinstance(trips_data, dict) else []
        incidents = incidents_data.get("incidents", []) if isinstance(incidents_data, dict) else []
        return {
            "buses": buses,
            "drivers": drivers,
            "routes": routes,
            "trips": trips,
            "incidents": incidents,
        }

    def _build_report(data: dict[str, Any]) -> dict[str, Any]:
        buses = data["buses"]
        drivers = data["drivers"]
        routes = data["routes"]
        trips = data["trips"]
        incidents = data["incidents"]

        total_trips = len(trips)
        cancelled_trips = sum(1 for t in trips if t.get("status") == "cancelled")
        delayed_trips = sum(1 for t in trips if t.get("status") == "delayed" or int(t.get("delay_minutes", 0)) > 0)
        scheduled_trips = sum(1 for t in trips if t.get("status") in ("scheduled", "rescheduled"))
        avg_delay = (
            round(sum(int(t.get("delay_minutes", 0)) for t in trips) / total_trips, 1)
            if total_trips > 0
            else 0.0
        )
        delay_rate = round((delayed_trips / total_trips) * 100, 1) if total_trips > 0 else 0.0

        # Bus utilization
        bus_trip_counts: dict[int, int] = {}
        for t in trips:
            bid = t.get("bus_id")
            if bid:
                bus_trip_counts[int(bid)] = bus_trip_counts.get(int(bid), 0) + 1
        bus_utilization = [
            {
                "bus_id": b.get("id"),
                "bus_number": b.get("bus_number"),
                "status": b.get("status"),
                "assigned_trips": bus_trip_counts.get(int(b.get("id", 0)), 0),
            }
            for b in buses
        ]

        # Route utilization
        route_trip_counts: dict[int, int] = {}
        for t in trips:
            rid = t.get("route_id")
            if rid:
                route_trip_counts[int(rid)] = route_trip_counts.get(int(rid), 0) + 1
        route_utilization = [
            {
                "route_id": r.get("id"),
                "route_code": r.get("route_code"),
                "name": r.get("name"),
                "scheduled_trips": route_trip_counts.get(int(r.get("id", 0)), 0),
            }
            for r in routes
        ]

        # Deterministic operational recommendations (works without external AI API)
        recommendations: list[str] = []
        maintenance_buses = [b for b in buses if b.get("status") == "maintenance"]
        if maintenance_buses:
            names = ", ".join(str(b.get("bus_number")) for b in maintenance_buses)
            recommendations.append(
                f"Complete preventive maintenance for {names} to restore full spare fleet capacity."
            )
        if delay_rate > 15:
            recommendations.append(
                f"Delay rate is {delay_rate}% (average {avg_delay} min). Consider adding a 5-minute buffer or promoting alternative routes during peak hours."
            )
        if cancelled_trips > 0:
            recommendations.append(
                f"{cancelled_trips} cancelled trip(s) detected. Review standby driver coverage and notification delivery logs."
            )
        unassigned_trips = sum(1 for t in trips if not t.get("bus_id") or not t.get("driver_id"))
        if unassigned_trips > 0:
            recommendations.append(
                f"{unassigned_trips} trip(s) are missing a bus or driver assignment. Dispatch via Operations Service."
            )
        if not recommendations:
            recommendations.append(
                "Fleet operations are nominal. Maintain 15-minute peak schedules and monitor Prometheus error rates."
            )

        return {
            "generated_at": utc_now_iso(),
            "fleet_summary": {
                "total_buses": len(buses),
                "available_buses": sum(1 for b in buses if b.get("status") == "available"),
                "maintenance_buses": len(maintenance_buses),
                "total_drivers": len(drivers),
                "active_drivers": sum(1 for d in drivers if d.get("status") != "inactive"),
            },
            "trip_statistics": {
                "total_trips": total_trips,
                "scheduled_trips": scheduled_trips,
                "delayed_trips": delayed_trips,
                "cancelled_trips": cancelled_trips,
                "delay_rate_percent": delay_rate,
                "average_delay_minutes": avg_delay,
            },
            "incidents_count": len(incidents),
            "bus_utilization": bus_utilization,
            "route_utilization": route_utilization,
            "recommendations": recommendations,
        }

    @app.route("/api/analytics/report", methods=["GET"])
    def full_report() -> tuple[Response, int]:
        report = _build_report(_collect_data())
        conn = db()
        try:
            conn.execute(
                "INSERT INTO report_snapshots (report_type, summary_json, generated_at) VALUES (?, ?, ?)",
                ("full_report", json.dumps(report), report["generated_at"]),
            )
            conn.commit()
        finally:
            conn.close()
        return jsonify(report), 200

    @app.route("/api/analytics/recommendations", methods=["GET"])
    def recommendations() -> tuple[Response, int]:
        report = _build_report(_collect_data())
        return jsonify({"recommendations": report["recommendations"], "generated_at": report["generated_at"]}), 200

    @app.route("/api/analytics/snapshots", methods=["GET"])
    def snapshots() -> tuple[Response, int]:
        conn = db()
        try:
            rows = conn.execute(
                "SELECT id, report_type, generated_at FROM report_snapshots ORDER BY id DESC LIMIT 20"
            ).fetchall()
            return jsonify({"snapshots": [dict(r) for r in rows]}), 200
        finally:
            conn.close()

    @app.route("/api/ai/assistant", methods=["POST"])
    def ai_assistant() -> tuple[Response, int]:
        data = request.get_json(silent=True) or {}
        prompt = str(data.get("prompt", "")).strip()
        if not prompt:
            return jsonify({"error": "prompt is required"}), 400
        report = _build_report(_collect_data())
        llm_answer = _optional_llm_response(prompt, report)
        if llm_answer:
            return jsonify({"mode": "llm", "answer": llm_answer, "generated_at": utc_now_iso()}), 200
        # Rule-based fallback so the platform works cleanly without any external AI key
        p_low = prompt.lower()
        if "delay" in p_low:
            stats = report["trip_statistics"]
            answer = (
                f"Current delay rate is {stats['delay_rate_percent']}% across {stats['total_trips']} trips "
                f"(average delay: {stats['average_delay_minutes']} min). Recommendation: {report['recommendations'][0]}"
            )
        elif "fleet" in p_low or "bus" in p_low:
            fs = report["fleet_summary"]
            answer = (
                f"Fleet status: {fs['available_buses']}/{fs['total_buses']} buses available, "
                f"{fs['maintenance_buses']} in maintenance."
            )
        elif "devops" in p_low or "kubernetes" in p_low or "pod" in p_low:
            answer = (
                "DevOps check: Verify all 8 pods with `kubectl get pods -n transitnexus`, "
                "check `/ready` endpoints, inspect SQLite PVC bindings, and review Loki JSON logs."
            )
        else:
            answer = " | ".join(report["recommendations"])
        return jsonify({"mode": "rule_based_fallback", "answer": answer, "generated_at": utc_now_iso()}), 200

    return app


def init_db(db_path: str) -> None:
    conn = get_db_connection(db_path)
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS report_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                report_type TEXT NOT NULL,
                summary_json TEXT NOT NULL,
                generated_at TEXT NOT NULL
            );
            """
        )
        conn.commit()
    finally:
        conn.close()


app = create_app()

if __name__ == "__main__":
    # Educational development server only - not for public internet production traffic.
    port = int(os.getenv("PORT", "5008"))
    debug = os.getenv("FLASK_DEBUG", "false").lower() == "true"
    app.run(host="0.0.0.0", port=port, debug=debug)
