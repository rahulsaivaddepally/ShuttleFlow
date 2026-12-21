#!/usr/bin/env bash
set -euo pipefail

AWS_REGION="${AWS_REGION:?AWS_REGION is required}"
AWS_ACCOUNT_ID="${AWS_ACCOUNT_ID:?AWS_ACCOUNT_ID is required}"
EKS_CLUSTER_NAME="${EKS_CLUSTER_NAME:?EKS_CLUSTER_NAME is required}"
IMAGE_TAG="${IMAGE_TAG:-latest}"
K8S_NAMESPACE="${K8S_NAMESPACE:-transitnexus}"
ECR_REGISTRY="${AWS_ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com"
SKIP_BUILD="${SKIP_BUILD:-false}"
SKIP_PUSH="${SKIP_PUSH:-false}"

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${REPO_ROOT}"

echo "==> 1. Verifying AWS identity"
aws sts get-caller-identity >/dev/null

echo "==> 2. Configuring kubectl for EKS cluster ${EKS_CLUSTER_NAME}"
aws eks update-kubeconfig --region "${AWS_REGION}" --name "${EKS_CLUSTER_NAME}"

if [[ "${SKIP_BUILD}" != "true" ]]; then
  echo "==> 3. Building all 8 Docker images"
  IMAGE_TAG="${IMAGE_TAG}" ./scripts/build-images.sh
fi

if [[ "${SKIP_PUSH}" != "true" ]]; then
  echo "==> 4. Pushing all 8 Docker images to AWS ECR"
  AWS_REGION="${AWS_REGION}" AWS_ACCOUNT_ID="${AWS_ACCOUNT_ID}" IMAGE_TAG="${IMAGE_TAG}" ./scripts/push-images.sh
fi

echo "==> 5. Rendering manifests with ECR image references into temp dir"
RENDER_DIR="$(mktemp -d)"
trap 'rm -rf "${RENDER_DIR}"' EXIT
cp -R infrastructure/kubernetes/* "${RENDER_DIR}/"

for f in "${RENDER_DIR}"/deployments/*.yaml; do
  sed -i "s|image: transitnexus-\([a-z0-9-]*\):latest|image: ${ECR_REGISTRY}/transitnexus-\1:${IMAGE_TAG}|g" "${f}"
  sed -i "s|imagePullPolicy: IfNotPresent|imagePullPolicy: Always|g" "${f}"
done

echo "==> 6. Applying Namespace, ConfigMap, RBAC, and PVCs"
kubectl apply -f "${RENDER_DIR}/namespace.yaml"
kubectl apply -f "${RENDER_DIR}/configmaps/"
kubectl apply -f "${RENDER_DIR}/rbac/"
kubectl apply -f "${RENDER_DIR}/pvcs/"

echo "==> 7. Applying 8 Deployments and 8 Services"
kubectl apply -f "${RENDER_DIR}/deployments/"
kubectl apply -f "${RENDER_DIR}/services/"

echo "==> 8. Applying Ingress"
kubectl apply -f "${RENDER_DIR}/ingress/"

echo "==> 9. Verifying deployment health"
K8S_NAMESPACE="${K8S_NAMESPACE}" ./scripts/verify-deployment.sh
