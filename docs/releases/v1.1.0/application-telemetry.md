# Application security telemetry

The customer agent and the MCP server export security events to the workspace-based Application Insights resource. Logs land in `AppTraces`. Spans from the service that received the call land in `AppRequests`, and outbound client spans land in `AppDependencies`. Exceptions land in `AppExceptions`.

Those tables appear after the first export. Terraform does not create them. Level 2 already grants the forensic caller read access to all four. This logging does not change Baseline or Level 2 permissions.

Application sampling is 1.0. The Application Insights daily cap and the 30-day Log Analytics retention can still drop data.

## Identifiers

| Field | Scope |
| --- | --- |
| `gradio_session_id` | Gradio `session_hash` for the browser page. One chat has one session id. |
| `interaction_id` | New UUID for one Send, or for one later Approve or Reject click. A session contains many interactions. |
| `trace_id` | W3C trace for that agent action. Spans inside the agent process share it. |
| `correlation_id` | SHA-256 fingerprint of one tool call. This is the join between the agent and MCP on the live Toolbox path. |
| `mcp_invocation_id` | MCP session id and request id when both are present, otherwise a random id. Repeated tool arguments still get a new invocation id. |

The Gradio UI has no authenticated user. Agent events record `caller` as `unauthenticated`. MCP events record `oid`, `azp`, and `roles` from the validated token. The token itself is never logged.

## Why the Toolbox path does not share `trace_id`

The customer agent does not call MCP. `FoundryToolbox` asks Foundry to issue `tools/call`. Agent Framework injects W3C context into MCP `params._meta` only for sessions the agent process opens itself. That injection does not apply to Toolbox tools.

The agent still starts one trace per Gradio action and sends `traceparent` on its own HTTP calls to Foundry. MCP continues that parent when `traceparent` arrives on the HTTP request or in `_meta`. An HTTP header wins if both are present. Unit tests supply those carriers and assert the MCP span's parent is that trace.

On the live Toolbox path the header and `_meta` are absent, so MCP starts a new trace. Do not join the two services on `trace_id`, and do not join them on timestamps.

## `correlation_id`

Both processes compute the same digest from the tool call they already have:

1. Remove a leading `agentic-lab-mcp___` or `agentic-lab-mcp.` prefix. The agent sees the Toolbox name; MCP sees the bare tool name.
2. Encode the arguments as compact JSON with sorted keys and UTF-8. Keys whose value is null are omitted.
3. Hash `tool-name + newline + json` with SHA-256 and store the hex digest.

The digest is not sent to MCP and is not placed in the tool arguments. The same tool with the same arguments always produces the same `correlation_id`, including a later repeat. `interaction_id` and `mcp_invocation_id` distinguish those occurrences.

A forensic query finds the agent event, then finds `mcp.tool.*` events with that `correlation_id`.

## Events

Agent:

- `agent.invocation.started`, `.completed`, and `.failed` wrap each Gradio send and each approval decision. A missing page session is `agent.invocation.failed`. A model content-filter block on a new message is `agent.invocation.completed` with outcome `blocked`. Attributes include `interaction_id`, `gradio_session_id`, `trace_id`, `span_id`, model name, duration, and outcome.
- `agent.model.completed` records the response this process can see: model name, finish reason, function-call names, and their `correlation_id` values. Response text is included only while full content is on.
- `agent.tool.started`, `.completed`, and `.failed` come from function middleware beside the existing update-customer recorder. Each one carries `correlation_id`. A Foundry tool result whose error says the call was blocked by policy, or whose structured result has a filtered category, is recorded as `agent.tool.completed` with outcome `blocked` and control `content_shield`. The blocked output is not copied into the event.
- `content_shield.detected` or `content_shield.rejected` is emitted only when the framework response or exception already exposes a filter category, source, or block result. A direct prompt-jailbreak block from the Responses API is in that exception's `content_filters` list, with `source_type` `prompt` and category `jailbreak`. A PostToolCall indirect attack is in the tool error's `raiPostToolAnnotations`, with `source_type` `post_tool` and category `indirect_attack`. The log message includes the category, so a workspace text search for `jailbreak` or `indirect_attack` finds it. The same categories are copied onto `agent.invocation.completed`. A turn with no such result does not get an invented event. Prompt Shield and Content Shield still run inside the Foundry guardrail, not in this process.
- `approval.requested` when a pending call is stored. `approval.granted`, `approval.rejected`, or `approval.timed_out` from the reason recorded for that decision. `approval.failed` when resuming the decision raises. Storing a request is not logged as granted.

MCP:

- `mcp.tool.denied` in the existing authorization deny branch, before the tool body runs. A denied call does not emit success.
- `mcp.tool.started`, `.completed`, and `.failed` wrap the call after authorization. Fields include `mcp_invocation_id`, `oid`, `azp`, roles, `correlation_id`, duration, and outcome.
- `language_pii.rejected` when a case write is blocked because configured categories were detected. `language_pii.detected` with outcome `unavailable` when inspection fails. Disabled detection emits nothing. Categories and counts only. Language entity text is never logged.

An exporter failure is recorded locally and does not change the tool result. A denial stays a denial.

## Full content

`LAB_LOG_FULL_CONTENT` defaults to false. The pipeline parameter `labLogFullContent` and the Terraform variable `lab_log_full_content` pass it only to the customer agent and the MCP container. While it is off, prompts, model text, tool arguments, and tool results are left out of these events.

While it is on, those values may be included. Values whose keys look like tokens, passwords, secrets, credentials, or connection strings are replaced with `[REDACTED]`. Bearer tokens and `Key=value` secret assignments inside strings are replaced the same way. The existing redacted `update_customer` audit log is unchanged.

## Ingestion limits

`configure_azure_monitor` uses `sampling_ratio=1.0` and the service names `customer-agent` and `agentic-lab-mcp`. A missing `APPLICATIONINSIGHTS_CONNECTION_STRING`, or a failure while configuring the exporter, leaves the process running. Security outcomes are structured logs, so they remain in `AppTraces` even if a span is dropped. Session ids, prompts, and payloads are not metric dimensions.
