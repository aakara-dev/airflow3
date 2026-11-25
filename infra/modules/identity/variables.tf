variable "stage" {
  description = "Stage name (nonprod | prod)."
  type        = string
}

variable "namespace" {
  description = "Kubernetes namespace that hosts the Airflow service accounts."
  type        = string
}

variable "resource_group_name" {
  description = "Resource group for the managed identities."
  type        = string
}

variable "location" {
  description = "Azure region."
  type        = string
}

variable "aks_oidc_issuer_url" {
  description = "OIDC issuer URL of the AKS cluster (workload identity must be enabled)."
  type        = string
}

variable "tenants" {
  description = "Tenants keyed by \"{team}_{env}\"."
  type = map(object({
    team     = string
    env      = string
    k8s_name = string
  }))
}

variable "teams" {
  description = "Teams in this stage, keyed by name; repo is the GitLab project path."
  type = map(object({
    repo = string
  }))
}

variable "container_ids" {
  description = "Container resource IDs keyed dags | team_config | logs | scratch."
  type        = map(string)
}

variable "platform_key_vault_id" {
  description = "Platform Key Vault; the platform identity gets Secrets User on it."
  type        = string
}

variable "app_configuration_id" {
  description = "Optional App Configuration store for tenant read access."
  type        = string
  default     = null
}

variable "gitlab_oidc_issuer" {
  description = "GitLab OIDC issuer URL."
  type        = string
}

variable "gitlab_oidc_audience" {
  description = "Audience GitLab ID tokens are minted for."
  type        = string
}

variable "ci_branch" {
  description = "Branch allowed to deploy into this stage (develop | main)."
  type        = string
}

variable "tags" {
  description = "Tags applied to identities."
  type        = map(string)
  default     = {}
}
