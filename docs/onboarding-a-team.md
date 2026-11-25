# Onboarding a team or an environment

Everything is driven by `teams.yaml`. There is no manual step in Airflow.

## Add a team

1. Edit `teams.yaml`:
   ```yaml
   teams:
     orca:
       owners: ["owner1@company.com"]   # must exist in Entra (guests: invited first)
       envs: ["dev"]
       repo: "data-teams/orca-dags"
       notifications:                    # optional
         email_recipients: ["orca-alerts@company.com"]
   ```
2. Validate:
   ```bash
   uvx --from check-jsonschema==0.39.0 check-jsonschema --schemafile teams.schema.json teams.yaml
   # expected: ok -- validation done
   ```
3. Open an MR to `develop`. The pipeline plans the nonprod stage. Read `destructive.txt`: adding a team must list **no** destroy/replace.
4. Merge, then run the manual `apply` job. It creates, in order: the Entra group, the team runtime and CI identities, storage prefixes, the API-user password in the platform vault, the Airflow team/bundle/executors/dag-processor/triggerer, the `orca_dev_user` role and the `orca_api` user.
5. Give the team the values from the Terraform output `team_ci.orca` for their GitLab CI variables (all non-secret):
   ```bash
   terraform -chdir=infra output -json team_ci | jq '.orca'
   # expected keys: azure_client_id, azure_tenant_id, dags_account, airflow_api_url,
   #   airflow_api_user, api_password_key_vault, api_password_secret_name, ...
   ```
   Map them to `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `DAGS_ACCOUNT`, `AIRFLOW_API_URL`, `AIRFLOW_API_PASSWORD_VAULT`, `AIRFLOW_API_PASSWORD_SECRET`. They copy `examples/team-repo-cicd/`. Nobody handles the API password: the team CI identity reads it from the vault at deploy time.

## Add an environment to an existing team

Change `envs: ["dev"]` to `envs: ["dev", "uat"]`. The plan should show only additions for the new tenant (`lion_uat`), plus in-place updates of the team's role assignments:
- a federated credential on the team identity
- the team's ABAC role assignment conditions gain `lion_uat/` (update in place or replace; read the plan)
- a prefix marker
- a ServiceAccount, dag-processor and triggerer
- a config change for the executor, bundle and role mapping, which restarts the core deployments via the config checksum

`prod` is only provisioned by the prod stage (branch `main`).

## Smoke test after the first apply of a stage

```bash
export NS=airflow-nonprod
kubectl -n $NS get deploy                       # every deployment READY n/n
kubectl -n $NS exec deploy/airflow-scheduler -- airflow teams list
# expected: one row per tenant
kubectl -n $NS exec deploy/airflow-scheduler -- airflow teams verify
# expected: Verification succeeded.
kubectl -n $NS exec deploy/airflow-scheduler -- airflow roles list | grep -E '_user|_api'
# expected: <tenant>_user for every tenant, <team>_api for every team
kubectl -n $NS get deploy -l app.kubernetes.io/component=celery-worker
kubectl -n $NS get statefulset airflow-redis
# expected: READY n/n
```

Celery path (shared worker without `--team`, not yet proven on a cluster): trigger a DAG with one `executor="CeleryExecutor"` task (the example `sales_ingest` has `start`) and check it succeeds and that the worker log shows it:
```bash
kubectl -n $NS logs deploy/airflow-celery-worker-workernodepool1 --tail=50 | grep -i "execute_workload"
```

API user isolation (must fail with 403): with lion's token, try to create an mvis variable:
```bash
TOKEN=$(curl -s -X POST "https://$AIRFLOW_HOST/auth/token" -H 'Content-Type: application/json' \
  -d "{\"username\":\"lion_api\",\"password\":\"$LION_API_PASSWORD\"}" | jq -r .access_token)
curl -s -o /dev/null -w '%{http_code}\n' -X POST "https://$AIRFLOW_HOST/api/v2/variables" \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"key":"mvis_dev_x","value":"1","team_name":"mvis_dev"}'
# expected: 403
```

Cross-tenant checks (these must fail; run each from a pod as the given tenant):
```bash
# Blob ABAC: lion_dev identity cannot list mvis_dev DAGs (expect AuthorizationPermissionMismatch)
kubectl -n $NS exec deploy/airflow-dag-processor-lion-dev -- python -c "
from azure.storage.blob import ContainerClient; from azure.identity import DefaultAzureCredential; import os, json
url = json.loads(os.environ['AIRFLOW_CONN_PLATFORM_DAGS_WASB'])['host'] + 'dags'
print(list(ContainerClient.from_container_url(url, credential=DefaultAzureCredential()).list_blobs(name_starts_with='mvis_dev/')))"
# ...and can list its own (expect [ ... 'lion_dev/.airflowignore' ... ])
kubectl -n $NS exec deploy/airflow-dag-processor-lion-dev -- python -c "
from azure.storage.blob import ContainerClient; from azure.identity import DefaultAzureCredential; import os, json
url = json.loads(os.environ['AIRFLOW_CONN_PLATFORM_DAGS_WASB'])['host'] + 'dags'
print([b.name for b in ContainerClient.from_container_url(url, credential=DefaultAzureCredential()).list_blobs(name_starts_with='lion_dev/')])"
```

## Remove an environment or team

This is destructive: it deletes the federated credential (or, for a whole team, the identities and API user secret), the role assignments and the Airflow team. DAG code and logs remain in storage until cleaned up deliberately; the team's connections/variables remain in the metadata DB. Plan, read every destroy line, and get a second reviewer before applying.
