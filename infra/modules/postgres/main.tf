# Dedicated metadata database and login role on the existing Flexible Server.
# The provider (configured in the root) connects as the server admin from a
# runner inside the VNet.

resource "random_password" "airflow" {
  length  = 40
  special = false # keeps the SQLAlchemy URI free of characters that need escaping
}

resource "postgresql_role" "airflow" {
  name     = var.role_name
  login    = true
  password = random_password.airflow.result
}

resource "postgresql_database" "airflow" {
  name              = var.database_name
  owner             = postgresql_role.airflow.name
  encoding          = "UTF8"
  lc_collate        = "en_US.utf8"
  lc_ctype          = "en_US.utf8"
  connection_limit  = -1
  allow_connections = true
}

resource "azurerm_key_vault_secret" "sql_alchemy_conn" {
  name         = "airflow-${var.stage}-sql-alchemy-conn"
  value        = "postgresql+psycopg2://${postgresql_role.airflow.name}:${random_password.airflow.result}@${var.server_fqdn}:5432/${postgresql_database.airflow.name}?sslmode=require"
  key_vault_id = var.platform_key_vault_id
  content_type = "SQLAlchemy URI for the Airflow ${var.stage} metadata database"
}
