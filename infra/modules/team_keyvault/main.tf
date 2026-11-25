# One Key Vault per team per stage. The team's Entra group manages secrets in
# it (connection passwords, webhook URLs, keytabs); the team's tenant identities
# and the platform config-sync job may read them. No other team has access.

resource "azurerm_key_vault" "team" {
  for_each = var.teams

  name                          = "kvb3${var.stage_short}${each.key}${var.name_suffix}"
  resource_group_name           = var.resource_group_name
  location                      = var.location
  tenant_id                     = var.tenant_id
  sku_name                      = "standard"
  rbac_authorization_enabled    = true
  purge_protection_enabled      = true
  soft_delete_retention_days    = 90
  public_network_access_enabled = false

  network_acls {
    default_action = "Deny"
    bypass         = "AzureServices"
  }

  tags = merge(var.tags, { team = each.key })
}

resource "azurerm_private_endpoint" "team" {
  for_each = var.teams

  name                = "pe-${azurerm_key_vault.team[each.key].name}"
  resource_group_name = var.resource_group_name
  location            = var.location
  subnet_id           = var.private_endpoint_subnet_id

  private_service_connection {
    name                           = "psc-${azurerm_key_vault.team[each.key].name}"
    private_connection_resource_id = azurerm_key_vault.team[each.key].id
    subresource_names              = ["vault"]
    is_manual_connection           = false
  }

  private_dns_zone_group {
    name                 = "default"
    private_dns_zone_ids = [var.vault_private_dns_zone_id]
  }

  tags = var.tags
}

resource "azurerm_role_assignment" "team_group_officer" {
  for_each = var.teams

  scope                = azurerm_key_vault.team[each.key].id
  role_definition_name = "Key Vault Secrets Officer"
  principal_id         = var.team_group_object_ids[each.key]
  principal_type       = "Group"
}

resource "azurerm_role_assignment" "platform_reader" {
  for_each = var.teams

  scope                = azurerm_key_vault.team[each.key].id
  role_definition_name = "Key Vault Secrets User"
  principal_id         = var.platform_principal_id
  principal_type       = "ServicePrincipal"
}

resource "azurerm_role_assignment" "tenant_reader" {
  for_each = var.tenant_principal_ids

  scope                = azurerm_key_vault.team[split("_", each.key)[0]].id
  role_definition_name = "Key Vault Secrets User"
  principal_id         = each.value
  principal_type       = "ServicePrincipal"
}
