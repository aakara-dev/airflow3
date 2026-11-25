variable "stage_short" {
  description = "One-letter stage code used in vault names (n | p)."
  type        = string
}

variable "name_suffix" {
  description = "Globally-unique suffix for vault names."
  type        = string
}

variable "resource_group_name" {
  description = "Resource group for the vaults."
  type        = string
}

variable "location" {
  description = "Azure region."
  type        = string
}

variable "tenant_id" {
  description = "Entra tenant ID."
  type        = string
}

variable "teams" {
  description = "Teams in this stage (keys are used; values ignored)."
  type        = map(any)
}

variable "team_group_object_ids" {
  description = "Entra group object ID per team."
  type        = map(string)
}

variable "tenant_principal_ids" {
  description = "Principal ID of each tenant identity keyed \"{team}_{env}\"."
  type        = map(string)
}

variable "platform_principal_id" {
  description = "Principal ID of the platform identity (config-sync reads team secrets)."
  type        = string
}

variable "private_endpoint_subnet_id" {
  description = "Existing subnet for private endpoints."
  type        = string
}

variable "vault_private_dns_zone_id" {
  description = "Existing privatelink.vaultcore.azure.net zone ID."
  type        = string
}

variable "tags" {
  description = "Tags applied to every resource."
  type        = map(string)
  default     = {}
}
