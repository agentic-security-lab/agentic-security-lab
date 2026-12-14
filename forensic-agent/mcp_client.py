"""Call the log-search tool on the existing MCP server."""

from __future__ import annotations

import json
import os

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from identity import acquire_agent_identity_token


async def call_search_logs(query: str) -> str:
    scope = os.environ["MCP_SCOPE"]
    url = os.environ["MCP_SERVER_URL"]
    token = acquire_agent_identity_token(scope)
    timeout = httpx2.Timeout(90.0, read=90.0)
    async with httpx2.AsyncClient(
        headers={"Authorization": f"Bearer {token}"},
        timeout=timeout,
    ) as http_client:
        async with streamable_http_client(url, http_client=http_client) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.call_tool("search_logs", {"query": query})
    text = _result_text(result)
    if getattr(result, "isError", False):
        return json.dumps({
            "status": "error",
            "message": text or "MCP rejected the log search.",
        })
    return text or json.dumps({"status": "error", "message": "MCP returned an empty result."})


def _result_text(result) -> str:
    parts = []
    for block in getattr(result, "content", []) or []:
        text = getattr(block, "text", None)
        if text:
            parts.append(text)
    return "\n".join(parts)
