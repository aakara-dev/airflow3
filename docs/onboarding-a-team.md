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
4. Merge, then run the manual `apply` job. It creates, in order: the Entra group, team vault and identities, storage prefixes, the Airflow team/bundle/executor/dag-processor/triggerer, and the `orca_dev_user` role.
5. Give the team the values from the Terraform output `team_ci.orca` (client ID, tenant ID, storage account) for their GitLab CI variables. They copy `examples/team-repo-cicd/`.

## Add an environment to an existing team

Change `envs: ["dev"]` to `envs: ["dev", "uat"]`. The plan should show only additions for the new tenant (`lion_uat`):
- an identity and federated credential
- ABAC role assignments
- prefix markers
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
kubectl -n $NS exec deploy/airflow-scheduler -- airflow roles list | grep _user
# expected: <tenant>_user for every tenant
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

This is destructive: it deletes the identity, the role assignments and the Airflow team. DAG code, logs and the team vault (purge-protected) remain in storage until cleaned up deliberately. Plan, read every destroy line, and get a second reviewer before applying.
