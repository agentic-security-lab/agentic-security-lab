# Deployment and CI/CD

<br>

   ![Deployment and CI/CD](images/deployment-cicd.drawio.png)

## Steps:

### Azure Resources

1. Create a Storage Account to store Terraform state
2. Create a Storage Account to hold the bootstrap script for the Browser VM
3. Grant the pipeline's service connection  
   1. Storage Data Blob Contributor on both storage accounts
   2. User Access Administrator on the subscription

### Azure DevOps

1. Enable Billing

   ![Billing to run MS hosted DevOps agents](images/billing_Azure_DevOps.png)

2. Create Pipeline

   ![Billing to run MS hosted DevOps agents](images/pipeline_service_connection_Azure_DevOps.png)

3. Create Pipeline Service Connection

   ![Create Pipeline](images/create_pipeline_Azure_DevOps.png)

4. Create a variable group named `vg-agenticlab-dev` and link it to the pipeline. The pipeline reads that group on every run. Do not commit the group's values.

   The group supplies resource names and Entra identifiers. These are not secrets, except `VM_ADMIN_PASSWORD`. Leave the names as plain variables so the pipeline can expand them.

   | Name | Used for |
   | --- | --- |
   | `azureServiceConnection` | Azure Resource Manager service connection used by Terraform and Azure CLI steps |
   | `AZURE_SUBSCRIPTION_ID` | Subscription Terraform deploys into |
   | `PROJECT_NAME` | Short token in resource names, such as the resource group, registry, and Foundry account |
   | `ENVIRONMENT_NAME` | Environment token in those names. Terraform's default is `dev` when this is omitted from a local run |
   | `SQL_SERVER_NAME` | Globally unique Azure SQL logical server name |
   | `SQL_DATABASE_NAME` | Database on that server |
   | `SQL_AZUREAD_ADMIN_LOGIN` | Display name of the Entra administrator on the SQL server. The object ID is the pipeline identity |
   | `BROWSER_VM_STORAGE_ACCOUNT` | Storage account that holds the browser VM bootstrap script |
   | `backendAzureRmResourceGroupName` | Resource group of the Terraform state storage account |
   | `backendAzureRmStorageAccountName` | Terraform state storage account |
   | `backendAzureRmContainerName` | Blob container for the state file |
   | `backendAzureRmKey` | State blob name |
   | `VM_ADMIN_PASSWORD` | Local administrator password for the browser VM. Mark this secret |
   | `FORENSIC_BLUEPRINT_CLIENT_ID` | Client ID of the manually created agent identity blueprint |
   | `FORENSIC_BLUEPRINT_OBJECT_ID` | Object ID of that blueprint application |
   | `FORENSIC_AGENT_IDENTITY_CLIENT_ID` | Client ID of the child agent identity |
   | `FORENSIC_AGENT_IDENTITY_OBJECT_ID` | Object ID of the child agent identity |

   `terraform init` reads the four `backendAzureRm*` values. It does not read them from the Terraform files.

   ![Variable Group](images/variable_group_Azure_DevOps.png)

6. Create Agent Pool



### Entra ID

1. Grant Entra ID roles to the pipeline service connection
   1. Application.ReadWrite.All
   2. AppRoleAssignment.ReadWrite.All
   3. AgentIdentityBlueprint.AddRemoveCreds.All
   4. AgentIdentityBlueprint.Read.All
2. Create Agent Identity Blueprint

   ![Variable Group](images/agent_blueprint_EntraAdminCenter.png)

3. Create Child Agent Identity

   ![Variable Group](images/child_agent_identity_EntraAdminCenter.png)

4. Set up Entra ID Diagnostic Logs, route to Log Analytics Workspace.
   1. SigninLogs
   2. AADServicePrincipalSigninLogs
   3. AADNonInteractiveUserSigninLogs
   4. AADManagedIdentitySigninLogs

