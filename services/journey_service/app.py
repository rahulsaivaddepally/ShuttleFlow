"""TransitNexus - Service 5: Journey Planner Service & HTML5/CSS3 Frontend Host (Port 5005).

Strictly serves standalone HTML5 and CSS3 files using Python string replacement and html.escape().
Does NOT use Jinja2, render_template(), or JavaScript.
"""

from __future__ import annotations

import html
import os
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote_plus

from flask import Flask, Response, jsonify, make_response, redirect, request, send_from_directory

from service_utils import (
    get_db_connection,
    register_observability,
    rest_call,
    setup_logger,
    utc_now_iso,
)

SERVICE_NAME = "journey-service"
SESSION_COOKIE = "tn_session"


def _esc(val: Any) -> str:
    return html.escape("" if val is None else str(val), quote=True)


def _badge(status: str) -> str:
    st = (status or "").lower()
    if st in ("available", "scheduled", "ok", "active"):
        cls = "badge-ok"
    elif st in ("delayed", "maintenance", "rescheduled", "assigned"):
        cls = "badge-warn"
    elif st in ("cancelled", "inactive", "off_duty", "breakdown"):
        cls = "badge-danger"
    else:
        cls = "badge-info"
    return f'<span class="badge {cls}">{_esc(status or "unknown")}</span>'


def _flash_html(msg: str, kind: str = "info") -> str:
    if not msg:
        return ""
    cls = "alert-success" if kind == "success" else "alert-error" if kind == "error" else "alert-info"
    return f'<div class="alert {cls}">{_esc(msg)}</div>'


def _render_table(headers: list[str], rows: list[list[str]], empty_msg: str = "No records found.") -> str:
    if not rows:
        return f'<p class="muted">{_esc(empty_msg)}</p>'
    thead = "".join(f"<th>{_esc(h)}</th>" for h in headers)
    tbody = "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows)
    return f'<div class="table-wrap"><table><thead><tr>{thead}</tr></thead><tbody>{tbody}</tbody></table></div>'


def _find_frontend_dir() -> str:
    env_dir = os.getenv("FRONTEND_DIR", "").strip()
    if env_dir and os.path.isdir(env_dir):
        return env_dir
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        os.path.join(here, "frontend"),
        os.path.abspath(os.path.join(here, "..", "..", "frontend")),
    ]
    for path in candidates:
        if os.path.isdir(path):
            return path
    return candidates[0]


def create_app(db_path: str | None = None, seed: bool = True) -> Flask:
    app = Flask(__name__)
    app.config["DB_PATH"] = db_path or os.getenv("DB_PATH", "./data/journey.db")
    app.config["FRONTEND_DIR"] = _find_frontend_dir()
    logger = setup_logger(SERVICE_NAME)
    register_observability(app, SERVICE_NAME, logger)
    init_db(app.config["DB_PATH"])

    def db() -> Any:
        return get_db_connection(app.config["DB_PATH"])

    def _urls() -> dict[str, str]:
        return {
            "org": os.getenv("ORG_IDENTITY_URL", "http://localhost:5001").rstrip("/"),
            "fleet": os.getenv("FLEET_URL", "http://localhost:5002").rstrip("/"),
            "route": os.getenv("ROUTE_URL", "http://localhost:5003").rstrip("/"),
            "schedule": os.getenv("SCHEDULE_URL", "http://localhost:5004").rstrip("/"),
            "ops": os.getenv("OPERATIONS_URL", "http://localhost:5006").rstrip("/"),
            "notif": os.getenv("NOTIFICATION_URL", "http://localhost:5007").rstrip("/"),
            "analytics": os.getenv("ANALYTICS_URL", "http://localhost:5008").rstrip("/"),
        }

    def _read_page(filename: str) -> str:
        path = os.path.join(app.config["FRONTEND_DIR"], "pages", filename)
        with open(path, "r", encoding="utf-8") as fh:
            return fh.read()

    def _fill(template: str, replacements: dict[str, str]) -> str:
        out = template
        for key, value in replacements.items():
            out = out.replace(f"<!-- {key} -->", value)
        return out

    def _current_session() -> dict[str, Any] | None:
        token = request.cookies.get(SESSION_COOKIE, "").strip()
        if not token:
            return None
        code, data = rest_call("GET", f"{_urls()['org']}/api/auth/verify?token={quote_plus(token)}")
        if code == 200 and data.get("valid"):
            return data.get("session")
        return None

    def _nav_links(active: str, session: dict[str, Any] | None) -> str:
        links = [
            ("journey", "/journey-search", "Journey Search"),
            ("passenger", "/passenger-dashboard", "Passenger"),
            ("admin", "/admin-dashboard", "Transport Admin"),
            ("org", "/organization-dashboard", "Organization"),
        ]
        html_parts = [
            f'<a href="{href}" class="{"active" if key == active else ""}">{label}</a>'
            for key, href, label in links
        ]
        if session:
            html_parts.append(
                '<form method="post" action="/logout" style="display:inline;">'
                '<button class="btn btn-secondary btn-small" type="submit">Logout</button>'
                "</form>"
            )
        else:
            html_parts.append('<a href="/login">Sign In</a>')
        return "".join(html_parts)

    def _dashboard_for_role(role: str) -> str:
        if role in ("System Admin", "Organization Admin"):
            return "/organization-dashboard"
        if role in ("Transport Admin", "Fleet Manager", "Driver"):
            return "/admin-dashboard"
        return "/passenger-dashboard"

    def _search_journeys(origin: str, destination: str, service_date: str = "") -> dict[str, Any]:
        u = _urls()
        _, routes_data = rest_call("GET", f"{u['route']}/api/routes")
        _, trips_data = rest_call("GET", f"{u['schedule']}/api/trips")
        _, buses_data = rest_call("GET", f"{u['fleet']}/api/buses")
        _, drivers_data = rest_call("GET", f"{u['fleet']}/api/drivers")

        routes = routes_data.get("routes", []) if isinstance(routes_data, dict) else []
        trips = trips_data.get("trips", []) if isinstance(trips_data, dict) else []
        buses = {int(b["id"]): b for b in (buses_data.get("buses", []) if isinstance(buses_data, dict) else [])}
        drivers = {int(d["id"]): d for d in (drivers_data.get("drivers", []) if isinstance(drivers_data, dict) else [])}

        if service_date:
            trips = [t for t in trips if t.get("service_date") == service_date]

        def _stop_sequence(r: dict[str, Any]) -> list[str]:
            stops = [str(s.get("stop_name", "")) for s in r.get("stops", [])]
            if not stops:
                return [str(r.get("origin", "")), str(r.get("destination", ""))]
            return stops

        def _find_idx(names: list[str], query: str) -> int:
            q = query.lower().strip()
            for idx, name in enumerate(names):
                if q in name.lower():
                    return idx
            return -1

        def _enrich_trips(route_id: int) -> list[dict[str, Any]]:
            enriched = []
            for t in trips:
                if int(t.get("route_id", 0)) == route_id:
                    bus = buses.get(int(t["bus_id"])) if t.get("bus_id") else None
                    drv = drivers.get(int(t["driver_id"])) if t.get("driver_id") else None
                    item = dict(t)
                    item["bus_number"] = bus.get("bus_number") if bus else "Unassigned"
                    item["bus_model"] = bus.get("model") if bus else "-"
                    item["bus_capacity"] = bus.get("capacity") if bus else "-"
                    item["driver_name"] = drv.get("full_name") if drv else "Unassigned"
                    enriched.append(item)
            return enriched

        o_low = origin.strip().lower()
        d_low = destination.strip().lower()

        direct: list[dict[str, Any]] = []
        connecting: list[dict[str, Any]] = []

        if o_low and d_low:
            for r in routes:
                seq = _stop_sequence(r)
                oi = _find_idx(seq, o_low)
                di = _find_idx(seq, d_low)
                if oi >= 0 and di >= 0 and oi < di:
                    direct.append({"route": r, "trips": _enrich_trips(int(r["id"])), "stops": seq[oi : di + 1]})

            # Single-transfer connecting journeys
            for r1 in routes:
                seq1 = _stop_sequence(r1)
                oi = _find_idx(seq1, o_low)
                if oi < 0:
                    continue
                for r2 in routes:
                    if r1["id"] == r2["id"]:
                        continue
                    seq2 = _stop_sequence(r2)
                    di = _find_idx(seq2, d_low)
                    if di < 0:
                        continue
                    after_origin = seq1[oi + 1 :]
                    before_dest = seq2[:di]
                    transfers = [s for s in after_origin if any(s.lower() == b.lower() for b in before_dest)]
                    if transfers:
                        connecting.append(
                            {
                                "transfer_stop": transfers[0],
                                "first_leg": r1,
                                "second_leg": r2,
                                "total_duration_min": int(r1.get("estimated_duration_min", 0))
                                + int(r2.get("estimated_duration_min", 0)),
                                "first_trips": _enrich_trips(int(r1["id"])),
                                "second_trips": _enrich_trips(int(r2["id"])),
                            }
                        )
        else:
            for r in routes:
                direct.append({"route": r, "trips": _enrich_trips(int(r["id"])), "stops": _stop_sequence(r)})

        if origin or destination:
            conn = db()
            try:
                conn.execute(
                    "INSERT INTO search_history (origin, destination, searched_at, results_count) VALUES (?, ?, ?, ?)",
                    (origin, destination, utc_now_iso(), len(direct) + len(connecting)),
                )
                conn.commit()
            finally:
                conn.close()

        return {
            "origin": origin,
            "destination": destination,
            "service_date": service_date,
            "direct_journeys": direct,
            "connecting_journeys": connecting,
            "all_routes": routes,
        }

    # --- Static CSS ---
    @app.route("/css/<path:filename>", methods=["GET"])
    def serve_css(filename: str) -> Response:
        return send_from_directory(os.path.join(app.config["FRONTEND_DIR"], "css"), filename)

    # --- REST API Endpoints ---
    @app.route("/api/journeys/search", methods=["GET"])
    def api_search_journeys() -> tuple[Response, int]:
        origin = request.args.get("origin", "").strip()
        destination = request.args.get("destination", "").strip()
        service_date = request.args.get("service_date", "").strip()
        return jsonify(_search_journeys(origin, destination, service_date)), 200

    @app.route("/api/journeys/compare", methods=["GET"])
    def api_compare_journeys() -> tuple[Response, int]:
        origin = request.args.get("origin", "").strip()
        destination = request.args.get("destination", "").strip()
        result = _search_journeys(origin, destination)
        comparison = [
            {
                "route_code": item["route"].get("route_code"),
                "route_name": item["route"].get("name"),
                "is_alternative": bool(item["route"].get("is_alternative")),
                "duration_min": item["route"].get("estimated_duration_min"),
                "distance_km": item["route"].get("distance_km"),
                "available_trips": len(item["trips"]),
                "buses": list({t["bus_number"] for t in item["trips"]}),
            }
            for item in result["direct_journeys"]
        ]
        return jsonify({"origin": origin, "destination": destination, "comparison": comparison}), 200

    @app.route("/api/journeys/history", methods=["GET"])
    def api_search_history() -> tuple[Response, int]:
        conn = db()
        try:
            rows = conn.execute("SELECT * FROM search_history ORDER BY id DESC LIMIT 30").fetchall()
            return jsonify({"history": [dict(r) for r in rows]}), 200
        finally:
            conn.close()

    # --- HTML5/CSS3 Frontend Routes ---
    @app.route("/", methods=["GET"])
    def home() -> Response:
        sess = _current_session()
        if sess:
            return redirect(_dashboard_for_role(sess.get("role", "")))
        return redirect("/login")

    @app.route("/login", methods=["GET", "POST"])
    def login_page() -> Response:
        if request.method == "POST":
            email = request.form.get("email", "").strip()
            password = request.form.get("password", "")
            code, data = rest_call("POST", f"{_urls()['org']}/api/auth/login", {"email": email, "password": password})
            if code == 200 and data.get("token"):
                target = _dashboard_for_role(data.get("user", {}).get("role", "Student"))
                resp = make_response(redirect(target))
                resp.set_cookie(SESSION_COOKIE, data["token"], httponly=True, samesite="Lax", max_age=43200)
                return resp
            page = _fill(
                _read_page("login.html"),
                {"FLASH_MESSAGE": _flash_html(data.get("error", "Invalid login credentials."), "error")},
            )
            return Response(page, status=401, mimetype="text/html")

        msg = request.args.get("msg", "")
        kind = request.args.get("kind", "info")
        page = _fill(_read_page("login.html"), {"FLASH_MESSAGE": _flash_html(msg, kind)})
        return Response(page, status=200, mimetype="text/html")

    @app.route("/register-org", methods=["POST"])
    def register_org_form() -> Response:
        org_name = request.form.get("org_name", "").strip()
        org_type = request.form.get("org_type", "University").strip()
        full_name = request.form.get("full_name", "").strip()
        email = request.form.get("email", "").strip()
        password = request.form.get("password", "")
        u = _urls()
        o_code, org = rest_call(
            "POST",
            f"{u['org']}/api/organizations",
            {"name": org_name, "org_type": org_type, "contact_email": email},
        )
        if o_code not in (200, 201):
            return redirect(f"/login?kind=error&msg={quote_plus(str(org.get('error', 'Org registration failed')))}")
        u_code, usr = rest_call(
            "POST",
            f"{u['org']}/api/users",
            {
                "org_id": org["id"],
                "full_name": full_name,
                "email": email,
                "password": password,
                "role": "Organization Admin",
            },
        )
        if u_code not in (200, 201):
            return redirect(f"/login?kind=error&msg={quote_plus(str(usr.get('error', 'User registration failed')))}")
        return redirect("/login?kind=success&msg=" + quote_plus("Organization registered. Please sign in."))

    @app.route("/logout", methods=["POST"])
    def logout_form() -> Response:
        token = request.cookies.get(SESSION_COOKIE, "").strip()
        if token:
            rest_call("POST", f"{_urls()['org']}/api/auth/logout", {"token": token})
        resp = make_response(redirect("/login?kind=info&msg=" + quote_plus("You have been signed out.")))
        resp.delete_cookie(SESSION_COOKIE)
        return resp

    @app.route("/journey-search", methods=["GET"])
    def journey_search_page() -> Response:
        sess = _current_session()
        origin = request.args.get("origin", "").strip()
        destination = request.args.get("destination", "").strip()
        service_date = request.args.get("service_date", "").strip()
        result = _search_journeys(origin, destination, service_date)

        # Render direct journey comparison cards & trip tables
        if result["direct_journeys"]:
            cards = []
            for item in result["direct_journeys"]:
                r = item["route"]
                alt_tag = ' <span class="badge badge-info">Alternative</span>' if r.get("is_alternative") else ""
                stops_html = "".join(f'<span class="pill">{_esc(s)}</span>' for s in item["stops"])
                trip_rows = [
                    [
                        f"#{_esc(t.get('id'))}",
                        _esc(t.get("service_date")),
                        f"{_esc(t.get('departure_time'))} &rarr; {_esc(t.get('arrival_time'))}",
                        f"{_esc(t.get('bus_number'))} ({_esc(t.get('bus_model'))})",
                        _esc(t.get("driver_name")),
                        _badge(str(t.get("status", "scheduled")))
                        + (f' <span class="muted">(+{_esc(t.get("delay_minutes"))}m)</span>' if int(t.get("delay_minutes", 0)) > 0 else ""),
                        _esc(t.get("status_reason") or "-"),
                    ]
                    for t in item["trips"]
                ]
                trips_tbl = _render_table(
                    ["Trip", "Date", "Time", "Bus", "Driver", "Status", "Notes"],
                    trip_rows,
                    "No trips scheduled on this route yet.",
                )
                cards.append(
                    f'<div class="journey-card" style="margin-bottom:0.9rem;">'
                    f'<h4>{_esc(r.get("route_code"))}: {_esc(r.get("name"))}{alt_tag}</h4>'
                    f'<p class="muted">{_esc(r.get("origin"))} &rarr; {_esc(r.get("destination"))} &bull; '
                    f'{_esc(r.get("distance_km"))} km &bull; Est. {_esc(r.get("estimated_duration_min"))} min</p>'
                    f'<div class="pill-list" style="margin-bottom:0.75rem;">{stops_html}</div>'
                    f"{trips_tbl}</div>"
                )
            direct_html = "".join(cards)
        else:
            direct_html = '<p class="muted">No direct routes matched your search criteria.</p>'

        # Render connecting journeys
        if result["connecting_journeys"]:
            conn_cards = []
            for c in result["connecting_journeys"]:
                r1, r2 = c["first_leg"], c["second_leg"]
                conn_cards.append(
                    '<div class="journey-card">'
                    f'<h4>Transfer via {_esc(c["transfer_stop"])}</h4>'
                    f'<p class="muted">Leg 1: {_esc(r1.get("route_code"))} ({_esc(r1.get("name"))}) &rarr; '
                    f'Leg 2: {_esc(r2.get("route_code"))} ({_esc(r2.get("name"))})</p>'
                    f'<p class="muted">Estimated combined travel time: <strong>{_esc(c["total_duration_min"])} min</strong></p>'
                    "</div>"
                )
            connecting_html = f'<div class="compare-grid">{"".join(conn_cards)}</div>'
        elif origin and destination:
            connecting_html = '<p class="muted">No single-transfer connecting journeys found for this search.</p>'
        else:
            connecting_html = '<p class="muted">Enter both origin and destination above to compute connecting transfer journeys.</p>'

        all_routes_rows = [
            [
                _esc(r.get("id")),
                _esc(r.get("route_code")),
                _esc(r.get("name")),
                _esc(r.get("origin")),
                _esc(r.get("destination")),
                f'{_esc(r.get("estimated_duration_min"))} min',
                "Alternative" if r.get("is_alternative") else "Primary",
            ]
            for r in result["all_routes"]
        ]
        all_routes_html = _render_table(
            ["ID", "Code", "Name", "Origin", "Destination", "Duration", "Type"],
            all_routes_rows,
            "No routes configured.",
        )

        page = _fill(
            _read_page("journey_search.html"),
            {
                "NAV_LINKS": _nav_links("journey", sess),
                "FLASH_MESSAGE": _flash_html(request.args.get("msg", ""), request.args.get("kind", "info")),
                "ORIGIN_VALUE": _esc(origin),
                "DESTINATION_VALUE": _esc(destination),
                "DATE_VALUE": _esc(service_date),
                "DIRECT_RESULTS": direct_html,
                "CONNECTING_RESULTS": connecting_html,
                "ALL_ROUTES": all_routes_html,
            },
        )
        return Response(page, status=200, mimetype="text/html")

    @app.route("/passenger-dashboard", methods=["GET"])
    def passenger_dashboard() -> Response:
        sess = _current_session()
        if not sess:
            return redirect("/login?kind=info&msg=" + quote_plus("Please sign in to view your dashboard."))
        u = _urls()
        _, routes_data = rest_call("GET", f"{u['route']}/api/routes")
        _, trips_data = rest_call("GET", f"{u['schedule']}/api/trips")
        _, notifs_data = rest_call("GET", f"{u['notif']}/api/notifications?limit=8")

        routes = routes_data.get("routes", []) if isinstance(routes_data, dict) else []
        trips = trips_data.get("trips", []) if isinstance(trips_data, dict) else []
        notifs = notifs_data.get("notifications", []) if isinstance(notifs_data, dict) else []
        route_map = {int(r["id"]): f"{r['route_code']} - {r['name']}" for r in routes}

        notifs_html = _render_table(
            ["Type", "Title", "Message"],
            [[_badge(str(n.get("notification_type"))), _esc(n.get("title")), _esc(n.get("message"))] for n in notifs],
            "No notifications right now.",
        )
        trips_html = _render_table(
            ["Trip", "Route", "Date", "Departure", "Arrival", "Status", "Reason"],
            [
                [
                    f"#{_esc(t.get('id'))}",
                    _esc(route_map.get(int(t.get("route_id", 0)), f"Route {t.get('route_id')}")),
                    _esc(t.get("service_date")),
                    _esc(t.get("departure_time")),
                    _esc(t.get("arrival_time")),
                    _badge(str(t.get("status"))),
                    _esc(t.get("status_reason") or "-"),
                ]
                for t in trips
            ],
            "No scheduled trips available.",
        )
        routes_html = _render_table(
            ["Code", "Name", "Origin", "Destination", "Duration"],
            [
                [
                    _esc(r.get("route_code")),
                    _esc(r.get("name")),
                    _esc(r.get("origin")),
                    _esc(r.get("destination")),
                    f'{_esc(r.get("estimated_duration_min"))} min',
                ]
                for r in routes
            ],
            "No routes configured.",
        )

        page = _fill(
            _read_page("passenger_dashboard.html"),
            {
                "NAV_LINKS": _nav_links("passenger", sess),
                "USER_NAME": _esc(sess.get("full_name", "User")),
                "USER_ROLE": _esc(sess.get("role", "Student")),
                "FLASH_MESSAGE": _flash_html(request.args.get("msg", ""), request.args.get("kind", "info")),
                "STAT_ROUTES": str(len(routes)),
                "STAT_TRIPS": str(len(trips)),
                "STAT_DELAYED": str(sum(1 for t in trips if t.get("status") == "delayed")),
                "STAT_CANCELLED": str(sum(1 for t in trips if t.get("status") == "cancelled")),
                "NOTIFICATIONS_HTML": notifs_html,
                "TRIPS_TABLE": trips_html,
                "ROUTES_TABLE": routes_html,
            },
        )
        return Response(page, status=200, mimetype="text/html")

    @app.route("/admin-dashboard", methods=["GET"])
    def admin_dashboard() -> Response:
        sess = _current_session()
        if not sess:
            return redirect("/login?kind=info&msg=" + quote_plus("Please sign in as Transport Admin."))
        u = _urls()
        _, buses_data = rest_call("GET", f"{u['fleet']}/api/buses")
        _, drivers_data = rest_call("GET", f"{u['fleet']}/api/drivers")
        _, routes_data = rest_call("GET", f"{u['route']}/api/routes")
        _, trips_data = rest_call("GET", f"{u['schedule']}/api/trips")
        _, report = rest_call("GET", f"{u['analytics']}/api/analytics/report")

        buses = buses_data.get("buses", []) if isinstance(buses_data, dict) else []
        drivers = drivers_data.get("drivers", []) if isinstance(drivers_data, dict) else []
        routes = routes_data.get("routes", []) if isinstance(routes_data, dict) else []
        trips = trips_data.get("trips", []) if isinstance(trips_data, dict) else []

        buses_tbl = _render_table(
            ["ID", "Bus #", "Model", "Cap", "Status", "Notes"],
            [
                [
                    _esc(b.get("id")),
                    _esc(b.get("bus_number")),
                    _esc(b.get("model")),
                    _esc(b.get("capacity")),
                    _badge(str(b.get("status"))),
                    _esc(b.get("maintenance_notes") or "-"),
                ]
                for b in buses
            ],
        )
        drivers_tbl = _render_table(
            ["ID", "Name", "License", "Phone", "Status"],
            [
                [
                    _esc(d.get("id")),
                    _esc(d.get("full_name")),
                    _esc(d.get("license_number")),
                    _esc(d.get("phone")),
                    _badge(str(d.get("status"))),
                ]
                for d in drivers
            ],
        )
        routes_tbl = _render_table(
            ["ID", "Code", "Name", "Origin", "Destination", "Stops"],
            [
                [
                    _esc(r.get("id")),
                    _esc(r.get("route_code")),
                    _esc(r.get("name")),
                    _esc(r.get("origin")),
                    _esc(r.get("destination")),
                    str(len(r.get("stops", []))),
                ]
                for r in routes
            ],
        )
        trips_tbl = _render_table(
            ["ID", "Route ID", "Date", "Departure", "Arrival", "Bus ID", "Driver ID", "Status", "Delay"],
            [
                [
                    _esc(t.get("id")),
                    _esc(t.get("route_id")),
                    _esc(t.get("service_date")),
                    _esc(t.get("departure_time")),
                    _esc(t.get("arrival_time")),
                    _esc(t.get("bus_id") or "-"),
                    _esc(t.get("driver_id") or "-"),
                    _badge(str(t.get("status"))),
                    f'{_esc(t.get("delay_minutes", 0))}m',
                ]
                for t in trips
            ],
        )

        recs = report.get("recommendations", []) if isinstance(report, dict) else []
        rec_items = "".join(f"<li>{_esc(rec)}</li>" for rec in recs) or "<li>No recommendations available.</li>"
        delay_rate = report.get("trip_statistics", {}).get("delay_rate_percent", 0) if isinstance(report, dict) else 0
        reports_html = (
            f'<div class="grid-2">'
            f'<div><h3>Operational Recommendations</h3><ul class="recommendation-list">{rec_items}</ul></div>'
            f'<div><h3>Trip Delay Rate</h3><p class="muted">Current delay rate: <strong>{_esc(delay_rate)}%</strong> &bull; '
            f'Open incidents: <strong>{_esc(report.get("incidents_count", 0) if isinstance(report, dict) else 0)}</strong></p></div>'
            f"</div>"
        )

        page = _fill(
            _read_page("admin_dashboard.html"),
            {
                "NAV_LINKS": _nav_links("admin", sess),
                "USER_NAME": _esc(sess.get("full_name", "Admin")),
                "USER_ROLE": _esc(sess.get("role", "Transport Admin")),
                "FLASH_MESSAGE": _flash_html(request.args.get("msg", ""), request.args.get("kind", "info")),
                "STAT_BUSES": str(len(buses)),
                "STAT_DRIVERS": str(len(drivers)),
                "STAT_ROUTES": str(len(routes)),
                "STAT_TRIPS": str(len(trips)),
                "STAT_DELAY_RATE": f"{delay_rate}%",
                "FLEET_TABLES": f'<div class="grid-2"><div><h3>Buses</h3>{buses_tbl}</div><div><h3>Drivers</h3>{drivers_tbl}</div></div>',
                "ROUTES_AND_TRIPS_TABLES": f'<div class="stack"><div><h3>Routes</h3>{routes_tbl}</div><div><h3>Scheduled Trips</h3>{trips_tbl}</div></div>',
                "REPORTS_HTML": reports_html,
            },
        )
        return Response(page, status=200, mimetype="text/html")

    # --- Admin HTML Form Handlers ---
    def _admin_redirect(code: int, ok_msg: str, err_data: Any) -> Response:
        if code in (200, 201):
            return redirect("/admin-dashboard?kind=success&msg=" + quote_plus(ok_msg))
        err = err_data.get("error", "Operation failed") if isinstance(err_data, dict) else "Operation failed"
        return redirect("/admin-dashboard?kind=error&msg=" + quote_plus(str(err)))

    @app.route("/admin/add-bus", methods=["POST"])
    def admin_add_bus() -> Response:
        code, data = rest_call(
            "POST",
            f"{_urls()['fleet']}/api/buses",
            {
                "bus_number": request.form.get("bus_number", ""),
                "model": request.form.get("model", ""),
                "capacity": int(request.form.get("capacity", 40)),
                "status": request.form.get("status", "available"),
            },
        )
        return _admin_redirect(code, "Bus added to fleet.", data)

    @app.route("/admin/add-driver", methods=["POST"])
    def admin_add_driver() -> Response:
        code, data = rest_call(
            "POST",
            f"{_urls()['fleet']}/api/drivers",
            {
                "full_name": request.form.get("full_name", ""),
                "license_number": request.form.get("license_number", ""),
                "phone": request.form.get("phone", ""),
            },
        )
        return _admin_redirect(code, "Driver added.", data)

    @app.route("/admin/add-route", methods=["POST"])
    def admin_add_route() -> Response:
        code, data = rest_call(
            "POST",
            f"{_urls()['route']}/api/routes",
            {
                "route_code": request.form.get("route_code", ""),
                "name": request.form.get("name", ""),
                "origin": request.form.get("origin", ""),
                "destination": request.form.get("destination", ""),
                "distance_km": float(request.form.get("distance_km", 0)),
                "estimated_duration_min": int(request.form.get("estimated_duration_min", 30)),
            },
        )
        return _admin_redirect(code, "Route created.", data)

    @app.route("/admin/add-stop", methods=["POST"])
    def admin_add_stop() -> Response:
        rid = int(request.form.get("route_id", 1))
        code, data = rest_call(
            "POST",
            f"{_urls()['route']}/api/routes/{rid}/stops",
            {
                "stop_name": request.form.get("stop_name", ""),
                "stop_sequence": int(request.form.get("stop_sequence", 1)),
                "stop_type": request.form.get("stop_type", "both"),
            },
        )
        return _admin_redirect(code, f"Stop added to Route #{rid}.", data)

    @app.route("/admin/add-schedule", methods=["POST"])
    def admin_add_schedule() -> Response:
        code, data = rest_call(
            "POST",
            f"{_urls()['schedule']}/api/schedules",
            {
                "route_id": int(request.form.get("route_id", 1)),
                "schedule_name": request.form.get("schedule_name", ""),
                "start_time": request.form.get("start_time", "07:00"),
                "end_time": request.form.get("end_time", "10:00"),
                "frequency_minutes": int(request.form.get("frequency_minutes", 30)),
            },
        )
        return _admin_redirect(code, "Schedule created.", data)

    @app.route("/admin/add-trip", methods=["POST"])
    def admin_add_trip() -> Response:
        code, data = rest_call(
            "POST",
            f"{_urls()['schedule']}/api/trips",
            {
                "route_id": int(request.form.get("route_id", 1)),
                "schedule_id": int(request.form.get("schedule_id", 1)),
                "service_date": request.form.get("service_date") or datetime.now(timezone.utc).strftime("%Y-%m-%d"),
                "departure_time": request.form.get("departure_time", "08:00"),
                "arrival_time": request.form.get("arrival_time", "08:30"),
            },
        )
        return _admin_redirect(code, "Trip created.", data)

    @app.route("/admin/assign-trip", methods=["POST"])
    def admin_assign_trip() -> Response:
        code, data = rest_call(
            "POST",
            f"{_urls()['ops']}/api/operations/assign",
            {
                "trip_id": int(request.form.get("trip_id", 1)),
                "bus_id": int(request.form.get("bus_id", 1)),
                "driver_id": int(request.form.get("driver_id", 1)),
            },
        )
        return _admin_redirect(code, "Bus and driver assigned.", data)

    @app.route("/admin/replace-bus", methods=["POST"])
    def admin_replace_bus() -> Response:
        code, data = rest_call(
            "POST",
            f"{_urls()['ops']}/api/operations/replace-bus",
            {
                "trip_id": int(request.form.get("trip_id", 1)),
                "new_bus_id": int(request.form.get("new_bus_id", 1)),
                "reason": request.form.get("reason", "Bus replacement"),
            },
        )
        return _admin_redirect(code, "Bus replaced and notification sent.", data)

    @app.route("/admin/cancel-trip", methods=["POST"])
    def admin_cancel_trip() -> Response:
        code, data = rest_call(
            "POST",
            f"{_urls()['ops']}/api/operations/cancel-trip",
            {
                "trip_id": int(request.form.get("trip_id", 1)),
                "reason": request.form.get("reason", "Cancelled"),
            },
        )
        return _admin_redirect(code, "Trip cancelled and notification sent.", data)

    @app.route("/admin/reschedule-trip", methods=["POST"])
    def admin_reschedule_trip() -> Response:
        code, data = rest_call(
            "POST",
            f"{_urls()['ops']}/api/operations/reschedule-trip",
            {
                "trip_id": int(request.form.get("trip_id", 1)),
                "new_departure_time": request.form.get("new_departure_time", ""),
                "new_arrival_time": request.form.get("new_arrival_time", ""),
                "delay_minutes": int(request.form.get("delay_minutes", 0)),
                "reason": request.form.get("reason", "Rescheduled"),
            },
        )
        return _admin_redirect(code, "Trip rescheduled and notification sent.", data)

    @app.route("/organization-dashboard", methods=["GET"])
    def organization_dashboard() -> Response:
        sess = _current_session()
        if not sess:
            return redirect("/login?kind=info&msg=" + quote_plus("Please sign in as Organization Admin."))
        u = _urls()
        _, orgs_data = rest_call("GET", f"{u['org']}/api/organizations")
        _, users_data = rest_call("GET", f"{u['org']}/api/users")
        _, report = rest_call("GET", f"{u['analytics']}/api/analytics/report")

        orgs = orgs_data.get("organizations", []) if isinstance(orgs_data, dict) else []
        users = users_data.get("users", []) if isinstance(users_data, dict) else []
        fs = report.get("fleet_summary", {}) if isinstance(report, dict) else {}
        ts = report.get("trip_statistics", {}) if isinstance(report, dict) else {}
        ru = report.get("route_utilization", []) if isinstance(report, dict) else []

        orgs_tbl = _render_table(
            ["ID", "Name", "Type", "Contact Email", "Phone", "Address"],
            [
                [
                    _esc(o.get("id")),
                    _esc(o.get("name")),
                    _esc(o.get("org_type")),
                    _esc(o.get("contact_email")),
                    _esc(o.get("contact_phone")),
                    _esc(o.get("address")),
                ]
                for o in orgs
            ],
        )
        users_tbl = _render_table(
            ["ID", "Org ID", "Name", "Email", "Role", "Status"],
            [
                [
                    _esc(usr.get("id")),
                    _esc(usr.get("org_id")),
                    _esc(usr.get("full_name")),
                    _esc(usr.get("email")),
                    _esc(usr.get("role")),
                    _badge("active" if usr.get("active") else "inactive"),
                ]
                for usr in users
            ],
        )
        summary_tbl = _render_table(
            ["Route Code", "Route Name", "Scheduled Trips"],
            [[_esc(r.get("route_code")), _esc(r.get("name")), _esc(r.get("scheduled_trips"))] for r in ru],
            "Analytics service unavailable or no routes yet.",
        )

        page = _fill(
            _read_page("organization_dashboard.html"),
            {
                "NAV_LINKS": _nav_links("org", sess),
                "USER_NAME": _esc(sess.get("full_name", "Admin")),
                "USER_ROLE": _esc(sess.get("role", "Organization Admin")),
                "FLASH_MESSAGE": _flash_html(request.args.get("msg", ""), request.args.get("kind", "info")),
                "STAT_ORGS": str(len(orgs)),
                "STAT_USERS": str(len(users)),
                "STAT_BUSES": str(fs.get("total_buses", 0)),
                "STAT_ROUTES": str(len(ru)),
                "STAT_TRIPS": str(ts.get("total_trips", 0)),
                "ORGS_TABLE": orgs_tbl,
                "USERS_TABLE": users_tbl,
                "TRANSIT_SUMMARY": summary_tbl,
            },
        )
        return Response(page, status=200, mimetype="text/html")

    @app.route("/org/update", methods=["POST"])
    def org_update() -> Response:
        oid = int(request.form.get("org_id", 1))
        code, data = rest_call(
            "PUT",
            f"{_urls()['org']}/api/organizations/{oid}",
            {
                "name": request.form.get("name", ""),
                "contact_email": request.form.get("contact_email", ""),
                "contact_phone": request.form.get("contact_phone", ""),
                "address": request.form.get("address", ""),
            },
        )
        if code == 200:
            return redirect("/organization-dashboard?kind=success&msg=" + quote_plus("Organization updated."))
        return redirect("/organization-dashboard?kind=error&msg=" + quote_plus(str(data.get("error", "Update failed"))))

    @app.route("/org/add-user", methods=["POST"])
    def org_add_user() -> Response:
        code, data = rest_call(
            "POST",
            f"{_urls()['org']}/api/users",
            {
                "org_id": int(request.form.get("org_id", 1)),
                "full_name": request.form.get("full_name", ""),
                "email": request.form.get("email", ""),
                "password": request.form.get("password", ""),
                "role": request.form.get("role", "Employee"),
            },
        )
        if code in (200, 201):
            return redirect("/organization-dashboard?kind=success&msg=" + quote_plus("User registered."))
        return redirect("/organization-dashboard?kind=error&msg=" + quote_plus(str(data.get("error", "Failed"))))

    return app


def init_db(db_path: str) -> None:
    conn = get_db_connection(db_path)
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS search_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                origin TEXT DEFAULT '',
                destination TEXT DEFAULT '',
                searched_at TEXT NOT NULL,
                results_count INTEGER NOT NULL DEFAULT 0
            );
            """
        )
        conn.commit()
    finally:
        conn.close()


app = create_app()

if __name__ == "__main__":
    # Educational development server only - not for public internet production traffic.
    port = int(os.getenv("PORT", "5005"))
    debug = os.getenv("FLASK_DEBUG", "false").lower() == "true"
    app.run(host="0.0.0.0", port=port, debug=debug)
