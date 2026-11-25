data "azuread_client_config" "current" {}

data "azuread_application_published_app_ids" "well_known" {}

data "azuread_service_principal" "msgraph" {
  client_id = data.azuread_application_published_app_ids.well_known.result["MicrosoftGraph"]
}

locals {
  all_mails = distinct(concat(flatten([for t in var.teams : t.owners]), var.platform_admin_mails))
}

# Guest accounts have UPNs like abc_gmail.com#EXT#@tenant, so look owners up by mail.
data "azuread_users" "people" {
  count = length(local.all_mails) > 0 ? 1 : 0
  mails = local.all_mails
}

locals {
  mail_to_oid = length(local.all_mails) > 0 ? {
    for u in data.azuread_users.people[0].users : lower(u.mail) => u.object_id
  } : {}

  # Always owner + member of every Bedrock3 group: the deploy SP and whoever runs Terraform.
  platform_principals = distinct([
    var.aks_deployment_sp_object_id,
    data.azuread_client_config.current.object_id,
  ])

  team_principals = {
    for name, t in var.teams : name => distinct(concat(
      local.platform_principals,
      [for m in t.owners : local.mail_to_oid[m]],
    ))
  }

  admin_principals = distinct(concat(
    local.platform_principals,
    [for m in var.platform_admin_mails : local.mail_to_oid[m]],
  ))
}

resource "azuread_group" "team" {
  for_each = var.teams

  display_name            = "Bedrock3-${var.stage_title}-${each.key}"
  description             = "Bedrock3 ${var.stage_title} Airflow tenant group for team ${each.key}. Managed by Terraform from teams.yaml."
  security_enabled        = true
  prevent_duplicate_names = true
  owners                  = local.team_principals[each.key]
  members                 = local.team_principals[each.key]
}

resource "azuread_group" "admins" {
  display_name            = "Bedrock3-${var.stage_title}-Admins"
  description             = "Bedrock3 ${var.stage_title} Airflow platform administrators. Managed by Terraform."
  security_enabled        = true
  prevent_duplicate_names = true
  owners                  = local.platform_principals
  members                 = local.admin_principals
}

# --- Airflow OIDC application -------------------------------------------------

resource "azuread_application" "airflow" {
  display_name            = "Bedrock3-${var.stage_title}-Airflow"
  sign_in_audience        = "AzureADMyOrg"
  prevent_duplicate_names = true
  owners                  = local.platform_principals

  # Only groups assigned to the enterprise app are emitted, which keeps the
  # token small (no >200-group overage) and limits claims to Bedrock3 groups.
  group_membership_claims = ["ApplicationGroup"]

  optional_claims {
    id_token {
      name = "groups"
    }
    id_token {
      name = "email"
    }
  }

  web {
    # FAB is mounted under /auth by the Airflow 3 api-server; route is /oauth-authorized/<provider>.
    redirect_uris = ["https://${var.airflow_hostname}/auth/oauth-authorized/azure"]

    implicit_grant {
      id_token_issuance_enabled     = false
      access_token_issuance_enabled = false
    }
  }

  required_resource_access {
    resource_app_id = data.azuread_application_published_app_ids.well_known.result["MicrosoftGraph"]

    dynamic "resource_access" {
      for_each = toset(["openid", "profile", "email", "User.Read"])
      content {
        id   = data.azuread_service_principal.msgraph.oauth2_permission_scope_ids[resource_access.value]
        type = "Scope"
      }
    }
  }
}

resource "azuread_service_principal" "airflow" {
  client_id                    = azuread_application.airflow.client_id
  app_role_assignment_required = true
  owners                       = local.platform_principals
}

resource "azuread_app_role_assignment" "team" {
  for_each = azuread_group.team

  app_role_id         = "00000000-0000-0000-0000-000000000000" # default access
  principal_object_id = each.value.object_id
  resource_object_id  = azuread_service_principal.airflow.object_id
}

resource "azuread_app_role_assignment" "admins" {
  app_role_id         = "00000000-0000-0000-0000-000000000000"
  principal_object_id = azuread_group.admins.object_id
  resource_object_id  = azuread_service_principal.airflow.object_id
}

# Rotated every 180 days; each secret stays valid 30 days past rotation so
# running pods keep working until the CSI driver picks up the new version.
resource "time_rotating" "oauth_secret" {
  rotation_days = 180
}

resource "azuread_application_password" "airflow" {
  application_id = azuread_application.airflow.id
  display_name   = "airflow-api-server-${var.stage_title}"
  end_date       = timeadd(time_rotating.oauth_secret.rotation_rfc3339, "720h")

  rotate_when_changed = {
    rotation = time_rotating.oauth_secret.id
  }
}

resource "azurerm_key_vault_secret" "oauth_client_secret" {
  name            = "airflow-${var.stage}-oauth-client-secret"
  value           = azuread_application_password.airflow.value
  key_vault_id    = var.platform_key_vault_id
  content_type    = "Entra client secret for ${azuread_application.airflow.display_name}"
  expiration_date = azuread_application_password.airflow.end_date
}
