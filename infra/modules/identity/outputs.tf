output "platform" {
  description = "Platform identity client/principal IDs."
  value = {
    client_id    = azurerm_user_assigned_identity.platform.client_id
    principal_id = azurerm_user_assigned_identity.platform.principal_id
  }
}

output "teams" {
  description = "Per-team runtime identity client/principal IDs."
  value = {
    for k, i in azurerm_user_assigned_identity.team : k => {
      client_id    = i.client_id
      principal_id = i.principal_id
    }
  }
}

output "tenants" {
  description = "Runtime identity client ID per tenant (its team's identity)."
  value = {
    for k, t in var.tenants : k => {
      client_id = azurerm_user_assigned_identity.team[t.team].client_id
    }
  }
}

output "celery" {
  description = "Shared Celery worker identity client/principal IDs."
  value = {
    client_id    = azurerm_user_assigned_identity.celery.client_id
    principal_id = azurerm_user_assigned_identity.celery.principal_id
  }
}

output "ci" {
  description = "Per-team CI identity client IDs (set as AZURE_CLIENT_ID in the team pipeline)."
  value       = { for k, i in azurerm_user_assigned_identity.ci : k => i.client_id }
}

output "ci_principal_ids" {
  description = "Per-team CI identity principal IDs (for role assignments outside this module)."
  value       = { for k, i in azurerm_user_assigned_identity.ci : k => i.principal_id }
}
