"""TransitNexus - Service 6: Dispatch and Transport Operations Service (Port 5006)."""

from __future__ import annotations

import os
from typing import Any

from flask import Flask, Response, jsonify, request

from service_utils import (
    get_db_connection,
    register_observability,
    rest_call,
    setup_logger,
    utc_now_iso,
)

SERVICE_NAME = "operations-service"


def create_app(db_path: str | None = None, seed: bool = True) -> Flask:
    app = Flask(__name__)
    app.config["DB_PATH"] = db_path or os.getenv("DB_PATH", "./data/operations.db")
    logger = setup_logger(SERVICE_NAME)
    register_observability(app, SERVICE_NAME, logger)
    init_db(app.config["DB_PATH"], seed=seed)

    def db() -> Any:
        return get_db_connection(app.config["DB_PATH"])

    def _schedule_url() -> str:
        return os.getenv("SCHEDULE_URL", "http://localhost:5004").rstrip("/")

    def _fleet_url() -> str:
        return os.getenv("FLEET_URL", "http://localhost:5002").rstrip("/")

    def _notification_url() -> str:
        return os.getenv("NOTIFICATION_URL", "http://localhost:5007").rstrip("/")

    def _notify(notification_type: str, title: str, message: str, trip_id: int | None = None) -> None:
        rest_call(
            "POST",
            f"{_notification_url()}/api/notifications",
            {
                "notification_type": notification_type,
                "title": title,
                "message": message,
                "trip_id": trip_id,
                "recipient_role": "All",
            },
            timeout=3,
        )

    @app.route("/api/operations/history", methods=["GET"])
    def list_history() -> tuple[Response, int]:
        trip_id = request.args.get("trip_id", type=int)
        conn = db()
        try:
            if trip_id:
                rows = conn.execute(
                    "SELECT * FROM operations_log WHERE trip_id = ? ORDER BY id DESC", (trip_id,)
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM operations_log ORDER BY id DESC LIMIT 100").fetchall()
            return jsonify({"history": [dict(r) for r in rows]}), 200
        finally:
            conn.close()

    @app.route("/api/operations/assign", methods=["POST"])
    def assign_trip_resources() -> tuple[Response, int]:
        data = request.get_json(silent=True) or {}
        trip_id = data.get("trip_id")
        bus_id = data.get("bus_id")
        driver_id = data.get("driver_id")
        performed_by = str(data.get("performed_by", "transport-admin")).strip()
        if not trip_id or not bus_id or not driver_id:
            return jsonify({"error": "trip_id, bus_id, and driver_id are required"}), 400

        # Validate bus & driver availability via Fleet Service
        b_status, bus = rest_call("GET", f"{_fleet_url()}/api/buses/{int(bus_id)}")
        if b_status != 200:
            return jsonify({"error": "Bus not found or fleet service unavailable", "details": bus}), 400
        if bus.get("status") in ("maintenance", "inactive"):
            return jsonify({"error": f"Bus {bus.get('bus_number')} is not available (status: {bus.get('status')})"}), 409

        d_status, driver = rest_call("GET", f"{_fleet_url()}/api/drivers/{int(driver_id)}")
        if d_status != 200:
            return jsonify({"error": "Driver not found or fleet service unavailable", "details": driver}), 400
        if driver.get("status") in ("off_duty", "inactive"):
            return jsonify({"error": f"Driver {driver.get('full_name')} is not available (status: {driver.get('status')})"}), 409

        t_status, trip = rest_call(
            "PUT",
            f"{_schedule_url()}/api/trips/{int(trip_id)}",
            {"bus_id": int(bus_id), "driver_id": int(driver_id)},
        )
        if t_status != 200:
            return jsonify({"error": "Failed to update trip assignment", "details": trip}), t_status

        conn = db()
        try:
            conn.execute(
                """
                INSERT INTO operations_log (trip_id, action_type, bus_id, driver_id,
                                            previous_bus_id, reason, notes, performed_by, created_at)
                VALUES (?, 'assign', ?, ?, NULL, 'Dispatch assignment', ?, ?, ?)
                """,
                (
                    int(trip_id),
                    int(bus_id),
                    int(driver_id),
                    f"Assigned bus {bus.get('bus_number')} and driver {driver.get('full_name')}",
                    performed_by,
                    utc_now_iso(),
                ),
            )
            conn.commit()
        finally:
            conn.close()

        _notify(
            "admin",
            f"Trip #{trip_id} Assigned",
            f"Bus {bus.get('bus_number')} and driver {driver.get('full_name')} assigned to Trip #{trip_id}.",
            int(trip_id),
        )
        return jsonify({"status": "assigned", "trip": trip, "bus": bus, "driver": driver}), 200

    @app.route("/api/operations/replace-bus", methods=["POST"])
    def replace_bus() -> tuple[Response, int]:
        data = request.get_json(silent=True) or {}
        trip_id = data.get("trip_id")
        new_bus_id = data.get("new_bus_id")
        reason = str(data.get("reason", "Bus replacement")).strip()
        performed_by = str(data.get("performed_by", "transport-admin")).strip()
        if not trip_id or not new_bus_id:
            return jsonify({"error": "trip_id and new_bus_id are required"}), 400

        t_status, existing_trip = rest_call("GET", f"{_schedule_url()}/api/trips/{int(trip_id)}")
        if t_status != 200:
            return jsonify({"error": "Trip not found", "details": existing_trip}), 404
        previous_bus_id = existing_trip.get("bus_id")

        b_status, new_bus = rest_call("GET", f"{_fleet_url()}/api/buses/{int(new_bus_id)}")
        if b_status != 200:
            return jsonify({"error": "Replacement bus not found", "details": new_bus}), 400
        if new_bus.get("status") in ("maintenance", "inactive"):
            return jsonify({"error": f"Replacement bus is unavailable (status: {new_bus.get('status')})"}), 409

        u_status, updated_trip = rest_call(
            "PUT",
            f"{_schedule_url()}/api/trips/{int(trip_id)}",
            {"bus_id": int(new_bus_id), "status_reason": reason},
        )
        if u_status != 200:
            return jsonify({"error": "Failed to replace bus on trip", "details": updated_trip}), u_status

        conn = db()
        try:
            conn.execute(
                """
                INSERT INTO operations_log (trip_id, action_type, bus_id, driver_id,
                                            previous_bus_id, reason, notes, performed_by, created_at)
                VALUES (?, 'replace_bus', ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(trip_id),
                    int(new_bus_id),
                    existing_trip.get("driver_id"),
                    previous_bus_id,
                    reason,
                    f"Replaced bus {previous_bus_id} with {new_bus.get('bus_number')}",
                    performed_by,
                    utc_now_iso(),
                ),
            )
            conn.commit()
        finally:
            conn.close()

        _notify(
            "bus_replacement",
            f"Bus Replaced on Trip #{trip_id}",
            f"Trip #{trip_id} reassigned to bus {new_bus.get('bus_number')}. Reason: {reason}",
            int(trip_id),
        )
        return jsonify({"status": "bus_replaced", "trip": updated_trip, "new_bus": new_bus}), 200

    @app.route("/api/operations/cancel-trip", methods=["POST"])
    def cancel_trip() -> tuple[Response, int]:
        data = request.get_json(silent=True) or {}
        trip_id = data.get("trip_id")
        reason = str(data.get("reason", "Operational disruption")).strip()
        performed_by = str(data.get("performed_by", "transport-admin")).strip()
        if not trip_id:
            return jsonify({"error": "trip_id is required"}), 400

        c_status, trip = rest_call(
            "POST",
            f"{_schedule_url()}/api/trips/{int(trip_id)}/cancel",
            {"reason": reason},
        )
        if c_status != 200:
            return jsonify({"error": "Failed to cancel trip", "details": trip}), c_status

        conn = db()
        try:
            conn.execute(
                """
                INSERT INTO operations_log (trip_id, action_type, bus_id, driver_id,
                                            previous_bus_id, reason, notes, performed_by, created_at)
                VALUES (?, 'cancel_trip', ?, ?, NULL, ?, 'Trip cancelled via dispatch', ?, ?)
                """,
                (int(trip_id), trip.get("bus_id"), trip.get("driver_id"), reason, performed_by, utc_now_iso()),
            )
            conn.commit()
        finally:
            conn.close()

        _notify(
            "cancellation",
            f"Trip #{trip_id} Cancelled",
            f"Trip #{trip_id} scheduled for {trip.get('departure_time')} has been cancelled. Reason: {reason}",
            int(trip_id),
        )
        return jsonify({"status": "cancelled", "trip": trip}), 200

    @app.route("/api/operations/reschedule-trip", methods=["POST"])
    def reschedule_trip() -> tuple[Response, int]:
        data = request.get_json(silent=True) or {}
        trip_id = data.get("trip_id")
        new_dep = str(data.get("new_departure_time", "")).strip()
        new_arr = str(data.get("new_arrival_time", "")).strip()
        delay_minutes = int(data.get("delay_minutes", 0))
        reason = str(data.get("reason", "Schedule change")).strip()
        performed_by = str(data.get("performed_by", "transport-admin")).strip()
        if not trip_id or not new_dep or not new_arr:
            return jsonify({"error": "trip_id, new_departure_time, and new_arrival_time are required"}), 400

        r_status, trip = rest_call(
            "POST",
            f"{_schedule_url()}/api/trips/{int(trip_id)}/reschedule",
            {
                "new_departure_time": new_dep,
                "new_arrival_time": new_arr,
                "delay_minutes": delay_minutes,
                "reason": reason,
            },
        )
        if r_status != 200:
            return jsonify({"error": "Failed to reschedule trip", "details": trip}), r_status

        conn = db()
        try:
            conn.execute(
                """
                INSERT INTO operations_log (trip_id, action_type, bus_id, driver_id,
                                            previous_bus_id, reason, notes, performed_by, created_at)
                VALUES (?, 'reschedule_trip', ?, ?, NULL, ?, ?, ?, ?)
                """,
                (
                    int(trip_id),
                    trip.get("bus_id"),
                    trip.get("driver_id"),
                    reason,
                    f"New time {new_dep}-{new_arr} (delay {delay_minutes}m)",
                    performed_by,
                    utc_now_iso(),
                ),
            )
            conn.commit()
        finally:
            conn.close()

        ntype = "delay" if delay_minutes > 0 else "schedule_change"
        _notify(
            ntype,
            f"Trip #{trip_id} Updated ({new_dep})",
            f"Trip #{trip_id} moved to {new_dep}-{new_arr}. Delay: {delay_minutes} min. Reason: {reason}",
            int(trip_id),
        )
        return jsonify({"status": "rescheduled", "trip": trip}), 200

    @app.route("/api/incidents", methods=["GET"])
    def list_incidents() -> tuple[Response, int]:
        conn = db()
        try:
            rows = conn.execute("SELECT * FROM incidents ORDER BY id DESC").fetchall()
            return jsonify({"incidents": [dict(r) for r in rows]}), 200
        finally:
            conn.close()

    @app.route("/api/incidents", methods=["POST"])
    def record_incident() -> tuple[Response, int]:
        data = request.get_json(silent=True) or {}
        incident_type = str(data.get("incident_type", "breakdown")).strip().lower()
        severity = str(data.get("severity", "medium")).strip().lower()
        description = str(data.get("description", "")).strip()
        if not description:
            return jsonify({"error": "description is required"}), 400
        trip_id = data.get("trip_id")
        bus_id = data.get("bus_id")
        driver_id = data.get("driver_id")
        conn = db()
        try:
            cur = conn.execute(
                """
                INSERT INTO incidents (trip_id, bus_id, driver_id, incident_type, severity, description, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 'open', ?)
                """,
                (trip_id, bus_id, driver_id, incident_type, severity, description, utc_now_iso()),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM incidents WHERE id = ?", (cur.lastrowid,)).fetchone()
        finally:
            conn.close()

        # Mark bus as maintenance on breakdown if requested
        if incident_type == "breakdown" and bus_id:
            rest_call(
                "PUT",
                f"{_fleet_url()}/api/buses/{int(bus_id)}",
                {"status": "maintenance", "maintenance_notes": description},
            )
        _notify(
            "admin",
            f"Incident Recorded ({incident_type.upper()})",
            f"{description} (severity: {severity})",
            int(trip_id) if trip_id else None,
        )
        return jsonify(dict(row)), 201

    return app


def init_db(db_path: str, seed: bool = True) -> None:
    conn = get_db_connection(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS operations_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                trip_id INTEGER,
                action_type TEXT NOT NULL,
                bus_id INTEGER,
                driver_id INTEGER,
                previous_bus_id INTEGER,
                reason TEXT DEFAULT '',
                notes TEXT DEFAULT '',
                performed_by TEXT DEFAULT 'system',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS incidents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                trip_id INTEGER,
                bus_id INTEGER,
                driver_id INTEGER,
                incident_type TEXT NOT NULL DEFAULT 'breakdown',
                severity TEXT NOT NULL DEFAULT 'medium',
                description TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'open',
                created_at TEXT NOT NULL
            );
            """
        )
        if seed and conn.execute("SELECT COUNT(*) FROM operations_log").fetchone()[0] == 0:
            conn.execute(
                """
                INSERT INTO operations_log (trip_id, action_type, bus_id, driver_id,
                                            previous_bus_id, reason, notes, performed_by, created_at)
                VALUES (1, 'assign', 1, 1, NULL, 'Initial dispatch', 'Assigned TN-BUS-101 to Morning Express', 'system', ?)
                """,
                (utc_now_iso(),),
            )
        conn.commit()
    finally:
        conn.close()


app = create_app()

if __name__ == "__main__":
    # Educational development server only - not for public internet production traffic.
    port = int(os.getenv("PORT", "5006"))
    debug = os.getenv("FLASK_DEBUG", "false").lower() == "true"
    app.run(host="0.0.0.0", port=port, debug=debug)
