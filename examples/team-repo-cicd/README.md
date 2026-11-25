# Team repository template (Bedrock3 Airflow)

Copy this folder into your team's GitLab project (the `repo` listed for your team
in the platform's `teams.yaml`). It shows the contract between a team repo and
the platform.

| You own (this repo)                                          | The platform owns                                     |
|--------------------------------------------------------------|-------------------------------------------------------|
| `dags/` Python DAGs and libs                                 | Airflow install, image, plugins, policies, RBAC       |
| `config/<env>/variables.yaml`, `connections.yaml`, `pools.yaml` | Your API user `<team>_api`, scoped to your tenants |
| Secret values as masked, protected GitLab CI variables       | Identities, storage, node pools, network isolation    |

## Rules (enforced in CI and again by the platform)

- Your tenant is `<team>_<env>` (e.g. `lion_dev`). Every conn id, variable key and
  pool you use must start with `<tenant>_` (or use the default pool `default_pool_<tenant>`).
- Write DAG ids without a prefix (`sales_ingest`); the platform registers them as
  `<tenant>_sales_ingest`. A DAG id that names another tenant is rejected.
- Never put passwords in YAML: write `password: ${ORACLE_DWH_PASSWORD}` and define
  `ORACLE_DWH_PASSWORD` as a masked, protected CI variable for that environment.
- Read env-specific ids from `os.environ["BEDROCK3_TENANT"]` so one codebase deploys to every env.

## Executors and node pools

| Task kind | Executor | How |
|---|---|---|
| Data pipelines, anything heavy | KubernetesExecutor (default) | nothing to set; one pod per task, your team identity |
| Light tasks (EmptyOperator, email, short Python) | CeleryExecutor | `executor="CeleryExecutor"` on the task |

- Bigger machine for a KubernetesExecutor task:
  `executor_config=nodepools.k8s("workernodepool2")` (`from enterprise_utils import nodepools`).
- Celery tasks run on the shared workers of a pool: `queue=nodepools.celery("workernodepool1")`
  (the default queue). Celery workers are shared by all teams and have no access to `scratch`;
  keep data processing on KubernetesExecutor.
- The system node pool is never available to tasks.

## Secrets your DAGs read

Team secrets are Airflow connections you create through `connections.yaml`:

| Connection id | Used by |
|---|---|
| `<tenant>_ms_teams_webhook` (password = webhook URL) | failure notifier, if `ms_teams_webhook: true` in `teams.yaml` |
| `<tenant>_smtp` (login/password) | email notifier, if the relay needs auth |
| any `<tenant>_*` with a base64 keytab or SSH key as password | `kerberos_ticket(..., keytab_conn_id=...)`, `edge_node_client(..., private_key_conn_id=...)` |

## Run the checks locally

```bash
python scripts/validate_prefixes.py --tenant lion_dev --dags dags --config config/dev
# expected: 0 prefix violation(s) for tenant lion_dev

docker run --rm -v "$PWD:/repo:ro" -w /repo --entrypoint "" "$PLATFORM_IMAGE" \
  python -m enterprise_utils.config_apply --tenant lion_dev --config config/dev --dry-run
# expected: INFO ... tenant lion_dev: applied=0 pruned=0 errors=0 (dry run)

docker run --rm -v "$PWD:/repo:ro" -w /repo --entrypoint "" "$PLATFORM_IMAGE" \
  python scripts/import_check.py --tenant lion_dev --dags dags
# expected: OK lion_dev_sales_ingest / OK lion_dev_sales_report / 2 DAG(s) parsed, 0 import error(s)
```

## Pipeline

See `.gitlab-ci.yml`: `develop` deploys `dev` automatically and `uat` on demand;
`main` deploys `prod` manually through a protected environment. Per env, two jobs:

1. `config:<env>` applies `config/<env>/` through the REST API as `<team>_api`. The
   password is read from the platform Key Vault with the CI identity, which may read
   only that one secret. Entries removed from the YAML are deleted (only those this
   job created).
2. `dags:<env>` mirrors `dags/` into `dags/<team>_<env>/` in storage.

Neither identity can touch another team's folders, connections, variables or pools.
