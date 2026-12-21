#!/usr/bin/env bash
set -euo pipefail

K8S_NAMESPACE="${K8S_NAMESPACE:-transitnexus}"

DEPLOYMENTS=(
  "organization-identity-service"
  "fleet-service"
  "route-service"
  "schedule-service"
  "journey-service"
  "operations-service"
  "notification-service"
  "analytics-ai-service"
)

echo "==> Cluster nodes"
kubectl get nodes

echo "==> Namespace resources (${K8S_NAMESPACE})"
kubectl get pods -n "${K8S_NAMESPACE}" -o wide
kubectl get deployments -n "${K8S_NAMESPACE}"
kubectl get services -n "${K8S_NAMESPACE}"
kubectl get pvc -n "${K8S_NAMESPACE}"
kubectl get ingress -n "${K8S_NAMESPACE}"

echo "==> Waiting for rollout status on all 8 deployments"
for dep in "${DEPLOYMENTS[@]}"; do
  echo "Checking rollout: ${dep}"
  kubectl rollout status "deployment/${dep}" -n "${K8S_NAMESPACE}" --timeout=180s
done

echo "All 8 TransitNexus deployments are healthy and ready."
