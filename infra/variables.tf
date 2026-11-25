variable "stage" {
  description = "Deployment stage. nonprod hosts dev/uat/intg tenants, prod hosts prod tenants."
  type        = string
  validation {
    condition     = contains(["nonprod", "prod"], var.stage)
    error_message = "stage must be nonprod or prod."
  }
}

variable "subscription_id" {
  description = "Subscription for all new resources. Passed explicitly to avoid acting on the wrong az context."
  type        = string
}

variable "location" {
  type    = string
  default = "westeurope"
}

variable "resource_group_name" {
  description = "Existing resource group that receives the new stage resources (storage, identities, team vaults)."
  type        = string
}

variable "name_suffix" {
  description = "Short globally-unique suffix for storage account and Key Vault names (1-4 lowercase alphanumerics)."
  type        = string
  validation {
    condition     = can(regex("^[a-z0-9]{1,4}$", var.name_suffix))
    error_message = "name_suffix must be 1-4 lowercase alphanumerics."
  }
}

variable "teams_file" {
  description = "Path to the tenant registry."
  type        = string
  default     = "../teams.yaml"
}

variable "tags" {
  type    = map(string)
  default = {}
}

# --- Existing infrastructure (referenced, never created) -------------------

variable "aks_cluster_name" {
  type = string
}

variable "aks_resource_group_name" {
  type = string
}

variable "kubelogin_mode" {
  description = "kubelogin --login mode used by the kubernetes provider (azurecli in CI after az login, or workloadidentity)."
  type        = string
  default     = "azurecli"
}

variable "private_endpoint_subnet_id" {
  description = "Existing subnet for private endpoints."
  type        = string
}

variable "private_dns_zone_ids" {
  description = "Existing private DNS zone IDs keyed blob, dfs, vault."
  type = object({
    blob  = string
    dfs   = string
    vault = string
  })
}

variable "platform_key_vault_id" {
  description = "Existing platform Key Vault (RBAC mode) that holds Airflow platform secrets."
  type        = string
}

variable "acr_id" {
  description = "Existing ACR resource ID; kubelet pull access is assumed to be configured on the cluster."
  type        = string
}

variable "postgres_server_name" {
  type = string
}

variable "postgres_resource_group_name" {
  type = string
}

variable "postgres_admin_username" {
  type = string
}

variable "postgres_admin_password_kv_secret" {
  description = "Name of the secret in the platform Key Vault holding the Flexible Server admin password."
  type        = string
}

variable "app_configuration_id" {
  description = "Optional existing App Configuration store; tenant identities get App Configuration Data Reader on it."
  type        = string
  default     = null
}

# --- Identities -----------------------------------------------------------

variable "aks_deployment_sp_object_id" {
  description = "Object ID of the AKS deployment service principal; owner and member of every Bedrock3 group."
  type        = string
}

variable "gitlab_oidc_issuer" {
  description = "GitLab OIDC issuer URL used for team CI federated credentials, e.g. https://gitlab.example.com"
  type        = string
}

variable "gitlab_oidc_audience" {
  type    = string
  default = "api://AzureADTokenExchange"
}

# --- Airflow ----------------------------------------------------------------

variable "airflow_image" {
  description = "Fully-qualified image reference, pinned by digest: <acr>/bedrock3-airflow:<tag>@sha256:<digest>"
  type        = string
  validation {
    condition     = can(regex("@sha256:[a-f0-9]{64}$", var.airflow_image))
    error_message = "airflow_image must be pinned by digest."
  }
}

variable "airflow_hostname" {
  description = "Public (internal) hostname of the Airflow UI/API, used for the OAuth redirect URI and ingress."
  type        = string
}

variable "ingress_class_name" {
  type    = string
  default = "nginx"
}

variable "ingress_namespace" {
  description = "Namespace of the ingress controller; the only namespace allowed to reach the api-server."
  type        = string
  default     = "ingress-nginx"
}

variable "tls_secret_name" {
  description = "Existing TLS secret in the Airflow namespace (e.g. issued by cert-manager)."
  type        = string
  default     = "airflow-tls"
}

variable "krb5_conf" {
  description = "Contents of /etc/krb5.conf for Hadoop edge-node access (not secret). Empty disables the mount."
  type        = string
  default     = ""
}

variable "smtp" {
  description = <<-EOT
    SMTP relay for email notifications (corporate relay or Azure Communication
    Services SMTP, smtp.azurecomm.net:587). No password here on purpose: task
    callbacks run in tenant pods, so a platform credential would be readable by
    team code. If the relay needs auth, each team stores "smtp-username" and
    "smtp-password" in its own Key Vault and the notifier reads them with the
    tenant identity.
  EOT
  type = object({
    host       = string
    port       = number
    from_email = string
    starttls   = bool
  })
  default = null
}

variable "component_resources" {
  description = "Requests/limits per component."
  type = map(object({
    replicas       = number
    cpu_request    = string
    memory_request = string
    memory_limit   = string
  }))
  default = {
    api_server    = { replicas = 2, cpu_request = "500m", memory_request = "1Gi", memory_limit = "2Gi" }
    scheduler     = { replicas = 2, cpu_request = "500m", memory_request = "1Gi", memory_limit = "2Gi" }
    dag_processor = { replicas = 1, cpu_request = "250m", memory_request = "512Mi", memory_limit = "1536Mi" }
    triggerer     = { replicas = 1, cpu_request = "100m", memory_request = "256Mi", memory_limit = "1Gi" }
    worker        = { replicas = 0, cpu_request = "250m", memory_request = "512Mi", memory_limit = "2Gi" }
  }
}
