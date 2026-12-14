# Default-deny outbound for the Container Apps infrastructure subnet.
#
# Everything in this file is created only when deploy_azure_firewall is true.
# When it is false, Terraform leaves Container Apps egress on the Azure default
# route and destroys the firewall, its subnets, public IPs, policy, diagnostics,
# and the Container Apps route table if a previous run created them.
#
# The live environment is a workload-profiles environment (it already has the
# Consumption profile). Microsoft supports a 0.0.0.0/0 user-defined route only
# on that environment type. The legacy Consumption-only type does not. The
# profile is not declared on azurerm_container_app_environment: adding
# workload_profile forces that resource to be recreated. The guard below reads
# the deployed environment and stops before any firewall or route is created
# when the profile is absent.
#
# Traffic inside 10.50.0.0/16 stays on the system route. Private endpoints
# (Foundry, Azure SQL) and internal Container Apps ingress therefore do not
# pass through the firewall. Only Internet-bound packets from snet-aca are
# sent to the firewall. snet-vm and snet-foundry-agents are not associated
# with this route table.
#
# Unmatched traffic is denied. There is no allow for 0.0.0.0/0 and no allow
# for TCP 443 to an unrestricted destination. Azure Firewall Basic cannot
# run threat intelligence in Deny mode and cannot proxy DNS; threat
# intelligence is Alert only, and name resolution stays on Azure DNS.
# 168.63.129.16 is not subject to user-defined routes, and Azure rejects a
# route for that prefix, so private DNS zones keep working without one.

locals {
  aca_environment_output = try(
    jsondecode(one(data.azapi_resource.aca_environment[*].output)),
    one(data.azapi_resource.aca_environment[*].output),
    {}
  )

  aca_workload_profiles = coalesce(
    try(local.aca_environment_output.properties.workloadProfiles, null),
    []
  )

  aca_egress_source    = azurerm_subnet.aca.address_prefixes[0]
  azure_firewall_count = var.deploy_azure_firewall ? 1 : 0

  firewall_existing_prefixes = concat(
    azurerm_subnet.aca.address_prefixes,
    azurerm_subnet.vm.address_prefixes,
    azurerm_subnet.private_endpoints.address_prefixes,
    azurerm_subnet.foundry_agents.address_prefixes,
  )

  firewall_search_fqdn   = trimprefix(local.search_endpoint, "https://")
  firewall_language_fqdn = trimsuffix(trimprefix(azurerm_cognitive_account.language_pii.endpoint, "https://"), "/")
  firewall_sql_fqdn      = azurerm_mssql_server.sql.fully_qualified_domain_name

  # Inclusive start and exclusive end for each prefix. Adjacent /26s do not overlap.
  firewall_address_ranges = {
    for prefix in distinct(concat(
      [var.firewall_subnet_address_prefix, var.firewall_management_subnet_address_prefix],
      local.firewall_existing_prefixes,
      )) : prefix => {
      start = (
        tonumber(split(".", cidrhost(prefix, 0))[0]) * 16777216 +
        tonumber(split(".", cidrhost(prefix, 0))[1]) * 65536 +
        tonumber(split(".", cidrhost(prefix, 0))[2]) * 256 +
        tonumber(split(".", cidrhost(prefix, 0))[3])
      )
      end = (
        tonumber(split(".", cidrhost(prefix, 0))[0]) * 16777216 +
        tonumber(split(".", cidrhost(prefix, 0))[1]) * 65536 +
        tonumber(split(".", cidrhost(prefix, 0))[2]) * 256 +
        tonumber(split(".", cidrhost(prefix, 0))[3]) +
        pow(2, 32 - tonumber(split("/", prefix)[1]))
      )
    }
  }

  # Service tags are IP groups. A match allows any host on those addresses
  # for TCP 443 and is evaluated before application rules. Each tag is the
  # narrowest published tag that covers a platform dependency whose addresses
  # are not a single stable FQDN.
  platform_service_tag_rules = {
    microsoft-container-registry = {
      service_tag = "MicrosoftContainerRegistry"
      description = "Platform container images. Microsoft documents this tag as the alternative to mcr.microsoft.com and *.data.mcr.microsoft.com."
    }
    azure-front-door-first-party = {
      service_tag = "AzureFrontDoor.FirstParty"
      description = "Required companion of MicrosoftContainerRegistry. First-party Front Door addresses, not customer Front Door and not AzureFrontDoor.Frontend."
    }
    azure-container-registry = {
      service_tag = "AzureContainerRegistry"
      description = "Registry login server for image pulls. Basic registries store layers in a separate storage account, allowed by the exact host rule below rather than the Storage tag or *.blob.core.windows.net."
    }
    azure-active-directory = {
      service_tag = "AzureActiveDirectory"
      description = "Managed identity and Container Apps platform calls to Entra, including login.microsoftonline.com. The tag is not limited to one tenant."
    }
    azure-monitor = {
      service_tag = "AzureMonitor"
      description = "Environment log shipping, Application Insights ingestion and live metrics, and Log Analytics queries. Ingestion host names vary by workspace and region."
    }
  }

  # Microsoft lists these hosts for every Container Apps firewall deployment.
  # They are exact names, not wildcards. AzureKeyVault is not included: this
  # lab does not use Key Vault.
  platform_https_fqdns = [
    "packages.aks.azure.com",
    "acs-mirror.azureedge.net",
  ]

  # Basic ACR has no dedicated data endpoint. Firewall logs showed image
  # layers for agenticlabdevacr on this Microsoft-managed account. The
  # AzureContainerRegistry tag does not include it, so pulls reached the
  # registry and then failed. This is one host, not *.blob.core.windows.net.
  # If the registry is recreated, the account name can change; the new host
  # appears as a denied FQDN in AZFWApplicationRule.
  acr_data_endpoint_fqdn = "auemanaged70.blob.core.windows.net"
}

data "azapi_resource" "aca_environment" {
  count                  = local.azure_firewall_count
  type                   = "Microsoft.App/managedEnvironments@2025-07-01"
  resource_id            = azurerm_container_app_environment.aca.id
  response_export_values = ["properties.workloadProfiles"]
}

resource "terraform_data" "aca_udr_guard" {
  count = local.azure_firewall_count

  lifecycle {
    precondition {
      condition     = length(local.aca_workload_profiles) > 0
      error_message = "The Container Apps environment has no workload profile, so it is a legacy Consumption-only environment. Microsoft does not support a 0.0.0.0/0 route to Azure Firewall on that environment type. No firewall and no route were created. Do not associate a default route with snet-aca until the environment shows a workload profile."
    }
  }

  depends_on = [data.azapi_resource.aca_environment]
}

resource "azurerm_subnet" "firewall" {
  count                = local.azure_firewall_count
  name                 = "AzureFirewallSubnet"
  resource_group_name  = azurerm_resource_group.lab.name
  virtual_network_name = azurerm_virtual_network.lab.name
  address_prefixes     = [var.firewall_subnet_address_prefix]

  lifecycle {
    precondition {
      condition = alltrue([
        for prefix in local.firewall_existing_prefixes :
        local.firewall_address_ranges[var.firewall_subnet_address_prefix].end <= local.firewall_address_ranges[prefix].start ||
        local.firewall_address_ranges[prefix].end <= local.firewall_address_ranges[var.firewall_subnet_address_prefix].start
      ])
      error_message = "AzureFirewallSubnet overlaps an existing lab subnet. Choose a free /26 inside the VNet address space."
    }
  }

  depends_on = [terraform_data.aca_udr_guard]
}

resource "azurerm_subnet" "firewall_management" {
  count                = local.azure_firewall_count
  name                 = "AzureFirewallManagementSubnet"
  resource_group_name  = azurerm_resource_group.lab.name
  virtual_network_name = azurerm_virtual_network.lab.name
  address_prefixes     = [var.firewall_management_subnet_address_prefix]

  lifecycle {
    precondition {
      condition = (
        (
          local.firewall_address_ranges[var.firewall_management_subnet_address_prefix].end <= local.firewall_address_ranges[var.firewall_subnet_address_prefix].start ||
          local.firewall_address_ranges[var.firewall_subnet_address_prefix].end <= local.firewall_address_ranges[var.firewall_management_subnet_address_prefix].start
        ) &&
        alltrue([
          for prefix in local.firewall_existing_prefixes :
          local.firewall_address_ranges[var.firewall_management_subnet_address_prefix].end <= local.firewall_address_ranges[prefix].start ||
          local.firewall_address_ranges[prefix].end <= local.firewall_address_ranges[var.firewall_management_subnet_address_prefix].start
        ])
      )
      error_message = "AzureFirewallManagementSubnet overlaps AzureFirewallSubnet or another lab subnet. Choose a free /26 inside the VNet address space."
    }
  }

  depends_on = [terraform_data.aca_udr_guard]
}

resource "azurerm_public_ip" "firewall" {
  count               = local.azure_firewall_count
  name                = "pip-${var.project_name}-${var.environment}-afw"
  location            = azurerm_resource_group.lab.location
  resource_group_name = azurerm_resource_group.lab.name
  allocation_method   = "Static"
  sku                 = "Standard"

  # Australia East currently has a capacity constraint in zone 2 for new
  # Basic firewalls. Leave zones unset so Azure assigns an available zone.
  tags = {
    project     = var.project_name
    environment = var.environment
    component   = "firewall"
  }

  depends_on = [terraform_data.aca_udr_guard]
}

resource "azurerm_public_ip" "firewall_management" {
  count               = local.azure_firewall_count
  name                = "pip-${var.project_name}-${var.environment}-afw-mgmt"
  location            = azurerm_resource_group.lab.location
  resource_group_name = azurerm_resource_group.lab.name
  allocation_method   = "Static"
  sku                 = "Standard"

  tags = {
    project     = var.project_name
    environment = var.environment
    component   = "firewall"
  }

  depends_on = [terraform_data.aca_udr_guard]
}

resource "azurerm_firewall_policy" "lab" {
  count                    = local.azure_firewall_count
  name                     = "afwp-${var.project_name}-${var.environment}"
  resource_group_name      = azurerm_resource_group.lab.name
  location                 = azurerm_resource_group.lab.location
  sku                      = "Basic"
  threat_intelligence_mode = "Alert"

  # Do not add a dns block. Basic rejects the DNS proxy and custom DNS
  # properties even when the proxy is set to false.

  tags = {
    project     = var.project_name
    environment = var.environment
    component   = "firewall"
  }

  depends_on = [terraform_data.aca_udr_guard]
}

resource "azurerm_firewall" "lab" {
  count               = local.azure_firewall_count
  name                = "afw-${var.project_name}-${var.environment}"
  location            = azurerm_resource_group.lab.location
  resource_group_name = azurerm_resource_group.lab.name
  sku_name            = "AZFW_VNet"
  sku_tier            = "Basic"
  firewall_policy_id  = azurerm_firewall_policy.lab[0].id

  ip_configuration {
    name                 = "data"
    subnet_id            = azurerm_subnet.firewall[0].id
    public_ip_address_id = azurerm_public_ip.firewall[0].id
  }

  management_ip_configuration {
    name                 = "management"
    subnet_id            = azurerm_subnet.firewall_management[0].id
    public_ip_address_id = azurerm_public_ip.firewall_management[0].id
  }

  tags = {
    project     = var.project_name
    environment = var.environment
    component   = "firewall"
  }
}

resource "azurerm_monitor_diagnostic_setting" "firewall" {
  count                          = local.azure_firewall_count
  name                           = "firewall-logs"
  target_resource_id             = azurerm_firewall.lab[0].id
  log_analytics_workspace_id     = azurerm_log_analytics_workspace.logs.id
  log_analytics_destination_type = "Dedicated"

  enabled_log {
    category = "AZFWApplicationRule"
  }

  enabled_log {
    category = "AZFWNetworkRule"
  }

  enabled_log {
    category = "AZFWThreatIntel"
  }
}

resource "azurerm_firewall_policy_rule_collection_group" "platform" {
  count              = local.azure_firewall_count
  name               = "aca-platform"
  firewall_policy_id = azurerm_firewall_policy.lab[0].id
  priority           = 100

  network_rule_collection {
    name     = "allow-platform-service-tags"
    priority = 100
    action   = "Allow"

    dynamic "rule" {
      for_each = local.platform_service_tag_rules
      content {
        name                  = "allow-${rule.key}"
        description           = rule.value.description
        protocols             = ["TCP"]
        source_addresses      = [local.aca_egress_source]
        destination_addresses = [rule.value.service_tag]
        destination_ports     = ["443"]
      }
    }
  }

  application_rule_collection {
    name     = "allow-platform-https"
    priority = 200
    action   = "Allow"

    rule {
      name        = "allow-container-apps-platform-hosts"
      description = "Kubernetes and Azure CNI package hosts required by the Container Apps platform. Exact FQDNs from the Microsoft firewall guidance."
      source_addresses = [
        local.aca_egress_source
      ]
      destination_fqdns = local.platform_https_fqdns

      protocols {
        type = "Https"
        port = 443
      }
    }

    rule {
      name        = "allow-acr-image-layers"
      description = "Image layers for the lab Basic registry. Exact storage host only."
      source_addresses = [
        local.aca_egress_source
      ]
      destination_fqdns = [
        local.acr_data_endpoint_fqdn
      ]

      protocols {
        type = "Https"
        port = 443
      }
    }
  }

  # Port 53/853 is denied by name so a container cannot switch to a public
  # resolver. Azure DNS (168.63.129.16) is not subject to user-defined routes,
  # so it never reaches the firewall and private DNS zones still resolve.
  # This deny does not match TCP 443, so application rules still run.
  network_rule_collection {
    name     = "deny-external-dns"
    priority = 400
    action   = "Deny"

    rule {
      name        = "deny-external-dns"
      description = "Block DNS and DNS-over-TLS to any resolver that is forwarded to the firewall. Azure DNS at 168.63.129.16 is not subject to user-defined routes and does not hit this rule."
      protocols   = ["TCP", "UDP"]
      source_addresses = [
        local.aca_egress_source
      ]
      destination_addresses = ["*"]
      destination_ports     = ["53", "853"]
    }
  }
}

resource "azurerm_firewall_policy_rule_collection_group" "azure_services" {
  count              = local.azure_firewall_count
  name               = "aca-azure-services"
  firewall_policy_id = azurerm_firewall_policy.lab[0].id
  priority           = 200

  application_rule_collection {
    name     = "allow-azure-application-https"
    priority = 100
    action   = "Allow"

    rule {
      name        = "allow-ai-search"
      description = "MCP queries Azure AI Search on its public endpoint. Foundry reaches Search from snet-foundry-agents, which is not behind this firewall."
      source_addresses = [
        local.aca_egress_source
      ]
      destination_fqdns = [
        local.firewall_search_fqdn
      ]

      protocols {
        type = "Https"
        port = 443
      }
    }

    rule {
      name        = "allow-ai-language"
      description = "MCP calls the deployed Azure AI Language account when case-write PII inspection is enabled. The account is public and has no private endpoint."
      source_addresses = [
        local.aca_egress_source
      ]
      destination_fqdns = [
        local.firewall_language_fqdn
      ]

      protocols {
        type = "Https"
        port = 443
      }
    }

    # Private DNS resolves this name to the SQL private endpoint, so the
    # working path never reaches the firewall. This rule is the explicit
    # allow if a connection for this server name is presented to the
    # firewall. It matches the FQDN on TCP 1433 in proxy mode. It does not
    # allow the Azure SQL service tag or the redirect-mode port range.
    rule {
      name        = "allow-azure-sql"
      description = "Exact lab SQL server FQDN. Runtime connectivity from MCP uses the private endpoint and stays inside the VNet."
      source_addresses = [
        local.aca_egress_source
      ]
      destination_fqdns = [
        local.firewall_sql_fqdn
      ]

      protocols {
        type = "Mssql"
        port = 1433
      }
    }
  }
}

resource "azurerm_route_table" "aca_egress" {
  count                         = local.azure_firewall_count
  name                          = "rt-${var.project_name}-${var.environment}-aca"
  location                      = azurerm_resource_group.lab.location
  resource_group_name           = azurerm_resource_group.lab.name
  bgp_route_propagation_enabled = false

  tags = {
    project     = var.project_name
    environment = var.environment
    component   = "firewall"
  }

  depends_on = [terraform_data.aca_udr_guard]
}

resource "azurerm_route" "aca_default" {
  count                  = local.azure_firewall_count
  name                   = "default-via-firewall"
  resource_group_name    = azurerm_resource_group.lab.name
  route_table_name       = azurerm_route_table.aca_egress[0].name
  address_prefix         = "0.0.0.0/0"
  next_hop_type          = "VirtualAppliance"
  next_hop_in_ip_address = one(azurerm_firewall.lab[0].ip_configuration).private_ip_address
}

resource "azurerm_subnet_route_table_association" "aca" {
  count          = local.azure_firewall_count
  subnet_id      = azurerm_subnet.aca.id
  route_table_id = azurerm_route_table.aca_egress[0].id

  depends_on = [
    azurerm_route.aca_default,
    azurerm_firewall_policy_rule_collection_group.platform,
    azurerm_firewall_policy_rule_collection_group.azure_services,
    azurerm_monitor_diagnostic_setting.firewall,
  ]
}
