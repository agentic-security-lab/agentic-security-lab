# Audit logs are routed to the existing Log Analytics workspace.
# Category groups below match the live diagnosticSettingsCategories API:
# - ACR, Search, and SQL use the lowercase group "audit".
# - The Foundry project group is "Audit" and contains only the Audit category.
# - The Foundry account and Language group "Audit" also contains RequestResponse
#   and AzureOpenAIRequestUsage, so those resources enable the Audit category
#   alone. Trace and ManagedNetworkEvent are not audit categories.
#
# A diagnostic setting does not generate Azure SQL audit events. The server
# auditing policies below do that. Microsoft.Sql/servers exposes no resource-log
# categories. Server-level events are delivered through master, and customer
# database events through azurerm_mssql_database.customer. The SQL audit group
# is DevOpsOperationsAudit and SQLSecurityAuditEvents. SQLInsights is not included.
#
# These settings already exist and must be imported before the first apply.
# Creating a second setting would ingest the same events twice:
#   terraform import 'azurerm_monitor_diagnostic_setting.audit["foundry"]' '<foundry-id>|foundry-logs'
#   terraform import 'azurerm_monitor_diagnostic_setting.audit["foundry_project"]' '<project-id>|foundry-project-logs'
#   terraform import 'azurerm_monitor_diagnostic_setting.audit["sql_database"]' '<database-id>|sql-diagnostics'
# The Foundation pipeline imports them when they are absent from state.
# Importing narrows foundry-logs and foundry-project-logs from allLogs to audit
# logs, and removes SQLInsights from sql-diagnostics.
#
# The free Azure AI Search SKU exposes OperationLogs in the audit group. Do not
# upgrade the SKU if creating the setting is rejected.
# After the first apply, list diagnostic settings on master and the customer
# database. If Azure also created SQLSecurityAuditEvents_<guid>, delete that
# generated setting. Terraform does not delete settings it does not manage.

locals {
  audit_diagnostic_targets = {
    acr = {
      name               = "audit-to-law"
      target_resource_id = azurerm_container_registry.acr.id
      category_group     = "audit"
      categories         = []
    }
    foundry = {
      name               = "foundry-logs"
      target_resource_id = azapi_resource.foundry.id
      category_group     = null
      categories         = ["Audit"]
    }
    foundry_project = {
      name               = "foundry-project-logs"
      target_resource_id = azurerm_cognitive_account_project.lab.id
      category_group     = "Audit"
      categories         = []
    }
    language = {
      name               = "audit-to-law"
      target_resource_id = azurerm_cognitive_account.language_pii.id
      category_group     = null
      categories         = ["Audit"]
    }
    search = {
      name               = "audit-to-law"
      target_resource_id = azurerm_search_service.search.id
      category_group     = "audit"
      categories         = []
    }
    sql_master = {
      name               = "audit-to-law"
      target_resource_id = "${azurerm_mssql_server.sql.id}/databases/master"
      category_group     = "audit"
      categories         = []
    }
    sql_database = {
      name               = "sql-diagnostics"
      target_resource_id = azurerm_mssql_database.customer.id
      category_group     = "audit"
      categories         = []
    }
  }
}

resource "azurerm_monitor_diagnostic_setting" "audit" {
  for_each = local.audit_diagnostic_targets

  name                       = each.value.name
  target_resource_id         = each.value.target_resource_id
  log_analytics_workspace_id = azurerm_log_analytics_workspace.logs.id

  dynamic "enabled_log" {
    for_each = each.value.category_group == null ? [] : [each.value.category_group]
    content {
      category_group = enabled_log.value
    }
  }

  dynamic "enabled_log" {
    for_each = toset(each.value.categories)
    content {
      category = enabled_log.value
    }
  }
}

resource "azurerm_mssql_server_extended_auditing_policy" "sql" {
  server_id              = azurerm_mssql_server.sql.id
  enabled                = true
  log_monitoring_enabled = true

  audit_actions_and_groups = [
    "SUCCESSFUL_DATABASE_AUTHENTICATION_GROUP",
    "FAILED_DATABASE_AUTHENTICATION_GROUP",
    "BATCH_COMPLETED_GROUP",
  ]

  depends_on = [
    azurerm_monitor_diagnostic_setting.audit["sql_master"],
    azurerm_monitor_diagnostic_setting.audit["sql_database"],
  ]
}

resource "azurerm_mssql_server_microsoft_support_auditing_policy" "sql" {
  server_id              = azurerm_mssql_server.sql.id
  enabled                = true
  log_monitoring_enabled = true

  depends_on = [
    azurerm_monitor_diagnostic_setting.audit["sql_master"],
    azurerm_monitor_diagnostic_setting.audit["sql_database"],
  ]
}

resource "azurerm_application_insights" "lab" {
  name                = "appi-${var.project_name}-${var.environment}"
  location            = azurerm_resource_group.lab.location
  resource_group_name = azurerm_resource_group.lab.name
  workspace_id        = azurerm_log_analytics_workspace.logs.id
  application_type    = "web"

  # Workspace-based retention follows the Log Analytics workspace. This matches
  # that workspace's 30-day retention. The provider's 100 GB daily cap is the
  # Application Insights platform default.
  retention_in_days = 30

  tags = {
    project     = var.project_name
    environment = var.environment
    component   = "monitoring"
  }
}
