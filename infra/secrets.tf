# Airflow platform secrets, generated once per stage and stored in the existing
# platform Key Vault. Pods receive them through the Key Vault CSI driver.

resource "random_bytes" "fernet_key" {
  length = 32
}

resource "random_password" "jwt_secret" {
  length  = 64
  special = false
}

resource "random_password" "api_secret_key" {
  length  = 64
  special = false
}

# Celery broker (in-cluster Redis). URL-safe so it can sit inside redis:// URLs.
resource "random_password" "redis" {
  length  = 48
  special = false
}

# Per-team Airflow API user "{team}_api" (Connections/Variables/Pools of the
# team's own tenants only; see enterprise_utils.auth_manager).
resource "random_password" "api_password" {
  for_each = local.teams

  length  = 48
  special = false
}

locals {
  # Fernet needs URL-safe base64 of 32 bytes; random_bytes emits standard base64.
  fernet_key = replace(replace(random_bytes.fernet_key.base64, "+", "-"), "/", "_")

  platform_secret_names = {
    sql_alchemy_conn    = module.postgres.sql_alchemy_conn_kv_name
    oauth_client_secret = module.entra.oauth_client_secret_kv_name
    fernet_key          = azurerm_key_vault_secret.fernet_key.name
    jwt_secret          = azurerm_key_vault_secret.jwt_secret.name
    api_secret_key      = azurerm_key_vault_secret.api_secret_key.name
    redis_password      = azurerm_key_vault_secret.redis_password.name
    celery_broker_url   = azurerm_key_vault_secret.celery_broker_url.name
    celery_result_url   = azurerm_key_vault_secret.celery_result_url.name
  }

  redis_url = "redis://:${random_password.redis.result}@airflow-redis.${local.namespace}.svc.cluster.local:6379"
}

resource "azurerm_key_vault_secret" "fernet_key" {
  name         = "airflow-${var.stage}-fernet-key"
  value        = local.fernet_key
  key_vault_id = var.platform_key_vault_id
  content_type = "Airflow Fernet key"
}

resource "azurerm_key_vault_secret" "jwt_secret" {
  name         = "airflow-${var.stage}-jwt-secret"
  value        = random_password.jwt_secret.result
  key_vault_id = var.platform_key_vault_id
  content_type = "Airflow [api_auth] jwt_secret"
}

resource "azurerm_key_vault_secret" "api_secret_key" {
  name         = "airflow-${var.stage}-api-secret-key"
  value        = random_password.api_secret_key.result
  key_vault_id = var.platform_key_vault_id
  content_type = "Airflow [api] secret_key"
}

resource "azurerm_key_vault_secret" "redis_password" {
  name         = "airflow-${var.stage}-redis-password"
  value        = random_password.redis.result
  key_vault_id = var.platform_key_vault_id
  content_type = "Celery broker (Redis) password"
}

resource "azurerm_key_vault_secret" "celery_broker_url" {
  name         = "airflow-${var.stage}-celery-broker-url"
  value        = "${local.redis_url}/0"
  key_vault_id = var.platform_key_vault_id
  content_type = "Airflow [celery] broker_url"
}

# Result backend on Redis too, so shared Celery workers hold no metadata-DB credentials.
resource "azurerm_key_vault_secret" "celery_result_url" {
  name         = "airflow-${var.stage}-celery-result-backend"
  value        = "${local.redis_url}/1"
  key_vault_id = var.platform_key_vault_id
  content_type = "Airflow [celery] result_backend"
}

resource "azurerm_key_vault_secret" "api_password" {
  for_each = local.teams

  name         = "airflow-${var.stage}-${each.key}-api-password"
  value        = random_password.api_password[each.key].result
  key_vault_id = var.platform_key_vault_id
  content_type = "Airflow API user ${each.key}_api"
}

# The team's CI identity may read its own API password and nothing else in the vault.
resource "azurerm_role_assignment" "ci_api_password" {
  for_each = local.teams

  scope                = azurerm_key_vault_secret.api_password[each.key].resource_versionless_id
  role_definition_name = "Key Vault Secrets User"
  principal_id         = module.identity.ci_principal_ids[each.key]
  principal_type       = "ServicePrincipal"
}
