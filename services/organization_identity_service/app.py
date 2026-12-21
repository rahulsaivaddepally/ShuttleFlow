"""TransitNexus - Service 1: Organization and Identity Service (Port 5001)."""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from flask import Flask, Response, jsonify, request

from service_utils import (
    get_db_connection,
    register_observability,
    setup_logger,
    utc_now_iso,
)

SERVICE_NAME = "organization-identity-service"
VALID_ROLES = {
    "System Admin",
    "Organization Admin",
    "Transport Admin",
    "Fleet Manager",
    "Driver",
    "Employee",
    "Student",
    "Staff",
}


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100000)
    return f"pbkdf2_sha256${salt}${digest.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    parts = stored_hash.split("$")
    if len(parts) != 3 or parts[0] != "pbkdf2_sha256":
        return False
    _, salt, expected_hex = parts
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100000)
    return hmac.compare_digest(digest.hex(), expected_hex)


def create_app(db_path: str | None = None, seed: bool = True) -> Flask:
    app = Flask(__name__)
    app.config["DB_PATH"] = db_path or os.getenv("DB_PATH", "./data/organization_identity.db")
    logger = setup_logger(SERVICE_NAME)
    register_observability(app, SERVICE_NAME, logger)
    init_db(app.config["DB_PATH"], seed=seed)

    def db() -> Any:
        return get_db_connection(app.config["DB_PATH"])

    def _get_session(token: str) -> dict[str, Any] | None:
        if not token:
            return None
        conn = db()
        try:
            row = conn.execute(
                "SELECT token, user_id, org_id, role, full_name, email, expires_at FROM sessions WHERE token = ?",
                (token,),
            ).fetchone()
            if not row:
                return None
            if row["expires_at"] < utc_now_iso():
                conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
                conn.commit()
                return None
            return dict(row)
        finally:
            conn.close()

    @app.route("/api/organizations", methods=["GET"])
    def list_organizations() -> tuple[Response, int]:
        conn = db()
        try:
            rows = conn.execute("SELECT * FROM organizations ORDER BY id").fetchall()
            return jsonify({"organizations": [dict(r) for r in rows]}), 200
        finally:
            conn.close()

    @app.route("/api/organizations/<int:org_id>", methods=["GET"])
    def get_organization(org_id: int) -> tuple[Response, int]:
        conn = db()
        try:
            row = conn.execute("SELECT * FROM organizations WHERE id = ?", (org_id,)).fetchone()
            if not row:
                return jsonify({"error": "Organization not found"}), 404
            return jsonify(dict(row)), 200
        finally:
            conn.close()

    @app.route("/api/organizations", methods=["POST"])
    def create_organization() -> tuple[Response, int]:
        data = request.get_json(silent=True) or {}
        name = str(data.get("name", "")).strip()
        org_type = str(data.get("org_type", "University")).strip()
        if not name:
            return jsonify({"error": "Organization name is required"}), 400
        conn = db()
        try:
            cur = conn.execute(
                """
                INSERT INTO organizations (name, org_type, address, contact_email, contact_phone, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    name,
                    org_type,
                    str(data.get("address", "")).strip(),
                    str(data.get("contact_email", "")).strip(),
                    str(data.get("contact_phone", "")).strip(),
                    utc_now_iso(),
                ),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM organizations WHERE id = ?", (cur.lastrowid,)).fetchone()
            return jsonify(dict(row)), 201
        except Exception as exc:
            if "UNIQUE" in str(exc):
                return jsonify({"error": "Organization already exists"}), 409
            logger.error(f"Create organization error: {exc}")
            return jsonify({"error": "Failed to create organization"}), 500
        finally:
            conn.close()

    @app.route("/api/organizations/<int:org_id>", methods=["PUT"])
    def update_organization(org_id: int) -> tuple[Response, int]:
        data = request.get_json(silent=True) or {}
        conn = db()
        try:
            existing = conn.execute("SELECT * FROM organizations WHERE id = ?", (org_id,)).fetchone()
            if not existing:
                return jsonify({"error": "Organization not found"}), 404
            conn.execute(
                """
                UPDATE organizations
                SET name = ?, org_type = ?, address = ?, contact_email = ?, contact_phone = ?
                WHERE id = ?
                """,
                (
                    str(data.get("name", existing["name"])).strip(),
                    str(data.get("org_type", existing["org_type"])).strip(),
                    str(data.get("address", existing["address"])).strip(),
                    str(data.get("contact_email", existing["contact_email"])).strip(),
                    str(data.get("contact_phone", existing["contact_phone"])).strip(),
                    org_id,
                ),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM organizations WHERE id = ?", (org_id,)).fetchone()
            return jsonify(dict(row)), 200
        finally:
            conn.close()

    @app.route("/api/roles", methods=["GET"])
    def list_roles() -> tuple[Response, int]:
        return jsonify({"roles": sorted(VALID_ROLES)}), 200

    @app.route("/api/users", methods=["GET"])
    def list_users() -> tuple[Response, int]:
        org_id = request.args.get("org_id", type=int)
        conn = db()
        try:
            if org_id:
                rows = conn.execute(
                    "SELECT id, org_id, full_name, email, role, active, created_at FROM users WHERE org_id = ? ORDER BY id",
                    (org_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id, org_id, full_name, email, role, active, created_at FROM users ORDER BY id"
                ).fetchall()
            return jsonify({"users": [dict(r) for r in rows]}), 200
        finally:
            conn.close()

    @app.route("/api/users/<int:user_id>", methods=["GET"])
    def get_user(user_id: int) -> tuple[Response, int]:
        conn = db()
        try:
            row = conn.execute(
                "SELECT id, org_id, full_name, email, role, active, created_at FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
            if not row:
                return jsonify({"error": "User not found"}), 404
            return jsonify(dict(row)), 200
        finally:
            conn.close()

    @app.route("/api/users", methods=["POST"])
    def register_user() -> tuple[Response, int]:
        data = request.get_json(silent=True) or {}
        full_name = str(data.get("full_name", "")).strip()
        email = str(data.get("email", "")).strip().lower()
        password = str(data.get("password", ""))
        role = str(data.get("role", "Employee")).strip()
        org_id = int(data.get("org_id", 1))
        if not full_name or not email or len(password) < 6:
            return jsonify({"error": "full_name, email, and password (min 6 chars) are required"}), 400
        if role not in VALID_ROLES:
            return jsonify({"error": f"Invalid role. Allowed: {sorted(VALID_ROLES)}"}), 400
        conn = db()
        try:
            org = conn.execute("SELECT id FROM organizations WHERE id = ?", (org_id,)).fetchone()
            if not org:
                return jsonify({"error": "Referenced organization not found"}), 400
            cur = conn.execute(
                """
                INSERT INTO users (org_id, full_name, email, password_hash, role, active, created_at)
                VALUES (?, ?, ?, ?, ?, 1, ?)
                """,
                (org_id, full_name, email, hash_password(password), role, utc_now_iso()),
            )
            conn.commit()
            row = conn.execute(
                "SELECT id, org_id, full_name, email, role, active, created_at FROM users WHERE id = ?",
                (cur.lastrowid,),
            ).fetchone()
            return jsonify(dict(row)), 201
        except Exception as exc:
            if "UNIQUE" in str(exc):
                return jsonify({"error": "Email already registered"}), 409
            logger.error(f"Register user error: {exc}")
            return jsonify({"error": "Failed to register user"}), 500
        finally:
            conn.close()

    @app.route("/api/users/<int:user_id>", methods=["PUT"])
    def update_user(user_id: int) -> tuple[Response, int]:
        data = request.get_json(silent=True) or {}
        conn = db()
        try:
            existing = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            if not existing:
                return jsonify({"error": "User not found"}), 404
            role = str(data.get("role", existing["role"])).strip()
            if role not in VALID_ROLES:
                return jsonify({"error": "Invalid role"}), 400
            active = int(bool(data.get("active", existing["active"])))
            full_name = str(data.get("full_name", existing["full_name"])).strip()
            conn.execute(
                "UPDATE users SET full_name = ?, role = ?, active = ? WHERE id = ?",
                (full_name, role, active, user_id),
            )
            conn.commit()
            row = conn.execute(
                "SELECT id, org_id, full_name, email, role, active, created_at FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
            return jsonify(dict(row)), 200
        finally:
            conn.close()

    @app.route("/api/auth/login", methods=["POST"])
    def login() -> tuple[Response, int]:
        data = request.get_json(silent=True) or {}
        email = str(data.get("email", "")).strip().lower()
        password = str(data.get("password", ""))
        if not email or not password:
            return jsonify({"error": "Email and password are required"}), 400
        conn = db()
        try:
            user = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
            if not user or not user["active"] or not verify_password(password, user["password_hash"]):
                return jsonify({"error": "Invalid credentials"}), 401
            token = secrets.token_urlsafe(32)
            expires = (datetime.now(timezone.utc) + timedelta(hours=12)).isoformat()
            conn.execute(
                """
                INSERT INTO sessions (token, user_id, org_id, role, full_name, email, created_at, expires_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    token,
                    user["id"],
                    user["org_id"],
                    user["role"],
                    user["full_name"],
                    user["email"],
                    utc_now_iso(),
                    expires,
                ),
            )
            conn.commit()
            return (
                jsonify(
                    {
                        "token": token,
                        "expires_at": expires,
                        "user": {
                            "id": user["id"],
                            "org_id": user["org_id"],
                            "full_name": user["full_name"],
                            "email": user["email"],
                            "role": user["role"],
                        },
                    }
                ),
                200,
            )
        finally:
            conn.close()

    @app.route("/api/auth/verify", methods=["GET", "POST"])
    def verify_session() -> tuple[Response, int]:
        token = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
        if not token:
            data = request.get_json(silent=True) or {}
            token = str(data.get("token", "")).strip()
        if not token:
            token = request.args.get("token", "").strip()
        session_data = _get_session(token)
        if not session_data:
            return jsonify({"valid": False, "error": "Invalid or expired session"}), 401
        return jsonify({"valid": True, "session": session_data}), 200

    @app.route("/api/auth/logout", methods=["POST"])
    def logout() -> tuple[Response, int]:
        token = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
        if not token:
            data = request.get_json(silent=True) or {}
            token = str(data.get("token", "")).strip()
        if token:
            conn = db()
            try:
                conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
                conn.commit()
            finally:
                conn.close()
        return jsonify({"status": "logged_out"}), 200

    return app


def init_db(db_path: str, seed: bool = True) -> None:
    conn = get_db_connection(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS organizations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                org_type TEXT NOT NULL DEFAULT 'University',
                address TEXT DEFAULT '',
                contact_email TEXT DEFAULT '',
                contact_phone TEXT DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                org_id INTEGER NOT NULL,
                full_name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL,
                active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                FOREIGN KEY (org_id) REFERENCES organizations(id)
            );

            CREATE TABLE IF NOT EXISTS sessions (
                token TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                org_id INTEGER NOT NULL,
                role TEXT NOT NULL,
                full_name TEXT NOT NULL,
                email TEXT NOT NULL,
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id)
            );
            """
        )
        if seed:
            count = conn.execute("SELECT COUNT(*) FROM organizations").fetchone()[0]
            if count == 0:
                now = utc_now_iso()
                conn.execute(
                    """
                    INSERT INTO organizations (name, org_type, address, contact_email, contact_phone, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        "TransitNexus State University",
                        "University",
                        "100 Campus Way, Metro City",
                        "transit@transitnexus.edu",
                        "+1-555-0100",
                        now,
                    ),
                )
                org_id = conn.execute("SELECT id FROM organizations LIMIT 1").fetchone()[0]
                seed_users = [
                    ("System Administrator", "sysadmin@transitnexus.edu", "Admin@123", "System Admin"),
                    ("Organization Admin", "orgadmin@transitnexus.edu", "OrgAdmin@123", "Organization Admin"),
                    ("Transport Manager", "transport@transitnexus.edu", "Transport@123", "Transport Admin"),
                    ("Fleet Supervisor", "fleet@transitnexus.edu", "Fleet@123", "Fleet Manager"),
                    ("Maya Chen", "student@transitnexus.edu", "Student@123", "Student"),
                    ("David Park", "employee@transitnexus.edu", "Employee@123", "Employee"),
                ]
                for full_name, email, pw, role in seed_users:
                    conn.execute(
                        """
                        INSERT INTO users (org_id, full_name, email, password_hash, role, active, created_at)
                        VALUES (?, ?, ?, ?, ?, 1, ?)
                        """,
                        (org_id, full_name, email, hash_password(pw), role, now),
                    )
        conn.commit()
    finally:
        conn.close()


app = create_app()

if __name__ == "__main__":
    # Educational development server only - not for public internet production traffic.
    port = int(os.getenv("PORT", "5001"))
    debug = os.getenv("FLASK_DEBUG", "false").lower() == "true"
    app.run(host="0.0.0.0", port=port, debug=debug)
