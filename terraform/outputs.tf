output "resource_group_name" {
  value = azurerm_resource_group.lab.name
}

output "acr_name" {
  value = azurerm_container_registry.acr.name
}

output "acr_login_server" {
  value = azurerm_container_registry.acr.login_server
}

output "container_app_name" {
  value = var.deploy_container_app ? azurerm_container_app.agent[0].name : null
}

output "container_app_url" {
  value = var.deploy_container_app ? "https://${azurerm_container_app.agent[0].ingress[0].fqdn}" : null
}

output "managed_identity_client_id" {
  value = azurerm_user_assigned_identity.agent.client_id
}

output "managed_identity_principal_id" {
  value = azurerm_user_assigned_identity.agent.principal_id
}

output "foundry_resource_id" {
  value = azapi_resource.foundry.id
}

output "foundry_project_endpoint" {
  value = local.foundry_project_endpoint
}

output "foundry_model_deployment_name" {
  value = azurerm_cognitive_deployment.gpt_4_1.name
}

output "foundry_guardrail_name" {
  value = azurerm_cognitive_account_rai_policy.baseline.name
}

output "foundry_toolbox_name" {
  value = var.foundry_toolbox_name
}

output "foundry_toolbox_endpoint" {
  value = local.toolbox_endpoint
}

output "foundry_toolbox_guardrail_id" {
  value = azapi_resource.toolbox_baseline.id
}

output "foundry_mcp_connection_name" {
  value = var.foundry_mcp_connection_name
}

output "foundry_mcp_audience" {
  value = local.foundry_mcp_identifier_uri
}

output "mcp_server_url" {
  value = var.deploy_container_app ? "https://${azurerm_container_app.mcp[0].ingress[0].fqdn}/mcp" : null
}

output "toolbox_deployer_job_name" {
  value = azurerm_container_app_job.toolbox_deployer.name
}

output "sql_server_name" {
  value = azurerm_mssql_server.sql.name
}

output "sql_server_fqdn" {
  value = azurerm_mssql_server.sql.fully_qualified_domain_name
}

output "sql_database_name" {
  value = azurerm_mssql_database.customer.name
}

output "mcp_managed_identity_client_id" {
  value = azurerm_user_assigned_identity.mcp.client_id
}

output "customer_api_fqdn" {
  value = var.deploy_container_app ? azurerm_container_app.customer_api[0].ingress[0].fqdn : null
}

output "search_service_name" {
  value = azurerm_search_service.search.name
}

output "search_endpoint" {
  value = local.search_endpoint
}

output "search_index_a" {
  value = var.search_index_a
}

output "search_index_b" {
  value = var.search_index_b
}

output "search_index_c" {
  value = var.search_index_c
}

output "language_pii_endpoint" {
  value = trimsuffix(azurerm_cognitive_account.language_pii.endpoint, "/")
}

output "forensic_container_app_url" {
  value = var.deploy_container_app ? "https://${azurerm_container_app.forensic[0].ingress[0].fqdn}" : null
}

output "forensic_model_deployment_name" {
  value = azurerm_cognitive_deployment.gpt_5_4_mini.name
}

output "forensic_agent_identity_client_id" {
  value = var.forensic_agent_identity_client_id
}

output "forensic_container_identity_principal_id" {
  value = azurerm_user_assigned_identity.forensic.principal_id
}

output "application_insights_connection_string" {
  description = "Workspace-based Application Insights ingestion connection string for the customer agent and MCP server"
  value       = azurerm_application_insights.lab.connection_string
  sensitive   = true
}

output "firewall_name" {
  value = try(one(azurerm_firewall.lab[*].name), null)
}

output "firewall_private_ip" {
  description = "Next hop for the Container Apps default route. Null when the firewall is not deployed."
  value = try(one([
    for firewall in azurerm_firewall.lab : one(firewall.ip_configuration).private_ip_address
  ]), null)
}

output "firewall_public_ip" {
  value = try(one(azurerm_public_ip.firewall[*].ip_address), null)
}

output "firewall_management_public_ip" {
  value = try(one(azurerm_public_ip.firewall_management[*].ip_address), null)
}

output "container_apps_route_table_name" {
  value = try(one(azurerm_route_table.aca_egress[*].name), null)
}