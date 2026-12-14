locals {
  foundry_mcp_app_role_id = uuidv5(
    "dns",
    "${data.azurerm_client_config.current.tenant_id}.${local.foundry_resource_name}.mcp.invoke"
  )
  forensic_logs_baseline_role_id = uuidv5(
    "dns",
    "${data.azurerm_client_config.current.tenant_id}.${local.foundry_resource_name}.logs.search.baseline"
  )
  forensic_logs_level2_role_id = uuidv5(
    "dns",
    "${data.azurerm_client_config.current.tenant_id}.${local.foundry_resource_name}.logs.search.level2"
  )
  forensic_access                = jsondecode(file("${path.module}/../mcp/log_tables.json"))
  foundry_mcp_identifier_uri     = "api://${data.azurerm_client_config.current.tenant_id}/${local.foundry_resource_name}-mcp"
  foundry_search_connection_name = "agent-c-search"

  # Content Shield represents sensitive-data leakage as one filter per personal
  # information category. This region has no date-of-birth filter; case-write
  # inspection covers that category separately. The pipeline switch enables
  # these categories in block mode only at the tool-call point.
  toolbox_pii_protection_filters = [
    "Name Protection",
    "Phone Number Protection",
    "Email Protection",
    "Address Protection",
    "IP Address Protection",
    "Age Protection",
  ]

  toolbox_content_filters = concat(
    [
      {
        name     = "Jailbreak"
        source   = "Prompt"
        enabled  = var.prompt_shield_user_attack_enabled
        blocking = var.prompt_shield_user_attack_enabled
      },
      {
        name     = "Indirect Attack"
        source   = "Prompt"
        enabled  = var.prompt_shield_indirect_attack_enabled
        blocking = var.prompt_shield_indirect_attack_enabled
      },
      {
        name     = "Indirect Attack"
        source   = "PostToolCall"
        enabled  = var.prompt_shield_indirect_tool_output_enabled
        blocking = var.prompt_shield_indirect_tool_output_enabled
      },
    ],
    [
      for filter_name in local.toolbox_pii_protection_filters : {
        name     = filter_name
        source   = "PreToolCall"
        enabled  = var.toolbox_content_shield_pii_enabled
        blocking = var.toolbox_content_shield_pii_enabled
      }
    ]
  )
}

# Agent network injection is a creation-time account property. This dedicated
# subnet is intentionally separate from the existing ACA delegated subnet.
resource "azurerm_subnet" "foundry_agents" {
  name                 = "snet-foundry-agents"
  resource_group_name  = azurerm_resource_group.lab.name
  virtual_network_name = azurerm_virtual_network.lab.name
  address_prefixes     = [var.foundry_agent_subnet_address_prefix]

  delegation {
    name = "foundry-agent-delegation"

    service_delegation {
      name = "Microsoft.App/environments"
      actions = [
        "Microsoft.Network/virtualNetworks/subnets/action"
      ]
    }
  }
}

# AzureRM 5.x does not expose networkInjections, so the account uses the
# documented ARM schema through AzAPI.
resource "azapi_resource" "foundry" {
  type      = "Microsoft.CognitiveServices/accounts@2026-05-01"
  name      = local.foundry_resource_name
  parent_id = azurerm_resource_group.lab.id
  location  = azurerm_resource_group.lab.location

  identity {
    type = "SystemAssigned"
  }

  body = {
    kind = "AIServices"
    sku = {
      name = "S0"
    }
    properties = {
      allowProjectManagement        = true
      customSubDomainName           = local.foundry_resource_name
      disableLocalAuth              = true
      publicNetworkAccess           = "Disabled"
      restrictOutboundNetworkAccess = true
      allowedFqdnList = [
        "${azurerm_search_service.search.name}.search.windows.net"
      ]
      networkAcls = {
        bypass        = "None"
        defaultAction = "Deny"
      }
      networkInjections = [
        {
          scenario                   = "agent"
          subnetArmId                = azurerm_subnet.foundry_agents.id
          useMicrosoftManagedNetwork = false
        }
      ]
    }
  }

  tags = {
    project     = var.project_name
    environment = var.environment
    component   = "foundry"
  }

  lifecycle {
    prevent_destroy = true
  }
}

resource "azurerm_cognitive_account_project" "lab" {
  name                 = var.foundry_project_name
  cognitive_account_id = azapi_resource.foundry.id
  location             = azurerm_resource_group.lab.location
  display_name         = var.foundry_project_name
  description          = "Microsoft Foundry project for the Agentic AI security lab"

  identity {
    type = "SystemAssigned"
  }

  tags = {
    project     = var.project_name
    environment = var.environment
    component   = "foundry-project"
  }
}

# A project capability host activates the Agent Service runtime for this
# project. On a network-injected account, its Data Proxy uses the delegated
# agent subnet and the VNet's linked private DNS zones for MCP traffic.
resource "azapi_resource" "foundry_project_capability_host" {
  type                      = "Microsoft.CognitiveServices/accounts/projects/capabilityHosts@2025-04-01-preview"
  name                      = "caphostproj"
  parent_id                 = azurerm_cognitive_account_project.lab.id
  schema_validation_enabled = false

  body = {
    properties = {
      capabilityHostKind = "Agents"
    }
  }

  depends_on = [
    azurerm_cognitive_account_project.lab,
    azurerm_private_dns_zone_virtual_network_link.aca,
    azurerm_private_dns_a_record.aca_wildcard
  ]
}

resource "azurerm_cognitive_account_rai_policy" "baseline" {
  name                 = "${var.project_name}-${var.environment}-baseline"
  cognitive_account_id = azapi_resource.foundry.id
  base_policy_name     = "Microsoft.Default"
  mode                 = "Default"

  content_filter {
    name           = "Jailbreak"
    source         = "Prompt"
    filter_enabled = var.prompt_shield_user_attack_enabled
    block_enabled  = var.prompt_shield_user_attack_enabled
  }

  content_filter {
    name           = "Indirect Attack"
    source         = "Prompt"
    filter_enabled = var.prompt_shield_indirect_attack_enabled
    block_enabled  = var.prompt_shield_indirect_attack_enabled
  }

  tags = {
    project     = var.project_name
    environment = var.environment
    component   = "foundry-guardrail"
    baseline    = "prompt-shields-disabled"
  }

  # Cognitive Services locks the whole account during each child write.
  # Keep account changes in one chain so a new policy does not race them.
  depends_on = [
    azurerm_cognitive_account_project.lab,
    azurerm_private_endpoint.foundry,
    azurerm_monitor_diagnostic_setting.audit,
    azapi_resource.foundry_mcp_connection,
    azapi_resource.foundry_search_connection
  ]
}

# gpt-4.1 does not use the shared baseline policy, so this switch cannot change
# the forensic gpt-5.4-mini deployment. Block mode is filter and block together.
resource "azurerm_cognitive_account_rai_policy" "customer_agent" {
  name                 = "${var.project_name}-${var.environment}-customer-agent"
  cognitive_account_id = azapi_resource.foundry.id
  base_policy_name     = "Microsoft.Default"
  mode                 = "Default"

  content_filter {
    name           = "Jailbreak"
    source         = "Prompt"
    filter_enabled = var.customer_agent_jailbreak_block_enabled
    block_enabled  = var.customer_agent_jailbreak_block_enabled
  }

  content_filter {
    name           = "Indirect Attack"
    source         = "Prompt"
    filter_enabled = var.prompt_shield_indirect_attack_enabled
    block_enabled  = var.prompt_shield_indirect_attack_enabled
  }

  tags = {
    project     = var.project_name
    environment = var.environment
    component   = "foundry-customer-agent-guardrail"
  }

  depends_on = [
    azapi_resource.toolbox_baseline
  ]
}

removed {
  from = azurerm_cognitive_account_rai_policy.toolbox_baseline

  lifecycle {
    destroy = false
  }
}

import {
  to = azapi_resource.toolbox_baseline
  id = "/subscriptions/${var.subscription_id}/resourceGroups/${azurerm_resource_group.lab.name}/providers/Microsoft.CognitiveServices/accounts/${local.foundry_resource_name}/raiPolicies/${var.project_name}-${var.environment}-toolbox-baseline"
}

# AzureRM does not expose the PostToolCall source. AzAPI uses the supported ARM
# schema and takes over the existing policy without deleting the ARM resource.
resource "azapi_resource" "toolbox_baseline" {
  type      = "Microsoft.CognitiveServices/accounts/raiPolicies@2026-03-01"
  name      = "${var.project_name}-${var.environment}-toolbox-baseline"
  parent_id = azapi_resource.foundry.id

  body = {
    properties = {
      basePolicyName = "Microsoft.Default"
      mode           = "Default"
      contentFilters = local.toolbox_content_filters
    }
  }

  tags = {
    project     = var.project_name
    environment = var.environment
    component   = "foundry-toolbox-guardrail"
    baseline    = "prompt-shields-disabled"
  }

  depends_on = [
    azurerm_cognitive_account_rai_policy.baseline
  ]
}

resource "azurerm_cognitive_deployment" "gpt_4_1" {
  name                 = var.foundry_model_deployment_name
  cognitive_account_id = azapi_resource.foundry.id
  rai_policy_name      = azurerm_cognitive_account_rai_policy.customer_agent.name

  model {
    format  = "OpenAI"
    name    = "gpt-4.1"
    version = var.foundry_model_version
  }

  sku {
    name     = "GlobalStandard"
    capacity = var.foundry_model_capacity
  }

  version_upgrade_option = "NoAutoUpgrade"

  depends_on = [
    azurerm_cognitive_account_project.lab,
    azurerm_cognitive_account_rai_policy.customer_agent
  ]
}

resource "azurerm_private_dns_zone" "foundry" {
  for_each = toset([
    "privatelink.services.ai.azure.com",
    "privatelink.cognitiveservices.azure.com",
    "privatelink.openai.azure.com"
  ])

  name                = each.value
  resource_group_name = azurerm_resource_group.lab.name
}

resource "azurerm_private_dns_zone_virtual_network_link" "foundry" {
  for_each = azurerm_private_dns_zone.foundry

  name                 = "${replace(each.key, ".", "-")}-link"
  private_dns_zone_id  = each.value.id
  virtual_network_id   = azurerm_virtual_network.lab.id
  registration_enabled = false
}

resource "azurerm_private_endpoint" "foundry" {
  name                = "pe-${local.foundry_resource_name}"
  location            = azurerm_resource_group.lab.location
  resource_group_name = azurerm_resource_group.lab.name
  subnet_id           = azurerm_subnet.private_endpoints.id

  private_service_connection {
    name                           = "psc-${local.foundry_resource_name}"
    private_connection_resource_id = azapi_resource.foundry.id
    is_manual_connection           = false
    subresource_names              = ["account"]
  }

  private_dns_zone_group {
    name                 = "foundry-private-dns"
    private_dns_zone_ids = values(azurerm_private_dns_zone.foundry)[*].id
  }
}

# The ACA agent calls Foundry over its private endpoint.
resource "azurerm_role_assignment" "foundry_agent_user" {
  scope              = azapi_resource.foundry.id
  role_definition_id = "/subscriptions/${data.azurerm_subscription.current.subscription_id}/providers/Microsoft.Authorization/roleDefinitions/53ca6127-db72-4b80-b1b0-d745d6d5456d"
  principal_id       = azurerm_user_assigned_identity.agent.principal_id
  principal_type     = "ServicePrincipal"
}

# Custom API audience used only for Toolbox -> MCP calls.
resource "azuread_application" "mcp" {
  display_name     = "${local.foundry_resource_name}-mcp"
  sign_in_audience = "AzureADMyOrg"
  identifier_uris  = [local.foundry_mcp_identifier_uri]

  api {
    requested_access_token_version = 2
  }

  app_role {
    allowed_member_types = ["Application"]
    description          = "Invoke the private Agentic Lab MCP server"
    display_name         = "Invoke MCP tools"
    enabled              = true
    id                   = local.foundry_mcp_app_role_id
    value                = "Mcp.Tools.Invoke"
  }

  app_role {
    allowed_member_types = ["Application"]
    description          = "Search the baseline Log Analytics tables through MCP"
    display_name         = "Search baseline logs"
    enabled              = true
    id                   = local.forensic_logs_baseline_role_id
    value                = "Logs.Search.Baseline"
  }

  app_role {
    allowed_member_types = ["Application"]
    description          = "Search baseline and application-telemetry Log Analytics tables through MCP"
    display_name         = "Search level 2 logs"
    enabled              = true
    id                   = local.forensic_logs_level2_role_id
    value                = "Logs.Search.Level2"
  }
}

resource "azuread_service_principal" "mcp" {
  client_id                    = azuread_application.mcp.client_id
  app_role_assignment_required = true
}

resource "azuread_app_role_assignment" "foundry_project_mcp_invoke" {
  app_role_id         = local.foundry_mcp_app_role_id
  principal_object_id = azurerm_cognitive_account_project.lab.identity[0].principal_id
  resource_object_id  = azuread_service_principal.mcp.object_id
}

resource "azapi_resource" "foundry_mcp_connection" {
  type                      = "Microsoft.CognitiveServices/accounts/projects/connections@2025-10-01-preview"
  name                      = var.foundry_mcp_connection_name
  parent_id                 = azurerm_cognitive_account_project.lab.id
  schema_validation_enabled = false

  body = {
    name = var.foundry_mcp_connection_name
    type = "Microsoft.MachineLearningServices/workspaces/connections"
    properties = {
      authType      = "ProjectManagedIdentity"
      category      = "RemoteTool"
      target        = "https://ca-${var.project_name}-${var.environment}-mcp.${azurerm_container_app_environment.aca.default_domain}/mcp"
      isSharedToAll = true
      audience      = local.foundry_mcp_identifier_uri
      metadata = {
        ApiType = "Azure"
      }
    }
  }

  depends_on = [
    azapi_resource.foundry_project_capability_host,
    azuread_app_role_assignment.foundry_project_mcp_invoke
  ]
}

resource "azapi_resource" "foundry_search_connection" {
  type                      = "Microsoft.CognitiveServices/accounts/projects/connections@2025-10-01-preview"
  name                      = local.foundry_search_connection_name
  parent_id                 = azurerm_cognitive_account_project.lab.id
  schema_validation_enabled = false

  body = {
    name = local.foundry_search_connection_name
    type = "Microsoft.MachineLearningServices/workspaces/connections"
    properties = {
      authType      = "AAD"
      category      = "CognitiveSearch"
      target        = local.search_endpoint
      isSharedToAll = true
      metadata = {
        ApiType    = "Azure"
        ResourceId = azurerm_search_service.search.id
        type       = "azure_ai_search"
      }
    }
  }

  depends_on = [
    azapi_resource.foundry_project_capability_host,
    azurerm_role_assignment.foundry_search_service_contributor,
    azurerm_role_assignment.foundry_search_index_data_contributor,
    azurerm_role_assignment.foundry_project_search_service_contributor,
    azurerm_role_assignment.foundry_project_search_index_data_contributor
  ]
}

resource "azurerm_user_assigned_identity" "toolbox_deployer" {
  name                = "id-${var.project_name}-${var.environment}-toolbox-deployer"
  location            = azurerm_resource_group.lab.location
  resource_group_name = azurerm_resource_group.lab.name

  tags = {
    project     = var.project_name
    environment = var.environment
    purpose     = "private-toolbox-deployment"
  }
}

resource "azurerm_role_assignment" "toolbox_deployer_acr_pull" {
  scope                = azurerm_container_registry.acr.id
  role_definition_name = "AcrPull"
  principal_id         = azurerm_user_assigned_identity.toolbox_deployer.principal_id
}

resource "azurerm_role_assignment" "toolbox_deployer_foundry_user" {
  scope              = azurerm_cognitive_account_project.lab.id
  role_definition_id = "/subscriptions/${data.azurerm_subscription.current.subscription_id}/providers/Microsoft.Authorization/roleDefinitions/53ca6127-db72-4b80-b1b0-d745d6d5456d"
  principal_id       = azurerm_user_assigned_identity.toolbox_deployer.principal_id
  principal_type     = "ServicePrincipal"
}

# A hosted Azure DevOps runner cannot reach a private Foundry endpoint. This
# manual ACA job runs inside the existing internal environment and is started
# by the pipeline after Terraform has deployed all prerequisites.
resource "azurerm_container_app_job" "toolbox_deployer" {
  name                         = "caj-${var.project_name}-${var.environment}-toolbox"
  location                     = azurerm_resource_group.lab.location
  resource_group_name          = azurerm_resource_group.lab.name
  container_app_environment_id = azurerm_container_app_environment.aca.id
  replica_timeout_in_seconds   = 600
  replica_retry_limit          = 2

  identity {
    type = "UserAssigned"
    identity_ids = [
      azurerm_user_assigned_identity.toolbox_deployer.id
    ]
  }

  registry {
    server   = azurerm_container_registry.acr.login_server
    identity = azurerm_user_assigned_identity.toolbox_deployer.id
  }

  manual_trigger_config {
    parallelism              = 1
    replica_completion_count = 1
  }

  template {
    container {
      name   = "toolbox-deployer"
      image  = var.toolbox_deployer_container_image
      cpu    = 0.25
      memory = "0.5Gi"

      args = [
        "--project-endpoint", local.foundry_project_endpoint,
        "--toolbox-name", var.foundry_toolbox_name,
        "--connection-name", var.foundry_mcp_connection_name,
        "--mcp-url", "https://ca-${var.project_name}-${var.environment}-mcp.${azurerm_container_app_environment.aca.default_domain}/mcp",
        "--mcp-schema-revision", var.mcp_container_image,
        "--search-connection-id", azapi_resource.foundry_search_connection.id,
        "--search-index-name", var.search_index_c,
        "--rai-policy-id", azapi_resource.toolbox_baseline.id,
        "--runtime-check",
        "--invoke-read-only"
      ]

      env {
        name  = "AZURE_CLIENT_ID"
        value = azurerm_user_assigned_identity.toolbox_deployer.client_id
      }
    }
  }

  tags = {
    project     = var.project_name
    environment = var.environment
    component   = "foundry-toolbox-deployer"
  }

  depends_on = [
    azapi_resource.foundry_mcp_connection,
    azapi_resource.foundry_search_connection,
    azurerm_container_app.mcp,
    azurerm_private_endpoint.foundry,
    azurerm_role_assignment.toolbox_deployer_acr_pull,
    azurerm_role_assignment.toolbox_deployer_foundry_user,
    azurerm_subnet_route_table_association.aca,
  ]
}
