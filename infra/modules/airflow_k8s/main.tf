# Applies the manifests rendered by ../airflow_render with kubernetes_manifest,
# in ordered groups: namespace -> base (identity, config, secrets, policy)
# -> migrate Job -> workloads.

module "render" {
  source = "../airflow_render"

  manifests_dir               = var.manifests_dir
  stage                       = var.stage
  namespace                   = var.namespace
  image                       = var.image
  entra                       = var.entra
  platform_identity_client_id = var.platform_identity_client_id
  celery_identity_client_id   = var.celery_identity_client_id
  platform_key_vault_name     = var.platform_key_vault_name
  platform_secret_names       = var.platform_secret_names
  api_password_secret_names   = var.api_password_secret_names
  secrets_revision            = var.secrets_revision
  tenants                     = var.tenants
  storage                     = var.storage
  ingress                     = var.ingress
  smtp                        = var.smtp
  krb5_conf                   = var.krb5_conf
  component_resources         = var.component_resources
  worker_node_pools           = var.worker_node_pools
  core_node_pool              = var.core_node_pool
  redis_image                 = var.redis_image
}

resource "kubernetes_manifest" "namespace" {
  manifest = module.render.namespace
}

resource "kubernetes_manifest" "base" {
  for_each = module.render.objects.base
  manifest = each.value

  depends_on = [kubernetes_manifest.namespace]
}

resource "kubernetes_manifest" "migrate" {
  for_each = module.render.objects.migrate
  manifest = each.value

  wait {
    condition {
      type   = "Complete"
      status = "True"
    }
  }

  timeouts {
    create = "20m"
  }

  depends_on = [kubernetes_manifest.base]
}

resource "kubernetes_manifest" "workloads" {
  for_each = module.render.objects.workloads
  manifest = each.value

  dynamic "wait" {
    for_each = each.value.kind == "Deployment" ? [1] : []
    content {
      rollout = true
    }
  }

  timeouts {
    create = "15m"
    update = "15m"
  }

  depends_on = [kubernetes_manifest.migrate]
}
