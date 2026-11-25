variable "stage_short" {
  description = "One-letter stage code used in account names (n | p)."
  type        = string
}

variable "name_suffix" {
  description = "Globally-unique suffix for storage account names."
  type        = string
}

variable "resource_group_name" {
  description = "Resource group for the storage accounts and private endpoints."
  type        = string
}

variable "location" {
  description = "Azure region."
  type        = string
}

variable "tenants" {
  description = "Tenants in this stage keyed by \"{team}_{env}\"; each gets a prefix in every container."
  type        = map(any)
}

variable "private_endpoint_subnet_id" {
  description = "Existing subnet for private endpoints."
  type        = string
}

variable "private_dns_zone_ids" {
  description = "Existing private DNS zone IDs keyed by subresource (blob, dfs)."
  type        = map(string)
}

variable "terraform_principal_object_id" {
  description = "Principal running Terraform; granted blob data access to write tenant markers."
  type        = string
}

variable "replication_type" {
  description = "Storage replication (LRS, ZRS, GRS ...)."
  type        = string
  default     = "ZRS"
}

variable "log_retention_days" {
  description = "Days before task logs are deleted."
  type        = number
  default     = 90
}

variable "scratch_retention_days" {
  description = "Days before scratch blobs are deleted."
  type        = number
  default     = 7
}

variable "tags" {
  description = "Tags applied to every resource."
  type        = map(string)
  default     = {}
}
