# Forensic analyst: a separate Container App that calls MCP directly.
# The Entra Agent ID blueprint and child identity already exist. Terraform
# does not create them. The container managed identity is only the federated
# credential subject; the MCP app role is assigned to the child identity.

locals {
  forensic_baseline_tables          = local.forensic_access.baseline_tables
  forensic_level2_additional_tables = local.forensic_access.level2_additional_tables
  # Existing table resource IDs. These assignments do not create or update the tables.
  forensic_table_ids = {
    for table in concat(local.forensic_baseline_tables, local.forensic_level2_additional_tables) :
    table => "${azurerm_log_analytics_workspace.logs.id}/tables/${table}"
  }
}

resource "azurerm_user_assigned_identity" "forensic" {
  name                = "id-${var.project_name}-${var.environment}-forensic"
  location            = azurerm_resource_group.lab.location
  resource_group_name = azurerm_resource_group.lab.name

  tags = {
    project     = var.project_name
    environment = var.environment
    purpose     = "forensic-agent-federation"
  }
}

resource "azurerm_user_assigned_identity" "forensic_logs" {
  name                = "id-${var.project_name}-${var.environment}-forensic-logs"
  location            = azurerm_resource_group.lab.location
  resource_group_name = azurerm_resource_group.lab.name

  tags = {
    project     = var.project_name
    environment = var.environment
    purpose     = "forensic-log-query"
  }
}

resource "azurerm_role_assignment" "forensic_acr_pull" {
  scope                = azurerm_container_registry.acr.id
  role_definition_name = "AcrPull"
  principal_id         = azurerm_user_assigned_identity.forensic.principal_id
}

resource "azurerm_role_assignment" "forensic_foundry_user" {
  scope              = azapi_resource.foundry.id
  role_definition_id = "/subscriptions/${data.azurerm_subscription.current.subscription_id}/providers/Microsoft.Authorization/roleDefinitions/53ca6127-db72-4b80-b1b0-d745d6d5456d"
  principal_id       = azurerm_user_assigned_identity.forensic.principal_id
  principal_type     = "ServicePrincipal"
}

resource "azuread_app_role_assignment" "forensic_logs_baseline" {
  count               = var.enable_forensic_application_telemetry ? 0 : 1
  app_role_id         = local.forensic_logs_baseline_role_id
  principal_object_id = var.forensic_agent_identity_object_id
  resource_object_id  = azuread_service_principal.mcp.object_id
}

resource "azuread_app_role_assignment" "forensic_logs_level2" {
  count               = var.enable_forensic_application_telemetry ? 1 : 0
  app_role_id         = local.forensic_logs_level2_role_id
  principal_object_id = var.forensic_agent_identity_object_id
  resource_object_id  = azuread_service_principal.mcp.object_id
}

resource "azurerm_cognitive_deployment" "gpt_5_4_mini" {
  name                 = var.forensic_model_deployment_name
  cognitive_account_id = azapi_resource.foundry.id
  rai_policy_name      = azurerm_cognitive_account_rai_policy.baseline.name

  model {
    format  = "OpenAI"
    name    = "gpt-5.4-mini"
    version = var.forensic_model_version
  }

  sku {
    name     = "GlobalStandard"
    capacity = var.forensic_model_capacity
  }

  version_upgrade_option = "NoAutoUpgrade"

  depends_on = [
    azurerm_cognitive_account_project.lab,
    azurerm_cognitive_account_rai_policy.baseline,
    azurerm_cognitive_account_rai_policy.customer_agent
  ]
}

# Submit queries at the workspace without granting data-plane read of every table.
resource "azurerm_role_definition" "log_query_submit" {
  name        = "${var.project_name}-${var.environment}-log-query-submit"
  scope       = data.azurerm_subscription.current.id
  description = "Read a Log Analytics workspace and submit queries. Does not grant table data."

  permissions {
    actions = [
      "Microsoft.OperationalInsights/workspaces/read",
      "Microsoft.OperationalInsights/workspaces/query/read",
    ]
    data_actions = []
  }

  assignable_scopes = [
    data.azurerm_subscription.current.id,
  ]
}

resource "azurerm_role_definition" "log_table_reader" {
  name        = "${var.project_name}-${var.environment}-log-table-reader"
  scope       = data.azurerm_subscription.current.id
  description = "Read rows from a Log Analytics table. Assign this role at table scope."

  permissions {
    actions      = []
    data_actions = ["Microsoft.OperationalInsights/workspaces/tables/data/read"]
  }

  assignable_scopes = [
    data.azurerm_subscription.current.id,
  ]
}

resource "azurerm_role_assignment" "forensic_logs_query" {
  scope              = azurerm_log_analytics_workspace.logs.id
  role_definition_id = azurerm_role_definition.log_query_submit.role_definition_resource_id
  principal_id       = azurerm_user_assigned_identity.forensic_logs.principal_id
  principal_type     = "ServicePrincipal"
}

resource "azurerm_role_assignment" "forensic_baseline_table" {
  for_each = toset(local.forensic_baseline_tables)

  scope              = local.forensic_table_ids[each.value]
  role_definition_id = azurerm_role_definition.log_table_reader.role_definition_resource_id
  principal_id       = azurerm_user_assigned_identity.forensic_logs.principal_id
  principal_type     = "ServicePrincipal"
}

resource "azurerm_role_assignment" "forensic_level2_table" {
  for_each = var.enable_forensic_application_telemetry ? toset(local.forensic_level2_additional_tables) : []

  scope              = local.forensic_table_ids[each.value]
  role_definition_id = azurerm_role_definition.log_table_reader.role_definition_resource_id
  principal_id       = azurerm_user_assigned_identity.forensic_logs.principal_id
  principal_type     = "ServicePrincipal"
}

resource "azurerm_container_app" "forensic" {
  count                        = var.deploy_container_app ? 1 : 0
  name                         = "ca-${var.project_name}-${var.environment}-forensic"
  container_app_environment_id = azurerm_container_app_environment.aca.id
  resource_group_name          = azurerm_resource_group.lab.name
  revision_mode                = "Single"

  identity {
    type = "UserAssigned"
    identity_ids = [
      azurerm_user_assigned_identity.forensic.id,
    ]
  }

  registry {
    server   = azurerm_container_registry.acr.login_server
    identity = azurerm_user_assigned_identity.forensic.id
  }

  ingress {
    external_enabled = true
    target_port      = 7860
    transport        = "auto"

    traffic_weight {
      latest_revision = true
      percentage      = 100
    }
  }

  template {
    container {
      name   = "forensic-analyst"
      image  = var.forensic_container_image
      cpu    = 0.5
      memory = "1Gi"

      env {
        name  = "FOUNDRY_PROJECT_ENDPOINT"
        value = local.foundry_project_endpoint
      }

      env {
        name  = "FOUNDRY_MODEL"
        value = azurerm_cognitive_deployment.gpt_5_4_mini.name
      }

      env {
        name  = "AZURE_CLIENT_ID"
        value = azurerm_user_assigned_identity.forensic.client_id
      }

      env {
        name  = "FORENSIC_TENANT_ID"
        value = data.azurerm_client_config.current.tenant_id
      }

      env {
        name  = "FORENSIC_BLUEPRINT_CLIENT_ID"
        value = var.forensic_blueprint_client_id
      }

      env {
        name  = "FORENSIC_AGENT_IDENTITY_CLIENT_ID"
        value = var.forensic_agent_identity_client_id
      }

      env {
        name  = "MCP_SERVER_URL"
        value = "https://ca-${var.project_name}-${var.environment}-mcp.${azurerm_container_app_environment.aca.default_domain}/mcp"
      }

      env {
        name  = "MCP_SCOPE"
        value = "${local.foundry_mcp_identifier_uri}/.default"
      }
    }

    min_replicas = 0
    max_replicas = 1
  }

  tags = {
    project     = var.project_name
    environment = var.environment
    component   = "forensic-analyst"
  }

  depends_on = [
    azurerm_role_assignment.forensic_acr_pull,
    azurerm_role_assignment.forensic_foundry_user,
    azuread_app_role_assignment.forensic_logs_baseline,
    azuread_app_role_assignment.forensic_logs_level2,
    azurerm_container_app.mcp,
    azurerm_subnet_route_table_association.aca,
  ]
}
