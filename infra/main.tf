data "azurerm_key_vault" "platform" {
  name                = provider::azurerm::parse_resource_id(var.platform_key_vault_id)["resource_name"]
  resource_group_name = provider::azurerm::parse_resource_id(var.platform_key_vault_id)["resource_group_name"]
}

module "entra" {
  source = "./modules/entra"

  stage                       = var.stage
  stage_title                 = local.stage_title
  teams                       = { for k, t in local.teams : k => { owners = t.owners } }
  platform_admin_mails        = local.platform_admin_mails
  aks_deployment_sp_object_id = var.aks_deployment_sp_object_id
  airflow_hostname            = var.airflow_hostname
  platform_key_vault_id       = var.platform_key_vault_id

  depends_on = [terraform_data.registry_validation]
}

module "storage" {
  source = "./modules/storage"

  stage_short                   = local.stage_short
  name_suffix                   = var.name_suffix
  resource_group_name           = var.resource_group_name
  location                      = var.location
  tenants                       = local.tenants
  private_endpoint_subnet_id    = var.private_endpoint_subnet_id
  private_dns_zone_ids          = { blob = var.private_dns_zone_ids.blob, dfs = var.private_dns_zone_ids.dfs }
  terraform_principal_object_id = module.entra.terraform_principal_object_id
  tags                          = local.tags
}

module "postgres" {
  source = "./modules/postgres"

  stage                 = var.stage
  server_fqdn           = data.azurerm_postgresql_flexible_server.this.fqdn
  database_name         = "airflow_${var.stage}"
  role_name             = "airflow_${var.stage}"
  platform_key_vault_id = var.platform_key_vault_id
}

module "identity" {
  source = "./modules/identity"

  stage                 = var.stage
  namespace             = local.namespace
  resource_group_name   = var.resource_group_name
  location              = var.location
  aks_oidc_issuer_url   = data.azurerm_kubernetes_cluster.aks.oidc_issuer_url
  tenants               = { for k, t in local.tenants : k => { team = t.team, env = t.env, k8s_name = t.k8s_name } }
  teams                 = { for k, t in local.teams : k => { repo = t.repo } }
  container_ids         = module.storage.container_ids
  platform_key_vault_id = var.platform_key_vault_id
  app_configuration_id  = var.app_configuration_id
  gitlab_oidc_issuer    = var.gitlab_oidc_issuer
  gitlab_oidc_audience  = var.gitlab_oidc_audience
  ci_branch             = local.stage_branch
  tags                  = local.tags
}

module "team_keyvault" {
  source = "./modules/team_keyvault"

  stage_short                = local.stage_short
  name_suffix                = var.name_suffix
  resource_group_name        = var.resource_group_name
  location                   = var.location
  tenant_id                  = module.entra.tenant_id
  teams                      = local.teams
  team_group_object_ids      = module.entra.team_group_object_ids
  tenant_principal_ids       = { for k, v in module.identity.tenants : k => v.principal_id }
  platform_principal_id      = module.identity.platform.principal_id
  private_endpoint_subnet_id = var.private_endpoint_subnet_id
  vault_private_dns_zone_id  = var.private_dns_zone_ids.vault
  tags                       = local.tags
}

module "airflow_k8s" {
  source = "./modules/airflow_k8s"

  manifests_dir = "${path.root}/../manifests"
  stage         = var.stage
  namespace     = local.namespace
  image         = var.airflow_image

  entra = {
    tenant_id             = module.entra.tenant_id
    client_id             = module.entra.client_id
    admin_group_object_id = module.entra.admin_group_object_id
    team_group_object_ids = module.entra.team_group_object_ids
  }

  platform_identity_client_id = module.identity.platform.client_id
  platform_key_vault_name     = data.azurerm_key_vault.platform.name
  platform_secret_names       = local.platform_secret_names
  smtp                        = var.smtp

  tenants = {
    for k, t in local.tenants : k => {
      team               = t.team
      env                = t.env
      k8s_name           = t.k8s_name
      identity_client_id = module.identity.tenants[k].client_id
      team_vault_uri     = module.team_keyvault.vault_uris[t.team]
      notifications      = t.notifications
    }
  }

  storage = {
    dags_blob_endpoint    = module.storage.blob_endpoints["dags"]
    logs_blob_endpoint    = module.storage.blob_endpoints["logs"]
    dags_container        = module.storage.container_names["dags"]
    team_config_container = module.storage.container_names["team_config"]
    logs_container        = module.storage.container_names["logs"]
    scratch_container     = module.storage.container_names["scratch"]
  }

  ingress = {
    hostname             = var.airflow_hostname
    class_name           = var.ingress_class_name
    controller_namespace = var.ingress_namespace
    tls_secret_name      = var.tls_secret_name
  }

  krb5_conf           = var.krb5_conf
  component_resources = var.component_resources

  # Identities and role assignments must exist before pods try to use them.
  depends_on = [module.identity, module.team_keyvault, module.postgres]
}
