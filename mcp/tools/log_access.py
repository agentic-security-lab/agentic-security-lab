"""Role and table authorization for the log-search MCP tool.

The token's roles claim is the only access input. A caller cannot widen
access by naming a role, a level, or a table list in the tool arguments.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

_CONFIG_PATH = Path(__file__).resolve().parents[1] / "log_tables.json"

_FORBIDDEN_QUERY = (
    (re.compile(r"(?i)\bexternaldata\b"), "externaldata is not allowed"),
    (re.compile(r"(?i)\bcluster\s*\("), "cluster() is not allowed"),
    (re.compile(r"(?i)\bworkspace\s*\("), "workspace() is not allowed"),
    (re.compile(r"(?is)\A\s*\."), "Kusto control commands are not allowed"),
    (re.compile(r"(?i)\bunion\s+\*"), "union * is not allowed"),
    (re.compile(r"(?i)\bsearch\s+\*"), "search * is not allowed"),
    (re.compile(r"(?i)\bin\s*\(\s*\*\s*\)"), "in (*) is not allowed"),
)


@lru_cache(maxsize=1)
def access_config() -> dict:
    with _CONFIG_PATH.open(encoding="utf-8") as handle:
        return json.load(handle)


def customer_role() -> str:
    return access_config()["customer_role"]


def baseline_role() -> str:
    return access_config()["baseline_role"]


def level2_role() -> str:
    return access_config()["level2_role"]


def log_tool_name() -> str:
    return access_config()["log_tool"]


def customer_tools() -> frozenset[str]:
    return frozenset(access_config()["customer_tools"])


def baseline_tables() -> tuple[str, ...]:
    return tuple(access_config()["baseline_tables"])


def level2_additional_tables() -> tuple[str, ...]:
    return tuple(access_config()["level2_additional_tables"])


def level2_tables() -> tuple[str, ...]:
    return baseline_tables() + level2_additional_tables()


def accepted_roles() -> frozenset[str]:
    return frozenset({customer_role(), baseline_role(), level2_role()})


def roles_from_claims(claims: dict | None) -> set[str]:
    if not isinstance(claims, dict):
        return set()
    roles = claims.get("roles", [])
    if isinstance(roles, str):
        return {roles}
    if isinstance(roles, list):
        return {str(role) for role in roles if isinstance(role, str)}
    return set()


def token_has_accepted_role(roles: set[str]) -> bool:
    return bool(roles & accepted_roles())


def tables_for_roles(roles: set[str]) -> frozenset[str]:
    """Level 2 is cumulative. A customer-service role grants no log tables."""
    if level2_role() in roles:
        return frozenset(level2_tables())
    if baseline_role() in roles:
        return frozenset(baseline_tables())
    return frozenset()


def tool_allowed(tool_name: str, roles: set[str]) -> bool:
    if tool_name == log_tool_name():
        return bool(tables_for_roles(roles))
    if tool_name in customer_tools():
        return customer_role() in roles
    return False


def visible_tool_names(roles: set[str]) -> frozenset[str]:
    names = set()
    if customer_role() in roles:
        names.update(customer_tools())
    if tables_for_roles(roles):
        names.add(log_tool_name())
    return frozenset(names)


def validate_log_query(query: str, allowed_tables: frozenset[str]) -> str | None:
    """Return a rejection reason, or None when the query may be sent.

    Known table names are rejected before the query reaches Azure. Obfuscated
    names are not relied on here; table-scoped Azure permissions are the
    data-plane boundary.
    """
    if not isinstance(query, str) or not query.strip():
        return "Query is empty."
    for pattern, reason in _FORBIDDEN_QUERY:
        if pattern.search(query):
            return reason
    known = set(level2_tables())
    referenced = {
        table
        for table in known
        if re.search(rf"\b{re.escape(table)}\b", query)
    }
    denied = referenced - allowed_tables
    if denied:
        names = ", ".join(sorted(denied))
        return f"Query references tables outside the caller role: {names}."
    return None
