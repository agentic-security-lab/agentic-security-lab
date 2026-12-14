"""Per-tool authorization for MCP callers.

Token validation still happens in the Entra JWT verifier. This layer decides
which validated caller may see or invoke each tool.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

from fastmcp.exceptions import AuthorizationError
from fastmcp.server.dependencies import get_access_token
from fastmcp.server.middleware import Middleware

from tools.log_access import roles_from_claims, tool_allowed

logger = logging.getLogger("mcp")


def _log_denial(context, tool_name: str, roles: set[str], reason: str) -> None:
    try:
        from telemetry import record_tool_denied

        arguments = getattr(getattr(context, "message", None), "arguments", None)
        record_tool_denied(tool_name, roles, arguments, reason)
    except Exception:
        logger.exception("MCP denial was not exported")


def current_roles() -> set[str]:
    token = get_access_token()
    claims = getattr(token, "claims", None)
    return roles_from_claims(claims if isinstance(claims, dict) else None)


class ToolRoleMiddleware(Middleware):
    async def on_list_tools(self, context, call_next):
        tools: Sequence = await call_next(context)
        roles = current_roles()
        return [tool for tool in tools if tool_allowed(tool.name, roles)]

    async def on_call_tool(self, context, call_next):
        tool_name = context.message.name
        roles = current_roles()
        if not tool_allowed(tool_name, roles):
            logger.warning("Denied MCP tool %s for roles %s", tool_name, sorted(roles))
            _log_denial(
                context,
                tool_name,
                roles,
                f"Not authorized to invoke {tool_name}.",
            )
            raise AuthorizationError(f"Not authorized to invoke {tool_name}.")
        return await call_next(context)
