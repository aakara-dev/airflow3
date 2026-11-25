variable "stage" {
  description = "Stage name (nonprod | prod)."
  type        = string
}

variable "stage_title" {
  description = "Title-cased stage used in group names (Nonprod | Prod)."
  type        = string
}

variable "teams" {
  description = "Teams present in this stage, keyed by team name."
  type = map(object({
    owners = list(string)
  }))
}

variable "platform_admin_mails" {
  description = "Mail addresses added to the Bedrock3-{Stage}-Admins group."
  type        = list(string)
  default     = []
}

variable "aks_deployment_sp_object_id" {
  description = "Object ID of the AKS deployment service principal (owner and member of every group)."
  type        = string
}

variable "airflow_hostname" {
  description = "Hostname of the Airflow api-server, used for the OAuth redirect URI."
  type        = string
}

variable "platform_key_vault_id" {
  description = "Platform Key Vault that receives the OAuth client secret."
  type        = string
}
