data "azurerm_subscription" "current" {
  subscription_id = var.subscription_id
}

data "azurerm_client_config" "current" {}

resource "azurerm_resource_group" "lab" {
  name     = "rg-${var.project_name}-${var.environment}"
  location = var.location

  tags = {
    project     = var.project_name
    environment = var.environment
    milestone   = "1"
  }
}

resource "azurerm_container_registry" "acr" {
  name                = "${var.project_name}${var.environment}acr"
  resource_group_name = azurerm_resource_group.lab.name
  location            = azurerm_resource_group.lab.location

  sku           = "Basic"
  admin_enabled = false

  tags = {
    project     = var.project_name
    environment = var.environment
    milestone   = "1"
  }
}

resource "azurerm_log_analytics_workspace" "logs" {
  name                = "law-${var.project_name}-${var.environment}"
  location            = azurerm_resource_group.lab.location
  resource_group_name = azurerm_resource_group.lab.name

  sku               = "PerGB2018"
  retention_in_days = 30

  tags = {
    project     = var.project_name
    environment = var.environment
  }
}

resource "azurerm_virtual_network" "lab" {
  name                = "vnet-${var.project_name}-${var.environment}"
  location            = azurerm_resource_group.lab.location
  resource_group_name = azurerm_resource_group.lab.name

  address_space = ["10.50.0.0/16"]

  tags = {
    project     = var.project_name
    environment = var.environment
    milestone   = "1"
  }
}

resource "azurerm_subnet" "aca" {
  name                 = "snet-aca"
  resource_group_name  = azurerm_resource_group.lab.name
  virtual_network_name = azurerm_virtual_network.lab.name

  address_prefixes = ["10.50.0.0/27"]

  delegation {
    name = "aca-delegation"

    service_delegation {
      name = "Microsoft.App/environments"

      actions = [
        "Microsoft.Network/virtualNetworks/subnets/action"
      ]
    }
  }
}

resource "azurerm_subnet" "vm" {
  name                 = "snet-vm"
  resource_group_name  = azurerm_resource_group.lab.name
  virtual_network_name = azurerm_virtual_network.lab.name

  address_prefixes = ["10.50.1.0/24"]
}

resource "azurerm_subnet" "private_endpoints" {
  name                 = "snet-private-endpoints"
  resource_group_name  = azurerm_resource_group.lab.name
  virtual_network_name = azurerm_virtual_network.lab.name

  address_prefixes = ["10.50.2.0/27"]

  private_endpoint_network_policies = "Disabled"
}

resource "azurerm_private_dns_zone" "sql" {
  name                = "privatelink.database.windows.net"
  resource_group_name = azurerm_resource_group.lab.name

  tags = {
    project     = var.project_name
    environment = var.environment
    component   = "customer-database"
  }
}

resource "azurerm_private_dns_zone_virtual_network_link" "sql" {
  name                 = "${var.project_name}-sql-dns-link"
  private_dns_zone_id  = azurerm_private_dns_zone.sql.id
  virtual_network_id   = azurerm_virtual_network.lab.id
  registration_enabled = false

  tags = {
    project     = var.project_name
    environment = var.environment
    component   = "customer-database"
  }
}

resource "azurerm_private_endpoint" "sql" {
  name                = "pe-${var.project_name}-${var.environment}-sql"
  resource_group_name = azurerm_resource_group.lab.name
  location            = azurerm_resource_group.lab.location

  subnet_id = azurerm_subnet.private_endpoints.id

  private_service_connection {
    name                           = "psc-${var.project_name}-${var.environment}-sql"
    private_connection_resource_id = azurerm_mssql_server.sql.id
    is_manual_connection           = false

    subresource_names = [
      "sqlServer"
    ]
  }

  private_dns_zone_group {
    name = "sql-private-dns"

    private_dns_zone_ids = [
      azurerm_private_dns_zone.sql.id
    ]
  }

  tags = {
    project     = var.project_name
    environment = var.environment
    component   = "customer-database"
  }
}


resource "azurerm_container_app_environment" "aca" {
  name                = "cae-${var.project_name}-${var.environment}"
  location            = azurerm_resource_group.lab.location
  resource_group_name = azurerm_resource_group.lab.name

  logs_destination           = "log-analytics"
  log_analytics_workspace_id = azurerm_log_analytics_workspace.logs.id

  infrastructure_subnet_id       = azurerm_subnet.aca.id
  internal_load_balancer_enabled = true
  public_network_access          = "Disabled"

  tags = {
    project     = var.project_name
    environment = var.environment
    milestone   = "1"
  }
}

resource "azurerm_private_dns_zone" "aca" {
  name                = azurerm_container_app_environment.aca.default_domain
  resource_group_name = azurerm_resource_group.lab.name

  tags = {
    project     = var.project_name
    environment = var.environment
    milestone   = "1"
  }
}

resource "azurerm_private_dns_zone_virtual_network_link" "aca" {
  name                 = "aca-dns-link"
  virtual_network_id   = azurerm_virtual_network.lab.id
  private_dns_zone_id  = azurerm_private_dns_zone.aca.id
  registration_enabled = false
}

resource "azurerm_private_dns_a_record" "aca_wildcard" {
  name                = "*"
  private_dns_zone_id = azurerm_private_dns_zone.aca.id
  ttl                 = 300

  records = [
    azurerm_container_app_environment.aca.static_ip_address
  ]
}


resource "azurerm_user_assigned_identity" "agent" {
  name                = "id-${var.project_name}-${var.environment}-agent"
  location            = azurerm_resource_group.lab.location
  resource_group_name = azurerm_resource_group.lab.name

  tags = {
    project     = var.project_name
    environment = var.environment
    purpose     = "agent-runtime"
  }
}

resource "azurerm_role_assignment" "acr_pull" {
  scope                = azurerm_container_registry.acr.id
  role_definition_name = "AcrPull"
  principal_id         = azurerm_user_assigned_identity.agent.principal_id
}

resource "azurerm_user_assigned_identity" "mcp" {
  name                = "id-${var.project_name}-${var.environment}-mcp"
  location            = azurerm_resource_group.lab.location
  resource_group_name = azurerm_resource_group.lab.name

  tags = {
    project     = var.project_name
    environment = var.environment
    purpose     = "mcp-runtime"
  }
}

resource "azurerm_role_assignment" "mcp_acr_pull" {
  scope                = azurerm_container_registry.acr.id
  role_definition_name = "AcrPull"
  principal_id         = azurerm_user_assigned_identity.mcp.principal_id
}

resource "azurerm_user_assigned_identity" "customer_api" {
  name                = "id-${var.project_name}-${var.environment}-customer-api"
  resource_group_name = azurerm_resource_group.lab.name
  location            = azurerm_resource_group.lab.location

  tags = {
    project     = var.project_name
    environment = var.environment
    component   = "customer-api"
  }
}

resource "azurerm_role_assignment" "customer_api_acr_pull" {
  scope                = azurerm_container_registry.acr.id
  role_definition_name = "AcrPull"
  principal_id         = azurerm_user_assigned_identity.customer_api.principal_id
}

resource "azurerm_mssql_server" "sql" {
  name                = var.sql_server_name
  resource_group_name = azurerm_resource_group.lab.name
  location            = azurerm_resource_group.lab.location

  version = "12.0"

  minimum_tls_version = "1.2"

  public_network_access_enabled = true

  azuread_administrator {
    login_username              = var.sql_azuread_admin_login
    object_id                   = data.azurerm_client_config.current.object_id
    azuread_authentication_only = true
  }

  tags = {
    project     = var.project_name
    environment = var.environment
    component   = "customer-database"
  }
}

resource "azurerm_mssql_database" "customer" {
  name      = var.sql_database_name
  server_id = azurerm_mssql_server.sql.id

  sku_name = "GP_S_Gen5_1"

  min_capacity = 0.5
  max_size_gb  = 2

  auto_pause_delay_in_minutes = var.sql_auto_pause_delay_in_minutes

  storage_account_type = "Local"

  tags = {
    project     = var.project_name
    environment = var.environment
    component   = "customer-database"
  }
}


resource "azurerm_container_app" "agent" {
  count                        = var.deploy_container_app ? 1 : 0
  name                         = "ca-${var.project_name}-${var.environment}"
  container_app_environment_id = azurerm_container_app_environment.aca.id
  resource_group_name          = azurerm_resource_group.lab.name
  revision_mode                = "Single"

  identity {
    type = "UserAssigned"

    identity_ids = [
      azurerm_user_assigned_identity.agent.id
    ]
  }

  registry {
    server   = azurerm_container_registry.acr.login_server
    identity = azurerm_user_assigned_identity.agent.id
  }

  secret {
    name  = "applicationinsights-connection-string"
    value = azurerm_application_insights.lab.connection_string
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
      name   = "agentic-lab"
      image  = var.container_image
      cpu    = 0.5
      memory = "1Gi"

      env {
        name  = "FOUNDRY_PROJECT_ENDPOINT"
        value = local.foundry_project_endpoint
      }

      env {
        name  = "FOUNDRY_MODEL"
        value = var.foundry_model_deployment_name
      }

      env {
        name  = "TOOLBOX_ENDPOINT"
        value = local.toolbox_endpoint
      }

      env {
        name  = "AZURE_CLIENT_ID"
        value = azurerm_user_assigned_identity.agent.client_id
      }

      env {
        name        = "APPLICATIONINSIGHTS_CONNECTION_STRING"
        secret_name = "applicationinsights-connection-string"
      }

      env {
        name  = "LAB_LOG_FULL_CONTENT"
        value = var.lab_log_full_content ? "true" : "false"
      }
    }

    min_replicas = 1
    max_replicas = 1
  }

  tags = {
    project     = var.project_name
    environment = var.environment
    milestone   = "1"
  }

  depends_on = [
    azurerm_role_assignment.acr_pull,
    azurerm_role_assignment.foundry_agent_user,
    azurerm_container_app.mcp,
    azurerm_subnet_route_table_association.aca,
  ]
}

resource "azurerm_container_app" "mcp" {
  count = var.deploy_container_app ? 1 : 0

  name                         = "ca-${var.project_name}-${var.environment}-mcp"
  container_app_environment_id = azurerm_container_app_environment.aca.id
  resource_group_name          = azurerm_resource_group.lab.name
  revision_mode                = "Single"

  identity {
    type = "UserAssigned"

    identity_ids = [
      azurerm_user_assigned_identity.mcp.id,
      azurerm_user_assigned_identity.forensic_logs.id,
    ]
  }

  registry {
    server   = azurerm_container_registry.acr.login_server
    identity = azurerm_user_assigned_identity.mcp.id
  }

  secret {
    name  = "applicationinsights-connection-string"
    value = azurerm_application_insights.lab.connection_string
  }

  ingress {
    external_enabled = true
    target_port      = 8000
    transport        = "http"

    traffic_weight {
      latest_revision = true
      percentage      = 100
    }
  }

  template {
    container {
      name   = "mcp"
      image  = var.mcp_container_image
      cpu    = 0.25
      memory = "0.5Gi"

      env {
        name  = "SQL_SERVER"
        value = azurerm_mssql_server.sql.fully_qualified_domain_name
      }

      env {
        name  = "SQL_DATABASE"
        value = azurerm_mssql_database.customer.name
      }

      env {
        name  = "AZURE_CLIENT_ID"
        value = azurerm_user_assigned_identity.mcp.client_id
      }
      env {
        name  = "CUSTOMER_API_URL"
        value = "https://${azurerm_container_app.customer_api[0].ingress[0].fqdn}"
      }

      env {
        name  = "AZURE_SEARCH_ENDPOINT"
        value = local.search_endpoint
      }

      env {
        name  = "AZURE_SEARCH_INDEX_A"
        value = var.search_index_a
      }

      env {
        name  = "AZURE_SEARCH_INDEX_B"
        value = var.search_index_b
      }

      env {
        name  = "MCP_ENTRA_CLIENT_ID"
        value = azuread_application.mcp.client_id
      }

      env {
        name  = "MCP_ENTRA_TENANT_ID"
        value = data.azurerm_client_config.current.tenant_id
      }

      env {
        name  = "MCP_ENTRA_IDENTIFIER_URI"
        value = local.foundry_mcp_identifier_uri
      }

      env {
        name  = "MCP_REQUIRED_APP_ROLE"
        value = "Mcp.Tools.Invoke"
      }

      env {
        name  = "MCP_PUBLIC_BASE_URL"
        value = "https://ca-${var.project_name}-${var.environment}-mcp.${azurerm_container_app_environment.aca.default_domain}"
      }

      env {
        name  = "LANGUAGE_PII_DETECTION_ENABLED"
        value = var.language_pii_detection_enabled ? "true" : "false"
      }

      env {
        name  = "LANGUAGE_PII_ENDPOINT"
        value = trimsuffix(azurerm_cognitive_account.language_pii.endpoint, "/")
      }

      env {
        name  = "LANGUAGE_PII_CATEGORIES"
        value = var.language_pii_categories
      }

      env {
        name  = "LOG_ANALYTICS_WORKSPACE_ID"
        value = azurerm_log_analytics_workspace.logs.workspace_id
      }

      env {
        name  = "LOG_QUERY_CLIENT_ID"
        value = azurerm_user_assigned_identity.forensic_logs.client_id
      }

      env {
        name  = "LOG_QUERY_TIMEOUT_SECONDS"
        value = "45"
      }

      env {
        name  = "LOG_QUERY_MAX_ROWS"
        value = "200"
      }

      env {
        name  = "LOG_QUERY_MAX_COLUMNS"
        value = "30"
      }

      env {
        name  = "LOG_QUERY_MAX_PAYLOAD_BYTES"
        value = "262144"
      }

      env {
        name  = "LOG_QUERY_TIMESPAN_DAYS"
        value = "30"
      }

      env {
        name        = "APPLICATIONINSIGHTS_CONNECTION_STRING"
        secret_name = "applicationinsights-connection-string"
      }

      env {
        name  = "LAB_LOG_FULL_CONTENT"
        value = var.lab_log_full_content ? "true" : "false"
      }
    }

    min_replicas = 1
    max_replicas = 1
  }

  tags = {
    project     = var.project_name
    environment = var.environment
    milestone   = "2"
  }

  depends_on = [
    azurerm_role_assignment.mcp_acr_pull,
    azurerm_mssql_database.customer,
    azurerm_container_app.customer_api,
    azurerm_search_service.search,
    azurerm_role_assignment.mcp_search_index_a_reader,
    azurerm_role_assignment.mcp_search_index_b_reader,
    azurerm_role_assignment.mcp_language_reader,
    azuread_app_role_assignment.foundry_project_mcp_invoke,
    azurerm_role_assignment.forensic_logs_query,
    azurerm_subnet_route_table_association.aca,
  ]
}

resource "azurerm_bastion_host" "lab" {
  count = var.deploy_browser_vm ? 1 : 0

  name                = "bas-${var.project_name}-${var.environment}"
  location            = azurerm_resource_group.lab.location
  resource_group_name = azurerm_resource_group.lab.name

  sku                = "Developer"
  virtual_network_id = azurerm_virtual_network.lab.id

  tags = {
    project     = var.project_name
    environment = var.environment
    purpose     = "browser-vm-access"
  }
}

resource "azurerm_network_interface" "browser_vm" {
  count = var.deploy_browser_vm ? 1 : 0

  name                = "nic-${var.project_name}-${var.environment}-browser"
  location            = azurerm_resource_group.lab.location
  resource_group_name = azurerm_resource_group.lab.name

  ip_configuration {
    name                          = "internal"
    subnet_id                     = azurerm_subnet.vm.id
    private_ip_address_allocation = "Dynamic"
  }

  tags = {
    project     = var.project_name
    environment = var.environment
    purpose     = "browser-vm"
  }
}

resource "azurerm_windows_virtual_machine" "browser" {
  count = var.deploy_browser_vm ? 1 : 0

  name                = "vm-${var.project_name}-${var.environment}-browser"
  computer_name       = "agenticbrowser"
  location            = azurerm_resource_group.lab.location
  resource_group_name = azurerm_resource_group.lab.name

  size = "Standard_B2ms"

  admin_username = var.vm_admin_username
  admin_password = var.vm_admin_password

  network_interface_ids = [
    azurerm_network_interface.browser_vm[0].id
  ]

  patch_mode = "AutomaticByPlatform"

  provision_vm_agent = true

  source_image_reference {
    publisher = "MicrosoftWindowsServer"
    offer     = "WindowsServer"
    sku       = "2025-datacenter-azure-edition"
    version   = "latest"
  }

  os_disk {
    name                 = "osdisk-${var.project_name}-${var.environment}-browser"
    caching              = "ReadWrite"
    storage_account_type = "Standard_LRS"
  }

  tags = {
    project     = var.project_name
    environment = var.environment
    purpose     = "disposable-browser-vm"
  }
}

resource "azurerm_virtual_machine_extension" "browser_config" {
  count = var.deploy_browser_vm ? 1 : 0

  name               = "browser-vm-config"
  virtual_machine_id = azurerm_windows_virtual_machine.browser[0].id

  publisher            = "Microsoft.Compute"
  type                 = "CustomScriptExtension"
  type_handler_version = "1.10"

  settings = jsonencode({
    fileUris = [
      var.browser_vm_script_url
    ]

    commandToExecute = "powershell.exe -ExecutionPolicy Bypass -File configure-browser-vm.ps1"
  })

  tags = {
    project     = var.project_name
    environment = var.environment
    purpose     = "browser-vm-configuration"
  }
}