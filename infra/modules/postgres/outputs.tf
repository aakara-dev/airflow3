output "database_name" {
  description = "Metadata database name."
  value       = postgresql_database.airflow.name
}

output "sql_alchemy_conn_kv_name" {
  description = "Platform Key Vault secret name holding the SQLAlchemy URI."
  value       = azurerm_key_vault_secret.sql_alchemy_conn.name
}
