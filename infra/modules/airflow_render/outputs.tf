output "namespace" {
  description = "Decoded Namespace object."
  value       = yamldecode(templatefile("${var.manifests_dir}/core/namespace.yaml.tftpl", local.tpl))
}

output "objects" {
  description = "Decoded Kubernetes objects keyed \"Kind/name\", grouped by apply phase (base | migrate | workloads)."
  value       = local.objects
}

output "executor" {
  description = "Rendered [core] executor string."
  value       = local.executor
}

output "bundle_config" {
  description = "Rendered [dag_processor] dag_bundle_config_list."
  value       = local.bundle_config
}

output "airflow_env" {
  description = "Non-secret environment shared by all Airflow containers."
  value       = local.airflow_env
}

output "files" {
  description = "Files mounted at /opt/airflow/platform."
  value       = local.files
}

output "roles_mapping" {
  description = "Entra group object ID -> FAB roles."
  value       = local.roles_mapping
}

output "pod_templates" {
  description = "KubernetesExecutor pod templates keyed file name."
  value       = local.pod_templates
}
