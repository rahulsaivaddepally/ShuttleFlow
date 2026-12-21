# TransitNexus Deployment Guide

## 1. Local Python & Pytest Execution

```bash
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows PowerShell: .\.venv\Scripts\Activate.ps1

pip install -r services/organization_identity_service/requirements.txt
pytest -v services/*/tests tests/test_e2e_workflow.py
```

## 2. Local Docker Compose Deployment

```bash
cp .env.example .env
docker compose -f infrastructure/docker/docker-compose.yml up --build -d
docker compose -f infrastructure/docker/docker-compose.yml ps
```

Access the HTML5/CSS3 frontend at `http://localhost:5005/login`.

Seeded demo accounts:
- `sysadmin@transitnexus.edu` / `Admin@123` (System Admin)
- `orgadmin@transitnexus.edu` / `OrgAdmin@123` (Organization Admin)
- `transport@transitnexus.edu` / `Transport@123` (Transport Admin)
- `student@transitnexus.edu` / `Student@123` (Student)

## 3. Terraform – Provision AWS VPC, IAM, EKS, and 8 ECR Repositories

```bash
cd infrastructure/terraform
cp terraform.tfvars.example terraform.tfvars
terraform init
terraform validate
terraform plan
terraform apply
```

To tear down AWS resources when finished:
```bash
terraform destroy
```

## 4. Build, Push to ECR, and Deploy to EKS

```bash
export AWS_REGION=us-east-1
export AWS_ACCOUNT_ID=<your-account-id>
export EKS_CLUSTER_NAME=transitnexus-dev-eks
export IMAGE_TAG=v1

# Create Kubernetes Secret first (do not commit secrets)
kubectl create namespace transitnexus --dry-run=client -o yaml | kubectl apply -f -
kubectl create secret generic transitnexus-secrets \
  -n transitnexus \
  --from-literal=INTERNAL_API_KEY="$(openssl rand -hex 24)"

# Build, push, deploy, and verify
./scripts/deploy-eks.sh
```

## 5. Jenkins CI/CD Credentials Required

Configure these credentials in Jenkins before running `jenkins/Jenkinsfile`:
- `aws-region` (Secret text)
- `aws-account-id` (Secret text)
- `eks-cluster-name` (Secret text)
- `aws-ecr-eks-creds` (AWS Credentials)
- SonarQube server named `SonarQube`

## 6. Monitoring Stack (Prometheus, Grafana, Loki)

- Prometheus scrape config: `monitoring/prometheus/prometheus.yml`
- Prometheus alert rules: `monitoring/prometheus/alert_rules.yml`
- Grafana datasource provisioning: `monitoring/grafana/provisioning/datasources.yaml`
- Grafana dashboard JSON: `monitoring/grafana/dashboards/transitnexus-overview.json`
- Loki & Promtail configs: `monitoring/loki/`

Every microservice exposes `/health`, `/ready`, and `/metrics`, and emits structured JSON logs to `stdout`.
