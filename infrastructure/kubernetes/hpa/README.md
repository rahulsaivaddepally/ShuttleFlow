# Horizontal Pod Autoscaler (HPA) Guidance for TransitNexus

TransitNexus intentionally keeps **1 replica per microservice** and does **NOT** attach active
HorizontalPodAutoscaler manifests to these Deployments.

## Why?
Each of the eight microservices stores its data in an independent **SQLite** database file mounted
via a `ReadWriteOnce` `PersistentVolumeClaim`.

- SQLite is an embedded file database designed for a single writer node.
- Scaling multiple pod replicas against the same SQLite file risks EBS Multi-Attach errors,
  write-lock contention, or database corruption.
- Each Deployment uses a `RollingUpdate` strategy configured with `maxSurge: 0` and
  `maxUnavailable: 1` so the old pod releases the volume lock cleanly before the replacement pod starts.

## Scaling Beyond This Educational Deployment
To enable horizontal autoscaling (HPA) safely in production:
1. Replace per-pod SQLite files with a managed relational database (e.g. Amazon RDS / Aurora).
2. Replace Flask's built-in development server with a production WSGI server.
3. Add stateless externalized session storage.
