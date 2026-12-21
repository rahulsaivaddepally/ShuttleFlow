# TransitNexus – Intelligent Institutional Transportation Management Platform

A **DevOps-focused microservices application** demonstrating end-to-end cloud engineering with eight independent Python Flask + SQLite microservices, a pure HTML5/CSS3 frontend, Docker, Kubernetes, Terraform, AWS ECR/EKS, Jenkins, SonarQube, Trivy, Prometheus, Grafana, and Loki.

```
GitHub → Jenkins → Pytest → SonarQube → Docker Build → Trivy → AWS ECR → AWS EKS → Prometheus → Grafana → Loki
```

## Key Strict Design Constraints
- **Backend**: Python, Flask, Flask REST APIs, Python standard library only (no SQLAlchemy, Gunicorn, Django, FastAPI).
- **Frontend**: Pure HTML5 & CSS3 only (no JavaScript, Node.js, TypeScript, Jinja2, or `render_template()`).
- **Database**: Independent SQLite file per microservice via Python's built-in `sqlite3` (1 replica per service).
- **Communication**: Direct HTTP JSON REST APIs only (no RabbitMQ/Kafka/message brokers).
- **Exclusions**: No live GPS tracking, real-time bus location, GPS ETA, seat booking, seat allocation, waiting lists, or check-in.

> **Educational Deployment Notice**: All microservices run Flask's built-in development server with single-replica SQLite storage for learning and portfolio demonstration. This setup is **not** intended for high-availability public internet production traffic.

## The Eight Microservices
1. **Organization & Identity Service** (`5001`) – Organizations, users, roles, PBKDF2 password hashing, sessions
2. **Fleet Management Service** (`5002`) – Buses, drivers, availability, maintenance
3. **Route & Stop Management Service** (`5003`) – Routes, stop sequences, alternative routes
4. **Schedule & Trip Management Service** (`5004`) – 15/30-min & custom schedules, trips, cancel/reschedule
5. **Journey Planner Service** (`5005`) – Origin/destination search, bus/route comparison, connecting journeys, **HTML5/CSS3 UI host**
6. **Dispatch & Transport Operations Service** (`5006`) – Assignments, bus replacements, breakdowns, incidents, history
7. **Notification Service** (`5007`) – In-app alerts & optional SMTP email notifications
8. **Analytics & AI Service** (`5008`) – Fleet/route utilization, delay statistics, rule-based + optional LLM assistant

## Repository Structure
- `services/` – 8 self-contained microservices (`app.py`, `service_utils.py`, `requirements.txt`, `Dockerfile`, `tests/`)
- `frontend/` – Pure HTML5 pages (`pages/`) and CSS3 stylesheets (`css/`)
- `infrastructure/docker/` – `docker-compose.yml` for all 8 services + SQLite volumes
- `infrastructure/kubernetes/` – Namespace, 8 Deployments, 8 Services, ConfigMap, Secret template, PVCs, RBAC, Ingress, HPA notes
- `infrastructure/terraform/` – AWS VPC, IAM, EKS, and 8 ECR repositories
- `jenkins/Jenkinsfile` – 15-stage CI/CD pipeline with changed-service detection
- `monitoring/` – Prometheus config/alerts, Grafana datasource & dashboard JSON, Loki & Promtail configs
- `scripts/` – `build-images.sh`, `push-images.sh`, `deploy-eks.sh`, `verify-deployment.sh`
- `docs/` – [architecture.md](docs/architecture.md), [deployment.md](docs/deployment.md), [troubleshooting.md](docs/troubleshooting.md)
- `tests/` – End-to-end 14-step workflow test across all 8 microservices

## Quick Start
```bash
# Run locally with Docker Compose
cp .env.example .env
docker compose -f infrastructure/docker/docker-compose.yml up --build -d
# Open http://localhost:5005/login
```

See [docs/deployment.md](docs/deployment.md) for local testing, Terraform provisioning, EKS deployment, Jenkins credentials, and monitoring setup.
