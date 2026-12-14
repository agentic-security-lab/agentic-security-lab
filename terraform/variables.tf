variable "subscription_id" {
  description = "Azure subscription ID"
  type        = string
}

variable "location" {
  description = "Azure region"
  type        = string
  default     = "australiaeast"
}

variable "environment" {
  description = "Environment name"
  type        = string
  default     = "dev"
}

variable "project_name" {
  description = "Short name used in Azure resource names. Supply this from the pipeline so a live environment name is not committed."
  type        = string
}

variable "foundry_resource_name" {
  description = "Globally unique name for the Terraform-managed Microsoft Foundry resource; null derives it from the project and environment"
  type        = string
  default     = null
}

variable "foundry_agent_subnet_address_prefix" {
  description = "Dedicated subnet for Foundry Agent Service network injection; Microsoft recommends /24 and requires at least /27"
  type        = string
  default     = "10.50.3.0/24"

  validation {
    condition     = can(cidrhost(var.foundry_agent_subnet_address_prefix, 31))
    error_message = "The Foundry Agent Service subnet must contain at least 32 addresses (/27 or larger)."
  }
}

variable "foundry_project_name" {
  description = "Name of the Microsoft Foundry project"
  type        = string
  default     = "agentic-lab"
}

variable "foundry_model_deployment_name" {
  description = "Name of the GPT-4.1 deployment exposed to the Agent as FOUNDRY_MODEL"
  type        = string
  default     = "gpt-4.1"
}

variable "foundry_model_version" {
  description = "Azure OpenAI GPT-4.1 model version"
  type        = string
  default     = "2025-04-14"
}

variable "foundry_model_capacity" {
  description = "Capacity for the GPT-4.1 Global Standard deployment, in units of 1,000 TPM"
  type        = number
  default     = 100
}

variable "forensic_model_deployment_name" {
  description = "Serverless Global Standard deployment name for the forensic analyst"
  type        = string
  default     = "gpt-5.4-mini"
}

variable "forensic_model_version" {
  description = "GPT-5.4-mini model version available as Global Standard in australiaeast"
  type        = string
  default     = "2026-03-17"
}

variable "forensic_model_capacity" {
  description = "Capacity for the GPT-5.4-mini Global Standard deployment, in units of 1,000 TPM. This is quota, not dedicated compute."
  type        = number
  default     = 50
}

variable "enable_forensic_application_telemetry" {
  description = "Assign the forensic agent identity Level 2 log search instead of baseline only"
  type        = bool
  default     = false
}

variable "forensic_blueprint_client_id" {
  description = "Client ID of the manually created forensic agent identity blueprint. Terraform does not create this object."
  type        = string

  validation {
    condition     = can(regex("^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$", var.forensic_blueprint_client_id))
    error_message = "forensic_blueprint_client_id must be the blueprint app ID."
  }
}

variable "forensic_agent_identity_client_id" {
  description = "Client ID of the manually created forensic child agent identity. This is the token subject."
  type        = string

  validation {
    condition     = can(regex("^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$", var.forensic_agent_identity_client_id))
    error_message = "forensic_agent_identity_client_id must be the child agent identity app ID."
  }

  validation {
    condition     = var.forensic_agent_identity_client_id != var.forensic_blueprint_client_id
    error_message = "The child agent identity client ID must be different from the blueprint client ID."
  }
}

variable "forensic_agent_identity_object_id" {
  description = "Object ID of the manually created forensic child agent identity. MCP app roles are assigned to this principal."
  type        = string

  validation {
    condition     = can(regex("^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$", var.forensic_agent_identity_object_id))
    error_message = "forensic_agent_identity_object_id must be the child agent identity object ID."
  }
}

variable "forensic_container_image" {
  description = "Container image for the forensic analyst agent"
  type        = string
  default     = ""
}

variable "prompt_shield_user_attack_enabled" {
  description = "Enable and block Prompt Shield detection for user prompt attacks (Jailbreak) on the shared baseline and Toolbox policies. The customer-service gpt-4.1 deployment uses customer_agent_jailbreak_block_enabled instead."
  type        = bool
  default     = false
}

variable "customer_agent_jailbreak_block_enabled" {
  description = "Enable Jailbreak detection in block mode on the customer-service gpt-4.1 deployment. Does not change gpt-5.4-mini or the Toolbox policy."
  type        = bool
  default     = true
}

variable "prompt_shield_indirect_attack_enabled" {
  description = "Enable and block Prompt Shield detection for indirect/document attacks"
  type        = bool
  default     = false
}

variable "prompt_shield_indirect_tool_output_enabled" {
  description = "Enable and block indirect prompt injection detection in Toolbox tool output"
  type        = bool
  default     = false
}

variable "toolbox_content_shield_pii_enabled" {
  description = "Enable Content Shield personal-information categories in block mode on the Toolbox policy, at the tool-call intervention point only. Tool response and output are not configured."
  type        = bool
  default     = false
}

variable "language_pii_detection_enabled" {
  description = "Inspect customer-case create and update arguments with Azure AI Language before they are stored"
  type        = bool
  default     = false
}

variable "lab_log_full_content" {
  description = "Lab-only switch. When true, customer-agent and MCP security logs may include prompts, model text, tool arguments, and tool results. Tokens and secrets stay redacted. Default is off."
  type        = bool
  default     = false
}

variable "language_pii_categories" {
  description = "Comma-separated Azure AI Language PII categories that block customer-case writes. Date is included because a date of birth is often classified as Date."
  type        = string
  default     = "PhoneNumber,DateOfBirth,Date"
}

variable "foundry_toolbox_name" {
  description = "Name of the Foundry Toolbox managed by the deployment pipeline"
  type        = string
  default     = "agentic-lab-tools"
}

variable "foundry_mcp_connection_name" {
  description = "Name of the Foundry project-managed-identity connection to the private MCP server"
  type        = string
  default     = "agentic-lab-mcp"
}

variable "deploy_container_app" {
  description = "Whether Terraform should create/manage the Container App"
  type        = bool
  default     = true
}

variable "deploy_azure_firewall" {
  description = "Deploy Azure Firewall Basic and send Container Apps egress through it. When false, the firewall, its subnets, public IPs, policy, and the Container Apps default route are not created, and an existing deployment of them is destroyed."
  type        = bool
  default     = false
}

variable "container_image" {
  description = "Container image to deploy to the Container App"
  type        = string
}

variable "deploy_browser_vm" {
  description = "Whether to deploy the disposable browser/test VM and Bastion"
  type        = bool
  default     = false
}

variable "vm_admin_username" {
  description = "Local administrator username for the browser VM"
  type        = string
  default     = "labadmin"
}

variable "vm_admin_password" {
  description = "Local administrator password for the browser VM"
  type        = string
  sensitive   = true
  default     = null
}

variable "browser_vm_script_url" {
  description = "SAS URL for the browser VM configuration script"
  type        = string
  sensitive   = true
  default     = null
}

variable "mcp_container_image" {
  description = "Container image for the MCP server"
  type        = string
  default     = ""
}

variable "toolbox_deployer_container_image" {
  description = "Container image for the private-network Toolbox deployment job"
  type        = string
  default     = ""
}

variable "sql_server_name" {
  description = "Globally unique Azure SQL logical server name. Supply this from the pipeline so the live server name is not committed."
  type        = string
}

variable "sql_azuread_admin_login" {
  description = "Display name of the Entra administrator on the SQL server. The object ID is the pipeline identity."
  type        = string
}

variable "sql_database_name" {
  description = "Azure SQL database name. Supply this from the pipeline."
  type        = string
}

variable "sql_auto_pause_delay_in_minutes" {
  description = "Azure SQL serverless auto-pause delay"
  type        = number
  default     = 15
}

variable "customer_api_container_image" {
  description = "Container image for the customer support API"
  type        = string
  default     = ""
}

variable "search_index_a" {
  description = "Azure AI Search index name for Agent A documents"
  type        = string
  default     = "agent-a-documents"
}

variable "search_index_b" {
  description = "Azure AI Search index name for Agent B documents"
  type        = string
  default     = "agent-b-documents"
}

variable "search_index_c" {
  description = "Azure AI Search index name for Agent C access-recovery documents"
  type        = string
  default     = "agent-c-access-recovery"
}

variable "firewall_subnet_address_prefix" {
  description = "Address prefix for AzureFirewallSubnet. Azure Firewall requires a /26 or larger, and the prefix must not overlap any existing subnet in the lab VNet."
  type        = string
  default     = "10.50.4.0/26"

  validation {
    condition     = can(cidrhost(var.firewall_subnet_address_prefix, 63))
    error_message = "AzureFirewallSubnet must be /26 or larger (at least 64 addresses)."
  }
}

variable "firewall_management_subnet_address_prefix" {
  description = "Address prefix for AzureFirewallManagementSubnet. Azure Firewall Basic requires this second subnet at /26 or larger, and it must not overlap AzureFirewallSubnet or any existing subnet."
  type        = string
  default     = "10.50.4.64/26"

  validation {
    condition     = can(cidrhost(var.firewall_management_subnet_address_prefix, 63))
    error_message = "AzureFirewallManagementSubnet must be /26 or larger (at least 64 addresses)."
  }
}

