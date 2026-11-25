output "namespace" {
  description = "Namespace hosting Airflow."
  value       = var.namespace
}

output "executor" {
  description = "Rendered [core] executor string (one KubernetesExecutor per tenant)."
  value       = module.render.executor
}

output "bundle_names" {
  description = "DAG bundles (one per tenant, team-owned)."
  value       = [for b in module.render.bundle_config : b.name]
}

output "rendered_objects" {
  description = "Keys of every rendered Kubernetes object, grouped by apply phase."
  value       = { for g, objs in module.render.objects : g => sort(keys(objs)) }
}
