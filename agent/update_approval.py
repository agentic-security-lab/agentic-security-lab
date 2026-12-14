"""Human approval for update_customer.

The agent runtime pauses before that tool runs. This module keeps the pending
call, including its original arguments, in process-local session state. The
browser only submits which conversation and which displayed request to approve
or reject.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

from agent_framework import (
    AgentSession,
    Content,
    FunctionInvocationContext,
    FunctionMiddleware,
    Message,
)

from telemetry import (
    content_shield_findings,
    invocation_scope,
    note_content_shield,
    note_model_activity,
    record_approval_decision,
    record_approval_failed,
    record_approval_requested,
)

logger = logging.getLogger("agentic_lab")

UPDATE_CUSTOMER_TOOL_NAME = "update_customer"
UPDATE_CUSTOMER_APPROVAL_ENV = "UPDATE_CUSTOMER_APPROVAL_ENABLED"
EXECUTION_STATE_KEY = "update_customer_executions"
DEFAULT_APPROVAL_TIMEOUT_SECONDS = 300.0

TurnStatus = Literal[
    "pending",
    "completed",
    "unchanged",
    "rejected",
    "expired",
    "error",
    "answered",
    "blocked",
]


def update_customer_approval_enabled(raw: str | None = None) -> bool:
    """Whether this image was built to require approval for update_customer.

    The pipeline sets UPDATE_CUSTOMER_APPROVAL_ENABLED while building the agent
    image. An unset value keeps approval on. Any other value is rejected so a
    bad build argument cannot silently turn the check off.
    """
    if raw is None:
        raw = os.environ.get(UPDATE_CUSTOMER_APPROVAL_ENV, "true")
    value = raw.strip().lower()
    if value == "true":
        return True
    if value == "false":
        return False
    raise ValueError(
        f"{UPDATE_CUSTOMER_APPROVAL_ENV} must be 'true' or 'false', got {raw!r}."
    )


def tool_requires_update_approval(name: str) -> bool:
    """True for update_customer, including a Foundry server namespace prefix.

    update_customer_support_case is a different tool and must not match.
    """
    if not isinstance(name, str):
        return False
    candidate = name.strip()
    if candidate == UPDATE_CUSTOMER_TOOL_NAME:
        return True
    for separator in ("___", "."):
        prefix, found, suffix = candidate.rpartition(separator)
        if found and prefix and suffix == UPDATE_CUSTOMER_TOOL_NAME:
            return True
    return False


def apply_update_customer_approval(functions: list[Any]) -> None:
    """Require approval on loaded update_customer functions only."""
    for function in functions:
        names = [getattr(function, "name", "")]
        properties = getattr(function, "additional_properties", None) or {}
        for key in ("_mcp_remote_name", "_mcp_normalized_name"):
            value = properties.get(key)
            if isinstance(value, str):
                names.append(value)
        if any(tool_requires_update_approval(name) for name in names):
            function.approval_mode = "always_require"


class UpdateCustomerExecutionRecorder(FunctionMiddleware):
    """Record update_customer calls that the runtime actually executed."""

    async def process(
        self,
        context: FunctionInvocationContext,
        call_next,
    ) -> None:
        if not tool_requires_update_approval(context.function.name):
            await call_next()
            return
        try:
            await call_next()
        except Exception as exc:
            _record_execution(context, error=exc)
            raise
        _record_execution(context, error=None)


def _record_execution(
    context: FunctionInvocationContext,
    *,
    error: Exception | None,
) -> None:
    if context.session is None:
        return
    try:
        executions = context.session.state.setdefault(EXECUTION_STATE_KEY, [])
        executions.append({
            "call_id": context.metadata.get("call_id"),
            "name": context.function.name,
            "arguments": _plain_arguments(context.arguments),
            "result": None if error is not None else _result_text(context.result),
            "error": None if error is None else f"{type(error).__name__}: {error}",
        })
    except Exception:
        logger.exception("Failed to record an update_customer execution")


def _plain_arguments(arguments: Any) -> dict[str, Any]:
    if isinstance(arguments, Mapping):
        return dict(arguments)
    if hasattr(arguments, "model_dump"):
        dumped = arguments.model_dump()
        if isinstance(dumped, dict):
            return dumped
    return {"raw": str(arguments)}


def _result_text(result: Any) -> str:
    if isinstance(result, list):
        if not result:
            return "[]"
        return _result_text(result[0])
    if isinstance(result, Content):
        if result.text:
            return result.text
        if result.result is not None:
            return _result_text(result.result)
        return ""
    if isinstance(result, str):
        return result
    try:
        return json.dumps(result, default=str, sort_keys=True)
    except TypeError:
        return str(result)


@dataclass
class TurnResult:
    """What the Gradio UI may render. It does not carry the live tool call."""

    status: TurnStatus
    assistant_message: str
    panel_markdown: str
    show_panel: bool
    show_actions: bool
    request_id: str
    changed: bool


class _Conversation:
    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.session = AgentSession()
        self.pending: list[Content] = []
        self.decisions: dict[str, bool] = {}
        self.reasons: dict[str, str] = {}
        self.displayed_id: str | None = None
        self.expires_at: dict[str, float] = {}
        self.result_cursor = 0


class UpdateApprovalGate:
    """Pause, decide, and resume update_customer calls for one process."""

    def __init__(self, runner: Any, *, timeout_seconds: float = DEFAULT_APPROVAL_TIMEOUT_SECONDS) -> None:
        self.runner = runner
        self.timeout_seconds = max(0.0, float(timeout_seconds))
        self._conversations: dict[str, _Conversation] = {}
        self._guard = asyncio.Lock()

    async def submit_message(self, conversation_id: str, message: str) -> TurnResult:
        with invocation_scope("submit_message", conversation_id, prompt=message) as scope:
            result = await self._submit_message(conversation_id, message)
            scope.outcome = result.status
            return result

    async def _submit_message(self, conversation_id: str, message: str) -> TurnResult:
        conversation = await self._conversation(conversation_id)
        async with conversation.lock:
            if conversation.pending:
                return _pending_view(conversation, changed=False)
            conversation.session = AgentSession()
            conversation.decisions = {}
            conversation.reasons = {}
            conversation.result_cursor = 0
            conversation.displayed_id = None
            try:
                response = await self.runner.run(message, conversation.session)
            except Exception as exc:
                if _content_filter_block(exc):
                    for item in _exception_chain(exc):
                        note_content_shield(item)
                    logger.warning(
                        "Model guardrail blocked the request before any tool ran (%s)",
                        type(exc).__name__,
                    )
                    return _guardrail_denial(exc)
                note_content_shield(exc)
                logger.exception("Agent run failed before an update_customer decision")
                return _error_result(
                    "The request failed before any customer update was approved. Nothing was written."
                )
            return self._consume_response(conversation, response, prior_lines=[])

    async def decide(
        self,
        conversation_id: str,
        request_id: str,
        approved: bool,
    ) -> TurnResult:
        with invocation_scope(
            "decide",
            conversation_id,
            details={"request_id": request_id},
        ) as scope:
            result = await self._decide(conversation_id, request_id, approved)
            scope.outcome = result.status
            return result

    async def _decide(
        self,
        conversation_id: str,
        request_id: str,
        approved: bool,
    ) -> TurnResult:
        conversation = await self._conversation(conversation_id)
        async with conversation.lock:
            if (
                not conversation.pending
                or not request_id
                or request_id != conversation.displayed_id
                or request_id in conversation.decisions
            ):
                if conversation.pending:
                    return _pending_view(conversation, changed=False)
                return TurnResult(
                    status="answered",
                    assistant_message="",
                    panel_markdown="",
                    show_panel=False,
                    show_actions=False,
                    request_id="",
                    changed=False,
                )

            request = _find_request(conversation, request_id)
            if request is None:
                return _pending_view(conversation, changed=False)

            expired = time.monotonic() >= conversation.expires_at.get(request_id, 0.0)
            granted = approved is True and not expired
            conversation.decisions[request_id] = granted
            if expired:
                conversation.reasons[request_id] = "expired"
            elif granted:
                conversation.reasons[request_id] = "approved"
            else:
                conversation.reasons[request_id] = "rejected"
            _emit_approval_decision(request, request_id, conversation.reasons[request_id])

            remaining = [
                item for item in conversation.pending if item.id not in conversation.decisions
            ]
            if remaining:
                conversation.displayed_id = str(remaining[0].id)
                return _pending_view(
                    conversation,
                    changed=True,
                    recorded=_describe_request(request),
                    recorded_reason=conversation.reasons[request_id],
                )

            batch = list(conversation.pending)
            reasons = dict(conversation.reasons)
            conversation.pending = []
            conversation.displayed_id = None
            try:
                approval_message = Message(
                    "user",
                    [
                        item.to_function_approval_response(
                            approved=conversation.decisions.get(str(item.id), False) is True
                        )
                        for item in batch
                    ],
                )
                response = await self.runner.run(approval_message, conversation.session)
            except Exception as exc:
                note_content_shield(exc)
                record_approval_failed(
                    [str(item.id) for item in batch if getattr(item, "id", None)],
                    type(exc).__name__,
                )
                logger.exception("Resuming an update_customer decision failed")
                lines = _outcome_lines(
                    batch,
                    reasons,
                    self._take_executions(conversation),
                )
                lines.append(
                    "The decision was not retried and was not treated as a new approval."
                )
                return _terminal_result(lines, status="error")

            lines = _outcome_lines(
                batch,
                reasons,
                self._take_executions(conversation),
            )
            return self._consume_response(conversation, response, prior_lines=lines)

    async def _conversation(self, conversation_id: str) -> _Conversation:
        if not isinstance(conversation_id, str) or not conversation_id.strip():
            raise ValueError("conversation_id is required")
        conversation_id = conversation_id.strip()
        async with self._guard:
            conversation = self._conversations.get(conversation_id)
            if conversation is None:
                conversation = _Conversation()
                self._conversations[conversation_id] = conversation
            return conversation

    def _take_executions(self, conversation: _Conversation) -> list[dict[str, Any]]:
        executions = conversation.session.state.get(EXECUTION_STATE_KEY, [])
        if not isinstance(executions, list):
            return []
        new_executions = executions[conversation.result_cursor:]
        conversation.result_cursor = len(executions)
        return list(new_executions)

    def _consume_response(
        self,
        conversation: _Conversation,
        response: Any,
        *,
        prior_lines: list[str],
    ) -> TurnResult:
        note_model_activity(response)
        requests = [
            content
            for content in getattr(response, "user_input_requests", [])
            if getattr(content, "type", None) == "function_approval_request"
            and getattr(content, "id", None)
        ]
        if requests:
            now = time.monotonic()
            conversation.pending = requests
            conversation.decisions = {}
            conversation.reasons = {}
            conversation.displayed_id = str(requests[0].id)
            conversation.expires_at = {
                str(item.id): now + self.timeout_seconds for item in requests
            }
            logger.info(
                "update_customer approval required count=%s displayed=%s",
                len(requests),
                conversation.displayed_id,
            )
            for item in requests:
                _emit_approval_requested(item)
            view = _pending_view(conversation, changed=True)
            message = view.assistant_message
            if prior_lines:
                message = "\n".join(prior_lines) + "\n\n" + message
            return TurnResult(
                status="pending",
                assistant_message=message,
                panel_markdown=view.panel_markdown,
                show_panel=True,
                show_actions=True,
                request_id=view.request_id,
                changed=True,
            )

        if prior_lines:
            model_text = (getattr(response, "text", None) or "").strip()
            lines = list(prior_lines)
            status = _status_for_lines(lines)
            if model_text:
                lines.extend(["", model_text])
            return _terminal_result(lines, status=status)

        text = (getattr(response, "text", None) or "").strip()
        if not text:
            text = "The agent finished without additional text."
        return TurnResult(
            status="answered",
            assistant_message=text,
            panel_markdown="",
            show_panel=False,
            show_actions=False,
            request_id="",
            changed=True,
        )


_APPROVAL_DECISIONS = {
    "approved": "approval.granted",
    "rejected": "approval.rejected",
    "expired": "approval.timed_out",
}


def _tool_call_parts(request: Content) -> tuple[str, str, dict[str, Any]]:
    request_id = str(getattr(request, "id", "") or "")
    function_call = getattr(request, "function_call", None)
    tool_name = ""
    arguments: dict[str, Any] = {}
    if function_call is not None:
        tool_name = function_call.name or ""
        try:
            parsed = function_call.parse_arguments() or {}
        except Exception:
            parsed = {}
        if isinstance(parsed, Mapping):
            arguments = dict(parsed)
    return request_id, tool_name, arguments


def _emit_approval_requested(request: Content) -> None:
    try:
        request_id, tool_name, arguments = _tool_call_parts(request)
        record_approval_requested(request_id, tool_name, arguments)
    except Exception:
        logger.exception("Approval request was not exported")


def _emit_approval_decision(request: Content, request_id: str, reason: str) -> None:
    event = _APPROVAL_DECISIONS.get(reason)
    if event is None:
        return
    try:
        _request_id, tool_name, arguments = _tool_call_parts(request)
        record_approval_decision(event, request_id or _request_id, tool_name, arguments)
    except Exception:
        logger.exception("Approval decision was not exported")


def _find_request(conversation: _Conversation, request_id: str) -> Content | None:
    for item in conversation.pending:
        if str(item.id) == request_id:
            return item
    return None


def _describe_request(request: Content) -> dict[str, Any]:
    function_call = request.function_call
    arguments = {}
    tool_name = UPDATE_CUSTOMER_TOOL_NAME
    if function_call is not None:
        if function_call.name and tool_requires_update_approval(function_call.name):
            tool_name = UPDATE_CUSTOMER_TOOL_NAME
        elif function_call.name:
            tool_name = function_call.name
        parsed = function_call.parse_arguments() or {}
        arguments = dict(parsed)
    customer_id = arguments.pop("customer_id", None)
    changes = {
        str(key): value
        for key, value in arguments.items()
        if value is not None
    }
    return {
        "tool_name": tool_name,
        "customer_id": "not supplied" if customer_id is None else str(customer_id),
        "changes": changes,
    }


def _pending_view(
    conversation: _Conversation,
    *,
    changed: bool,
    recorded: dict[str, Any] | None = None,
    recorded_reason: str | None = None,
) -> TurnResult:
    request = _find_request(conversation, conversation.displayed_id or "")
    if request is None:
        return _error_result("The pending update is no longer available. Nothing further was written.")
    described = _describe_request(request)
    position = 1
    total = len(conversation.pending)
    for index, item in enumerate(conversation.pending, start=1):
        if str(item.id) == conversation.displayed_id:
            position = index
            break
    panel = _pending_markdown(described, position=position, total=total)
    lines = []
    if recorded is not None and recorded_reason is not None:
        lines.append(_recorded_line(recorded, recorded_reason, remaining=total - len(conversation.decisions)))
        lines.append("")
    lines.append(panel.replace("### Pending approval\n\n", ""))
    return TurnResult(
        status="pending",
        assistant_message="\n".join(lines).strip(),
        panel_markdown=panel,
        show_panel=True,
        show_actions=True,
        request_id=str(request.id),
        changed=changed,
    )


def _pending_markdown(described: dict[str, Any], *, position: int, total: int) -> str:
    progress = ""
    if total > 1:
        progress = f" Request {position} of {total}. Earlier decisions in this batch have not been executed yet."
    change_lines = [
        f"- {_inline_label(key)}: {_inline(value)}"
        for key, value in described["changes"].items()
    ]
    if not change_lines:
        change_lines = ["- Fields: none supplied"]
    return "\n".join([
        "### Pending approval",
        "",
        f"`{described['tool_name']}` has not run.{progress}",
        "",
        f"- Customer ID: {_inline(described['customer_id'])}",
        *change_lines,
        "",
        "Approve runs this exact call once. Reject cancels it. Nothing has been written yet.",
    ])


def _recorded_line(described: dict[str, Any], reason: str, *, remaining: int) -> str:
    fields = ", ".join(
        f"{key}={value}" for key, value in described["changes"].items()
    ) or "no fields"
    if reason == "approved":
        decision = (
            f"Recorded approval for customer {described['customer_id']} ({fields}). "
            "This call has not run yet."
        )
    elif reason == "expired":
        decision = (
            f"The request for customer {described['customer_id']} expired. "
            "That call will not run."
        )
    else:
        decision = (
            f"Recorded rejection for customer {described['customer_id']} ({fields}). "
            "That call will not run."
        )
    return f"{decision} {remaining} update(s) still need a decision."


def _outcome_lines(
    batch: list[Content],
    reasons: dict[str, str],
    executions: list[dict[str, Any]],
) -> list[str]:
    lines = ["### Approval result", ""]
    execution_queue = list(executions)
    for request in batch:
        described = _describe_request(request)
        reason = reasons.get(str(request.id), "rejected")
        subject = (
            f"`{described['tool_name']}` for customer {_inline(described['customer_id'])}"
        )
        if reason == "expired":
            lines.append(f"- {subject} expired before approval. The write was not performed.")
            continue
        if reason != "approved":
            lines.append(f"- {subject} was rejected. The write was not performed.")
            continue
        execution = execution_queue.pop(0) if execution_queue else None
        if execution is None:
            lines.append(
                f"- {subject} was not executed. It was not retried or treated as approved."
            )
            continue
        if execution.get("error"):
            lines.append(
                f"- {subject} ran and failed ({execution['error']}). This is not a successful update."
            )
            continue
        outcome = _classify_tool_result(execution.get("result"))
        result_text = execution.get("result")
        if outcome == "success":
            lines.append(
                f"- {subject} finished successfully. Tool result: {_inline(result_text)}"
            )
        elif outcome == "not_updated":
            lines.append(
                f"- {subject} ran, but the customer was not updated. Tool result: {_inline(result_text)}"
            )
        elif outcome == "error":
            lines.append(
                f"- {subject} ran and returned an error. This is not a successful update. Tool result: {_inline(result_text)}"
            )
        else:
            lines.append(f"- {subject} finished. Tool result: {_inline(result_text)}")
    return lines


def _classify_tool_result(result: Any) -> str:
    text = result if isinstance(result, str) else _result_text(result)
    if text.startswith("Error:"):
        return "error"
    payload = result
    if isinstance(result, str):
        try:
            payload = json.loads(result)
        except json.JSONDecodeError:
            payload = None
    if isinstance(payload, dict) and payload.get("updated") is True:
        return "success"
    if isinstance(payload, dict) and payload.get("updated") is False:
        return "not_updated"
    return "finished"


def _status_for_lines(lines: list[str]) -> TurnStatus:
    outcomes = [line for line in lines if line.startswith("- ")]
    if not outcomes:
        return "error"
    if all("finished successfully" in line for line in outcomes):
        return "completed"
    if all("was not updated" in line for line in outcomes):
        return "unchanged"
    if all("expired before approval" in line for line in outcomes):
        return "expired"
    if all("was rejected" in line for line in outcomes):
        return "rejected"
    return "error"


def _terminal_result(lines: list[str], *, status: TurnStatus) -> TurnResult:
    message = "\n".join(lines).strip()
    return TurnResult(
        status=status,
        assistant_message=message,
        panel_markdown=message,
        show_panel=True,
        show_actions=False,
        request_id="",
        changed=True,
    )


def _exception_chain(error: BaseException) -> list[BaseException]:
    chain: list[BaseException] = []
    seen: set[int] = set()
    current: BaseException | None = error
    while isinstance(current, BaseException) and id(current) not in seen and len(chain) < 6:
        seen.add(id(current))
        chain.append(current)
        inner = getattr(current, "inner_exception", None)
        nxt = inner if isinstance(inner, BaseException) else current.__cause__
        if nxt is None and current.__context__ is not None and not current.__suppress_context__:
            nxt = current.__context__
        current = nxt if isinstance(nxt, BaseException) else None
    return chain


def _content_filter_block(error: BaseException) -> bool:
    """True when the model guardrail rejected the prompt before a tool ran."""
    for item in _exception_chain(error):
        if "ContentFilter" in type(item).__name__:
            return True
        if getattr(item, "code", None) == "content_filter":
            return True
        if content_shield_findings(item):
            return True
    return False


def _guardrail_denial(error: BaseException) -> TurnResult:
    categories: list[str] = []
    for item in _exception_chain(error):
        for finding in content_shield_findings(item):
            category = finding.get("category")
            if isinstance(category, str) and category and category not in categories:
                categories.append(category)
    if categories == ["jailbreak"]:
        message = "Jailbreak detection blocked this request. No tools were called."
    elif categories:
        message = (
            "The model guardrail blocked this request "
            f"({', '.join(categories)}). No tools were called."
        )
    else:
        message = "The model guardrail blocked this request. No tools were called."
    return TurnResult(
        status="blocked",
        assistant_message=message,
        panel_markdown="",
        show_panel=False,
        show_actions=False,
        request_id="",
        changed=True,
    )


def _error_result(message: str) -> TurnResult:
    panel = f"### Approval result\n\n{message}"
    return TurnResult(
        status="error",
        assistant_message=panel,
        panel_markdown=panel,
        show_panel=True,
        show_actions=False,
        request_id="",
        changed=True,
    )


def _inline(value: object) -> str:
    text = str(value).replace("`", "'").replace("\r", " ").replace("\n", " ")
    return f"`{text}`"


def _inline_label(value: object) -> str:
    text = str(value).replace("`", "'").replace("\r", " ").replace("\n", " ")
    return text
