output "team_group_object_ids" {
  description = "Entra group object ID per team (Bedrock3-{Stage}-{team})."
  value       = { for k, g in azuread_group.team : k => g.object_id }
}

output "admin_group_object_id" {
  description = "Object ID of Bedrock3-{Stage}-Admins."
  value       = azuread_group.admins.object_id
}

output "client_id" {
  description = "Client ID of the Airflow OIDC application."
  value       = azuread_application.airflow.client_id
}

output "tenant_id" {
  description = "Entra tenant ID."
  value       = data.azuread_client_config.current.tenant_id
}

output "terraform_principal_object_id" {
  description = "Object ID of the principal running Terraform."
  value       = data.azuread_client_config.current.object_id
}

output "oauth_client_secret_kv_name" {
  description = "Name of the platform Key Vault secret holding the OAuth client secret."
  value       = azurerm_key_vault_secret.oauth_client_secret.name
}
