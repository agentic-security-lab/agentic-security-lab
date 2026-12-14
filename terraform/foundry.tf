locals {
  foundry_resource_name = coalesce(
    var.foundry_resource_name,
    "${var.project_name}-${var.environment}-foundry"
  )

  foundry_project_endpoint = "https://${local.foundry_resource_name}.services.ai.azure.com/api/projects/${var.foundry_project_name}"
  toolbox_endpoint         = "${local.foundry_project_endpoint}/toolboxes/${var.foundry_toolbox_name}/mcp?api-version=v1"
}

