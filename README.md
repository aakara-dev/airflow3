# Bedrock3: multi-tenant Apache Airflow 3 on AKS

Platform repository: Azure infrastructure, the Airflow 3.4.0 image, cluster
policies, shared enterprise utilities, and raw Kubernetes manifests. All of it is
driven by [`teams.yaml`](teams.yaml). Team DAGs live in team repositories; see
[`examples/team-repo-cicd`](examples/team-repo-cicd).

- Architecture and isolation model: [docs/architecture.md](docs/architecture.md)
- Adding a team or an environment: [docs/onboarding-a-team.md](docs/onboarding-a-team.md)
- On-call: [docs/runbook.md](docs/runbook.md)

## Quick checks (no cloud access needed)

```bash
# teams.yaml schema
uvx --from check-jsonschema==0.39.0 check-jsonschema --schemafile teams.schema.json teams.yaml

# Terraform: format, validate, render every manifest and assert the tenant wiring
terraform fmt -check -recursive infra
terraform -chdir=infra init -backend=false && terraform -chdir=infra validate
terraform -chdir=infra/modules/airflow_render init && terraform -chdir=infra/modules/airflow_render test

# Image + cluster-policy / library test suite, run inside the built image
docker build -f docker/Dockerfile --target test .
```

## Deploying a stage

Done by the GitLab pipeline (`.gitlab-ci.yml`): `develop` -> nonprod, `main` -> prod.
The image is built and pushed by digest, `terraform plan` output is saved with
destructive changes listed first, and `apply` is a manual job that applies
exactly that plan. Locally (runner inside the VNet, correct `az` context):

```bash
az account show --query '{sub:id, tenant:tenantId}'          # confirm before any plan
terraform -chdir=infra init -backend-config=backend/nonprod.hcl
terraform -chdir=infra plan -var-file=stages/nonprod.tfvars \
  -var airflow_image='<acr>.azurecr.io/bedrock3-airflow:3.4.0-<rev>@sha256:<digest>' -out=tfplan
```
