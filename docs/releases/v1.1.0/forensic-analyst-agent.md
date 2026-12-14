# Forensic analyst agent

The forensic analyst is a separate Container App. It calls the existing MCP server directly and has one tool, `search_logs`. It does not use the Foundry toolbox and it is not granted `Mcp.Tools.Invoke`.

## Authentication and authorisation

The customer-service agent is unchanged. Its container identity calls the Foundry toolbox. Foundry then calls MCP as the Foundry project managed identity. That identity has the `Mcp.Tools.Invoke` app role, so it can use the customer-service tools and cannot use `search_logs`.

The forensic container's user-assigned identity is not the MCP caller. It has two jobs:

- pull the image and call the Foundry model (`Azure AI User` on the Foundry account)
- sign a federated assertion for the manually created agent identity blueprint

The blueprint and the child agent identity are created in the Microsoft Entra admin center. Terraform does not create either object. The container exchanges the managed-identity assertion for a blueprint token with `fmi_path` set to the child, then exchanges that for an MCP token whose subject is the child. The MCP app role is assigned to the child's object ID. The blueprint principal is not granted that role.

After Terraform creates `id-<project>-<environment>-forensic`, the pipeline adds one federated credential to the blueprint through `POST /applications/{blueprint-object-id}/microsoft.graph.agentIdentityBlueprint/federatedIdentityCredentials`. The subject is that managed identity's principal ID. If a credential for that subject already exists, the step does nothing.

MCP validates the bearer token with the existing Entra JWT verifier: signature, issuer, audience, and expiry. A token must also contain one of `Mcp.Tools.Invoke`, `Logs.Search.Baseline`, or `Logs.Search.Level2`. After that, tool access is decided on the server from the `roles` claim:

| Role | Tools | Tables |
| --- | --- | --- |
| `Mcp.Tools.Invoke` | the nine customer-service tools | none |
| `Logs.Search.Baseline` | `search_logs` | eight baseline tables |
| `Logs.Search.Level2` | `search_logs` | baseline plus six application-telemetry tables |

List and direct call both use this map. An unknown tool is denied. The tool arguments cannot select a role or a table list.

## Table permissions

The table names live in `mcp/log_tables.json`. Terraform and the MCP server both read that file.

Baseline:

- `AADManagedIdentitySignInLogs`
- `AADServicePrincipalSignInLogs`
- `AzureDiagnostics`
- `AADNonInteractiveUserSignInLogs`
- `SigninLogs`
- `AZFWApplicationRule`
- `AZFWNetworkRule`
- `AZFWThreatIntel`

Level 2 adds:

- `ContainerAppConsoleLogs_CL`
- `ContainerAppSystemLogs_CL`
- `AppTraces`
- `AppRequests`
- `AppExceptions`
- `AppDependencies`

Azure enforcement uses a separate user-assigned identity on the MCP container, `id-<project>-<environment>-forensic-logs`. The forensic agent identity cannot query Log Analytics itself.

That query identity receives:

- a custom role at the workspace with `Microsoft.OperationalInsights/workspaces/read` and `Microsoft.OperationalInsights/workspaces/query/read`, and no data action
- a custom role at each allowed table with only `Microsoft.OperationalInsights/workspaces/tables/data/read`

It does not receive Log Analytics Reader or any workspace-wide data action. Baseline table assignments always exist. Level 2 table assignments exist only while Level 2 is enabled, so turning it off removes those assignments.

The MCP role check and the KQL pre-check bind the caller to the same table set. The pre-check rejects known table names outside the role, plus `externaldata`, `cluster()`, `workspace()`, leading control commands, `union *`, `search *`, and `in (*)`. It is not the Azure boundary. A query that hides a table name is still subject to the table data action. This design was not executed against a live workspace.

Terraform does not create or update these tables and does not change their retention. Role assignments use the table resource IDs and do not require the table to exist or to contain rows. The firewall diagnostic setting creates `AZFWApplicationRule`, `AZFWNetworkRule`, and `AZFWThreatIntel` when the firewall is deployed, including when a category has no events yet. A query against a table that was never created fails at query time.

## Variable group

Add these entries to the pipeline variable group before running the pipeline. They are identifiers, not secrets. Store the values only in that group. This repository does not record them and does not write to the variable group.

| Name | What to store |
| --- | --- |
| `FORENSIC_BLUEPRINT_CLIENT_ID` | Application (client) ID of the agent identity blueprint |
| `FORENSIC_BLUEPRINT_OBJECT_ID` | Object ID of the blueprint application. The federated-credential step calls Microsoft Graph with this id. |
| `FORENSIC_AGENT_IDENTITY_CLIENT_ID` | Application (client) ID of the child agent identity. This is the token subject. |
| `FORENSIC_AGENT_IDENTITY_OBJECT_ID` | Object ID of the child agent identity. MCP app roles are assigned to this principal. |

The blueprint service principal object ID is not a pipeline variable. The log-search role is assigned to the child object ID above.

The pipeline service principal also needs Microsoft Graph application permission `AgentIdentityBlueprint.AddRemoveCreds.All`, with admin consent, before the federated-credential step can succeed. Listing existing credentials on that blueprint collection may also require `AgentIdentityBlueprint.Read.All`. User Access Administrator does not include these permissions. The app-role assignment uses the same Entra permission the pipeline already uses to assign `Mcp.Tools.Invoke` to the Foundry project identity.

## Pipeline parameter

`enableForensicApplicationTelemetry` defaults to `false`.

- `false` assigns `Logs.Search.Baseline` and the eight baseline table data actions
- `true` assigns `Logs.Search.Level2` and the baseline plus application-telemetry table data actions

The two app-role assignments use `count`, so exactly one is present. The Level 2 table assignments use `for_each`, so disabling the flag deletes them. The forensic identity never receives `Mcp.Tools.Invoke`.

The forensic model deployment is `gpt-5.4-mini`, version `2026-03-17`, SKU `GlobalStandard`, capacity 50 (50,000 tokens per minute of quota, not dedicated compute). Microsoft's Global Standard region matrix lists this version in `australiaeast`. Do not replace it with another model. The customer-service `gpt-4.1` deployment is unchanged.

## Network

The forensic app `ca-<project>-<environment>-forensic` joins the existing internal Container Apps environment. Ingress uses the environment endpoint, the same `external_enabled` setting as the customer-service app, and the existing wildcard private DNS record. The Browser VM subnet can resolve that name. There is no new public IP. The app scales from 0 to 1 replica.

From that network the app calls Foundry through the existing private endpoint and MCP through the internal MCP app name.

## Query limits

Defaults, also set on the MCP container:

| Limit | Default | Setting |
| --- | --- | --- |
| Server timeout | 45 seconds | `LOG_QUERY_TIMEOUT_SECONDS` |
| Rows | 200 | `LOG_QUERY_MAX_ROWS` |
| Columns | 30 | `LOG_QUERY_MAX_COLUMNS` |
| Payload | 262144 bytes | `LOG_QUERY_MAX_PAYLOAD_BYTES` |
| Timespan | 30 days | `LOG_QUERY_TIMESPAN_DAYS` |

The server prepends `set truncationmaxrecords=<max rows>` and passes `server_timeout` to the Azure Monitor Logs client. The SDK retry policy is zero. A timeout, throttle, or bad query is returned once and is not run again with a wider range or a higher limit. Truncated output sets `truncated` and `additional_results_may_exist`, and tells the agent to narrow the query.

## Manual checks against Azure

The unit tests mock the query client and the token endpoint. They do not prove Entra claim contents, table RBAC, or network reachability. After a pipeline run, check the following from an identity that is allowed to read role assignments. These commands only read Azure; they do not change it.

1. Confirm the blueprint service principal has exactly one of the log roles, and not `Mcp.Tools.Invoke`:

```bash
az rest --method GET \
  --url "https://graph.microsoft.com/v1.0/servicePrincipals/<blueprint-object-id>/appRoleAssignments"
```

2. Confirm the query identity's role assignments. Baseline should list the five tables. With the parameter false, the six telemetry tables should be absent:

```bash
az role assignment list \
  --assignee-object-id <forensic-logs-principal-id> \
  --all \
  --query "[].{role:roleDefinitionName,scope:scope}"
```

3. From the Browser VM, open `https://ca-<project>-<environment>-forensic.<aca-default-domain>` and ask a baseline question such as recent rows from `SigninLogs`. Then ask for `AppTraces`. The second call must be rejected when the parameter is false.

4. With the parameter true, redeploy and repeat. `AppTraces` is allowed only when the Level 2 role and table assignments both exist. Set the parameter back to false and confirm the Level 2 assignment is gone.

5. Submit an invalid KQL statement, then a query that cannot finish within 45 seconds. The tool result should be an error, and the workspace query history should show one attempt.

6. Confirm the customer-service app still answers a customer lookup. Its token path is still the project identity and `Mcp.Tools.Invoke`.
