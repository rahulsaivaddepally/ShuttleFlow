# TransitNexus Troubleshooting Guide

## Pod Stuck in `ContainerCreating` (Multi-Attach Error)
Because each service uses a `ReadWriteOnce` PVC for SQLite:
- Confirm `replicas: 1` on every Deployment.
- Confirm strategy is `RollingUpdate` with `maxSurge: 0` and `maxUnavailable: 1`.
- Inspect events: `kubectl describe pod <pod-name> -n transitnexus`.

## `/ready` Returns 503
- Verify `/data` is writable by the non-root `transitnexus` user (check `fsGroup: 999` in Deployment spec).
- Check logs: `kubectl logs <pod-name> -n transitnexus`.

## Journey Planner Shows Empty Routes or "Upstream Request Failed"
- Check `transitnexus-config` ConfigMap service URLs match Kubernetes Service names and ports (`5001`-`5008`).
- Test DNS inside the cluster:
  `kubectl run tmp-check --rm -it -n transitnexus --image=python:3.12-slim -- python -c "import urllib.request; print(urllib.request.urlopen('http://route-service:5003/health').read())"`

## Docker Build Fails on `journey_service`
`journey_service` copies root `frontend/` files into its container image. Always build it from the repository root:
```bash
docker build -f services/journey_service/Dockerfile -t transitnexus-journey-service:latest .
```

## Trivy Reports HIGH/CRITICAL Vulnerabilities
- Update base image tag (`python:3.12-slim`) and rebuild.
- Review unfixed OS package CVEs before relaxing `--ignore-unfixed`.

## Jenkins Pipeline Stops at SonarQube Quality Gate
- Check SonarQube dashboard for code smells, bugs, or coverage thresholds under project key `transitnexus`.
