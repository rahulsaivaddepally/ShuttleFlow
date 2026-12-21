"""Self-contained runtime utilities for a TransitNexus Flask microservice.

Uses only the Python standard library and Flask:
- Structured JSON logging to stdout (ready for Loki / Promtail)
- Prometheus exposition format metrics (/metrics)
- Thread-safe SQLite connection helper
- Internal REST API client (urllib.request)
- Internal API key verification helper
"""

from __future__ import annotations

import hmac
import json
import logging
import os
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Any

from flask import Flask, Response, g, jsonify, request


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class JsonLogFormatter(logging.Formatter):
    def __init__(self, service_name: str) -> None:
        super().__init__()
        self.service_name = service_name

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "service": self.service_name,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["error"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def setup_logger(service_name: str) -> logging.Logger:
    logger = logging.getLogger(service_name)
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(JsonLogFormatter(service_name))
        logger.addHandler(handler)
    level_name = os.getenv("LOG_LEVEL", "INFO").upper()
    logger.setLevel(getattr(logging, level_name, logging.INFO))
    logger.propagate = False
    return logger


def get_db_connection(db_path: str) -> sqlite3.Connection:
    parent = os.path.dirname(os.path.abspath(db_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    return conn


def _esc(val: str) -> str:
    return val.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


class MetricsRegistry:
    def __init__(self, service_name: str, db_path_getter: Any) -> None:
        self.service_name = service_name
        self._db_path_getter = db_path_getter
        self.start_time = time.time()
        self._lock = threading.Lock()
        self.requests_total: dict[tuple[str, str, int], int] = {}
        self.errors_total: dict[tuple[str, str], int] = {}
        self.duration_sum: dict[tuple[str, str], float] = {}
        self.duration_count: dict[tuple[str, str], int] = {}

    def record(self, method: str, path: str, status: int, duration_sec: float) -> None:
        with self._lock:
            key = (method, path, status)
            self.requests_total[key] = self.requests_total.get(key, 0) + 1
            ep = (method, path)
            self.duration_sum[ep] = self.duration_sum.get(ep, 0.0) + duration_sec
            self.duration_count[ep] = self.duration_count.get(ep, 0) + 1
            if status >= 400:
                self.errors_total[ep] = self.errors_total.get(ep, 0) + 1

    def render(self) -> str:
        svc = _esc(self.service_name)
        uptime = max(0.0, time.time() - self.start_time)
        db_path = self._db_path_getter()
        db_size = os.path.getsize(db_path) if db_path and os.path.exists(db_path) else 0
        lines = [
            "# HELP transitnexus_up Service availability flag.",
            "# TYPE transitnexus_up gauge",
            f'transitnexus_up{{service="{svc}"}} 1',
            "# HELP transitnexus_process_uptime_seconds Service uptime in seconds.",
            "# TYPE transitnexus_process_uptime_seconds gauge",
            f'transitnexus_process_uptime_seconds{{service="{svc}"}} {uptime:.2f}',
            "# HELP transitnexus_sqlite_db_size_bytes SQLite database file size in bytes.",
            "# TYPE transitnexus_sqlite_db_size_bytes gauge",
            f'transitnexus_sqlite_db_size_bytes{{service="{svc}"}} {db_size}',
            "# HELP transitnexus_http_requests_total Total HTTP requests handled.",
            "# TYPE transitnexus_http_requests_total counter",
        ]
        with self._lock:
            for (method, path, status), count in sorted(self.requests_total.items()):
                lines.append(
                    f'transitnexus_http_requests_total{{service="{svc}",method="{_esc(method)}",path="{_esc(path)}",status="{status}"}} {count}'
                )
            lines.append("# HELP transitnexus_http_errors_total Total HTTP 4xx/5xx responses.")
            lines.append("# TYPE transitnexus_http_errors_total counter")
            for (method, path), count in sorted(self.errors_total.items()):
                lines.append(
                    f'transitnexus_http_errors_total{{service="{svc}",method="{_esc(method)}",path="{_esc(path)}"}} {count}'
                )
            lines.append("# HELP transitnexus_http_request_duration_seconds Request latency sum/count.")
            lines.append("# TYPE transitnexus_http_request_duration_seconds summary")
            for (method, path), total in sorted(self.duration_sum.items()):
                cnt = self.duration_count.get((method, path), 0)
                lines.append(
                    f'transitnexus_http_request_duration_seconds_sum{{service="{svc}",method="{_esc(method)}",path="{_esc(path)}"}} {total:.6f}'
                )
                lines.append(
                    f'transitnexus_http_request_duration_seconds_count{{service="{svc}",method="{_esc(method)}",path="{_esc(path)}"}} {cnt}'
                )
        return "\n".join(lines) + "\n"


def verify_internal_key(required: bool = False) -> bool:
    expected = os.getenv("INTERNAL_API_KEY", "")
    provided = request.headers.get("X-Internal-API-Key", "")
    if not expected:
        return not required
    if not provided:
        return not required
    return hmac.compare_digest(expected, provided)


def rest_call(
    method: str,
    url: str,
    payload: dict[str, Any] | None = None,
    timeout: float | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, Any]:
    req_timeout = timeout if timeout is not None else float(os.getenv("REQUEST_TIMEOUT_SECONDS", "5"))
    req_headers = {"Accept": "application/json"}
    internal_key = os.getenv("INTERNAL_API_KEY", "")
    if internal_key:
        req_headers["X-Internal-API-Key"] = internal_key
    if headers:
        req_headers.update(headers)
    body = None
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        req_headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=req_headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=req_timeout) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8") if exc.fp else ""
        try:
            data = json.loads(raw) if raw else {"error": exc.reason}
        except json.JSONDecodeError:
            data = {"error": raw or str(exc.reason)}
        return exc.code, data
    except Exception as exc:
        return 503, {"error": f"Upstream request failed: {exc}"}


def register_observability(app: Flask, service_name: str, logger: logging.Logger) -> MetricsRegistry:
    registry = MetricsRegistry(service_name, lambda: app.config.get("DB_PATH", ""))

    @app.before_request
    def _before() -> None:
        g._req_start = time.perf_counter()

    @app.after_request
    def _after(response: Response) -> Response:
        start = getattr(g, "_req_start", time.perf_counter())
        duration = max(0.0, time.perf_counter() - start)
        route_path = request.url_rule.rule if request.url_rule else request.path
        registry.record(request.method, route_path, response.status_code, duration)
        if route_path not in ("/health", "/ready", "/metrics"):
            logger.info(
                f"{request.method} {request.path} -> {response.status_code} ({duration * 1000:.1f}ms)"
            )
        return response

    @app.route("/health", methods=["GET"])
    def health() -> tuple[Response, int]:
        return jsonify({"status": "ok", "service": service_name, "timestamp": utc_now_iso()}), 200

    @app.route("/ready", methods=["GET"])
    def ready() -> tuple[Response, int]:
        try:
            conn = get_db_connection(app.config["DB_PATH"])
            try:
                conn.execute("SELECT 1").fetchone()
            finally:
                conn.close()
            return jsonify({"status": "ready", "service": service_name, "database": "sqlite_ok"}), 200
        except Exception as exc:
            logger.error(f"Readiness check failed: {exc}")
            return jsonify({"status": "not_ready", "service": service_name, "error": str(exc)}), 503

    @app.route("/metrics", methods=["GET"])
    def metrics() -> Response:
        return Response(registry.render(), status=200, mimetype="text/plain; version=0.0.4; charset=utf-8")

    return registry
