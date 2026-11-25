# Pure rendering of the raw manifests in manifests/ (no providers), so the
# output can be unit-tested with `terraform test` without a cluster.

locals {
  tenant_list = sort(keys(var.tenants))
  api_svc     = "airflow-api-server.${var.namespace}.svc.cluster.local"

  # Multi-team executors: per Airflow team a KubernetesExecutor (first = default,
  # data pipelines, per-team identity) and a CeleryExecutor (light tasks on the
  # shared workers, chosen per task with executor="CeleryExecutor"), plus the
  # mandatory global entry (no global bundles exist, so it never runs team code).
  executor = join(";", concat(["KubernetesExecutor"], [for t in local.tenant_list : "${t}=KubernetesExecutor,CeleryExecutor"]))

  # Node pools. Task pods default to the first worker pool; each worker pool with
  # celery_replicas > 0 gets a shared Celery worker Deployment consuming the queue
  # named after the pool.
  worker_pool_names = sort(keys(var.worker_node_pools))
  default_pool      = local.worker_pool_names[0]
  pool_tolerations = {
    for p, cfg in var.worker_node_pools : p => [
      for t in cfg.tolerations : { for k, v in t : k => v if v != null }
    ]
  }
  celery_pools = { for p, cfg in var.worker_node_pools : p => cfg.celery_replicas if cfg.celery_replicas > 0 }

  bundle_config = [
    for t in local.tenant_list : {
      name      = t
      classpath = "airflow.providers.microsoft.azure.bundles.wasb.WasbDagBundle"
      team_name = t
      kwargs = {
        wasb_conn_id     = "platform_dags_wasb"
        container_name   = var.storage.dags_container
        prefix           = t
        refresh_interval = 60
      }
    }
  ]

  # Team-scoped config does NOT fall back to the global value (verified on
  # 3.4.0), so every non-default executor key is repeated per team.
  executor_keys = {
    NAMESPACE                       = var.namespace
    DELETE_WORKER_PODS              = "True"
    DELETE_WORKER_PODS_ON_FAILURE   = "False"
    WORKER_PODS_CREATION_BATCH_SIZE = "8"
  }

  team_executor_env = merge([
    for t in local.tenant_list : merge(
      { for k, v in local.executor_keys : "AIRFLOW__${upper(t)}___KUBERNETES_EXECUTOR__${k}" => v },
      { "AIRFLOW__${upper(t)}___KUBERNETES_EXECUTOR__POD_TEMPLATE_FILE" = "/opt/airflow/pod_templates/${t}.yaml" },
      # Team Celery executors publish to the shared queues; broker/result backend
      # (secrets) are set per team in the scheduler from airflow-platform-secrets.
      { "AIRFLOW__${upper(t)}___OPERATORS__DEFAULT_QUEUE" = local.default_pool },
    )
  ]...)

  # Non-secret configuration shared by every Airflow container (core and task
  # pods). Secrets come from the CSI-synced Kubernetes Secret, never from here.
  airflow_env = merge(
    {
      AIRFLOW__CORE__EXECUTOR                                  = local.executor
      AIRFLOW__CORE__MULTI_TEAM                                = "True"
      AIRFLOW__CORE__AUTH_MANAGER                              = "enterprise_utils.auth_manager.BedrockFabAuthManager"
      AIRFLOW__CORE__LOAD_EXAMPLES                             = "False"
      AIRFLOW__CORE__EXECUTION_API_SERVER_URL                  = "http://${local.api_svc}:8080/execution/"
      AIRFLOW__API__BASE_URL                                   = "https://${var.ingress.hostname}/"
      AIRFLOW__API__EXPOSE_CONFIG                              = "False"
      AIRFLOW__FAB__CONFIG_FILE                                = "/opt/airflow/platform/webserver_config.py"
      AIRFLOW__FAB__ENABLE_PROXY_FIX                           = "True"
      AIRFLOW__DAG_PROCESSOR__DAG_BUNDLE_CONFIG_LIST           = jsonencode(local.bundle_config)
      AIRFLOW__DAG_PROCESSOR__DAG_BUNDLE_STORAGE_PATH          = "/opt/airflow/bundles"
      AIRFLOW__LOGGING__REMOTE_LOGGING                         = "True"
      AIRFLOW__LOGGING__REMOTE_BASE_LOG_FOLDER                 = "wasb://"
      AIRFLOW__LOGGING__REMOTE_LOG_CONN_ID                     = "platform_logs_wasb"
      AIRFLOW__AZURE_REMOTE_LOGGING__REMOTE_WASB_LOG_CONTAINER = var.storage.logs_container
      # Leading "{tenant}/" lets ABAC confine each tenant identity to its own logs.
      AIRFLOW__LOGGING__LOG_FILENAME_TEMPLATE         = "{{ '_'.join(ti.dag_id.split('_')[:2]) }}/dag_id={{ ti.dag_id }}/run_id={{ ti.run_id }}/task_id={{ ti.task_id }}/{% if ti.map_index >= 0 %}map_index={{ ti.map_index }}/{% endif %}attempt={{ try_number|default(ti.try_number) }}.log"
      AIRFLOW__KUBERNETES_EXECUTOR__POD_TEMPLATE_FILE = "/opt/airflow/pod_templates/global.yaml"
      AIRFLOW__OPERATORS__DEFAULT_QUEUE               = local.default_pool
      # Platform connections carry no credentials: each pod authenticates with
      # its own workload identity, so a tenant that reads them gains nothing.
      AIRFLOW_CONN_PLATFORM_DAGS_WASB = jsonencode({ conn_type = "wasb", host = var.storage.dags_blob_endpoint })
      AIRFLOW_CONN_PLATFORM_LOGS_WASB = jsonencode({ conn_type = "wasb", host = var.storage.logs_blob_endpoint })
      BEDROCK3_STAGE                  = var.stage
      BEDROCK3_TENANTS_FILE           = "/opt/airflow/platform/tenants.json"
      BEDROCK3_SCRATCH_URL            = "${var.storage.logs_blob_endpoint}${var.storage.scratch_container}"
      BEDROCK3_NODEPOOLS_FILE         = "/opt/airflow/platform/nodepools.json"
      AZURE_TENANT_ID                 = var.entra.tenant_id
      AIRFLOW_OAUTH_CLIENT_ID         = var.entra.client_id
    },
    { for k, v in local.executor_keys : "AIRFLOW__KUBERNETES_EXECUTOR__${k}" => v },
    local.team_executor_env,
    var.krb5_conf == "" ? {} : { KRB5_CONFIG = "/opt/airflow/platform/krb5.conf" },
  )

  # Runtime tenant metadata read by policies and notifiers (no secrets).
  tenants_json = jsonencode({
    for t, v in var.tenants : t => {
      team = v.team
      env  = v.env
      notifications = {
        ms_teams_webhook = v.notifications.ms_teams_webhook
        email_recipients = v.notifications.email_recipients
      }
    }
  })

  # Entra group object ID -> FAB roles. A team group maps to the user role of
  # every tenant of that team in this stage.
  roles_mapping = merge(
    { (var.entra.admin_group_object_id) = ["Admin"] },
    {
      for team, oid in var.entra.team_group_object_ids : oid => [
        for t in local.tenant_list : "${t}_user" if var.tenants[t].team == team
      ]
    },
  )

  smtp_json = var.smtp == null ? "{}" : jsonencode(var.smtp)

  files = merge(
    {
      "webserver_config.py" = templatefile("${var.manifests_dir}/files/webserver_config.py.tftpl", {
        tenant_id     = var.entra.tenant_id
        roles_mapping = jsonencode(local.roles_mapping)
      })
      "tenants.json" = local.tenants_json
      "smtp.json"    = local.smtp_json
      # Worker pools tasks may choose (enterprise_utils.nodepools, cluster policy).
      "nodepools.json" = jsonencode({
        default = local.default_pool
        pools   = { for p in local.worker_pool_names : p => { tolerations = local.pool_tolerations[p] } }
      })
    },
    var.krb5_conf == "" ? {} : { "krb5.conf" = var.krb5_conf },
  )

  pod_template_vars = {
    namespace    = var.namespace
    image        = var.image
    krb5_enabled = var.krb5_conf != ""
    worker       = var.component_resources["worker"]
    node_pool    = local.default_pool
    tolerations  = local.pool_tolerations[local.default_pool]
  }

  pod_templates = merge(
    {
      "global.yaml" = templatefile("${var.manifests_dir}/tenant/pod-template.yaml.tftpl", merge(local.pod_template_vars, {
        tenant            = "global"
        service_account   = "airflow-global-worker"
        workload_identity = false
      }))
    },
    {
      for t in local.tenant_list : "${t}.yaml" => templatefile("${var.manifests_dir}/tenant/pod-template.yaml.tftpl", merge(local.pod_template_vars, {
        tenant            = t
        service_account   = "airflow-${var.tenants[t].k8s_name}"
        workload_identity = true
      }))
    },
  )

  config_checksum = sha1(jsonencode([local.airflow_env, local.files, local.pod_templates]))

  # Re-run migrations (and team/role/API-user sync) whenever the image, tenant
  # set or an API password secret version changes (rotation re-asserts users).
  migrate_job_name = "airflow-migrate-${substr(sha1(jsonencode([var.image, local.tenant_list, local.roles_mapping, var.secrets_revision])), 0, 10)}"

  tpl = {
    namespace          = var.namespace
    stage              = var.stage
    image              = var.image
    tenants            = var.tenants
    tenant_list        = local.tenant_list
    platform_client_id = var.platform_identity_client_id
    celery_client_id   = var.celery_identity_client_id
    entra_tenant_id    = var.entra.tenant_id
    kv_name            = var.platform_key_vault_name
    secret_names       = var.platform_secret_names
    api_password_names = var.api_password_secret_names
    core_node_pool     = var.core_node_pool
    celery_pools       = local.celery_pools
    pool_tolerations   = local.pool_tolerations
    redis_image        = var.redis_image
    storage            = var.storage
    ingress            = var.ingress
    res                = var.component_resources
    krb5_enabled       = var.krb5_conf != ""
    airflow_env        = local.airflow_env
    files              = local.files
    pod_templates      = local.pod_templates
    config_checksum    = local.config_checksum
    migrate_job_name   = local.migrate_job_name
  }

  # Split a rendered multi-document template into decoded objects, dropping
  # empty or comment-only documents.
  render = { for group, files in {
    base      = ["core/serviceaccounts", "core/rbac", "core/configmap", "core/secrets-provider", "core/networkpolicy"]
    migrate   = ["core/db-migrate-job"]
    workloads = ["core/redis", "core/api-server", "core/scheduler", "core/celery-worker", "tenant/dag-processor", "tenant/triggerer"]
    } : group => flatten([
      for f in files : [
        for doc in split("\n---\n", templatefile("${var.manifests_dir}/${f}.yaml.tftpl", local.tpl)) :
        yamldecode(doc) if trimspace(replace(doc, "/(?m)^\\s*#.*$/", "")) != ""
      ]
    ])
  }

  objects = {
    for group, docs in local.render : group => {
      for d in docs : "${d.kind}/${d.metadata.name}" => d
    }
  }
}

