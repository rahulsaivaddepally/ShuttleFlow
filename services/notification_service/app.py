"""TransitNexus - Service 7: Notification Service (Port 5007)."""

from __future__ import annotations

import os
import smtplib
from email.message import EmailMessage
from typing import Any

from flask import Flask, Response, jsonify, request

from service_utils import (
    get_db_connection,
    register_observability,
    setup_logger,
    utc_now_iso,
)

SERVICE_NAME = "notification-service"
VALID_TYPES = {
    "cancellation",
    "delay",
    "schedule_change",
    "bus_replacement",
    "admin",
    "general",
}


def send_email_if_configured(recipient: str, subject: str, body: str, logger: Any) -> str:
    smtp_host = os.getenv("SMTP_HOST", "").strip()
    if not smtp_host or not recipient:
        return "in_app_only"
    try:
        smtp_port = int(os.getenv("SMTP_PORT", "587"))
        smtp_user = os.getenv("SMTP_USER", "").strip()
        smtp_password = os.getenv("SMTP_PASSWORD", "").strip()
        smtp_from = os.getenv("SMTP_FROM", "noreply@transitnexus.local").strip()
        use_tls = os.getenv("SMTP_USE_TLS", "true").lower() == "true"

        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = smtp_from
        msg["To"] = recipient
        msg.set_content(body)

        with smtplib.SMTP(smtp_host, smtp_port, timeout=5) as server:
            if use_tls:
                server.starttls()
            if smtp_user and smtp_password:
                server.login(smtp_user, smtp_password)
            server.send_message(msg)
        return "email_sent"
    except Exception as exc:
        logger.warning(f"SMTP delivery failed for {recipient}: {exc}")
        return "email_failed"


def create_app(db_path: str | None = None, seed: bool = True) -> Flask:
    app = Flask(__name__)
    app.config["DB_PATH"] = db_path or os.getenv("DB_PATH", "./data/notification.db")
    logger = setup_logger(SERVICE_NAME)
    register_observability(app, SERVICE_NAME, logger)
    init_db(app.config["DB_PATH"], seed=seed)

    def db() -> Any:
        return get_db_connection(app.config["DB_PATH"])

    @app.route("/api/notifications", methods=["GET"])
    def list_notifications() -> tuple[Response, int]:
        ntype = request.args.get("type", "").strip().lower()
        limit = min(max(request.args.get("limit", default=50, type=int), 1), 200)
        conn = db()
        try:
            if ntype:
                rows = conn.execute(
                    "SELECT * FROM notifications WHERE notification_type = ? ORDER BY id DESC LIMIT ?",
                    (ntype, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM notifications ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return jsonify({"notifications": [dict(r) for r in rows]}), 200
        finally:
            conn.close()

    @app.route("/api/notifications", methods=["POST"])
    def create_notification() -> tuple[Response, int]:
        data = request.get_json(silent=True) or {}
        title = str(data.get("title", "")).strip()
        message = str(data.get("message", "")).strip()
        ntype = str(data.get("notification_type", "general")).strip().lower()
        recipient_email = str(data.get("recipient_email", "")).strip()
        recipient_role = str(data.get("recipient_role", "All")).strip()
        if not title or not message:
            return jsonify({"error": "title and message are required"}), 400
        if ntype not in VALID_TYPES:
            return jsonify({"error": f"Invalid notification_type. Allowed: {sorted(VALID_TYPES)}"}), 400

        delivery_status = send_email_if_configured(recipient_email, f"[TransitNexus] {title}", message, logger)
        channel = "email+in_app" if delivery_status == "email_sent" else "in_app"

        conn = db()
        try:
            cur = conn.execute(
                """
                INSERT INTO notifications (recipient_email, recipient_role, trip_id, notification_type,
                                           title, message, channel, delivery_status, is_read, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (
                    recipient_email,
                    recipient_role,
                    data.get("trip_id"),
                    ntype,
                    title,
                    message,
                    channel,
                    delivery_status,
                    utc_now_iso(),
                ),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM notifications WHERE id = ?", (cur.lastrowid,)).fetchone()
            return jsonify(dict(row)), 201
        finally:
            conn.close()

    @app.route("/api/notifications/<int:notification_id>/read", methods=["POST"])
    def mark_read(notification_id: int) -> tuple[Response, int]:
        conn = db()
        try:
            existing = conn.execute("SELECT * FROM notifications WHERE id = ?", (notification_id,)).fetchone()
            if not existing:
                return jsonify({"error": "Notification not found"}), 404
            conn.execute("UPDATE notifications SET is_read = 1 WHERE id = ?", (notification_id,))
            conn.commit()
            row = conn.execute("SELECT * FROM notifications WHERE id = ?", (notification_id,)).fetchone()
            return jsonify(dict(row)), 200
        finally:
            conn.close()

    return app


def init_db(db_path: str, seed: bool = True) -> None:
    conn = get_db_connection(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                recipient_email TEXT DEFAULT '',
                recipient_role TEXT DEFAULT 'All',
                trip_id INTEGER,
                notification_type TEXT NOT NULL DEFAULT 'general',
                title TEXT NOT NULL,
                message TEXT NOT NULL,
                channel TEXT NOT NULL DEFAULT 'in_app',
                delivery_status TEXT NOT NULL DEFAULT 'in_app_only',
                is_read INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );
            """
        )
        if seed and conn.execute("SELECT COUNT(*) FROM notifications").fetchone()[0] == 0:
            now = utc_now_iso()
            seeds = [
                ("", "All", 3, "delay", "City Loop Delayed 10 Min", "Route R-102 morning trip is delayed by 10 minutes due to downtown traffic."),
                ("", "Transport Admin", None, "admin", "Bus TN-BUS-104 in Maintenance", "BYD K9 Electric is scheduled for battery cooling check."),
            ]
            for email, role, tid, ntype, title, msg in seeds:
                conn.execute(
                    """
                    INSERT INTO notifications (recipient_email, recipient_role, trip_id, notification_type,
                                               title, message, channel, delivery_status, is_read, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, 'in_app', 'in_app_only', 0, ?)
                    """,
                    (email, role, tid, ntype, title, msg, now),
                )
        conn.commit()
    finally:
        conn.close()


app = create_app()

if __name__ == "__main__":
    # Educational development server only - not for public internet production traffic.
    port = int(os.getenv("PORT", "5007"))
    debug = os.getenv("FLASK_DEBUG", "false").lower() == "true"
    app.run(host="0.0.0.0", port=port, debug=debug)
