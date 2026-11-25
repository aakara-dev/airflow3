output "platform" {
  description = "Platform identity client/principal IDs."
  value = {
    client_id    = azurerm_user_assigned_identity.platform.client_id
    principal_id = azurerm_user_assigned_identity.platform.principal_id
  }
}

output "tenants" {
  description = "Per-tenant identity client/principal IDs."
  value = {
    for k, i in azurerm_user_assigned_identity.tenant : k => {
      client_id    = i.client_id
      principal_id = i.principal_id
    }
  }
}

output "ci" {
  description = "Per-team CI identity client IDs (set as AZURE_CLIENT_ID in the team pipeline)."
  value       = { for k, i in azurerm_user_assigned_identity.ci : k => i.client_id }
}
