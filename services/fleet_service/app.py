"""TransitNexus - Service 2: Fleet Management Service (Port 5002)."""

from __future__ import annotations

import os
from typing import Any

from flask import Flask, Response, jsonify, request

from service_utils import (
    get_db_connection,
    register_observability,
    setup_logger,
    utc_now_iso,
)

SERVICE_NAME = "fleet-service"
VALID_BUS_STATUSES = {"available", "assigned", "maintenance", "inactive"}
VALID_DRIVER_STATUSES = {"available", "assigned", "off_duty", "inactive"}


def create_app(db_path: str | None = None, seed: bool = True) -> Flask:
    app = Flask(__name__)
    app.config["DB_PATH"] = db_path or os.getenv("DB_PATH", "./data/fleet.db")
    logger = setup_logger(SERVICE_NAME)
    register_observability(app, SERVICE_NAME, logger)
    init_db(app.config["DB_PATH"], seed=seed)

    def db() -> Any:
        return get_db_connection(app.config["DB_PATH"])

    @app.route("/api/buses", methods=["GET"])
    def list_buses() -> tuple[Response, int]:
        status = request.args.get("status", "").strip()
        conn = db()
        try:
            if status:
                rows = conn.execute("SELECT * FROM buses WHERE status = ? ORDER BY id", (status,)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM buses ORDER BY id").fetchall()
            return jsonify({"buses": [dict(r) for r in rows]}), 200
        finally:
            conn.close()

    @app.route("/api/buses/<int:bus_id>", methods=["GET"])
    def get_bus(bus_id: int) -> tuple[Response, int]:
        conn = db()
        try:
            row = conn.execute("SELECT * FROM buses WHERE id = ?", (bus_id,)).fetchone()
            if not row:
                return jsonify({"error": "Bus not found"}), 404
            return jsonify(dict(row)), 200
        finally:
            conn.close()

    @app.route("/api/buses", methods=["POST"])
    def add_bus() -> tuple[Response, int]:
        data = request.get_json(silent=True) or {}
        bus_number = str(data.get("bus_number", "")).strip()
        model = str(data.get("model", "")).strip()
        capacity = int(data.get("capacity", 40))
        status = str(data.get("status", "available")).strip().lower()
        if not bus_number or not model or capacity <= 0:
            return jsonify({"error": "bus_number, model, and positive capacity are required"}), 400
        if status not in VALID_BUS_STATUSES:
            return jsonify({"error": f"Invalid status. Allowed: {sorted(VALID_BUS_STATUSES)}"}), 400
        conn = db()
        try:
            cur = conn.execute(
                """
                INSERT INTO buses (bus_number, model, capacity, status, assigned_driver_id,
                                   maintenance_notes, last_maintenance_date, org_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    bus_number,
                    model,
                    capacity,
                    status,
                    data.get("assigned_driver_id"),
                    str(data.get("maintenance_notes", "")).strip(),
                    str(data.get("last_maintenance_date", "")).strip(),
                    int(data.get("org_id", 1)),
                    utc_now_iso(),
                ),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM buses WHERE id = ?", (cur.lastrowid,)).fetchone()
            return jsonify(dict(row)), 201
        except Exception as exc:
            if "UNIQUE" in str(exc):
                return jsonify({"error": "Bus number already exists"}), 409
            logger.error(f"Add bus error: {exc}")
            return jsonify({"error": "Failed to add bus"}), 500
        finally:
            conn.close()

    @app.route("/api/buses/<int:bus_id>", methods=["PUT"])
    def update_bus(bus_id: int) -> tuple[Response, int]:
        data = request.get_json(silent=True) or {}
        conn = db()
        try:
            existing = conn.execute("SELECT * FROM buses WHERE id = ?", (bus_id,)).fetchone()
            if not existing:
                return jsonify({"error": "Bus not found"}), 404
            status = str(data.get("status", existing["status"])).strip().lower()
            if status not in VALID_BUS_STATUSES:
                return jsonify({"error": "Invalid bus status"}), 400
            conn.execute(
                """
                UPDATE buses
                SET bus_number = ?, model = ?, capacity = ?, status = ?,
                    assigned_driver_id = ?, maintenance_notes = ?, last_maintenance_date = ?
                WHERE id = ?
                """,
                (
                    str(data.get("bus_number", existing["bus_number"])).strip(),
                    str(data.get("model", existing["model"])).strip(),
                    int(data.get("capacity", existing["capacity"])),
                    status,
                    data.get("assigned_driver_id", existing["assigned_driver_id"]),
                    str(data.get("maintenance_notes", existing["maintenance_notes"])).strip(),
                    str(data.get("last_maintenance_date", existing["last_maintenance_date"])).strip(),
                    bus_id,
                ),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM buses WHERE id = ?", (bus_id,)).fetchone()
            return jsonify(dict(row)), 200
        finally:
            conn.close()

    @app.route("/api/buses/<int:bus_id>", methods=["DELETE"])
    def deactivate_bus(bus_id: int) -> tuple[Response, int]:
        conn = db()
        try:
            existing = conn.execute("SELECT * FROM buses WHERE id = ?", (bus_id,)).fetchone()
            if not existing:
                return jsonify({"error": "Bus not found"}), 404
            conn.execute("UPDATE buses SET status = 'inactive' WHERE id = ?", (bus_id,))
            conn.commit()
            return jsonify({"status": "deactivated", "bus_id": bus_id}), 200
        finally:
            conn.close()

    @app.route("/api/buses/<int:bus_id>/assign-driver", methods=["POST"])
    def assign_driver_to_bus(bus_id: int) -> tuple[Response, int]:
        data = request.get_json(silent=True) or {}
        driver_id = data.get("driver_id")
        if not driver_id:
            return jsonify({"error": "driver_id is required"}), 400
        conn = db()
        try:
            bus = conn.execute("SELECT * FROM buses WHERE id = ?", (bus_id,)).fetchone()
            if not bus:
                return jsonify({"error": "Bus not found"}), 404
            driver = conn.execute("SELECT * FROM drivers WHERE id = ?", (int(driver_id),)).fetchone()
            if not driver:
                return jsonify({"error": "Driver not found"}), 404
            conn.execute(
                "UPDATE buses SET assigned_driver_id = ? WHERE id = ?",
                (int(driver_id), bus_id),
            )
            conn.commit()
            updated = conn.execute("SELECT * FROM buses WHERE id = ?", (bus_id,)).fetchone()
            return jsonify(dict(updated)), 200
        finally:
            conn.close()

    @app.route("/api/drivers", methods=["GET"])
    def list_drivers() -> tuple[Response, int]:
        status = request.args.get("status", "").strip()
        conn = db()
        try:
            if status:
                rows = conn.execute("SELECT * FROM drivers WHERE status = ? ORDER BY id", (status,)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM drivers ORDER BY id").fetchall()
            return jsonify({"drivers": [dict(r) for r in rows]}), 200
        finally:
            conn.close()

    @app.route("/api/drivers/<int:driver_id>", methods=["GET"])
    def get_driver(driver_id: int) -> tuple[Response, int]:
        conn = db()
        try:
            row = conn.execute("SELECT * FROM drivers WHERE id = ?", (driver_id,)).fetchone()
            if not row:
                return jsonify({"error": "Driver not found"}), 404
            return jsonify(dict(row)), 200
        finally:
            conn.close()

    @app.route("/api/drivers", methods=["POST"])
    def add_driver() -> tuple[Response, int]:
        data = request.get_json(silent=True) or {}
        full_name = str(data.get("full_name", "")).strip()
        license_number = str(data.get("license_number", "")).strip()
        phone = str(data.get("phone", "")).strip()
        status = str(data.get("status", "available")).strip().lower()
        if not full_name or not license_number:
            return jsonify({"error": "full_name and license_number are required"}), 400
        if status not in VALID_DRIVER_STATUSES:
            return jsonify({"error": "Invalid driver status"}), 400
        conn = db()
        try:
            cur = conn.execute(
                """
                INSERT INTO drivers (full_name, license_number, phone, status, org_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (full_name, license_number, phone, status, int(data.get("org_id", 1)), utc_now_iso()),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM drivers WHERE id = ?", (cur.lastrowid,)).fetchone()
            return jsonify(dict(row)), 201
        except Exception as exc:
            if "UNIQUE" in str(exc):
                return jsonify({"error": "License number already exists"}), 409
            logger.error(f"Add driver error: {exc}")
            return jsonify({"error": "Failed to add driver"}), 500
        finally:
            conn.close()

    @app.route("/api/drivers/<int:driver_id>", methods=["PUT"])
    def update_driver(driver_id: int) -> tuple[Response, int]:
        data = request.get_json(silent=True) or {}
        conn = db()
        try:
            existing = conn.execute("SELECT * FROM drivers WHERE id = ?", (driver_id,)).fetchone()
            if not existing:
                return jsonify({"error": "Driver not found"}), 404
            status = str(data.get("status", existing["status"])).strip().lower()
            if status not in VALID_DRIVER_STATUSES:
                return jsonify({"error": "Invalid driver status"}), 400
            conn.execute(
                "UPDATE drivers SET full_name = ?, phone = ?, status = ? WHERE id = ?",
                (
                    str(data.get("full_name", existing["full_name"])).strip(),
                    str(data.get("phone", existing["phone"])).strip(),
                    status,
                    driver_id,
                ),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM drivers WHERE id = ?", (driver_id,)).fetchone()
            return jsonify(dict(row)), 200
        finally:
            conn.close()

    @app.route("/api/fleet/summary", methods=["GET"])
    def fleet_summary() -> tuple[Response, int]:
        conn = db()
        try:
            total_buses = conn.execute("SELECT COUNT(*) FROM buses").fetchone()[0]
            available_buses = conn.execute("SELECT COUNT(*) FROM buses WHERE status = 'available'").fetchone()[0]
            maintenance_buses = conn.execute("SELECT COUNT(*) FROM buses WHERE status = 'maintenance'").fetchone()[0]
            total_drivers = conn.execute("SELECT COUNT(*) FROM drivers").fetchone()[0]
            available_drivers = conn.execute("SELECT COUNT(*) FROM drivers WHERE status = 'available'").fetchone()[0]
            return (
                jsonify(
                    {
                        "total_buses": total_buses,
                        "available_buses": available_buses,
                        "maintenance_buses": maintenance_buses,
                        "total_drivers": total_drivers,
                        "available_drivers": available_drivers,
                    }
                ),
                200,
            )
        finally:
            conn.close()

    return app


def init_db(db_path: str, seed: bool = True) -> None:
    conn = get_db_connection(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS drivers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                full_name TEXT NOT NULL,
                license_number TEXT NOT NULL UNIQUE,
                phone TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'available',
                org_id INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS buses (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                bus_number TEXT NOT NULL UNIQUE,
                model TEXT NOT NULL,
                capacity INTEGER NOT NULL DEFAULT 40,
                status TEXT NOT NULL DEFAULT 'available',
                assigned_driver_id INTEGER,
                maintenance_notes TEXT DEFAULT '',
                last_maintenance_date TEXT DEFAULT '',
                org_id INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                FOREIGN KEY (assigned_driver_id) REFERENCES drivers(id)
            );
            """
        )
        if seed and conn.execute("SELECT COUNT(*) FROM buses").fetchone()[0] == 0:
            now = utc_now_iso()
            drivers = [
                ("Robert Hayes", "DL-TN-1001", "+1-555-0201", "available"),
                ("Priya Nair", "DL-TN-1002", "+1-555-0202", "available"),
                ("Carlos Mendez", "DL-TN-1003", "+1-555-0203", "available"),
            ]
            for name, lic, phone, st in drivers:
                conn.execute(
                    "INSERT INTO drivers (full_name, license_number, phone, status, org_id, created_at) VALUES (?, ?, ?, ?, 1, ?)",
                    (name, lic, phone, st, now),
                )
            buses = [
                ("TN-BUS-101", "Volvo 8900", 48, "available", 1, "Routine inspection passed", "2026-12-01"),
                ("TN-BUS-102", "Mercedes Citaro", 42, "available", 2, "Brakes serviced", "2026-11-20"),
                ("TN-BUS-103", "Tata Starbus Ultra", 36, "available", 3, "AC filter replaced", "2026-12-10"),
                ("TN-BUS-104", "BYD K9 Electric", 40, "maintenance", None, "Battery cooling check", "2026-12-15"),
            ]
            for num, model, cap, st, drv, notes, dt in buses:
                conn.execute(
                    """
                    INSERT INTO buses (bus_number, model, capacity, status, assigned_driver_id,
                                       maintenance_notes, last_maintenance_date, org_id, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)
                    """,
                    (num, model, cap, st, drv, notes, dt, now),
                )
        conn.commit()
    finally:
        conn.close()


app = create_app()

if __name__ == "__main__":
    # Educational development server only - not for public internet production traffic.
    port = int(os.getenv("PORT", "5002"))
    debug = os.getenv("FLASK_DEBUG", "false").lower() == "true"
    app.run(host="0.0.0.0", port=port, debug=debug)
