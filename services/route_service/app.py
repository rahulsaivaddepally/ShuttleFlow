"""TransitNexus - Service 3: Route and Stop Management Service (Port 5003)."""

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

SERVICE_NAME = "route-service"
VALID_STOP_TYPES = {"pickup", "dropoff", "both"}


def create_app(db_path: str | None = None, seed: bool = True) -> Flask:
    app = Flask(__name__)
    app.config["DB_PATH"] = db_path or os.getenv("DB_PATH", "./data/route.db")
    logger = setup_logger(SERVICE_NAME)
    register_observability(app, SERVICE_NAME, logger)
    init_db(app.config["DB_PATH"], seed=seed)

    def db() -> Any:
        return get_db_connection(app.config["DB_PATH"])

    def _hydrate_route(conn: Any, row: Any) -> dict[str, Any]:
        route = dict(row)
        stops = conn.execute(
            "SELECT * FROM stops WHERE route_id = ? ORDER BY stop_sequence ASC, id ASC",
            (route["id"],),
        ).fetchall()
        route["stops"] = [dict(s) for s in stops]
        return route

    @app.route("/api/routes", methods=["GET"])
    def list_routes() -> tuple[Response, int]:
        origin = request.args.get("origin", "").strip().lower()
        destination = request.args.get("destination", "").strip().lower()
        conn = db()
        try:
            rows = conn.execute("SELECT * FROM routes WHERE active = 1 ORDER BY id").fetchall()
            routes = [_hydrate_route(conn, r) for r in rows]
            if origin or destination:
                filtered = []
                for r in routes:
                    stop_names = [s["stop_name"].lower() for s in r["stops"]]
                    orig_idx = -1
                    dest_idx = -1
                    if origin:
                        if origin in r["origin"].lower():
                            orig_idx = 0
                        else:
                            for idx, name in enumerate(stop_names):
                                if origin in name:
                                    orig_idx = idx + 1
                                    break
                    else:
                        orig_idx = 0
                    if destination:
                        if destination in r["destination"].lower():
                            dest_idx = len(stop_names) + 1
                        else:
                            for idx, name in enumerate(stop_names):
                                if destination in name:
                                    dest_idx = idx + 1
                                    break
                    else:
                        dest_idx = len(stop_names) + 1
                    if orig_idx >= 0 and dest_idx >= 0 and orig_idx < dest_idx:
                        filtered.append(r)
                routes = filtered
            return jsonify({"routes": routes}), 200
        finally:
            conn.close()

    @app.route("/api/routes/<int:route_id>", methods=["GET"])
    def get_route(route_id: int) -> tuple[Response, int]:
        conn = db()
        try:
            row = conn.execute("SELECT * FROM routes WHERE id = ?", (route_id,)).fetchone()
            if not row:
                return jsonify({"error": "Route not found"}), 404
            return jsonify(_hydrate_route(conn, row)), 200
        finally:
            conn.close()

    @app.route("/api/routes", methods=["POST"])
    def create_route() -> tuple[Response, int]:
        data = request.get_json(silent=True) or {}
        route_code = str(data.get("route_code", "")).strip()
        name = str(data.get("name", "")).strip()
        origin = str(data.get("origin", "")).strip()
        destination = str(data.get("destination", "")).strip()
        if not route_code or not name or not origin or not destination:
            return jsonify({"error": "route_code, name, origin, and destination are required"}), 400
        conn = db()
        try:
            cur = conn.execute(
                """
                INSERT INTO routes (route_code, name, origin, destination, distance_km,
                                    estimated_duration_min, is_alternative, active, org_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (
                    route_code,
                    name,
                    origin,
                    destination,
                    float(data.get("distance_km", 0.0)),
                    int(data.get("estimated_duration_min", 30)),
                    int(bool(data.get("is_alternative", False))),
                    int(data.get("org_id", 1)),
                    utc_now_iso(),
                ),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM routes WHERE id = ?", (cur.lastrowid,)).fetchone()
            return jsonify(_hydrate_route(conn, row)), 201
        except Exception as exc:
            if "UNIQUE" in str(exc):
                return jsonify({"error": "Route code already exists"}), 409
            logger.error(f"Create route error: {exc}")
            return jsonify({"error": "Failed to create route"}), 500
        finally:
            conn.close()

    @app.route("/api/routes/<int:route_id>", methods=["PUT"])
    def update_route(route_id: int) -> tuple[Response, int]:
        data = request.get_json(silent=True) or {}
        conn = db()
        try:
            existing = conn.execute("SELECT * FROM routes WHERE id = ?", (route_id,)).fetchone()
            if not existing:
                return jsonify({"error": "Route not found"}), 404
            conn.execute(
                """
                UPDATE routes
                SET name = ?, origin = ?, destination = ?, distance_km = ?,
                    estimated_duration_min = ?, is_alternative = ?, active = ?
                WHERE id = ?
                """,
                (
                    str(data.get("name", existing["name"])).strip(),
                    str(data.get("origin", existing["origin"])).strip(),
                    str(data.get("destination", existing["destination"])).strip(),
                    float(data.get("distance_km", existing["distance_km"])),
                    int(data.get("estimated_duration_min", existing["estimated_duration_min"])),
                    int(bool(data.get("is_alternative", existing["is_alternative"]))),
                    int(bool(data.get("active", existing["active"]))),
                    route_id,
                ),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM routes WHERE id = ?", (route_id,)).fetchone()
            return jsonify(_hydrate_route(conn, row)), 200
        finally:
            conn.close()

    @app.route("/api/routes/<int:route_id>/stops", methods=["GET"])
    def list_stops(route_id: int) -> tuple[Response, int]:
        conn = db()
        try:
            rows = conn.execute(
                "SELECT * FROM stops WHERE route_id = ? ORDER BY stop_sequence ASC, id ASC",
                (route_id,),
            ).fetchall()
            return jsonify({"stops": [dict(r) for r in rows]}), 200
        finally:
            conn.close()

    @app.route("/api/routes/<int:route_id>/stops", methods=["POST"])
    def add_stop(route_id: int) -> tuple[Response, int]:
        data = request.get_json(silent=True) or {}
        stop_name = str(data.get("stop_name", "")).strip()
        stop_type = str(data.get("stop_type", "both")).strip().lower()
        stop_sequence = int(data.get("stop_sequence", 1))
        if not stop_name:
            return jsonify({"error": "stop_name is required"}), 400
        if stop_type not in VALID_STOP_TYPES:
            return jsonify({"error": f"Invalid stop_type. Allowed: {sorted(VALID_STOP_TYPES)}"}), 400
        conn = db()
        try:
            if not conn.execute("SELECT id FROM routes WHERE id = ?", (route_id,)).fetchone():
                return jsonify({"error": "Route not found"}), 404
            cur = conn.execute(
                """
                INSERT INTO stops (route_id, stop_name, location, stop_sequence, stop_type, arrival_offset_min)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    route_id,
                    stop_name,
                    str(data.get("location", stop_name)).strip(),
                    stop_sequence,
                    stop_type,
                    int(data.get("arrival_offset_min", (stop_sequence - 1) * 8)),
                ),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM stops WHERE id = ?", (cur.lastrowid,)).fetchone()
            return jsonify(dict(row)), 201
        finally:
            conn.close()

    @app.route("/api/stops", methods=["GET"])
    def all_stops() -> tuple[Response, int]:
        conn = db()
        try:
            rows = conn.execute("SELECT * FROM stops ORDER BY route_id ASC, stop_sequence ASC").fetchall()
            return jsonify({"stops": [dict(r) for r in rows]}), 200
        finally:
            conn.close()

    return app


def init_db(db_path: str, seed: bool = True) -> None:
    conn = get_db_connection(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS routes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                route_code TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                origin TEXT NOT NULL,
                destination TEXT NOT NULL,
                distance_km REAL DEFAULT 0.0,
                estimated_duration_min INTEGER DEFAULT 30,
                is_alternative INTEGER NOT NULL DEFAULT 0,
                active INTEGER NOT NULL DEFAULT 1,
                org_id INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS stops (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                route_id INTEGER NOT NULL,
                stop_name TEXT NOT NULL,
                location TEXT DEFAULT '',
                stop_sequence INTEGER NOT NULL,
                stop_type TEXT NOT NULL DEFAULT 'both',
                arrival_offset_min INTEGER NOT NULL DEFAULT 0,
                FOREIGN KEY (route_id) REFERENCES routes(id)
            );
            """
        )
        if seed and conn.execute("SELECT COUNT(*) FROM routes").fetchone()[0] == 0:
            now = utc_now_iso()
            seed_routes = [
                ("R-101", "Main Campus Express", "Main Campus", "Tech Park", 14.2, 30, 0),
                ("R-102", "City Loop Alternative", "Main Campus", "Tech Park", 16.5, 40, 1),
                ("R-103", "North Gate Shuttle", "North Gate", "Central Hub", 8.0, 20, 0),
                ("R-104", "Central Hub Connector", "Central Hub", "Science Block", 6.5, 18, 0),
            ]
            for code, name, orig, dest, dist, dur, alt in seed_routes:
                conn.execute(
                    """
                    INSERT INTO routes (route_code, name, origin, destination, distance_km,
                                        estimated_duration_min, is_alternative, active, org_id, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 1, 1, ?)
                    """,
                    (code, name, orig, dest, dist, dur, alt, now),
                )
            seed_stops = [
                (1, "Main Campus", "Gate A", 1, "pickup", 0),
                (1, "Library Square", "Central Campus", 2, "both", 10),
                (1, "Central Hub", "Transit Plaza", 3, "both", 20),
                (1, "Tech Park", "Block C", 4, "dropoff", 30),
                (2, "Main Campus", "Gate B", 1, "pickup", 0),
                (2, "West Hostel", "Residential Ave", 2, "both", 15),
                (2, "City Station", "Downtown", 3, "both", 28),
                (2, "Tech Park", "Block A", 4, "dropoff", 40),
                (3, "North Gate", "North Entry", 1, "pickup", 0),
                (3, "Engineering Quad", "East Walk", 2, "both", 10),
                (3, "Central Hub", "Transit Plaza", 3, "dropoff", 20),
                (4, "Central Hub", "Transit Plaza", 1, "pickup", 0),
                (4, "Medical Wing", "South Lawn", 2, "both", 9),
                (4, "Science Block", "Research Wing", 3, "dropoff", 18),
            ]
            for rid, sname, loc, seq, stype, offset in seed_stops:
                conn.execute(
                    """
                    INSERT INTO stops (route_id, stop_name, location, stop_sequence, stop_type, arrival_offset_min)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (rid, sname, loc, seq, stype, offset),
                )
        conn.commit()
    finally:
        conn.close()


app = create_app()

if __name__ == "__main__":
    # Educational development server only - not for public internet production traffic.
    port = int(os.getenv("PORT", "5003"))
    debug = os.getenv("FLASK_DEBUG", "false").lower() == "true"
    app.run(host="0.0.0.0", port=port, debug=debug)
