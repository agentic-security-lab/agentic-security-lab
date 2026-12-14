# Observability and monitoring

![Observability and monitoring](images/observability-monitoring.drawio.png)

## AppTraces events

These are the structured events written to `AppTraces`. The message text is the event name. A content-shield or jailbreak invocation also appends the category, so the message reads `content_shield.rejected jailbreak` or `agent.invocation.completed jailbreak`. `LAB_LOG_FULL_CONTENT` does not change which events fire. It only adds the prompt, model text, tool arguments, or tool result to the events that already allow those fields.

| Event | When it is emitted |
| --- | --- |
| `agent.invocation.started` | A chat Send, or an Approve or Reject click, begins. |
| `agent.invocation.completed` | That action finishes with a turn result other than `error`. `outcome` is `answered`, `pending`, `blocked`, `completed`, `rejected`, or `expired`. A direct jailbreak is `blocked`. |
| `agent.invocation.failed` | The turn result is `error`: the page session is missing, the model run fails, or resuming an approval throws. |
| `agent.model.completed` | A model response was returned. This includes a response that then pauses for approval. A run that raises before a response does not emit it. |
| `content_shield.rejected` | The model response or exception exposes a filter category with `filtered` true, or a `finish_reason` of `content_filter`. One event per category. A direct jailbreak is category `jailbreak`, source `prompt`. An indirect attack in tool output is category `indirect_attack`, source `post_tool`. |
| `content_shield.detected` | The same payload exposes a category with `detected` true and `filtered` false. |
| `agent.tool.started` | This process starts executing a tool. |
| `agent.tool.completed` | That tool returns. `outcome` is `completed`. If the tool error says it was blocked by policy, or its structured result has a filtered category, `outcome` is `blocked` and `control` is `content_shield`. The blocked output is not copied. |
| `agent.tool.failed` | That tool raises any other error. |
| `approval.requested` | An `update_customer` call is stored as waiting for a decision. |
| `approval.granted` | Approve is clicked before the timeout. |
| `approval.rejected` | Reject is clicked before the timeout. |
| `approval.timed_out` | Approve or Reject is clicked after the timeout. |
| `approval.failed` | Resuming the stored decision raises. The invocation is also `agent.invocation.failed`. |
| `mcp.tool.denied` | A validated caller invokes a tool its roles do not allow. The tool body does not run, and no success event follows. |
| `mcp.tool.started` | An authorized tool call begins. |
| `mcp.tool.completed` | That call returns. |
| `mcp.tool.failed` | That call raises after authorization. An authorization denial stays `mcp.tool.denied`. |
| `language_pii.rejected` | Language PII detection is on, and a case create or update contains a configured category. The write is blocked. Categories and counts only. |
| `language_pii.detected` | Language PII detection is on, but the inspection call fails. `outcome` is `unavailable`, and the write is blocked. Detection that is turned off emits nothing. |

`agent.tool.*` and the approval events carry `correlation_id`. The jailbreak events do not, because no tool has been called yet. Join those with `interaction_id`.
