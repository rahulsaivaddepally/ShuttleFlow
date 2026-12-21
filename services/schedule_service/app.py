"""TransitNexus - Service 4: Schedule and Trip Management Service (Port 5004)."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any

from flask import Flask, Response, jsonify, request

from service_utils import (
    get_db_connection,
    register_observability,
    setup_logger,
    utc_now_iso,
)

SERVICE_NAME = "schedule-service"
VALID_TRIP_STATUSES = {"scheduled", "delayed", "cancelled", "completed", "rescheduled"}


def create_app(db_path: str | None = None, seed: bool = True) -> Flask:
    app = Flask(__name__)
    app.config["DB_PATH"] = db_path or os.getenv("DB_PATH", "./data/schedule.db")
    logger = setup_logger(SERVICE_NAME)
    register_observability(app, SERVICE_NAME, logger)
    init_db(app.config["DB_PATH"], seed=seed)

    def db() -> Any:
        return get_db_connection(app.config["DB_PATH"])

    @app.route("/api/schedules", methods=["GET"])
    def list_schedules() -> tuple[Response, int]:
        route_id = request.args.get("route_id", type=int)
        conn = db()
        try:
            if route_id:
                rows = conn.execute("SELECT * FROM schedules WHERE route_id = ? ORDER BY id", (route_id,)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM schedules ORDER BY id").fetchall()
            return jsonify({"schedules": [dict(r) for r in rows]}), 200
        finally:
            conn.close()

    @app.route("/api/schedules", methods=["POST"])
    def create_schedule() -> tuple[Response, int]:
        data = request.get_json(silent=True) or {}
        route_id = data.get("route_id")
        schedule_name = str(data.get("schedule_name", "")).strip()
        start_time = str(data.get("start_time", "")).strip()
        end_time = str(data.get("end_time", "")).strip()
        frequency_minutes = int(data.get("frequency_minutes", 30))
        if not route_id or not schedule_name or not start_time or not end_time:
            return jsonify({"error": "route_id, schedule_name, start_time, and end_time are required"}), 400
        if frequency_minutes not in (0, 15, 30, 45, 60):
            return jsonify({"error": "frequency_minutes should be 15, 30, 45, 60, or 0 for custom"}), 400
        conn = db()
        try:
            cur = conn.execute(
                """
                INSERT INTO schedules (route_id, schedule_name, start_time, end_time,
                                       frequency_minutes, custom_times, active, org_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (
                    int(route_id),
                    schedule_name,
                    start_time,
                    end_time,
                    frequency_minutes,
                    str(data.get("custom_times", "")).strip(),
                    int(data.get("org_id", 1)),
                    utc_now_iso(),
                ),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM schedules WHERE id = ?", (cur.lastrowid,)).fetchone()
            return jsonify(dict(row)), 201
        finally:
            conn.close()

    @app.route("/api/trips", methods=["GET"])
    def list_trips() -> tuple[Response, int]:
        route_id = request.args.get("route_id", type=int)
        service_date = request.args.get("service_date", "").strip()
        status = request.args.get("status", "").strip().lower()
        clauses = []
        params: list[Any] = []
        if route_id:
            clauses.append("route_id = ?")
            params.append(route_id)
        if service_date:
            clauses.append("service_date = ?")
            params.append(service_date)
        if status:
            clauses.append("status = ?")
            params.append(status)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        conn = db()
        try:
            rows = conn.execute(
                f"SELECT * FROM trips {where_sql} ORDER BY service_date ASC, departure_time ASC, id ASC",
                tuple(params),
            ).fetchall()
            return jsonify({"trips": [dict(r) for r in rows]}), 200
        finally:
            conn.close()

    @app.route("/api/trips/<int:trip_id>", methods=["GET"])
    def get_trip(trip_id: int) -> tuple[Response, int]:
        conn = db()
        try:
            row = conn.execute("SELECT * FROM trips WHERE id = ?", (trip_id,)).fetchone()
            if not row:
                return jsonify({"error": "Trip not found"}), 404
            return jsonify(dict(row)), 200
        finally:
            conn.close()

    @app.route("/api/trips", methods=["POST"])
    def create_trip() -> tuple[Response, int]:
        data = request.get_json(silent=True) or {}
        route_id = data.get("route_id")
        service_date = str(data.get("service_date", "")).strip()
        departure_time = str(data.get("departure_time", "")).strip()
        arrival_time = str(data.get("arrival_time", "")).strip()
        if not route_id or not service_date or not departure_time or not arrival_time:
            return jsonify({"error": "route_id, service_date, departure_time, and arrival_time are required"}), 400
        conn = db()
        try:
            cur = conn.execute(
                """
                INSERT INTO trips (schedule_id, route_id, service_date, departure_time, arrival_time,
                                   bus_id, driver_id, status, delay_minutes, status_reason, org_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'scheduled', 0, '', ?, ?)
                """,
                (
                    data.get("schedule_id"),
                    int(route_id),
                    service_date,
                    departure_time,
                    arrival_time,
                    data.get("bus_id"),
                    data.get("driver_id"),
                    int(data.get("org_id", 1)),
                    utc_now_iso(),
                ),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM trips WHERE id = ?", (cur.lastrowid,)).fetchone()
            return jsonify(dict(row)), 201
        finally:
            conn.close()

    @app.route("/api/trips/<int:trip_id>", methods=["PUT"])
    def update_trip(trip_id: int) -> tuple[Response, int]:
        data = request.get_json(silent=True) or {}
        conn = db()
        try:
            existing = conn.execute("SELECT * FROM trips WHERE id = ?", (trip_id,)).fetchone()
            if not existing:
                return jsonify({"error": "Trip not found"}), 404
            status = str(data.get("status", existing["status"])).strip().lower()
            if status not in VALID_TRIP_STATUSES:
                return jsonify({"error": "Invalid trip status"}), 400
            conn.execute(
                """
                UPDATE trips
                SET departure_time = ?, arrival_time = ?, bus_id = ?, driver_id = ?,
                    status = ?, delay_minutes = ?, status_reason = ?
                WHERE id = ?
                """,
                (
                    str(data.get("departure_time", existing["departure_time"])).strip(),
                    str(data.get("arrival_time", existing["arrival_time"])).strip(),
                    data.get("bus_id", existing["bus_id"]),
                    data.get("driver_id", existing["driver_id"]),
                    status,
                    int(data.get("delay_minutes", existing["delay_minutes"])),
                    str(data.get("status_reason", existing["status_reason"])).strip(),
                    trip_id,
                ),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM trips WHERE id = ?", (trip_id,)).fetchone()
            return jsonify(dict(row)), 200
        finally:
            conn.close()

    @app.route("/api/trips/<int:trip_id>/cancel", methods=["POST"])
    def cancel_trip(trip_id: int) -> tuple[Response, int]:
        data = request.get_json(silent=True) or {}
        reason = str(data.get("reason", "Operational cancellation")).strip()
        conn = db()
        try:
            existing = conn.execute("SELECT * FROM trips WHERE id = ?", (trip_id,)).fetchone()
            if not existing:
                return jsonify({"error": "Trip not found"}), 404
            conn.execute(
                "UPDATE trips SET status = 'cancelled', status_reason = ? WHERE id = ?",
                (reason, trip_id),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM trips WHERE id = ?", (trip_id,)).fetchone()
            return jsonify(dict(row)), 200
        finally:
            conn.close()

    @app.route("/api/trips/<int:trip_id>/reschedule", methods=["POST"])
    def reschedule_trip(trip_id: int) -> tuple[Response, int]:
        data = request.get_json(silent=True) or {}
        new_dep = str(data.get("new_departure_time", "")).strip()
        new_arr = str(data.get("new_arrival_time", "")).strip()
        delay_minutes = int(data.get("delay_minutes", 0))
        reason = str(data.get("reason", "Schedule adjustment")).strip()
        if not new_dep or not new_arr:
            return jsonify({"error": "new_departure_time and new_arrival_time are required"}), 400
        conn = db()
        try:
            existing = conn.execute("SELECT * FROM trips WHERE id = ?", (trip_id,)).fetchone()
            if not existing:
                return jsonify({"error": "Trip not found"}), 404
            status = "delayed" if delay_minutes > 0 else "rescheduled"
            conn.execute(
                """
                UPDATE trips
                SET departure_time = ?, arrival_time = ?, delay_minutes = ?, status = ?, status_reason = ?
                WHERE id = ?
                """,
                (new_dep, new_arr, delay_minutes, status, reason, trip_id),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM trips WHERE id = ?", (trip_id,)).fetchone()
            return jsonify(dict(row)), 200
        finally:
            conn.close()

    return app


def init_db(db_path: str, seed: bool = True) -> None:
    conn = get_db_connection(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS schedules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                route_id INTEGER NOT NULL,
                schedule_name TEXT NOT NULL,
                start_time TEXT NOT NULL,
                end_time TEXT NOT NULL,
                frequency_minutes INTEGER NOT NULL DEFAULT 30,
                custom_times TEXT DEFAULT '',
                active INTEGER NOT NULL DEFAULT 1,
                org_id INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS trips (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                schedule_id INTEGER,
                route_id INTEGER NOT NULL,
                service_date TEXT NOT NULL,
                departure_time TEXT NOT NULL,
                arrival_time TEXT NOT NULL,
                bus_id INTEGER,
                driver_id INTEGER,
                status TEXT NOT NULL DEFAULT 'scheduled',
                delay_minutes INTEGER NOT NULL DEFAULT 0,
                status_reason TEXT DEFAULT '',
                org_id INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            );
            """
        )
        if seed and conn.execute("SELECT COUNT(*) FROM schedules").fetchone()[0] == 0:
            now = utc_now_iso()
            today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            schedules = [
                (1, "Express Morning 15-min", "07:00", "10:00", 15, ""),
                (2, "City Loop 30-min", "07:15", "10:15", 30, ""),
                (3, "North Gate 30-min", "07:30", "11:00", 30, ""),
                (4, "Science Connector Custom", "08:00", "12:00", 0, "08:00,08:30,09:15,10:30"),
            ]
            for rid, name, st, et, freq, custom in schedules:
                conn.execute(
                    """
                    INSERT INTO schedules (route_id, schedule_name, start_time, end_time,
                                           frequency_minutes, custom_times, active, org_id, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, 1, 1, ?)
                    """,
                    (rid, name, st, et, freq, custom, now),
                )
            trips = [
                (1, 1, today, "08:00", "08:30", 1, 1, "scheduled", 0, ""),
                (1, 1, today, "08:15", "08:45", 2, 2, "scheduled", 0, ""),
                (2, 2, today, "08:10", "08:50", 3, 3, "delayed", 10, "City traffic"),
                (3, 3, today, "08:00", "08:20", 1, 1, "scheduled", 0, ""),
                (4, 4, today, "08:30", "08:48", 2, 2, "scheduled", 0, ""),
            ]
            for sid, rid, dt, dep, arr, bid, did, st, delay, reason in trips:
                conn.execute(
                    """
                    INSERT INTO trips (schedule_id, route_id, service_date, departure_time, arrival_time,
                                       bus_id, driver_id, status, delay_minutes, status_reason, org_id, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                    """,
                    (sid, rid, dt, dep, arr, bid, did, st, delay, reason, now),
                )
        conn.commit()
    finally:
        conn.close()


app = create_app()

if __name__ == "__main__":
    # Educational development server only - not for public internet production traffic.
    port = int(os.getenv("PORT", "5004"))
    debug = os.getenv("FLASK_DEBUG", "false").lower() == "true"
    app.run(host="0.0.0.0", port=port, debug=debug)
