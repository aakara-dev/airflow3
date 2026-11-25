# Runbook: Bedrock3 Airflow (nonprod / prod)

**Owner:** Data Platform team  ·  **Escalation:** Data Platform on-call; after 30 min without recovery, Cloud Platform on-call (AKS / networking)
**Source:** this repository (`infra/`, `manifests/`, `docker/`, `plugins/`)  ·  **Namespaces:** `airflow-nonprod`, `airflow-prod`

## What this does
Runs Apache Airflow 3.4 for every team listed in `teams.yaml`, one Airflow team per `{team}_{env}` tenant.
If it stays broken, no team's DAGs are scheduled or run. Deferred tasks and DAG updates also stop.

Before you run any command, set the context and namespace you are working on:

```bash
kubectl config current-context        # must be the AKS cluster for the stage you mean
export NS=airflow-nonprod             # or airflow-prod
```

## Symptoms
| Alert / symptom | Likely cause | Go to |
|---|---|---|
| UI/API down, 502/503 from ingress | api-server pods not Ready | §1 |
| Login loops or "Public" user sees nothing | Entra group/role mapping | §2 |
| No tasks start; health shows scheduler `unhealthy` | scheduler down or DB unreachable | §3 |
| One team's DAGs not updating / missing | that tenant's dag-processor or bundle access | §4 |
| Tasks stuck `queued`, pods `Pending`/`ImagePullBackOff`/403 to storage | worker pod identity or capacity | §5 |
| Pods `CreateContainerConfigError` mentioning `airflow-platform-secrets` | Key Vault CSI sync | §6 |
| Team variables/connections not appearing | team `config:<env>` job / API user | §7 |
| Celery tasks stuck `queued` | Redis or Celery workers | §9 |
| `terraform apply` migrate Job timed out | DB migration failure | §8 |

## 1. api-server down

### Diagnose
```bash
kubectl -n $NS get deploy airflow-api-server
kubectl -n $NS get pods -l app.kubernetes.io/component=api-server
kubectl -n $NS logs deploy/airflow-api-server --tail=100
```
Expect: `READY 2/2`. If a pod is `CrashLoopBackOff` and the logs show `NotImplementedError` from `_get_teams`, then `AIRFLOW__CORE__AUTH_MANAGER` is not `enterprise_utils.auth_manager.BedrockFabAuthManager`. Check the `airflow-env` ConfigMap:
```bash
kubectl -n $NS get cm airflow-env -o jsonpath='{.data.AIRFLOW__CORE__AUTH_MANAGER}'; echo
```
Expect: `enterprise_utils.auth_manager.BedrockFabAuthManager`.

Check health from inside the cluster:
```bash
kubectl -n $NS exec deploy/airflow-api-server -- curl -s localhost:8080/api/v2/monitor/health
```
Expect: `"metadatabase":{"status":"healthy"}`. If it reports `unhealthy`, go to §3.

### Remediate
```bash
kubectl -n $NS rollout restart deploy/airflow-api-server   # blast radius: UI/API only; tasks keep running
kubectl -n $NS rollout status deploy/airflow-api-server --timeout=5m
```

### Verify
`curl -s -o /dev/null -w '%{http_code}' https://<airflow host>/api/v2/monitor/health` returns `200`.

### Rollback
A restart changes nothing persistent. To roll back a bad image, re-run the `apply` job of the last good pipeline. Its plan pins the previous image digest.

## 2. Login works but the user sees no DAGs

### Diagnose
1. The user must be a member of `Bedrock3-{Nonprod|Prod}-{team}` in Entra ID, and that group must be assigned to the enterprise app `Bedrock3-{Stage}-Airflow`. Terraform does both from `teams.yaml`.
2. Roles are synced at login (`AUTH_ROLES_SYNC_AT_LOGIN`). Ask the user to sign out and back in.
3. Check the mapping that was deployed:
```bash
kubectl -n $NS get cm airflow-files -o jsonpath='{.data.webserver_config\.py}' | grep -A3 AUTH_ROLES_MAPPING
```
Expect: the team's group object ID maps to `["<team>_<env>_user", ...]`.
4. Check that the role exists and has per-DAG permissions:
```bash
kubectl -n $NS exec deploy/airflow-scheduler -- airflow roles list | grep _user
```

### Remediate
- Missing role: re-run the migrate job by re-applying the stage. `rbac_sync` recreates the roles idempotently.
- Missing per-DAG permission: the tenant's dag-processor syncs `access_control` on every parse. Restart it (§4).

### Verify
The user sees their `<tenant>_*` DAGs after logging in again.

## 3. Scheduler down / DB unreachable

### Diagnose
```bash
kubectl -n $NS get pods -l app.kubernetes.io/component=scheduler
kubectl -n $NS logs deploy/airflow-scheduler --tail=100 | grep -iE "error|operationalerror|timeout"
kubectl -n $NS exec deploy/airflow-scheduler -- airflow db check
```
Expect: `Connection successful.` On a timeout, check the Flexible Server status and the private DNS/network path. That is Cloud Platform territory, so escalate.

### Remediate
```bash
kubectl -n $NS rollout restart deploy/airflow-scheduler    # blast radius: scheduling pauses ~1 min; running tasks continue
```

### Verify
`airflow jobs check --job-type SchedulerJob` in the scheduler pod returns `Found one alive job.`

### Rollback
None needed for a restart.

## 4. One tenant's DAGs not updating

Each tenant has its own dag-processor `airflow-dag-processor-<team>-<env>`, running as identity `id-b3-<stage>-<team>-<env>`.

### Diagnose
```bash
T=lion-dev
kubectl -n $NS logs deploy/airflow-dag-processor-$T --tail=200 | grep -iE "error|403|AuthorizationPermissionMismatch|prefix"
```
- `AuthorizationPermissionMismatch` / 403: an ABAC role assignment on the `dags` container for that identity is missing or still propagating (allow up to 10 min after apply).
- `WASB prefix ... does not exist`: the marker `<tenant>/.airflowignore` was deleted. Re-apply Terraform, or ask the team to sync `dags/` including `.airflowignore`.
- `[bedrock3] ...`: a cluster-policy rejection. The team must fix its DAG. This is not a platform incident.

### Remediate
```bash
kubectl -n $NS rollout restart deploy/airflow-dag-processor-$T   # blast radius: that tenant's parsing only
```

### Verify
The DAG appears in the UI, or `airflow dags list -o plain | grep lion_dev_` in the scheduler pod shows it.

## 5. Tasks stuck queued / worker pods failing

### Diagnose
```bash
kubectl -n $NS get pods -l app.kubernetes.io/component=worker --sort-by=.metadata.creationTimestamp | tail
kubectl -n $NS describe pod <pod> | sed -n '/Events/,$p'
```
- `Pending` with an `Insufficient cpu/memory` event: the cluster needs capacity. Escalate to Cloud Platform.
- `serviceaccount "airflow-<t>" not found`: the tenant was added to `teams.yaml` but the stage was not applied.
- `Pending` with `didn't match Pod's node affinity/selector`: the requested worker pool does not exist or is full; check `worker_node_pools` against `az aks nodepool list`.
- 403 to storage from task code: the team identity lacks the role (§4), or the task touches another team's resources, which is by design.

### Remediate
Apply the stage from the pipeline. Never edit the pod templates by hand. Terraform will revert the change.

## 6. Platform secrets not available

### Diagnose
```bash
kubectl -n $NS get secret airflow-platform-secrets
kubectl -n $NS describe pod -l app.kubernetes.io/component=scheduler | grep -A5 -i "secrets-store"
```
The Kubernetes Secret exists only while at least one platform pod mounts the CSI volume. Tenant dag-processors and triggerers depend on it.

### Remediate
```bash
kubectl -n $NS rollout restart deploy/airflow-scheduler   # re-mounts the CSI volume and re-syncs the Secret
```
If mounts fail with 403, the platform identity `id-b3-<stage>-platform` lacks `Key Vault Secrets User` on the platform vault. Fix it via Terraform.

## 7. Team Variables/Connections not appearing

Teams apply config themselves: the `config:<env>` job in their repo runs `enterprise_utils.config_apply` as `<team>_api`.

### Diagnose
Ask for the job log. Expect: `tenant lion_dev: applied=N pruned=M errors=0`.
- `key ... must start with 'lion_dev_'` / `CI variable 'X' is not set`: team fix.
- `401` on `/auth/token`: the user or password is out of sync. Check the user exists:
  ```bash
  kubectl -n $NS exec deploy/airflow-scheduler -- airflow users list | grep _api
  ```
- `403`: the id or `team_name` is not one of the team's tenants (by design), or the user lost its role.
- `secret ... not found` / Key Vault 403: the team CI identity lacks `Key Vault Secrets User` on `airflow-<stage>-<team>-api-password`, or the runner cannot reach the vault.

### Remediate
API users and passwords are re-asserted by the migrate Job on every apply that changes the image, tenants or a password version. To re-run it, delete the last migrate Job and re-run the pipeline `apply` (§8). To rotate a team's password:
```bash
terraform -chdir=infra apply -replace='random_password.api_password["lion"]' -var-file=stages/<stage>.tfvars
# via the pipeline in practice; the new secret version re-runs the migrate Job
```

## 8. Migrate Job failed during apply

### Diagnose
```bash
kubectl -n $NS get jobs -l app.kubernetes.io/component=migrate
kubectl -n $NS logs job/<airflow-migrate-xxxxxxxxxx>
```
The Job runs `db migrate`, `fab-db migrate`, `sync-perm`, `teams sync`, `rbac_sync` (tenant roles and `<team>_api` users) and `teams verify`, in that order. `FileNotFoundError: /mnt/secrets/api_password_<team>` means the API password secret is missing from the platform vault or the SecretProviderClass. The last line printed names the failing step.

### Remediate
Fix the cause, then re-run the pipeline `apply`. The Job name is derived from the image, tenant set and API password versions, so an unchanged input reuses it. To force a re-run, delete the failed Job first (blast radius: none; it is a one-shot Job):
```bash
kubectl -n $NS delete job <airflow-migrate-xxxxxxxxxx>
```

### Rollback
Airflow schema migrations are forward-only. Restore the metadata DB from Flexible Server point-in-time restore, then re-apply the previous image. Escalate before doing this.

## 9. Celery tasks stuck queued

### Diagnose
```bash
kubectl -n $NS get statefulset airflow-redis
kubectl -n $NS get deploy -l app.kubernetes.io/component=celery-worker
kubectl -n $NS logs deploy/airflow-celery-worker-<pool> --tail=100
kubectl -n $NS logs deploy/airflow-scheduler --tail=200 | grep -i celery
```
- Redis `0/1` with `CreateContainerConfigError`: `airflow-platform-secrets` is missing (§6).
- No worker Deployment for the task's queue: the pool has `celery_replicas = 0` in `worker_node_pools`, or the queue is not a pool name.
- Worker up but nothing consumed: check the queue the task uses (`queue=`) against the worker's `--queues`. Tasks default to the first worker pool.

### Remediate
```bash
kubectl -n $NS rollout restart statefulset/airflow-redis              # loses queued messages; they retry after task_queued_timeout
kubectl -n $NS rollout restart deploy/airflow-celery-worker-<pool>    # warm shutdown, up to 10 min grace
```
To add capacity, raise `celery_replicas` for the pool and apply.

## Escalate when
- The metadata DB is unreachable from the cluster (§3) for more than 15 minutes: Cloud Platform on-call.
- Any step needs a schema rollback (§8).
- Entra group or app changes fail with Graph permission errors: Identity team.

## Known false alarms
- Health shows `dag_processor` / `triggerer` `unhealthy` for a few minutes after a tenant is added. The new deployments are still starting.
- A team reports "my DAG disappeared" after renaming it with another tenant's prefix. The policy rejected it as designed. Check import errors in the team CI `import-check` job.
