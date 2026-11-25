output "vault_uris" {
  description = "Vault URI per team."
  value       = { for k, v in azurerm_key_vault.team : k => v.vault_uri }
}

output "vault_names" {
  description = "Vault name per team."
  value       = { for k, v in azurerm_key_vault.team : k => v.name }
}
