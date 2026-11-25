# Workload identities for the Airflow platform, each tenant, and each team's CI.
# Blob access for tenants and CI is restricted to "{tenant}/" with ABAC
# conditions, so one container can serve every tenant without cross-reads.

locals {
  blob_action = "Microsoft.Storage/storageAccounts/blobServices/containers/blobs"

  # Read + list limited to a prefix. List requests carry no blob path, so they
  # are matched on the request's prefix parameter instead.
  abac_read = <<-EOT
    (
     (
      !(ActionMatches{'${local.blob_action}/read'} AND NOT SubOperationMatches{'Blob.List'})
     )
     OR
     (
      @Resource[${local.blob_action}:path] StringStartsWith '%[1]s/'
     )
    )
    AND
    (
     (
      !(ActionMatches{'${local.blob_action}/read'} AND SubOperationMatches{'Blob.List'})
     )
     OR
     (
      @Request[${local.blob_action}:prefix] StringStartsWith '%[1]s/'
     )
    )
  EOT

  abac_read_write = <<-EOT
    (
     (
      !(ActionMatches{'${local.blob_action}/read'} AND NOT SubOperationMatches{'Blob.List'})
      AND !(ActionMatches{'${local.blob_action}/write'})
      AND !(ActionMatches{'${local.blob_action}/delete'})
      AND !(ActionMatches{'${local.blob_action}/add/action'})
      AND !(ActionMatches{'${local.blob_action}/move/action'})
     )
     OR
     (
      @Resource[${local.blob_action}:path] StringStartsWith '%[1]s/'
     )
    )
    AND
    (
     (
      !(ActionMatches{'${local.blob_action}/read'} AND SubOperationMatches{'Blob.List'})
     )
     OR
     (
      @Request[${local.blob_action}:prefix] StringStartsWith '%[1]s/'
     )
    )
  EOT

  # tenant x container grants for tenant workload identities
  tenant_grants = merge([
    for t, _ in var.tenants : {
      "${t}-dags"    = { tenant = t, container = "dags", role = "Storage Blob Data Reader", condition = format(local.abac_read, t) }
      "${t}-logs"    = { tenant = t, container = "logs", role = "Storage Blob Data Contributor", condition = format(local.abac_read_write, t) }
      "${t}-scratch" = { tenant = t, container = "scratch", role = "Storage Blob Data Contributor", condition = format(local.abac_read_write, t) }
    }
  ]...)

  # team CI identities write DAGs and declarative config for their own tenants only
  ci_grants = merge([
    for t, v in var.tenants : {
      "${t}-dags"        = { team = v.team, tenant = t, container = "dags" }
      "${t}-team_config" = { team = v.team, tenant = t, container = "team_config" }
    }
  ]...)
}

# --- Platform (scheduler, api-server, migrate/config-sync jobs) ----------------

resource "azurerm_user_assigned_identity" "platform" {
  name                = "id-b3-${var.stage}-platform"
  resource_group_name = var.resource_group_name
  location            = var.location
  tags                = var.tags
}

resource "azurerm_federated_identity_credential" "platform" {
  name                      = "aks-${var.namespace}-airflow-platform"
  user_assigned_identity_id = azurerm_user_assigned_identity.platform.id
  audience                  = ["api://AzureADTokenExchange"]
  issuer                    = var.aks_oidc_issuer_url
  subject                   = "system:serviceaccount:${var.namespace}:airflow-platform"
}

resource "azurerm_role_assignment" "platform_kv" {
  scope                = var.platform_key_vault_id
  role_definition_name = "Key Vault Secrets User"
  principal_id         = azurerm_user_assigned_identity.platform.principal_id
  principal_type       = "ServicePrincipal"
}

resource "azurerm_role_assignment" "platform_blob" {
  for_each = toset(["logs", "team_config"])

  scope                = var.container_ids[each.key]
  role_definition_name = "Storage Blob Data Reader"
  principal_id         = azurerm_user_assigned_identity.platform.principal_id
  principal_type       = "ServicePrincipal"
}

# --- Tenants (dag-processor, triggerer, task pods) -----------------------------

resource "azurerm_user_assigned_identity" "tenant" {
  for_each = var.tenants

  name                = "id-b3-${var.stage}-${each.value.k8s_name}"
  resource_group_name = var.resource_group_name
  location            = var.location
  tags                = merge(var.tags, { tenant = each.key })
}

resource "azurerm_federated_identity_credential" "tenant" {
  for_each = var.tenants

  name                      = "aks-${var.namespace}-airflow-${each.value.k8s_name}"
  user_assigned_identity_id = azurerm_user_assigned_identity.tenant[each.key].id
  audience                  = ["api://AzureADTokenExchange"]
  issuer                    = var.aks_oidc_issuer_url
  subject                   = "system:serviceaccount:${var.namespace}:airflow-${each.value.k8s_name}"
}

resource "azurerm_role_assignment" "tenant_blob" {
  for_each = local.tenant_grants

  scope                = var.container_ids[each.value.container]
  role_definition_name = each.value.role
  principal_id         = azurerm_user_assigned_identity.tenant[each.value.tenant].principal_id
  principal_type       = "ServicePrincipal"
  condition            = each.value.condition
  condition_version    = "2.0"
}

resource "azurerm_role_assignment" "tenant_appconfig" {
  for_each = var.app_configuration_id == null ? {} : var.tenants

  scope                = var.app_configuration_id
  role_definition_name = "App Configuration Data Reader"
  principal_id         = azurerm_user_assigned_identity.tenant[each.key].principal_id
  principal_type       = "ServicePrincipal"
}

# --- Team CI (GitLab OIDC) ------------------------------------------------------

resource "azurerm_user_assigned_identity" "ci" {
  for_each = var.teams

  name                = "id-b3-${var.stage}-${each.key}-ci"
  resource_group_name = var.resource_group_name
  location            = var.location
  tags                = merge(var.tags, { team = each.key })
}

resource "azurerm_federated_identity_credential" "ci" {
  for_each = var.teams

  name                      = "gitlab-${replace(each.value.repo, "/", "-")}-${var.ci_branch}"
  user_assigned_identity_id = azurerm_user_assigned_identity.ci[each.key].id
  audience                  = [var.gitlab_oidc_audience]
  issuer                    = var.gitlab_oidc_issuer
  # Only pipelines on the stage branch of the team's own project can assume it.
  subject = "project_path:${each.value.repo}:ref_type:branch:ref:${var.ci_branch}"
}

resource "azurerm_role_assignment" "ci_blob" {
  for_each = local.ci_grants

  scope                = var.container_ids[each.value.container]
  role_definition_name = "Storage Blob Data Contributor"
  principal_id         = azurerm_user_assigned_identity.ci[each.value.team].principal_id
  principal_type       = "ServicePrincipal"
  condition            = format(local.abac_read_write, each.value.tenant)
  condition_version    = "2.0"
}
