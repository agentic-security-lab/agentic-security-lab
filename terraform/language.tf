# Free-tier Azure AI Language used only to inspect customer-case writes.
# Keys are disabled. The MCP user-assigned identity calls the data plane.
resource "azurerm_cognitive_account" "language_pii" {
  name                = "${var.project_name}-${var.environment}-lang-pii"
  resource_group_name = azurerm_resource_group.lab.name
  location            = azurerm_resource_group.lab.location
  kind                = "TextAnalytics"
  sku_name            = "F0"

  custom_subdomain_name         = "${var.project_name}-${var.environment}-lang-pii"
  local_auth_enabled            = false
  public_network_access_enabled = true

  tags = {
    project     = var.project_name
    environment = var.environment
    component   = "language-pii"
  }
}

resource "azurerm_role_assignment" "mcp_language_reader" {
  scope                = azurerm_cognitive_account.language_pii.id
  role_definition_name = "Cognitive Services Language Reader"
  principal_id         = azurerm_user_assigned_identity.mcp.principal_id
}