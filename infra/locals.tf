locals {
  registry = yamldecode(file(var.teams_file))

  stage_title = title(var.stage) # Nonprod | Prod
  stage_short = substr(var.stage, 0, 1)
  stage_envs  = var.stage == "prod" ? ["prod"] : ["dev", "uat", "intg"]
  namespace   = "airflow-${var.stage}"

  # GitLab branch whose pipelines may deploy into this stage.
  stage_branch = var.stage == "prod" ? "main" : "develop"

  # Normalised team map with optional keys defaulted.
  all_teams = {
    for name, t in local.registry.teams : name => {
      owners = distinct([for o in t.owners : lower(o)])
      envs   = distinct(t.envs)
      repo   = t.repo
      notifications = {
        ms_teams_webhook_kv_secret = try(t.notifications.ms_teams_webhook_kv_secret, null)
        email_recipients           = try(t.notifications.email_recipients, [])
      }
    }
  }

  # Teams with at least one env in this stage; the rest get nothing here.
  teams = {
    for name, t in local.all_teams : name => merge(t, {
      stage_envs = [for e in t.envs : e if contains(local.stage_envs, e)]
    }) if length([for e in t.envs : e if contains(local.stage_envs, e)]) > 0
  }

  # One tenant per team x env in this stage. The tenant key ("lion_dev") is the
  # Airflow team, DAG bundle, storage prefix and resource-name prefix.
  tenants = merge([
    for name, t in local.teams : {
      for env in t.stage_envs : "${name}_${env}" => {
        team          = name
        env           = env
        tenant        = "${name}_${env}"
        k8s_name      = "${name}-${env}" # DNS-1123 form for Kubernetes object names
        notifications = t.notifications
      }
    }
  ]...)

  platform_admin_mails = distinct([for m in try(local.registry.platform.admins, []) : lower(m)])

  tags = merge(var.tags, {
    platform   = "bedrock3"
    stage      = var.stage
    managed-by = "terraform"
  })
}

# A precondition (unlike a check block) fails the plan on an invalid registry.
resource "terraform_data" "registry_validation" {
  input = sha1(file(var.teams_file))

  lifecycle {
    precondition {
      condition = alltrue([
        for name, t in local.all_teams :
        can(regex("^[a-z][a-z0-9]{1,14}$", name)) &&
        alltrue([for e in t.envs : contains(["dev", "uat", "intg", "prod"], e)]) &&
        length(t.owners) > 0
      ])
      error_message = "teams.yaml is invalid: team names must match ^[a-z][a-z0-9]{1,14}$, envs must be dev|uat|intg|prod, owners must be non-empty. Run check-jsonschema against teams.schema.json for details."
    }
  }
}
