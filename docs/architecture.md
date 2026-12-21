# TransitNexus Architecture

TransitNexus is a DevOps-first institutional transportation management platform built with
**eight independent Python Flask + SQLite microservices** and a **pure HTML5/CSS3 frontend**.

## End-to-End DevOps Workflow

```
GitHub -> Jenkins -> Pytest -> SonarQube -> Docker Build -> Trivy -> AWS ECR -> AWS EKS -> Prometheus -> Grafana -> Loki
```

## Microservices & Ports

| # | Service Directory | Container Image | Port | SQLite DB | Key Responsibilities |
|---|---|---|---|---|---|
| 1 | `organization_identity_service` | `transitnexus-organization-identity-service` | `5001` | `organization_identity.db` | Orgs, users, roles, PBKDF2 password hashing, sessions |
| 2 | `fleet_service` | `transitnexus-fleet-service` | `5002` | `fleet.db` | Buses, drivers, availability, maintenance |
| 3 | `route_service` | `transitnexus-route-service` | `5003` | `route.db` | Routes, stops, sequences, alternative routes |
| 4 | `schedule_service` | `transitnexus-schedule-service` | `5004` | `schedule.db` | 15/30-min & custom schedules, trips, cancel/reschedule |
| 5 | `journey_service` | `transitnexus-journey-service` | `5005` | `journey.db` | Search, comparison, direct/connecting journeys, HTML5/CSS3 UI host |
| 6 | `operations_service` | `transitnexus-operations-service` | `5006` | `operations.db` | Dispatch assignments, bus replacement, incidents, history |
| 7 | `notification_service` | `transitnexus-notification-service` | `5007` | `notification.db` | In-app alerts & optional SMTP email notifications |
| 8 | `analytics_ai_service` | `transitnexus-analytics-ai-service` | `5008` | `analytics.db` | Utilization reports, delay stats, rule-based + optional LLM assistant |

## REST Communication Graph

- `journey-service` -> `organization-identity-service`, `fleet-service`, `route-service`, `schedule-service`, `operations-service`, `notification-service`, `analytics-ai-service`
- `operations-service` -> `fleet-service`, `schedule-service`, `notification-service`
- `analytics-ai-service` -> `fleet-service`, `route-service`, `schedule-service`, `operations-service`

No message brokers (RabbitMQ/Kafka) are used. All inter-service communication uses direct HTTP JSON REST calls with Python's `urllib.request`, explicit timeouts, and optional `X-Internal-API-Key` headers.

## Educational Design Notes & Limitations

1. **Flask Built-in Server**: Each service intentionally runs Flask's built-in development server for educational clarity (no Gunicorn). It is not intended for direct public internet production traffic.
2. **SQLite per Service (1 Replica)**: Each service owns an isolated SQLite database file mounted via Docker volume locally or a `ReadWriteOnce` PVC in Kubernetes. Deployments run **1 replica** with `RollingUpdate (maxSurge: 0, maxUnavailable: 1)` to prevent multi-writer corruption or EBS Multi-Attach errors.
3. **Pure HTML5 & CSS3**: `journey_service` serves standalone HTML files using Python string replacement and `html.escape()` (no JavaScript, no Jinja2, no `render_template()`).
4. **Excluded Features**: No live GPS tracking, no real-time location, no GPS ETA, and no seat booking/allocation/waitlists/check-in.
