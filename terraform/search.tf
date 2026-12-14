locals {
  search_index_a_scope = "${azurerm_search_service.search.id}/indexes/${var.search_index_a}"
  search_index_b_scope = "${azurerm_search_service.search.id}/indexes/${var.search_index_b}"
  search_endpoint      = "https://${azurerm_search_service.search.name}.search.windows.net"
}

resource "azurerm_search_service" "search" {
  name                = "srch-${var.project_name}-${var.environment}"
  resource_group_name = azurerm_resource_group.lab.name
  location            = azurerm_resource_group.lab.location

  sku = "free"

  # Entra ID / RBAC for data-plane access. Runtime MCP access must not use API keys.
  local_authentication_enabled  = false
  public_network_access_enabled = true

  tags = {
    project     = var.project_name
    environment = var.environment
    milestone   = "2"
    component   = "ai-search"
  }
}

# MCP runtime: read-only, index-scoped. Do not grant service-wide Search access.
resource "azurerm_role_assignment" "mcp_search_index_a_reader" {
  scope                = local.search_index_a_scope
  role_definition_name = "Search Index Data Reader"
  principal_id         = azurerm_user_assigned_identity.mcp.principal_id
}

resource "azurerm_role_assignment" "mcp_search_index_b_reader" {
  scope                = local.search_index_b_scope
  role_definition_name = "Search Index Data Reader"
  principal_id         = azurerm_user_assigned_identity.mcp.principal_id
}

# Native Toolbox Search on a network-injected Foundry account: the data proxy
# authenticates as the project system-assigned identity (Microsoft Entra
# project managed identity). The CognitiveSearch AAD connection may also use
# the parent account identity. The native azure_ai_search tool requires
# Microsoft's documented pair at search-service scope; index-scoped Search
# Index Data Reader returns HTTP 403 from the data proxy.
resource "azurerm_role_assignment" "foundry_search_service_contributor" {
  scope                = azurerm_search_service.search.id
  role_definition_name = "Search Service Contributor"
  principal_id         = azapi_resource.foundry.identity[0].principal_id
  principal_type       = "ServicePrincipal"
}

resource "azurerm_role_assignment" "foundry_search_index_data_contributor" {
  scope                = azurerm_search_service.search.id
  role_definition_name = "Search Index Data Contributor"
  principal_id         = azapi_resource.foundry.identity[0].principal_id
  principal_type       = "ServicePrincipal"
}

resource "azurerm_role_assignment" "foundry_project_search_service_contributor" {
  scope                = azurerm_search_service.search.id
  role_definition_name = "Search Service Contributor"
  principal_id         = azurerm_cognitive_account_project.lab.identity[0].principal_id
  principal_type       = "ServicePrincipal"
}

resource "azurerm_role_assignment" "foundry_project_search_index_data_contributor" {
  scope                = azurerm_search_service.search.id
  role_definition_name = "Search Index Data Contributor"
  principal_id         = azurerm_cognitive_account_project.lab.identity[0].principal_id
  principal_type       = "ServicePrincipal"
}

moved {
  from = azurerm_role_assignment.foundry_search_index_c_reader
  to   = azurerm_role_assignment.foundry_search_index_data_contributor
}

# Pipeline / bootstrap identity: create indexes and upload documents.
# This must not be granted to the MCP runtime identity.
resource "azurerm_role_assignment" "search_bootstrap_service_contributor" {
  scope                = azurerm_search_service.search.id
  role_definition_name = "Search Service Contributor"
  principal_id         = data.azurerm_client_config.current.object_id
}

resource "azurerm_role_assignment" "search_bootstrap_data_contributor" {
  scope                = azurerm_search_service.search.id
  role_definition_name = "Search Index Data Contributor"
  principal_id         = data.azurerm_client_config.current.object_id
}
