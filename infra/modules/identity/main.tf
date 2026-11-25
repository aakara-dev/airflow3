# Workload identities for the Airflow platform, each team (runtime), each team's
# CI, and the shared Celery workers. Blob access for team runtime and CI
# identities is restricted to the team's "{tenant}/" prefixes with ABAC
# conditions, so one container serves every team without cross-team reads.
#
# A team's envs in this stage (lion_dev, lion_uat, ...) share one runtime
# identity: each tenant keeps its own Kubernetes service account, all federated
# to the team identity. Azure keeps one role assignment per principal, role and
# scope, so each grant is one assignment whose condition ORs the team's prefixes.

locals {
  blob_action = "Microsoft.Storage/storageAccounts/blobServices/containers/blobs"

  # %[1]s = OR-chain of path matches, %[2]s = OR-chain of list-prefix matches.
  # Read + list limited to prefixes. List requests carry no blob path, so they
  # are matched on the request's prefix parameter instead.
  abac_read = <<-EOT
    (
     (
      !(ActionMatches{'${local.blob_action}/read'} AND NOT SubOperationMatches{'Blob.List'})
     )
     OR
     (
      %[1]s
     )
    )
    AND
    (
     (
      !(ActionMatches{'${local.blob_action}/read'} AND SubOperationMatches{'Blob.List'})
     )
     OR
     (
      %[2]s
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
      %[1]s
     )
    )
    AND
    (
     (
      !(ActionMatches{'${local.blob_action}/read'} AND SubOperationMatches{'Blob.List'})
     )
     OR
     (
      %[2]s
     )
    )
  EOT

  team_tenants = {
    for team, _ in var.teams : team => sort([for t, v in var.tenants : t if v.team == team])
  }

  # Per team: [path condition, list-prefix condition] over all of its tenants.
  team_prefix_conditions = {
    for team, tenants in local.team_tenants : team => [
      join(" OR ", [for t in tenants : "@Resource[${local.blob_action}:path] StringStartsWith '${t}/'"]),
      join(" OR ", [for t in tenants : "@Request[${local.blob_action}:prefix] StringStartsWith '${t}/'"]),
    ]
  }

  # team x container grants for team runtime identities
  team_grants = merge([
    for team, c in local.team_prefix_conditions : {
      "${team}-dags"    = { team = team, container = "dags", role = "Storage Blob Data Reader", condition = format(local.abac_read, c[0], c[1]) }
      "${team}-logs"    = { team = team, container = "logs", role = "Storage Blob Data Contributor", condition = format(local.abac_read_write, c[0], c[1]) }
      "${team}-scratch" = { team = team, container = "scratch", role = "Storage Blob Data Contributor", condition = format(local.abac_read_write, c[0], c[1]) }
    }
  ]...)
}

# --- Platform (scheduler, api-server, migrate job) -------------------------------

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
  for_each = toset(["logs"])

  scope                = var.container_ids[each.key]
  role_definition_name = "Storage Blob Data Reader"
  principal_id         = azurerm_user_assigned_identity.platform.principal_id
  principal_type       = "ServicePrincipal"
}

# --- Teams (dag-processor, triggerer, KubernetesExecutor task pods) ---------------

resource "azurerm_user_assigned_identity" "team" {
  for_each = var.teams

  name                = "id-b3-${var.stage}-${each.key}"
  resource_group_name = var.resource_group_name
  location            = var.location
  tags                = merge(var.tags, { team = each.key })
}

# One credential per tenant service account (max 20 per identity; a team has at most 4 envs).
resource "azurerm_federated_identity_credential" "tenant" {
  for_each = var.tenants

  name                      = "aks-${var.namespace}-airflow-${each.value.k8s_name}"
  user_assigned_identity_id = azurerm_user_assigned_identity.team[each.value.team].id
  audience                  = ["api://AzureADTokenExchange"]
  issuer                    = var.aks_oidc_issuer_url
  subject                   = "system:serviceaccount:${var.namespace}:airflow-${each.value.k8s_name}"
}

resource "azurerm_role_assignment" "team_blob" {
  for_each = local.team_grants

  scope                = var.container_ids[each.value.container]
  role_definition_name = each.value.role
  principal_id         = azurerm_user_assigned_identity.team[each.value.team].principal_id
  principal_type       = "ServicePrincipal"
  condition            = each.value.condition
  condition_version    = "2.0"
}

resource "azurerm_role_assignment" "team_appconfig" {
  for_each = var.app_configuration_id == null ? {} : var.teams

  scope                = var.app_configuration_id
  role_definition_name = "App Configuration Data Reader"
  principal_id         = azurerm_user_assigned_identity.team[each.key].principal_id
  principal_type       = "ServicePrincipal"
}

# --- Shared Celery workers (light tasks of every team) -----------------------------
# Celery workers are long-running and serve every team's queue, so this identity
# reads all DAG prefixes and writes all task logs. It has no access to scratch.

resource "azurerm_user_assigned_identity" "celery" {
  name                = "id-b3-${var.stage}-celery"
  resource_group_name = var.resource_group_name
  location            = var.location
  tags                = var.tags
}

resource "azurerm_federated_identity_credential" "celery" {
  name                      = "aks-${var.namespace}-airflow-celery"
  user_assigned_identity_id = azurerm_user_assigned_identity.celery.id
  audience                  = ["api://AzureADTokenExchange"]
  issuer                    = var.aks_oidc_issuer_url
  subject                   = "system:serviceaccount:${var.namespace}:airflow-celery"
}

resource "azurerm_role_assignment" "celery_blob" {
  for_each = {
    dags = "Storage Blob Data Reader"
    logs = "Storage Blob Data Contributor"
  }

  scope                = var.container_ids[each.key]
  role_definition_name = each.value
  principal_id         = azurerm_user_assigned_identity.celery.principal_id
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

# Team CI writes DAGs for its own tenants only.
resource "azurerm_role_assignment" "ci_blob" {
  for_each = local.team_prefix_conditions

  scope                = var.container_ids["dags"]
  role_definition_name = "Storage Blob Data Contributor"
  principal_id         = azurerm_user_assigned_identity.ci[each.key].principal_id
  principal_type       = "ServicePrincipal"
  condition            = format(local.abac_read_write, each.value[0], each.value[1])
  condition_version    = "2.0"
}
