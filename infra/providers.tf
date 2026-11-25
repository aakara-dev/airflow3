provider "azurerm" {
  subscription_id = var.subscription_id
  # Shared keys are disabled on every storage account; data-plane calls
  # (blobs, Key Vault secrets) must use Entra ID and reach the private endpoints,
  # so Terraform has to run from a runner inside the VNet.
  storage_use_azuread = true

  features {
    key_vault {
      purge_soft_delete_on_destroy = false
    }
  }
}

provider "azuread" {}

data "azurerm_kubernetes_cluster" "aks" {
  name                = var.aks_cluster_name
  resource_group_name = var.aks_resource_group_name
}

# Entra-integrated AKS with local accounts disabled: authenticate through
# kubelogin. 6dae42f8-... is the well-known AKS AAD server application ID.
provider "kubernetes" {
  host                   = data.azurerm_kubernetes_cluster.aks.kube_config[0].host
  cluster_ca_certificate = base64decode(data.azurerm_kubernetes_cluster.aks.kube_config[0].cluster_ca_certificate)

  exec {
    api_version = "client.authentication.k8s.io/v1beta1"
    command     = "kubelogin"
    args        = ["get-token", "--login", var.kubelogin_mode, "--server-id", "6dae42f8-4368-4678-94ff-3960e28e3630"]
  }
}

data "azurerm_postgresql_flexible_server" "this" {
  name                = var.postgres_server_name
  resource_group_name = var.postgres_resource_group_name
}

data "azurerm_key_vault_secret" "pg_admin_password" {
  name         = var.postgres_admin_password_kv_secret
  key_vault_id = var.platform_key_vault_id
}

provider "postgresql" {
  host            = data.azurerm_postgresql_flexible_server.this.fqdn
  port            = 5432
  database        = "postgres"
  username        = var.postgres_admin_username
  password        = data.azurerm_key_vault_secret.pg_admin_password.value
  sslmode         = "require"
  superuser       = false # Azure Flexible Server admins are not superusers
  connect_timeout = 15
}
