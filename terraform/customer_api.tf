resource "azurerm_container_app" "customer_api" {
  count                        = var.deploy_container_app ? 1 : 0
  name                         = "ca-${var.project_name}-${var.environment}-customer-api"
  container_app_environment_id = azurerm_container_app_environment.aca.id
  resource_group_name          = azurerm_resource_group.lab.name
  revision_mode                = "Single"

  identity {
    type = "UserAssigned"

    identity_ids = [
      azurerm_user_assigned_identity.customer_api.id
    ]
  }

  registry {
    server   = azurerm_container_registry.acr.login_server
    identity = azurerm_user_assigned_identity.customer_api.id
  }

  ingress {
    external_enabled = true
    target_port      = 8000
    transport        = "http"

    traffic_weight {
      percentage      = 100
      latest_revision = true
    }
  }

  template {
    min_replicas = 1
    max_replicas = 1

    container {
      name   = "customer-api"
      image  = var.customer_api_container_image
      cpu    = 0.25
      memory = "0.5Gi"

      liveness_probe {
        transport = "HTTP"
        port      = 8000
        path      = "/health"
      }

      readiness_probe {
        transport = "HTTP"
        port      = 8000
        path      = "/health"
      }
    }
  }

  tags = {
    project     = "agentic-lab"
    environment = var.environment
    component   = "customer-api"
  }

  depends_on = [
    azurerm_subnet_route_table_association.aca,
  ]
}