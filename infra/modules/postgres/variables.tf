variable "stage" {
  description = "Stage name (nonprod | prod)."
  type        = string
}

variable "server_fqdn" {
  description = "FQDN of the existing PostgreSQL Flexible Server."
  type        = string
}

variable "database_name" {
  description = "Airflow metadata database name."
  type        = string
}

variable "role_name" {
  description = "Login role that owns the metadata database."
  type        = string
}

variable "platform_key_vault_id" {
  description = "Platform Key Vault that receives the SQLAlchemy connection string."
  type        = string
}
