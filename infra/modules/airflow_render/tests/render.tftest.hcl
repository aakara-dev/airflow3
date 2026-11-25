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
  platform_key_vault_name     = "kv-platform"
  platform_secret_names = {
    sql_alchemy_conn    = "airflow-nonprod-sql-alchemy-conn"
    oauth_client_secret = "airflow-nonprod-oauth-client-secret"
    fernet_key          = "airflow-nonprod-fernet-key"
    jwt_secret          = "airflow-nonprod-jwt-secret"
    api_secret_key      = "airflow-nonprod-api-secret-key"
  }

  tenants = {
    mvis_dev  = { team = "mvis", env = "dev", k8s_name = "mvis-dev", identity_client_id = "m-dev", team_vault_uri = "https://kvb3nmvis01.vault.azure.net/", notifications = { ms_teams_webhook_kv_secret = "mvis-teams-webhook", email_recipients = ["mvis-alerts@company.com"] } }
    mvis_uat  = { team = "mvis", env = "uat", k8s_name = "mvis-uat", identity_client_id = "m-uat", team_vault_uri = "https://kvb3nmvis01.vault.azure.net/", notifications = { ms_teams_webhook_kv_secret = "mvis-teams-webhook", email_recipients = ["mvis-alerts@company.com"] } }
    mvis_intg = { team = "mvis", env = "intg", k8s_name = "mvis-intg", identity_client_id = "m-intg", team_vault_uri = "https://kvb3nmvis01.vault.azure.net/", notifications = { ms_teams_webhook_kv_secret = "mvis-teams-webhook", email_recipients = ["mvis-alerts@company.com"] } }
    lion_dev  = { team = "lion", env = "dev", k8s_name = "lion-dev", identity_client_id = "l-dev", team_vault_uri = "https://kvb3nlion01.vault.azure.net/", notifications = { ms_teams_webhook_kv_secret = null, email_recipients = [] } }
  }

  storage = {
    dags_blob_endpoint    = "https://stb3ndags01.blob.core.windows.net/"
    logs_blob_endpoint    = "https://stb3nlogs01.blob.core.windows.net/"
    dags_container        = "dags"
    team_config_container = "team-config"
    logs_container        = "logs"
    scratch_container     = "scratch"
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
  }
}

run "renders_multi_tenant_wiring" {
  command = plan

  assert {
    condition     = output.executor == "KubernetesExecutor;lion_dev=KubernetesExecutor;mvis_dev=KubernetesExecutor;mvis_intg=KubernetesExecutor;mvis_uat=KubernetesExecutor"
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
      "Deployment/airflow-scheduler", "CronJob/airflow-config-sync",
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
    error_message = "tenant SA must be federated to the tenant identity"
  }

  assert {
    condition     = length(output.objects.base["SecretProviderClass/airflow-platform-secrets"].spec.secretObjects[0].data) == 5
    error_message = "SecretProviderClass must expose all five platform secrets"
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
