# Renders every manifest with the example teams.yaml tenants and asserts the
# multi-tenant wiring. Pure plan: no cloud or cluster access.
#   cd infra/modules/airflow_render && terraform init && terraform test

variables {
  manifests_dir = "../../../manifests"
  stage         = "nonprod"
  namespace     = "airflow-nonprod"
  image         = "acr.example.io/bedrock3-airflow:3.4.0-1@sha256:0000000000000000000000000000000000000000000000000000000000000000"

  entra = {
    tenant_id             = "11111111-1111-1111-1111-111111111111"
    client_id             = "22222222-2222-2222-2222-222222222222"
    admin_group_object_id = "aaaaaaaa-0000-0000-0000-000000000000"
    team_group_object_ids = {
      mvis = "bbbbbbbb-0000-0000-0000-000000000000"
      lion = "cccccccc-0000-0000-0000-000000000000"
    }
  }

  platform_identity_client_id = "33333333-3333-3333-3333-333333333333"
  celery_identity_client_id   = "44444444-4444-4444-4444-444444444444"
  platform_key_vault_name     = "kv-platform"
  platform_secret_names = {
    sql_alchemy_conn    = "airflow-nonprod-sql-alchemy-conn"
    oauth_client_secret = "airflow-nonprod-oauth-client-secret"
    fernet_key          = "airflow-nonprod-fernet-key"
    jwt_secret          = "airflow-nonprod-jwt-secret"
    api_secret_key      = "airflow-nonprod-api-secret-key"
    redis_password      = "airflow-nonprod-redis-password"
    celery_broker_url   = "airflow-nonprod-celery-broker-url"
    celery_result_url   = "airflow-nonprod-celery-result-backend"
  }

  api_password_secret_names = {
    lion = "airflow-nonprod-lion-api-password"
    mvis = "airflow-nonprod-mvis-api-password"
  }
  secrets_revision = "rev1"

  worker_node_pools = {
    workernodepool1 = { celery_replicas = 2 }
    workernodepool2 = { tolerations = [{ key = "workload", value = "big", effect = "NoSchedule" }] }
  }
  core_node_pool = "corepool"
  redis_image    = "acr.example.io/redis:7.4@sha256:1111111111111111111111111111111111111111111111111111111111111111"

  tenants = {
    mvis_dev  = { team = "mvis", env = "dev", k8s_name = "mvis-dev", identity_client_id = "m-dev", notifications = { ms_teams_webhook = true, email_recipients = ["mvis-alerts@company.com"] } }
    mvis_uat  = { team = "mvis", env = "uat", k8s_name = "mvis-uat", identity_client_id = "m-uat", notifications = { ms_teams_webhook = true, email_recipients = ["mvis-alerts@company.com"] } }
    mvis_intg = { team = "mvis", env = "intg", k8s_name = "mvis-intg", identity_client_id = "m-intg", notifications = { ms_teams_webhook = true, email_recipients = ["mvis-alerts@company.com"] } }
    lion_dev  = { team = "lion", env = "dev", k8s_name = "lion-dev", identity_client_id = "l-dev", notifications = { ms_teams_webhook = false, email_recipients = [] } }
  }

  storage = {
    dags_blob_endpoint = "https://stb3ndags01.blob.core.windows.net/"
    logs_blob_endpoint = "https://stb3nlogs01.blob.core.windows.net/"
    dags_container     = "dags"
    logs_container     = "logs"
    scratch_container  = "scratch"
  }

  ingress = {
    hostname             = "airflow-nonprod.example.internal"
    class_name           = "nginx"
    controller_namespace = "ingress-nginx"
    tls_secret_name      = "airflow-tls"
  }

  krb5_conf = "[libdefaults]\n  default_realm = EXAMPLE.COM\n"

  component_resources = {
    api_server    = { replicas = 2, cpu_request = "500m", memory_request = "1Gi", memory_limit = "2Gi" }
    scheduler     = { replicas = 2, cpu_request = "500m", memory_request = "1Gi", memory_limit = "2Gi" }
    dag_processor = { replicas = 1, cpu_request = "250m", memory_request = "512Mi", memory_limit = "1536Mi" }
    triggerer     = { replicas = 1, cpu_request = "100m", memory_request = "256Mi", memory_limit = "1Gi" }
    worker        = { replicas = 0, cpu_request = "250m", memory_request = "512Mi", memory_limit = "2Gi" }
    celery_worker = { replicas = 0, cpu_request = "250m", memory_request = "1Gi", memory_limit = "2Gi" }
    redis         = { replicas = 1, cpu_request = "100m", memory_request = "128Mi", memory_limit = "512Mi" }
  }
}

run "renders_multi_tenant_wiring" {
  command = plan

  assert {
    condition     = output.executor == "KubernetesExecutor;lion_dev=KubernetesExecutor,CeleryExecutor;mvis_dev=KubernetesExecutor,CeleryExecutor;mvis_intg=KubernetesExecutor,CeleryExecutor;mvis_uat=KubernetesExecutor,CeleryExecutor"
    error_message = "unexpected executor string: ${output.executor}"
  }

  assert {
    condition     = alltrue([for b in output.bundle_config : b.team_name == b.name && b.kwargs.prefix == b.name])
    error_message = "every bundle must be owned by the team of the same name and read only its prefix"
  }

  assert {
    condition = alltrue([for t in ["lion_dev", "mvis_dev", "mvis_uat", "mvis_intg"] :
      output.airflow_env["AIRFLOW__${upper(t)}___KUBERNETES_EXECUTOR__POD_TEMPLATE_FILE"] == "/opt/airflow/pod_templates/${t}.yaml" &&
    output.airflow_env["AIRFLOW__${upper(t)}___KUBERNETES_EXECUTOR__NAMESPACE"] == "airflow-nonprod"])
    error_message = "each team executor needs its own pod template and namespace"
  }

  assert {
    condition     = output.airflow_env["AIRFLOW__CORE__AUTH_MANAGER"] == "enterprise_utils.auth_manager.BedrockFabAuthManager"
    error_message = "multi-team needs the team-aware FAB auth manager subclass"
  }

  assert {
    condition     = output.roles_mapping["cccccccc-0000-0000-0000-000000000000"] == ["lion_dev_user"]
    error_message = "lion group must map only to lion tenant roles"
  }

  assert {
    condition     = toset(output.roles_mapping["bbbbbbbb-0000-0000-0000-000000000000"]) == toset(["mvis_dev_user", "mvis_intg_user", "mvis_uat_user"])
    error_message = "mvis group must map to all mvis tenant roles"
  }

  assert {
    condition     = output.roles_mapping["aaaaaaaa-0000-0000-0000-000000000000"] == ["Admin"]
    error_message = "admin group must map to Admin"
  }

  assert {
    condition = toset(keys(output.objects.workloads)) == toset([
      "Deployment/airflow-api-server", "Service/airflow-api-server", "PodDisruptionBudget/airflow-api-server", "Ingress/airflow-api-server",
      "Deployment/airflow-scheduler",
      "Service/airflow-redis", "StatefulSet/airflow-redis", "Deployment/airflow-celery-worker-workernodepool1",
      "Deployment/airflow-dag-processor-lion-dev", "Deployment/airflow-dag-processor-mvis-dev", "Deployment/airflow-dag-processor-mvis-uat", "Deployment/airflow-dag-processor-mvis-intg",
      "Deployment/airflow-triggerer-lion-dev", "Deployment/airflow-triggerer-mvis-dev", "Deployment/airflow-triggerer-mvis-uat", "Deployment/airflow-triggerer-mvis-intg",
    ])
    error_message = "unexpected workload set: ${jsonencode(keys(output.objects.workloads))}"
  }

  assert {
    condition = (
      output.objects.workloads["Deployment/airflow-dag-processor-lion-dev"].spec.template.spec.serviceAccountName == "airflow-lion-dev" &&
      output.objects.workloads["Deployment/airflow-dag-processor-lion-dev"].spec.template.spec.containers[0].args == ["dag-processor", "--bundle-name", "lion_dev"] &&
      output.objects.workloads["Deployment/airflow-triggerer-mvis-uat"].spec.template.spec.containers[0].args == ["triggerer", "--team-name", "mvis_uat"]
    )
    error_message = "tenant components must run as the tenant SA and be scoped to the tenant"
  }

  assert {
    condition     = output.objects.base["ServiceAccount/airflow-mvis-intg"].metadata.annotations["azure.workload.identity/client-id"] == "m-intg"
    error_message = "tenant SA must be federated to the identity passed for that tenant (its team's)"
  }

  assert {
    condition     = length(output.objects.base["SecretProviderClass/airflow-platform-secrets"].spec.secretObjects[0].data) == 8
    error_message = "SecretProviderClass must sync all eight platform secrets"
  }

  assert {
    condition = (
      strcontains(output.objects.base["SecretProviderClass/airflow-platform-secrets"].spec.parameters.objects, "objectAlias: api_password_lion") &&
      !strcontains(jsonencode(output.objects.base["SecretProviderClass/airflow-platform-secrets"].spec.secretObjects), "api_password")
    )
    error_message = "API passwords must be CSI-mounted as files but never synced into the Kubernetes Secret"
  }

  # --- Celery, Redis, node pools ------------------------------------------------------

  assert {
    condition = (
      output.objects.workloads["Deployment/airflow-celery-worker-workernodepool1"].spec.replicas == 2 &&
      output.objects.workloads["Deployment/airflow-celery-worker-workernodepool1"].spec.template.spec.serviceAccountName == "airflow-celery" &&
      output.objects.workloads["Deployment/airflow-celery-worker-workernodepool1"].spec.template.spec.containers[0].args == ["celery", "worker", "--queues", "workernodepool1"] &&
      output.objects.workloads["Deployment/airflow-celery-worker-workernodepool1"].spec.template.spec.nodeSelector["kubernetes.azure.com/agentpool"] == "workernodepool1"
    )
    error_message = "one shared Celery worker per pool with celery_replicas > 0, consuming the pool queue, as the celery SA"
  }

  assert {
    condition = !anytrue([
      for e in output.objects.workloads["Deployment/airflow-celery-worker-workernodepool1"].spec.template.spec.containers[0].env :
      contains(["AIRFLOW__DATABASE__SQL_ALCHEMY_CONN", "AIRFLOW__CORE__FERNET_KEY", "AIRFLOW__API_AUTH__JWT_SECRET"], e.name)
    ])
    error_message = "shared Celery workers must not hold metadata-DB credentials, the Fernet key or the JWT secret"
  }

  assert {
    condition     = output.objects.base["ServiceAccount/airflow-celery"].metadata.annotations["azure.workload.identity/client-id"] == "44444444-4444-4444-4444-444444444444"
    error_message = "celery SA must be federated to the celery identity"
  }

  assert {
    condition = alltrue([for t in ["LION_DEV", "MVIS_DEV", "MVIS_UAT", "MVIS_INTG"] :
      contains([for e in output.objects.workloads["Deployment/airflow-scheduler"].spec.template.spec.containers[0].env : e.name], "AIRFLOW__${t}___CELERY__BROKER_URL") &&
      contains([for e in output.objects.workloads["Deployment/airflow-scheduler"].spec.template.spec.containers[0].env : e.name], "AIRFLOW__${t}___CELERY__RESULT_BACKEND") &&
      output.airflow_env["AIRFLOW__${t}___OPERATORS__DEFAULT_QUEUE"] == "workernodepool1"
    ])
    error_message = "team-scoped Celery config does not fall back to global, so every team needs broker, result backend and default queue"
  }

  assert {
    condition     = output.airflow_env["AIRFLOW__OPERATORS__DEFAULT_QUEUE"] == "workernodepool1"
    error_message = "global default queue must be the default worker pool"
  }

  assert {
    condition = (
      jsondecode(output.files["nodepools.json"]).default == "workernodepool1" &&
      toset(keys(jsondecode(output.files["nodepools.json"]).pools)) == toset(["workernodepool1", "workernodepool2"]) &&
      jsondecode(output.files["nodepools.json"]).pools.workernodepool2.tolerations == [{ key = "workload", operator = "Equal", value = "big", effect = "NoSchedule" }]
    )
    error_message = "nodepools.json must list the worker pools, the default and their tolerations"
  }

  assert {
    condition = alltrue([for k in ["Deployment/airflow-scheduler", "Deployment/airflow-api-server", "Deployment/airflow-dag-processor-lion-dev", "Deployment/airflow-triggerer-mvis-uat", "StatefulSet/airflow-redis"] :
    output.objects.workloads[k].spec.template.spec.nodeSelector["kubernetes.azure.com/agentpool"] == "corepool"])
    error_message = "core components and Redis must run on the core node pool"
  }

  assert {
    condition     = strcontains(output.pod_templates["lion_dev.yaml"], "kubernetes.azure.com/agentpool: \"workernodepool1\"")
    error_message = "task pods must default to the first worker pool"
  }

  assert {
    condition = (
      output.objects.base["NetworkPolicy/allow-redis"].spec.podSelector.matchLabels["app.kubernetes.io/component"] == "redis" &&
      length(output.objects.base["NetworkPolicy/allow-redis"].spec.ingress[0].from) == 2
    )
    error_message = "only the scheduler and Celery workers may reach Redis"
  }

  assert {
    condition = (
      jsondecode(output.files["tenants.json"]).mvis_dev.notifications.ms_teams_webhook == true &&
      !strcontains(output.files["tenants.json"], "vault")
    )
    error_message = "tenants.json carries notification flags and no vault references"
  }

  assert {
    condition     = length(keys(output.objects.migrate)) == 1 && startswith(keys(output.objects.migrate)[0], "Job/airflow-migrate-")
    error_message = "exactly one migrate Job expected"
  }

  assert {
    condition     = output.namespace.metadata.labels["pod-security.kubernetes.io/enforce"] == "restricted"
    error_message = "namespace must enforce the restricted Pod Security Standard"
  }

  assert {
    condition     = strcontains(output.files["webserver_config.py"], "\"lion_dev_user\"") && strcontains(output.files["webserver_config.py"], "AUTH_OAUTH_ROLE_KEYS")
    error_message = "webserver_config.py must embed the roles mapping"
  }
}
