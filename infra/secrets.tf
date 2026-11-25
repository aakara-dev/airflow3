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

locals {
  # Fernet needs URL-safe base64 of 32 bytes; random_bytes emits standard base64.
  fernet_key = replace(replace(random_bytes.fernet_key.base64, "+", "-"), "/", "_")

  platform_secret_names = {
    sql_alchemy_conn    = module.postgres.sql_alchemy_conn_kv_name
    oauth_client_secret = module.entra.oauth_client_secret_kv_name
    fernet_key          = azurerm_key_vault_secret.fernet_key.name
    jwt_secret          = azurerm_key_vault_secret.jwt_secret.name
    api_secret_key      = azurerm_key_vault_secret.api_secret_key.name
  }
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
