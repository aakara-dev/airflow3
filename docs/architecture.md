# Bedrock3 Airflow: architecture

Multi-tenant Apache Airflow **3.4.0** on an existing AKS cluster. It uses raw manifests applied by Terraform (no Helm) and is driven entirely by `teams.yaml`.
Everything stated as Airflow behaviour below was checked against the 3.4.0 source and providers pinned in `docker/constraints-3.4.0-python3.12.txt`.

## Concepts

| Term | Example | What it is |
|---|---|---|
| team | `lion` | A key in `teams.yaml`; owns one Entra group and one Key Vault per stage |
| env | `dev` | One of `dev`, `uat`, `intg`, `prod` |
| stage | `nonprod` | One Airflow installation: `nonprod` (branch `develop`) hosts dev/uat/intg, `prod` (branch `main`) hosts prod |
| tenant | `lion_dev` | `{team}_{env}`: the Airflow team, DAG bundle, storage prefix, managed identity, executor, dag-processor and triggerer, and the mandatory prefix of every dag_id/conn_id/variable/pool |

## What `teams.yaml` provisions (per stage)

| Per team | Per tenant (`{team}_{env}`) |
|---|---|
| Entra group `Bedrock3-{Stage}-{team}` (owners and members: listed owners, deploy SP, Terraform principal), assigned to the Airflow app | User-assigned identity `id-b3-{stage}-{team}-{env}` federated to SA `airflow-{team}-{env}` |
| Key Vault `kvb3{n\|p}{team}{suffix}` (private endpoint; group = Secrets Officer) | Prefix `{tenant}/` in containers `dags`, `team-config`, `logs`, `scratch`, with ABAC-scoped role assignments |
| CI identity `id-b3-{stage}-{team}-ci` federated to `project_path:{repo}:ref_type:branch:ref:{develop\|main}` | Airflow team + `WasbDagBundle` + default pool `default_pool_{tenant}` |
| | KubernetesExecutor instance with its own pod template, a dag-processor (`--bundle-name`), a triggerer (`--team-name`) |
| | FAB role `{tenant}_user`, mapped from the team's Entra group |

Shared per stage:
- the Entra app `Bedrock3-{Stage}-Airflow` (OIDC, `ApplicationGroup` claims) and group `Bedrock3-{Stage}-Admins`
- two storage accounts (DAGs: ADLS Gen2 with blob and dfs private endpoints; logs/scratch: blob with a private endpoint)
- a metadata DB and role on the existing Flexible Server
- the platform identity and the Airflow core (api-server, HA scheduler, config-sync CronJob)

## Repository layout

```
teams.yaml / teams.schema.json   tenant registry and its JSON schema
infra/                           Terraform root (one state per stage: backend/<stage>.hcl, stages/<stage>.tfvars)
  modules/entra                  groups, OIDC app + SP + rotating secret -> platform Key Vault
  modules/storage                2 accounts, private endpoints, containers, lifecycle, tenant prefix markers
  modules/postgres               DB + role on the existing server, SQLAlchemy URI -> Key Vault
  modules/identity               platform / tenant / CI identities, federated creds, ABAC role assignments
  modules/team_keyvault          per-team vault + private endpoint + RBAC
  modules/airflow_render         pure: renders manifests/ with tenant data (unit-tested with `terraform test`)
  modules/airflow_k8s            applies the rendered objects with kubernetes_manifest, in ordered phases
manifests/                       raw Kubernetes YAML templates (core/, tenant/, files/webserver_config.py)
docker/                          image (Airflow 3.4.0 + Kerberos/SASL/JRE + pinned providers)
plugins/                         airflow_local_settings.py (policies) + enterprise_utils package + tests
examples/team-repo-cicd/         reference team repository and pipeline
```

## Isolation layers

| Layer | Mechanism | Stops |
|---|---|---|
| Parse time | `airflow_local_settings.dag_policy` / `task_policy`: dag_id auto-prefix, prefix checks on conn ids, pools, templated `var`/`conn`, no `executor_config` identity swap, `access_control` forced to `{tenant}_user` | Accidental or deliberate cross-tenant references in DAG code |
| Process | One dag-processor and one triggerer per tenant, running as the tenant identity | One tenant's code running next to another's |
| Runtime secrets | Airflow multi-team: the Execution API resolves Variables/Connections with the task's team (team rows plus `global_*` rows only) | Tasks reading another team's Variables/Connections |
| Writes | `enterprise_utils.guards`: SQLAlchemy `before_flush` on Variable/Connection. A team row must carry its team's prefix; team-less rows must be `global_*` | Mis-scoped rows from UI, API, CLI or jobs |
| UI/API | FAB roles: `{tenant}_user` has per-DAG access only, and no Variables/Connections/Pools/Config/Admin. `BedrockFabAuthManager` implements Airflow's team hooks (`_get_teams`, `is_authorized_team`) from the same roles | Seeing or editing another team's DAGs, runs or logs |
| Azure | Per-tenant identity. ABAC limits blob access to `{tenant}/` in `dags` (read), `logs` and `scratch` (read/write). Per-team Key Vault | Data-plane access to other tenants' DAG code, logs, scratch or secrets |
| Kubernetes | Tenant SAs have no API token; `pod_mutation_hook` re-asserts SA/labels and strips hostPath; PSA `restricted`; default-deny ingress NetworkPolicies | Pod-level escalation and lateral traffic between tenants |
| Delivery | Team CI identity can write only its own prefixes in `dags` and `team-config`. Config is applied by the platform (config-sync), which takes `team_name` from the storage path | A team writing into another team's namespace |

## Decisions that differ from the original brief, and why

1. **Native Airflow multi-team mode** (`[core] multi_team`) instead of a home-grown secrets-backend filter. In 3.4.0 the Execution API scopes Variables/Connections to the task's team server-side, which is stronger than anything enforceable inside task code.
2. **FAB auth manager subclass.** FAB in 3.4.0 implements neither `_get_teams()` nor `is_authorized_team()`, and the api-server crashes at startup with `multi_team=True` (reproduced locally). `enterprise_utils.auth_manager.BedrockFabAuthManager` adds them. Everything else is stock FAB.
3. **`WasbDagBundle` (Azure provider)** instead of blobfuse/git-sync. It is native to Airflow 3 bundles, needs no CSI volume, and works with workload identity. HNS is kept on the DAGs account for team-side directory operations; Airflow reads through the blob endpoint.
4. **Team Variables/Connections via storage + config-sync, not the REST API.** FAB ignores `team_name`, so a REST call could write into any team's namespace. Writing through the tenant's storage prefix ties the namespace to an identity Azure enforces.
5. **Per-team Key Vault.** The only way teams can manage their own secrets (connection passwords, webhook URL, keytabs, SSH keys) without platform involvement or cross-team visibility.
6. **No platform SMTP password.** Callbacks run in tenant pods, so a shared credential would be readable by team code. Use an internal relay, or let a team store ACS SMTP credentials in its own vault.
7. **KubernetesExecutor, no KEDA.** KEDA scales Celery workers; per-tenant pod identity needs per-task pods.
8. **Rendering split from applying.** `airflow_render` is pure and covered by `terraform test`; `airflow_k8s` only applies.

## Known limitations / residual risk

- **dag-processors and triggerers hold metadata-DB credentials and the Fernet key** (Airflow 3.4 needs them). Team parse-time or trigger code runs in those pods and could read them. Per-tenant processes limit the blast radius but do not remove it; this is an upstream Airflow limitation. Mitigation: code review in team repos, plus DB audit logging.
- `global_*` Variables/Connections are visible to every team by design; admins create them deliberately.
- App Configuration Data Reader is store-wide. Per-tenant labels are a convention, not a boundary, so keep secrets out of App Configuration.
- KubernetesPodOperator is not supported for tenants: tenant pods have no Kubernetes API token.
- Import errors for a file that produced no DAG are hidden from tenant users (Airflow filters by readable DAGs). Teams rely on the CI `import-check` job.
- `/execution` is reachable through the ingress like the rest of the api-server. It requires a task-scoped JWT.
- The ABAC condition syntax and the HNS/blob-path behaviour are written to the documented format but were **not exercised against a live Azure subscription** here. The first nonprod apply should include the smoke test in `docs/onboarding-a-team.md`.

## Prerequisites (not created here)

- AKS with the OIDC issuer and workload identity enabled, the Key Vault CSI add-on (`azure-keyvault-secrets-provider`), an ingress controller, and a TLS secret for the hostname.
- The deploy SP has Microsoft Graph `Group.ReadWrite.All` and `Application.ReadWrite.All`, `Owner` (or `User Access Administrator` + `Contributor`) on the resource group, `Key Vault Secrets Officer` on the platform vault, and a GitLab federated credential.
- A GitLab runner inside the VNet with `TOOLS_IMAGE` (terraform 1.17.2, az, kubelogin).
- Existing VNet/subnet, private DNS zones (blob, dfs, vaultcore), platform Key Vault (RBAC mode), ACR, and PostgreSQL Flexible Server with the admin password in the platform vault.
- Databricks: add each tenant identity to the workspace as a service principal (workspace-side).
