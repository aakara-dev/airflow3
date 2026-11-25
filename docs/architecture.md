# Bedrock3 Airflow: architecture

Multi-tenant Apache Airflow **3.4.0** on an existing AKS cluster. It uses raw manifests applied by Terraform (no Helm) and is driven entirely by `teams.yaml`.
Everything stated as Airflow behaviour below was checked against the 3.4.0 source and providers pinned in `docker/constraints-3.4.0-python3.12.txt`.

## Concepts

| Term | Example | What it is |
|---|---|---|
| team | `lion` | A key in `teams.yaml`; owns, per stage, one Entra group, one runtime identity, one CI identity and one Airflow API user `{team}_api` |
| env | `dev` | One of `dev`, `uat`, `intg`, `prod` |
| stage | `nonprod` | One Airflow installation: `nonprod` (branch `develop`) hosts dev/uat/intg, `prod` (branch `main`) hosts prod |
| tenant | `lion_dev` | `{team}_{env}`: the Airflow team, DAG bundle, storage folder, service account, executors, dag-processor and triggerer, and the mandatory prefix of every dag_id/conn_id/variable/pool |

## What `teams.yaml` provisions (per stage)

| Per team | Per tenant (`{team}_{env}`) |
|---|---|
| Entra group `Bedrock3-{Stage}-{team}` (owners and members: listed owners, deploy SP, Terraform principal), assigned to the Airflow app; maps to every `{tenant}_user` role of the team | ServiceAccount `airflow-{team}-{env}`, federated to the team identity |
| Runtime identity `id-b3-{stage}-{team}`, shared by the team's envs, with ABAC-scoped role assignments on the team's `{tenant}/` folders in `dags` (read), `logs` and `scratch` (read/write) | Folder `{tenant}/` in containers `dags`, `logs`, `scratch` |
| CI identity `id-b3-{stage}-{team}-ci` federated to `project_path:{repo}:ref_type:branch:ref:{develop\|main}`: writes the team's `dags/{tenant}/` folders, reads its own API password | Airflow team + `WasbDagBundle` + default pool `default_pool_{tenant}` |
| Airflow API user and role `{team}_api` (Connections, Variables, Pools of the team's tenants only); password in the platform Key Vault `airflow-{stage}-{team}-api-password` | KubernetesExecutor (default) with its own pod template, a CeleryExecutor on the shared queues, a dag-processor (`--bundle-name`), a triggerer (`--team-name`) |
| | FAB role `{tenant}_user`, mapped from the team's Entra group |

Shared per stage:
- the Entra app `Bedrock3-{Stage}-Airflow` (OIDC, `ApplicationGroup` claims) and group `Bedrock3-{Stage}-Admins`
- two storage accounts (DAGs: ADLS Gen2 with blob and dfs private endpoints; logs/scratch ("temp"): blob with a private endpoint)
- a metadata DB and role on the existing Flexible Server
- the platform identity and the Airflow core (api-server, HA scheduler)
- in-cluster Redis (Celery broker and result backend) and one shared Celery worker Deployment per worker node pool with `celery_replicas > 0`, running as the `id-b3-{stage}-celery` identity

## Executors and node pools

| | KubernetesExecutor (default) | CeleryExecutor |
|---|---|---|
| For | data pipelines, anything heavy | light tasks: EmptyOperator, email, short Python |
| Select | nothing (default) | `executor="CeleryExecutor"` on the task |
| Runs as | the team identity (team's folders only) | the shared celery identity (all DAG folders read, all logs write, no scratch) |
| Node pool | default = first of `worker_node_pools`; `executor_config=nodepools.k8s("workernodepool2")` | `queue=nodepools.celery("<pool>")`, one worker Deployment per pool |

Node pools are prerequisites created outside this repo. The Airflow core and Redis run on `core_node_pool`; tasks only on `worker_node_pools` (the system pool is rejected). The cluster policy checks `nodeSelector`/`queue`, and `pod_mutation_hook` resets any other node selection at launch.

## Repository layout

```
teams.yaml / teams.schema.json   tenant registry and its JSON schema
infra/                           Terraform root (one state per stage: backend/<stage>.hcl, stages/<stage>.tfvars)
  modules/entra                  groups, OIDC app + SP + rotating secret -> platform Key Vault
  modules/storage                2 accounts, private endpoints, containers, lifecycle, tenant prefix markers
  modules/postgres               DB + role on the existing server, SQLAlchemy URI -> Key Vault
  modules/identity               platform / team / CI / celery identities, federated creds, ABAC role assignments
  modules/airflow_render         pure: renders manifests/ with tenant data (unit-tested with `terraform test`)
  modules/airflow_k8s            applies the rendered objects with kubernetes_manifest, in ordered phases
manifests/                       raw Kubernetes YAML templates (core/, tenant/, files/webserver_config.py)
docker/                          image (Airflow 3.4.0 + Kerberos/SASL/JRE + pinned providers)
plugins/                         airflow_local_settings.py (policies) + enterprise_utils package + tests
examples/team-repo-cicd/         reference team repository and pipeline (DAG sync + config_apply)
```

## Isolation layers

| Layer | Mechanism | Stops |
|---|---|---|
| Parse time | `airflow_local_settings.dag_policy` / `task_policy`: dag_id auto-prefix, prefix checks on conn ids, pools, templated `var`/`conn`, no `executor_config` identity swap, `access_control` forced to `{tenant}_user` | Accidental or deliberate cross-tenant references in DAG code |
| Process | One dag-processor and one triggerer per tenant, running as the team identity | One tenant's code running next to another's |
| Runtime secrets | Airflow multi-team: the Execution API resolves Variables/Connections with the task's team (team rows plus `global_*` rows only) | Tasks reading another team's Variables/Connections |
| Writes | `enterprise_utils.guards`: SQLAlchemy `before_flush` and `do_orm_execute` (INSERT statements, which `Variable.set` uses) on Variable/Connection. A team row must carry its team's prefix; team-less rows must be `global_*` | Mis-scoped rows from UI, API, CLI or jobs |
| UI/API | FAB roles: `{tenant}_user` has per-DAG access only, and no Variables/Connections/Pools/Config/Admin. `BedrockFabAuthManager` implements Airflow's team hooks (`_get_teams`, `is_authorized_team`) from the same roles | Seeing or editing another team's DAGs, runs or logs |
| API users | `{team}_api` holds FAB Connections/Variables/Pools permissions; `BedrockFabAuthManager` additionally requires the id to carry one of the team's tenant prefixes and the `team_name` to be one of its tenants, refuses team-less creates, and filters list calls item by item (FAB alone returns every row) | A team reading or writing another team's (or global) connections, variables or pools |
| Azure | Per-team identity. ABAC limits blob access to the team's `{tenant}/` folders in `dags` (read), `logs` and `scratch` (read/write) | Data-plane access to other teams' DAG code, logs or scratch |
| Kubernetes | Tenant SAs have no API token; `pod_mutation_hook` re-asserts SA/labels and strips hostPath; PSA `restricted`; default-deny ingress NetworkPolicies | Pod-level escalation and lateral traffic between tenants |
| Delivery | Team CI identity can write only its own folders in `dags` and read only its own API password. Config goes through the REST API as `{team}_api` (`enterprise_utils.config_apply`) | A team writing into another team's namespace |

## Decisions that differ from the original brief, and why

1. **Native Airflow multi-team mode** (`[core] multi_team`) instead of a home-grown secrets-backend filter. In 3.4.0 the Execution API scopes Variables/Connections to the task's team server-side, which is stronger than anything enforceable inside task code.
2. **FAB auth manager subclass.** FAB in 3.4.0 implements neither `_get_teams()` nor `is_authorized_team()`, and the api-server crashes at startup with `multi_team=True` (reproduced locally). `enterprise_utils.auth_manager.BedrockFabAuthManager` adds them. Everything else is stock FAB.
3. **`WasbDagBundle` (Azure provider)** instead of blobfuse/git-sync. It is native to Airflow 3 bundles, needs no CSI volume, and works with workload identity. HNS is kept on the DAGs account for team-side directory operations; Airflow reads through the blob endpoint.
4. **Team Variables/Connections/Pools via a per-team API user.** FAB cannot scope these resources per team, so `BedrockFabAuthManager` narrows `{team}_api` to the team's tenant prefixes and `team_name`s, including list calls. Verified end to end against the 3.4.0 api-server (`plugins/tests/test_api_users.py`). Variables are written one by one (POST/PATCH): in 3.4.0 the bulk variable create drops `team_name` and would write a global row.
5. **No team Key Vaults.** Team secrets (connection passwords, webhook URL, keytabs, SSH keys) are Airflow connections, written by the team's API user from masked GitLab CI variables (`${NAME}` placeholders) and read at runtime through the team-scoped Execution API (`enterprise_utils.secrets`).
6. **No platform SMTP password.** Callbacks run in tenant pods, so a shared credential would be readable by team code. Use an internal relay, or let a team store ACS SMTP credentials in its own vault.
7. **KubernetesExecutor by default, shared CeleryExecutor workers for light tasks.** Per-team identity needs per-task pods, so data work stays on KubernetesExecutor. Celery workers are started **without `--team`** on the global Celery config, so one Deployment per node pool consumes the queue every team executor publishes to. Upstream 3.4 designs Celery multi-team around per-team workers (`--team`); the shared-worker path relies on every team using the same broker, task name and queue names and **has not been exercised on a cluster yet**. Worker replicas are static (no KEDA).
8. **Rendering split from applying.** `airflow_render` is pure and covered by `terraform test`; `airflow_k8s` only applies.

## Known limitations / residual risk

- **A team's envs share one identity.** In nonprod, `lion_dev` task code can read and write `lion_uat/` and `lion_intg/` folders in `dags`, `logs` and `scratch`. Teams stay isolated from each other; prod has one env per team.
- **Shared Celery workers run every team's light tasks under one identity** that reads all DAG folders and writes all logs. Any Celery task can therefore read other teams' DAG source and write into other teams' log folders. Variables/Connections stay team-scoped (Execution API). Keep data processing and secrets-heavy work on KubernetesExecutor.
- Redis has no persistence: queued Celery messages are lost on a Redis restart; the scheduler fails or retries them after `[scheduler] task_queued_timeout`.

- **dag-processors and triggerers hold metadata-DB credentials and the Fernet key** (Airflow 3.4 needs them). Team parse-time or trigger code runs in those pods and could read them. Per-tenant processes limit the blast radius but do not remove it; this is an upstream Airflow limitation. Mitigation: code review in team repos, plus DB audit logging.
- `global_*` Variables/Connections are visible to every team by design; admins create them deliberately.
- App Configuration Data Reader is store-wide. Per-tenant labels are a convention, not a boundary, so keep secrets out of App Configuration.
- KubernetesPodOperator is not supported for tenants: tenant pods have no Kubernetes API token.
- Import errors for a file that produced no DAG are hidden from tenant users (Airflow filters by readable DAGs). Teams rely on the CI `import-check` job.
- `/execution` is reachable through the ingress like the rest of the api-server. It requires a task-scoped JWT.
- The ABAC condition syntax and the HNS/blob-path behaviour are written to the documented format but were **not exercised against a live Azure subscription** here. The first nonprod apply should include the smoke test in `docs/onboarding-a-team.md`.

## Prerequisites (not created here)

- AKS with the OIDC issuer and workload identity enabled, the Key Vault CSI add-on (`azure-keyvault-secrets-provider`), an ingress controller, and a TLS secret for the hostname.
- The deploy SP has Microsoft Graph `Group.ReadWrite.All` and `Application.ReadWrite.All`, `Owner` (or `User Access Administrator` + `Contributor`) on the resource group, `Key Vault Secrets Officer` and `User Access Administrator` (or `Owner`) on the platform vault (it grants each team CI identity read on its own API-password secret), and a GitLab federated credential.
- A GitLab runner inside the VNet with `TOOLS_IMAGE` (terraform 1.17.2, az, kubelogin).
- Existing VNet/subnet, private DNS zones (blob, dfs), platform Key Vault (RBAC mode) reachable from team CI runners, ACR (including a Redis image pinned by digest for `redis_image`), and PostgreSQL Flexible Server with the admin password in the platform vault.
- AKS node pools: the system pool, `core_node_pool` and every pool in `worker_node_pools` (taints on worker pools go into their `tolerations`).
- Team CI runners need network access to the Airflow API hostname (config apply) and the platform Key Vault private endpoint.
- Databricks: add each team identity to the workspace as a service principal (workspace-side).
