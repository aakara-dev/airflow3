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
  description = "Values each team pipeline needs (non-secret): AZURE_CLIENT_ID, storage targets, tenant list."
  value = {
    for team, t in local.teams : team => {
      azure_client_id       = module.identity.ci[team]
      azure_tenant_id       = module.entra.tenant_id
      dags_account          = module.storage.account_names["dags"]
      dags_container        = module.storage.container_names["dags"]
      team_config_container = module.storage.container_names["team_config"]
      tenants               = [for e in t.stage_envs : "${team}_${e}"]
      key_vault             = module.team_keyvault.vault_names[team]
      branch                = local.stage_branch
    }
  }
}
