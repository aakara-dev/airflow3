# Team repository template (Bedrock3 Airflow)

Copy this folder into your team's GitLab project (the `repo` listed for your team
in the platform's `teams.yaml`). It shows the contract between a team repo and
the platform.

| You own (this repo)                          | The platform owns                                   |
|----------------------------------------------|-----------------------------------------------------|
| `dags/` Python DAGs                          | Airflow install, image, policies, RBAC              |
| `config/<env>/variables.yaml`, `connections.yaml` | Applying them with your Airflow team scope     |
| Secrets in your team Key Vault (`kvb3<stage><team>...`) | Identities, storage, network isolation   |

## Rules (enforced in CI and again by the platform)

- Your tenant is `<team>_<env>` (e.g. `lion_dev`). Every conn id, variable key and
  pool you use must start with `<tenant>_` (or use the default pool `default_pool_<tenant>`).
- Write DAG ids without a prefix (`sales_ingest`); the platform registers them as
  `<tenant>_sales_ingest`. A DAG id that names another tenant is rejected.
- Never put passwords in YAML: `password_kv_secret: <name>` refers to your team Key Vault.
- Read env-specific ids from `os.environ["BEDROCK3_TENANT"]` so one codebase deploys to every env.

## Run the checks locally

```bash
python scripts/validate_prefixes.py --tenant lion_dev --dags dags --config config/dev
# expected: 0 prefix violation(s) for tenant lion_dev

docker run --rm -v "$PWD:/repo:ro" -w /repo --entrypoint "" "$PLATFORM_IMAGE" \
  python scripts/import_check.py --tenant lion_dev --dags dags
# expected: OK lion_dev_sales_ingest / OK lion_dev_sales_report / 2 DAG(s) parsed, 0 import error(s)
```

## Pipeline

See `.gitlab-ci.yml`: `develop` deploys `dev` automatically and `uat` on demand;
`main` deploys `prod` manually through a protected environment. Deployment is an
upload to storage only. The CI identity cannot touch Airflow or other teams.
