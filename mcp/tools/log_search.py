"""Read-only KQL search against one Log Analytics workspace.

The query runs as the forensic log identity. That identity's Azure role
assignments, not this module, decide which tables Azure will return.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from tools.log_access import (
    log_tool_name,
    tables_for_roles,
    tool_allowed,
    validate_log_query,
)

logger = logging.getLogger("mcp")

DEFAULT_TIMEOUT_SECONDS = 45
DEFAULT_MAX_ROWS = 200
DEFAULT_MAX_COLUMNS = 30
DEFAULT_MAX_PAYLOAD_BYTES = 262144
DEFAULT_TIMESPAN_DAYS = 30


@dataclass(frozen=True)
class QueryLimits:
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS
    max_rows: int = DEFAULT_MAX_ROWS
    max_columns: int = DEFAULT_MAX_COLUMNS
    max_payload_bytes: int = DEFAULT_MAX_PAYLOAD_BYTES
    timespan_days: int = DEFAULT_TIMESPAN_DAYS

    @classmethod
    def from_env(cls) -> "QueryLimits":
        return cls(
            timeout_seconds=_env_int("LOG_QUERY_TIMEOUT_SECONDS", DEFAULT_TIMEOUT_SECONDS),
            max_rows=_env_int("LOG_QUERY_MAX_ROWS", DEFAULT_MAX_ROWS),
            max_columns=_env_int("LOG_QUERY_MAX_COLUMNS", DEFAULT_MAX_COLUMNS),
            max_payload_bytes=_env_int(
                "LOG_QUERY_MAX_PAYLOAD_BYTES",
                DEFAULT_MAX_PAYLOAD_BYTES,
            ),
            timespan_days=_env_int("LOG_QUERY_TIMESPAN_DAYS", DEFAULT_TIMESPAN_DAYS),
        )


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    value = int(raw)
    if value < 1:
        raise ValueError(f"{name} must be at least 1.")
    return value


def run_log_search(
    query: str,
    roles: set[str],
    *,
    client: Any,
    limits: QueryLimits | None = None,
) -> dict[str, Any]:
    limits = limits or QueryLimits()
    if not tool_allowed(log_tool_name(), roles):
        return _error(
            "Not authorized to search logs.",
            code="unauthorized",
        )
    allowed = tables_for_roles(roles)
    rejection = validate_log_query(query, allowed)
    if rejection:
        return _error(rejection, code="rejected")

    bounded_query = f"set truncationmaxrecords={limits.max_rows};\n{query.strip()}"
    try:
        raw = client.query(
            bounded_query,
            timeout_seconds=limits.timeout_seconds,
            timespan=timedelta(days=limits.timespan_days),
        )
    except Exception as exc:
        status = getattr(exc, "status_code", None)
        if status in (401, 403):
            return _error(
                "Azure denied the query. The call was not retried.",
                code="access_denied",
            )
        if status == 429:
            return _error(
                "Azure throttled the query. The call was not retried.",
                code="throttled",
            )
        if status == 400:
            return _error(
                f"The query was rejected by Azure: {exc}",
                code="invalid_query",
            )
        message = str(exc).lower()
        if "timeout" in message or "timed out" in message:
            return _error(
                "The query timed out. It was not retried or widened.",
                code="timeout",
            )
        logger.exception("Log query failed")
        return _error(
            "The query failed and was not retried.",
            code="error",
        )
    return _shape_result(raw, limits)


def _shape_result(raw: Any, limits: QueryLimits) -> dict[str, Any]:
    columns, rows, azure_partial, azure_error = _read_raw(raw)
    columns_truncated = len(columns) > limits.max_columns
    if columns_truncated:
        columns = columns[: limits.max_columns]
        rows = [row[: limits.max_columns] for row in rows]

    kept: list[list[Any]] = []
    payload_truncated = False
    size = 0
    for row in rows:
        encoded = json.dumps(row, default=str)
        size += len(encoded.encode("utf-8"))
        if kept and size > limits.max_payload_bytes:
            payload_truncated = True
            break
        kept.append(row)
        if size > limits.max_payload_bytes:
            payload_truncated = True
            break
        if len(kept) >= limits.max_rows:
            break

    row_truncated = len(rows) > len(kept) or len(kept) >= limits.max_rows or azure_partial
    truncated = columns_truncated or payload_truncated or row_truncated
    reasons = []
    if row_truncated:
        reasons.append("row limit or Azure partial result")
    if columns_truncated:
        reasons.append(f"column limit of {limits.max_columns}")
    if payload_truncated:
        reasons.append(f"payload limit of {limits.max_payload_bytes} bytes")
    status = "partial" if truncated else "success"
    result = {
        "status": status,
        "columns": columns,
        "rows": kept,
        "row_count": len(kept),
        "truncated": truncated,
        "additional_results_may_exist": truncated,
        "timespan_days": limits.timespan_days,
        "timeout_seconds": limits.timeout_seconds,
    }
    if truncated:
        result["truncation_reason"] = ", ".join(reasons) or "Azure returned a partial result"
        result["guidance"] = (
            "Results are incomplete. Narrow the time range, filter to fewer "
            "tables, or project fewer columns before querying again. "
            "The failed or partial query was not retried."
        )
    if azure_error:
        result["azure_message"] = azure_error
    return result


def _read_raw(raw: Any) -> tuple[list[str], list[list[Any]], bool, str | None]:
    if isinstance(raw, dict):
        columns = [_column_name(column) for column in raw.get("columns", [])]
        rows = [list(row) for row in raw.get("rows", [])]
        return (
            columns,
            rows,
            bool(raw.get("partial")),
            raw.get("error"),
        )
    # A full SDK result uses tables. A partial SDK result uses partial_data.
    # The last table is the final KQL statement.
    tables = getattr(raw, "tables", None) or getattr(raw, "partial_data", None) or []
    table = tables[-1] if tables else None
    columns = [_column_name(column) for column in getattr(table, "columns", [])] if table else []
    rows = [list(row) for row in getattr(table, "rows", [])] if table else []
    status = str(getattr(raw, "status", "")).lower()
    partial = "partial" in status
    error = getattr(raw, "partial_error", None)
    error_text = str(error) if error else None
    return columns, rows, partial, error_text


def _column_name(column: Any) -> str:
    if isinstance(column, str):
        return column
    if isinstance(column, dict):
        return str(column.get("name", "column"))
    name = getattr(column, "name", None)
    return str(name or "column")


def _error(message: str, *, code: str) -> dict[str, Any]:
    return {
        "status": "error",
        "code": code,
        "columns": [],
        "rows": [],
        "row_count": 0,
        "truncated": False,
        "additional_results_may_exist": False,
        "message": message,
    }


class AzureLogQueryClient:
    """One attempt per query. Azure retries are disabled on the SDK client."""

    def __init__(self, credential: Any, workspace_id: str):
        from azure.core.pipeline.policies import RetryPolicy
        from azure.monitor.query import LogsQueryClient

        self.workspace_id = workspace_id
        self._client = LogsQueryClient(
            credential,
            retry_policy=RetryPolicy(retry_total=0),
        )

    def query(self, kql: str, *, timeout_seconds: int, timespan: timedelta) -> Any:
        return self._client.query_workspace(
            self.workspace_id,
            kql,
            timespan=timespan,
            server_timeout=timeout_seconds,
        )


def build_query_client() -> AzureLogQueryClient:
    from azure.identity import ManagedIdentityCredential

    workspace_id = os.environ["LOG_ANALYTICS_WORKSPACE_ID"]
    client_id = os.environ["LOG_QUERY_CLIENT_ID"]
    return AzureLogQueryClient(
        ManagedIdentityCredential(client_id=client_id),
        workspace_id,
    )
