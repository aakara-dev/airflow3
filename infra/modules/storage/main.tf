locals {
  accounts = {
    # ADLS Gen2 (HNS): real directories for team CI uploads (az storage fs
    # directory upload) and atomic directory ops. Airflow reads it through the
    # blob endpoint (WasbDagBundle), team CI through dfs, so both PEs exist.
    dags = {
      name    = "stb3${var.stage_short}dags${var.name_suffix}"
      hns     = true
      pe_subs = ["blob", "dfs"]
    }
    # Plain blob: remote task logs (wasb) and short-lived scratch space.
    logs = {
      name    = "stb3${var.stage_short}logs${var.name_suffix}"
      hns     = false
      pe_subs = ["blob"]
    }
  }

  containers = {
    dags        = { account = "dags", name = "dags" }
    team_config = { account = "dags", name = "team-config" }
    logs        = { account = "logs", name = "logs" }
    scratch     = { account = "logs", name = "scratch" }
  }

  private_endpoints = merge([
    for acct, a in local.accounts : {
      for sub in a.pe_subs : "${acct}-${sub}" => { account = acct, subresource = sub }
    }
  ]...)
}

resource "azurerm_storage_account" "this" {
  for_each = local.accounts

  name                              = each.value.name
  resource_group_name               = var.resource_group_name
  location                          = var.location
  account_kind                      = "StorageV2"
  account_tier                      = "Standard"
  account_replication_type          = var.replication_type
  is_hns_enabled                    = each.value.hns
  min_tls_version                   = "TLS1_2"
  https_traffic_only_enabled        = true
  shared_access_key_enabled         = false # Entra ID only; no account keys or SAS
  default_to_oauth_authentication   = true
  allow_nested_items_to_be_public   = false
  public_network_access             = "Disabled"
  local_user_enabled                = false
  infrastructure_encryption_enabled = true

  network_rules {
    default_action = "Deny"
    bypass         = ["AzureServices"]
  }

  blob_properties {
    delete_retention_policy {
      days = 7
    }
    container_delete_retention_policy {
      days = 7
    }
  }

  tags = var.tags
}

resource "azurerm_private_endpoint" "this" {
  for_each = local.private_endpoints

  name                = "pe-${azurerm_storage_account.this[each.value.account].name}-${each.value.subresource}"
  resource_group_name = var.resource_group_name
  location            = var.location
  subnet_id           = var.private_endpoint_subnet_id

  private_service_connection {
    name                           = "psc-${azurerm_storage_account.this[each.value.account].name}-${each.value.subresource}"
    private_connection_resource_id = azurerm_storage_account.this[each.value.account].id
    subresource_names              = [each.value.subresource]
    is_manual_connection           = false
  }

  private_dns_zone_group {
    name                 = "default"
    private_dns_zone_ids = [var.private_dns_zone_ids[each.value.subresource]]
  }

  tags = var.tags
}

# Containers are management-plane objects (no private endpoint needed).
resource "azurerm_storage_container" "this" {
  for_each = local.containers

  name                  = each.value.name
  storage_account_id    = azurerm_storage_account.this[each.value.account].id
  container_access_type = "private"
}

resource "azurerm_storage_management_policy" "logs" {
  storage_account_id = azurerm_storage_account.this["logs"].id

  rule {
    name    = "scratch-expiry"
    enabled = true
    filters {
      blob_types   = ["blockBlob", "appendBlob"]
      prefix_match = ["scratch/"]
    }
    actions {
      base_blob {
        delete_after_days_since_modification_greater_than = var.scratch_retention_days
      }
    }
  }

  rule {
    name    = "logs-retention"
    enabled = true
    filters {
      blob_types   = ["blockBlob", "appendBlob"]
      prefix_match = ["logs/"]
    }
    actions {
      base_blob {
        tier_to_cool_after_days_since_modification_greater_than = 30
        delete_after_days_since_modification_greater_than       = var.log_retention_days
      }
    }
  }
}

# --- Tenant prefixes ----------------------------------------------------------
# Blob "directories" exist only once something is under them, and WasbDagBundle
# refuses to start on a missing prefix. A platform-owned marker per tenant makes
# the prefix exist from day one. These are data-plane writes: the Terraform
# principal needs Storage Blob Data Contributor and network line of sight.

resource "azurerm_role_assignment" "terraform_blob_contributor" {
  for_each = local.accounts

  scope                = azurerm_storage_account.this[each.key].id
  role_definition_name = "Storage Blob Data Contributor"
  principal_id         = var.terraform_principal_object_id
}

resource "azurerm_storage_blob" "dags_marker" {
  for_each = var.tenants

  name                 = "${each.key}/.airflowignore"
  storage_container_id = azurerm_storage_container.this["dags"].id
  type                 = "Block"
  content_type         = "text/plain"
  source_content       = "# Managed by the Bedrock3 platform. Patterns listed here are ignored by the DAG parser.\n"

  depends_on = [azurerm_private_endpoint.this, azurerm_role_assignment.terraform_blob_contributor]
}

resource "azurerm_storage_blob" "config_marker" {
  for_each = var.tenants

  name                 = "${each.key}/README.md"
  storage_container_id = azurerm_storage_container.this["team_config"].id
  type                 = "Block"
  content_type         = "text/markdown"
  source_content       = "Declarative variables.yaml / connections.yaml for tenant ${each.key}, written by the team CI and applied by the platform config-sync job.\n"

  depends_on = [azurerm_private_endpoint.this, azurerm_role_assignment.terraform_blob_contributor]
}
