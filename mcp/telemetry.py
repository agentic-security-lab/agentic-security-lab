"""Security telemetry for the MCP server.

The correlation digest in this file must stay identical to agent/telemetry.py.
MCP hashes the tools/call it receives. It does not expect the agent to send
the digest.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
import uuid
from collections.abc import Mapping
from typing import Any

from fastmcp.exceptions import AuthorizationError
from fastmcp.server.middleware import Middleware
from opentelemetry import context as otel_context
from opentelemetry import trace
from opentelemetry._logs import LogRecord, SeverityNumber, get_logger
from opentelemetry.propagate import extract
from opentelemetry.trace import Status, StatusCode

from tools.log_access import roles_from_claims


logger = logging.getLogger("mcp.security")

SERVICE_NAME = "agentic-lab-mcp"
SERVER_LABEL = "agentic-lab-mcp"

_SENSITIVE_KEY = re.compile(
    r"(?i)(authorization|api[-_]?key|access[-_]?token|refresh[-_]?token|"
    r"id[-_]?token|password|passwd|secret|credential|connection[-_]?string|"
    r"instrumentation[-_]?key|shared[-_]?access[-_]?key)"
)
_BEARER = re.compile(r"(?i)\bBearer\s+\S+")
_SECRET_ASSIGNMENT = re.compile(
    r"(?i)\b(InstrumentationKey|SharedAccessKey|AccountKey|Password|Pwd|"
    r"Secret|ApiKey|ConnectionString)\s*=\s*\S+"
)


def full_content_enabled() -> bool:
    """Lab-only switch. Unset or any value other than true stays off."""
    value = os.environ.get("LAB_LOG_FULL_CONTENT", "false").strip().lower()
    return value in {"1", "true", "yes"}


def normalize_tool_name(name: str) -> str:
    """Drop the Foundry Toolbox server prefix so both services hash one name."""
    if not isinstance(name, str):
        return ""
    candidate = name.strip()
    for separator in ("___", "."):
        prefix = f"{SERVER_LABEL}{separator}"
        if candidate.startswith(prefix):
            return candidate[len(prefix):]
    return candidate


def plain_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if hasattr(value, "model_dump"):
        try:
            return plain_value(value.model_dump())
        except Exception:
            return str(value)
    if isinstance(value, Mapping):
        plain: dict[str, Any] = {}
        for key, item in value.items():
            if item is None:
                continue
            plain[str(key)] = plain_value(item)
        return plain
    if isinstance(value, (list, tuple)):
        return [plain_value(item) for item in value]
    return str(value)


def canonical_arguments(arguments: Any) -> str:
    """Stable JSON for the correlation digest. Null keys are omitted."""
    if isinstance(arguments, str):
        try:
            loaded: Any = json.loads(arguments)
        except json.JSONDecodeError:
            loaded = {"raw": arguments}
    elif arguments is None:
        loaded = {}
    else:
        loaded = arguments
    payload = plain_value(loaded)
    if not isinstance(payload, dict):
        payload = {"raw": payload}
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    )


def correlation_id(tool_name: str, arguments: Any) -> str:
    material = normalize_tool_name(tool_name) + "\n" + canonical_arguments(arguments)
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def redact(value: Any, *, key: str | None = None) -> Any:
    if key and _SENSITIVE_KEY.search(key):
        return "[REDACTED]"
    if isinstance(value, str):
        redacted = _BEARER.sub("[REDACTED]", value)
        return _SECRET_ASSIGNMENT.sub(r"\1=[REDACTED]", redacted)
    if isinstance(value, Mapping):
        return {str(item_key): redact(item, key=str(item_key)) for item_key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(item, key=key) for item in value]
    return value


def configure_telemetry() -> None:
    """Export to Application Insights when a connection string is present.

    A missing string or a failure inside the exporter leaves the process running.
    """
    connection_string = os.environ.get("APPLICATIONINSIGHTS_CONNECTION_STRING", "").strip()
    if not connection_string:
        return
    try:
        from azure.monitor.opentelemetry import configure_azure_monitor
        from opentelemetry.sdk.resources import SERVICE_NAME as RESOURCE_SERVICE_NAME
        from opentelemetry.sdk.resources import Resource

        configure_azure_monitor(
            connection_string=connection_string,
            sampling_ratio=1.0,
            resource=Resource.create({RESOURCE_SERVICE_NAME: SERVICE_NAME}),
            logger_name="agentic-lab-mcp.security",
        )
    except Exception:
        logger.exception("Application Insights export was not configured")


def emit(event: str, **fields: Any) -> None:
    """Write one structured security log and copy the fields onto the current span."""
    try:
        _export(event, fields)
    except Exception:
        logger.exception("Security event %s was not exported", event)


def _export(event: str, fields: dict[str, Any]) -> None:
    attributes = _attributes(fields)
    attributes["event.name"] = event
    span = trace.get_current_span()
    span_context = span.get_span_context()
    if span.is_recording():
        for key, value in attributes.items():
            span.set_attribute(key, value)
        span.add_event(event)
    severity_number, severity_text = _severity(event, fields)
    record = LogRecord(
        timestamp=time.time_ns(),
        observed_timestamp=time.time_ns(),
        trace_id=span_context.trace_id if span_context.is_valid else None,
        span_id=span_context.span_id if span_context.is_valid else None,
        trace_flags=span_context.trace_flags if span_context.is_valid else None,
        severity_number=severity_number,
        severity_text=severity_text,
        body=event,
        attributes=attributes,
    )
    get_logger(SERVICE_NAME).emit(record)


def _attributes(fields: dict[str, Any]) -> dict[str, Any]:
    output: dict[str, Any] = {}
    for key, value in redact(fields).items():
        if value is None:
            continue
        converted = _otel_value(value)
        if converted is not None:
            output[str(key)] = converted
    return output


def _otel_value(value: Any) -> Any:
    if isinstance(value, bool) or isinstance(value, (int, float, str)):
        return value
    if isinstance(value, (list, tuple)) and all(isinstance(item, str) for item in value):
        return [str(item) for item in value]
    if isinstance(value, (list, tuple)) and all(isinstance(item, (bool, int, float, str)) for item in value):
        return list(value)
    try:
        return json.dumps(value, sort_keys=True, default=str, ensure_ascii=False)
    except TypeError:
        return str(value)


def _severity(event: str, fields: dict[str, Any]) -> tuple[SeverityNumber, str]:
    failed = event.endswith(".failed") or fields.get("outcome") in {"error", "failed", "denied"}
    if failed:
        return SeverityNumber.ERROR, "ERROR"
    return SeverityNumber.INFO, "INFO"


def trace_fields() -> dict[str, str]:
    span_context = trace.get_current_span().get_span_context()
    if not span_context.is_valid:
        return {"trace_id": "", "span_id": ""}
    return {
        "trace_id": format(span_context.trace_id, "032x"),
        "span_id": format(span_context.span_id, "016x"),
    }


def caller_attributes() -> dict[str, Any]:
    """Copy oid, azp, and roles. Never copy the bearer token."""
    claims: dict[str, Any] = {}
    try:
        from fastmcp.server.dependencies import get_access_token

        token = get_access_token()
        raw = getattr(token, "claims", None)
        if isinstance(raw, dict):
            claims = raw
    except Exception:
        claims = {}
    azp = claims.get("azp") or claims.get("appid")
    return {
        "oid": claims.get("oid") if isinstance(claims.get("oid"), str) else "",
        "azp": azp if isinstance(azp, str) else "",
        "roles": sorted(roles_from_claims(claims)),
    }


def record_tool_denied(
    tool_name: str,
    roles: set[str] | list[str],
    arguments: Any,
    reason: str,
) -> None:
    identity = caller_attributes()
    identity["roles"] = sorted(str(role) for role in roles)
    fields = _tool_fields(tool_name, arguments, identity)
    emit("mcp.tool.denied", **fields, outcome="denied", reason=reason)


def _tool_fields(tool_name: str, arguments: Any, identity: dict[str, Any] | None = None) -> dict[str, Any]:
    fields: dict[str, Any] = {
        **(identity if identity is not None else caller_attributes()),
        **trace_fields(),
        "tool_name": normalize_tool_name(tool_name),
        "observed_tool_name": tool_name if isinstance(tool_name, str) else "",
        "correlation_id": correlation_id(tool_name, arguments),
    }
    if full_content_enabled():
        fields["arguments"] = arguments if arguments is not None else {}
    return fields


def _invocation_id(context: Any) -> str:
    fastmcp_context = getattr(context, "fastmcp_context", None)
    session_id = _context_value(fastmcp_context, "session_id")
    request_id = _context_value(fastmcp_context, "request_id")
    if session_id or request_id:
        return f"{session_id}:{request_id}"
    return str(uuid.uuid4())


def _context_value(source: Any, name: str) -> str:
    if source is None:
        return ""
    try:
        value = getattr(source, name)
    except Exception:
        return ""
    if callable(value):
        try:
            value = value()
        except Exception:
            return ""
    return value.strip() if isinstance(value, str) else ""


def _message_meta(message: Any) -> dict[str, Any]:
    for attr in ("meta", "_meta"):
        value = getattr(message, attr, None)
        if isinstance(value, dict):
            return value
        if value is not None and hasattr(value, "model_dump"):
            try:
                dumped = value.model_dump()
            except Exception:
                dumped = None
            if isinstance(dumped, dict):
                return dumped
    extra = getattr(message, "model_extra", None)
    if isinstance(extra, dict) and isinstance(extra.get("_meta"), dict):
        return extra["_meta"]
    return {}


def _header_map(context: Any) -> dict[str, str]:
    headers: dict[str, str] = {}
    try:
        from fastmcp.server.dependencies import get_http_headers

        try:
            found = get_http_headers(include_all=True) or {}
        except TypeError:
            found = get_http_headers() or {}
        if isinstance(found, Mapping):
            headers.update({str(key).lower(): str(value) for key, value in found.items()})
    except Exception:
        pass
    request = getattr(getattr(context, "fastmcp_context", None), "request", None)
    request_headers = getattr(request, "headers", None)
    if isinstance(request_headers, Mapping):
        headers.update({str(key).lower(): str(value) for key, value in request_headers.items()})
    explicit = getattr(context, "http_headers", None)
    if isinstance(explicit, Mapping):
        headers.update({str(key).lower(): str(value) for key, value in explicit.items()})
    return headers


def trace_context_from(context: Any):
    """Continue a parent trace from _meta or an HTTP traceparent header."""
    carrier: dict[str, str] = {}
    meta = _message_meta(getattr(context, "message", None))
    for key in ("traceparent", "tracestate"):
        value = meta.get(key)
        if isinstance(value, str) and value.strip():
            carrier[key] = value.strip()
    headers = _header_map(context)
    for key in ("traceparent", "tracestate"):
        value = headers.get(key)
        if isinstance(value, str) and value.strip():
            carrier[key] = value.strip()
    if not carrier:
        return None
    return extract(carrier)


class SecurityTelemetryMiddleware(Middleware):
    """Record allowed tool calls. Denial stays in ToolRoleMiddleware."""

    async def on_call_tool(self, context, call_next):
        token = None
        try:
            parent = trace_context_from(context)
            if parent is not None:
                token = otel_context.attach(parent)
        except Exception:
            logger.exception("Trace context was not attached")
            token = None
        try:
            with trace.get_tracer(SERVICE_NAME).start_as_current_span("mcp.tool") as span:
                started = time.perf_counter()
                message = getattr(context, "message", None)
                tool_name = getattr(message, "name", "") or ""
                arguments = getattr(message, "arguments", None)
                fields = _tool_fields(tool_name, arguments)
                fields["mcp_invocation_id"] = _invocation_id(context)
                span.set_attribute("tool_name", fields["tool_name"])
                span.set_attribute("correlation_id", fields["correlation_id"])
                span.set_attribute("mcp_invocation_id", fields["mcp_invocation_id"])
                emit("mcp.tool.started", **fields, outcome="started")
                try:
                    result = await call_next(context)
                except AuthorizationError:
                    raise
                except Exception as exc:
                    span.set_status(Status(StatusCode.ERROR, type(exc).__name__))
                    emit(
                        "mcp.tool.failed",
                        **fields,
                        outcome="failed",
                        error_type=type(exc).__name__,
                        duration_ms=int((time.perf_counter() - started) * 1000),
                    )
                    raise
                completed = dict(fields)
                completed["outcome"] = "completed"
                completed["duration_ms"] = int((time.perf_counter() - started) * 1000)
                if full_content_enabled():
                    completed["result"] = plain_value(result)
                emit("mcp.tool.completed", **completed)
                return result
        finally:
            if token is not None:
                otel_context.detach(token)
