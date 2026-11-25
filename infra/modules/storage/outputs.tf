output "account_ids" {
  description = "Storage account IDs keyed dags | logs."
  value       = { for k, a in azurerm_storage_account.this : k => a.id }
}

output "account_names" {
  description = "Storage account names keyed dags | logs."
  value       = { for k, a in azurerm_storage_account.this : k => a.name }
}

output "blob_endpoints" {
  description = "Primary blob endpoints keyed dags | logs."
  value       = { for k, a in azurerm_storage_account.this : k => a.primary_blob_endpoint }
}

output "container_ids" {
  description = "Container resource IDs (role-assignment scopes) keyed dags | team_config | logs | scratch."
  value       = { for k, c in azurerm_storage_container.this : k => c.id }
}

output "container_names" {
  description = "Container names keyed dags | team_config | logs | scratch."
  value       = { for k, c in azurerm_storage_container.this : k => c.name }
}
