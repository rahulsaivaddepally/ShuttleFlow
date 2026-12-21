#!/usr/bin/env bash
set -euo pipefail

AWS_REGION="${AWS_REGION:?AWS_REGION is required}"
AWS_ACCOUNT_ID="${AWS_ACCOUNT_ID:?AWS_ACCOUNT_ID is required}"
IMAGE_TAG="${IMAGE_TAG:-latest}"
ECR_REGISTRY="${AWS_ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com"
ALL_SERVICES="organization_identity_service fleet_service route_service schedule_service journey_service operations_service notification_service analytics_ai_service"
TARGET_SERVICES="${TARGET_SERVICES:-$ALL_SERVICES}"

echo "==> Logging in to AWS ECR (${ECR_REGISTRY})"
aws ecr get-login-password --region "${AWS_REGION}" \
  | docker login --username AWS --password-stdin "${ECR_REGISTRY}"

for svc in ${TARGET_SERVICES}; do
  kebab="${svc//_/-}"
  repo="transitnexus-${kebab}"
  local_img="${repo}:${IMAGE_TAG}"
  remote_img="${ECR_REGISTRY}/${repo}:${IMAGE_TAG}"
  echo "==> Tagging and pushing ${remote_img}"
  docker tag "${local_img}" "${remote_img}"
  docker push "${remote_img}"
done

echo "All target images pushed to ECR."
