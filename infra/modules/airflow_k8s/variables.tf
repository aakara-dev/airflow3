variable "manifests_dir" {
  description = "Directory holding the raw manifest templates (core/, tenant/, files/)."
  type        = string
}

variable "stage" {
  description = "Stage name (nonprod | prod)."
  type        = string
}

variable "namespace" {
  description = "Namespace for every Airflow object of this stage."
  type        = string
}

variable "image" {
  description = "Airflow image pinned by digest."
  type        = string
}

variable "entra" {
  description = "Entra IDs used for OIDC login and group-to-role mapping."
  type = object({
    tenant_id             = string
    client_id             = string
    admin_group_object_id = string
    team_group_object_ids = map(string)
  })
}

variable "platform_identity_client_id" {
  description = "Client ID of the platform workload identity."
  type        = string
}

variable "platform_key_vault_name" {
  description = "Name of the platform Key Vault read by the CSI driver."
  type        = string
}

variable "platform_secret_names" {
  description = "Platform Key Vault secret names keyed sql_alchemy_conn | oauth_client_secret | fernet_key | jwt_secret | api_secret_key."
  type        = map(string)
}

variable "tenants" {
  description = "Tenants keyed \"{team}_{env}\" with their identity and notification settings."
  type = map(object({
    team               = string
    env                = string
    k8s_name           = string
    identity_client_id = string
    team_vault_uri     = string
    notifications = object({
      ms_teams_webhook_kv_secret = optional(string)
      email_recipients           = list(string)
    })
  }))
}

variable "storage" {
  description = "Blob endpoints and container names."
  type = object({
    dags_blob_endpoint    = string
    logs_blob_endpoint    = string
    dags_container        = string
    team_config_container = string
    logs_container        = string
    scratch_container     = string
  })
}

variable "ingress" {
  description = "Ingress settings for the api-server."
  type = object({
    hostname             = string
    class_name           = string
    controller_namespace = string
    tls_secret_name      = string
  })
}

variable "smtp" {
  description = "Optional SMTP relay for the email notifier."
  type = object({
    host       = string
    port       = number
    from_email = string
    starttls   = bool
  })
  default = null
}

variable "krb5_conf" {
  description = "krb5.conf contents; empty disables Kerberos config."
  type        = string
  default     = ""
}

variable "component_resources" {
  description = "Replicas and resources per component."
  type = map(object({
    replicas       = number
    cpu_request    = string
    memory_request = string
    memory_limit   = string
  }))
}

variable "config_sync_schedule" {
  description = "Cron schedule of the team config-sync job."
  type        = string
  default     = "*/5 * * * *"
}
