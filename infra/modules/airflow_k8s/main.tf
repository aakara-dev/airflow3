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
  platform_key_vault_name     = var.platform_key_vault_name
  platform_secret_names       = var.platform_secret_names
  tenants                     = var.tenants
  storage                     = var.storage
  ingress                     = var.ingress
  smtp                        = var.smtp
  krb5_conf                   = var.krb5_conf
  component_resources         = var.component_resources
  config_sync_schedule        = var.config_sync_schedule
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
