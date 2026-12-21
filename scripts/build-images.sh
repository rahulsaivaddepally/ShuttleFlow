#!/usr/bin/env bash
set -euo pipefail

IMAGE_TAG="${IMAGE_TAG:-latest}"
ALL_SERVICES="organization_identity_service fleet_service route_service schedule_service journey_service operations_service notification_service analytics_ai_service"
TARGET_SERVICES="${TARGET_SERVICES:-$ALL_SERVICES}"

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${REPO_ROOT}"

for svc in ${TARGET_SERVICES}; do
  kebab="${svc//_/-}"
  image="transitnexus-${kebab}:${IMAGE_TAG}"
  echo "==> Building ${image}"
  if [[ "${svc}" == "journey_service" ]]; then
    # Journey service hosts standalone HTML5/CSS3 files from root frontend/
    docker build -f "services/${svc}/Dockerfile" -t "${image}" .
  else
    docker build -f "services/${svc}/Dockerfile" -t "${image}" "services/${svc}"
  fi
done

echo "All target images built successfully."
