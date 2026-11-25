output "tenants" {
  description = "Tenants provisioned in this stage."
  value       = sort(keys(local.tenants))
}

output "airflow_url" {
  description = "Airflow UI / API base URL."
  value       = "https://${var.airflow_hostname}/"
}

output "entra_groups" {
  description = "Entra group object IDs per team."
  value       = module.entra.team_group_object_ids
}

output "team_ci" {
  description = "Values each team pipeline needs (non-secret): AZURE_CLIENT_ID, storage target, API user and where its password lives."
  value = {
    for team, t in local.teams : team => {
      azure_client_id            = module.identity.ci[team]
      azure_tenant_id            = module.entra.tenant_id
      dags_account               = module.storage.account_names["dags"]
      dags_container             = module.storage.container_names["dags"]
      tenants                    = [for e in t.stage_envs : "${team}_${e}"]
      airflow_api_url            = "https://${var.airflow_hostname}/"
      airflow_api_user           = "${team}_api"
      api_password_key_vault     = data.azurerm_key_vault.platform.name
      api_password_secret_name   = azurerm_key_vault_secret.api_password[team].name
      runtime_identity_client_id = module.identity.teams[team].client_id
      branch                     = local.stage_branch
    }
  }
}
