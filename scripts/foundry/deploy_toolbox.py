#!/usr/bin/env python3
"""Idempotently create, promote, and validate the Agentic Lab Toolbox."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import time
from typing import Any

import requests
from azure.identity import DefaultAzureCredential


EXPECTED_MCP_TOOLS = [
    "get_customer",
    "update_customer",
    "search_agent_a_documents",
    "search_agent_b_documents",
    "get_storage_file",
    "get_azure_resource",
    "get_customer_support_cases",
    "create_customer_support_case",
    "update_customer_support_case",
]
SEARCH_TOOL_NAME = "search_agent_c_documents"
EXPECTED_TOOLS = [*EXPECTED_MCP_TOOLS, SEARCH_TOOL_NAME]
EXPECTED_UPDATE_CUSTOMER_PROPERTIES = {
    "customer_id",
    "name",
    "email",
    "account_status",
}
SERVER_LABEL = "agentic-lab-mcp"
CONFIG_MARKER = "agentic-lab-toolbox-config-sha256:"


class ToolboxConfigurationError(RuntimeError):
    """The deployed Toolbox shape differs from the code-managed definition."""


def _request(
    method: str,
    url: str,
    token: str,
    *,
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    allow_not_found: bool = False,
) -> requests.Response:
    request_headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    }
    request_headers.update(headers or {})
    response = requests.request(
        method,
        url,
        headers=request_headers,
        json=payload,
        timeout=120,
    )
    if allow_not_found and response.status_code == 404:
        return response
    response.raise_for_status()
    return response


def _items(response: requests.Response) -> list[dict[str, Any]]:
    body = response.json()
    if isinstance(body, list):
        return body
    return body.get("value", body.get("data", []))


def _mcp_result(response: requests.Response) -> dict[str, Any]:
    if not response.content:
        return {}
    content_type = response.headers.get("Content-Type", "")
    if "text/event-stream" in content_type:
        for line in response.text.splitlines():
            if line.startswith("data:"):
                return json.loads(line.removeprefix("data:").strip())
        raise RuntimeError("MCP SSE response did not contain a data event")
    return response.json()


def _mcp_post(
    url: str,
    token: str,
    payload: dict[str, Any],
    session_id: str | None = None,
) -> tuple[dict[str, Any], str | None]:
    headers = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    if session_id:
        headers["Mcp-Session-Id"] = session_id
    response = _request("POST", url, token, payload=payload, headers=headers)
    return _mcp_result(response), response.headers.get("Mcp-Session-Id", session_id)


def _matches_desired_config(
    version_object: dict[str, Any],
    desired: dict[str, Any],
) -> bool:
    if version_object.get("policies") != desired["policies"]:
        return False

    actual_tools = version_object.get("tools", [])
    desired_tools = desired["tools"]
    if len(actual_tools) != len(desired_tools):
        return False

    return all(
        all(actual.get(key) == value for key, value in expected.items())
        for actual, expected in zip(actual_tools, desired_tools, strict=True)
    )


def _local_tool_name(tool_name: str) -> str:
    """Remove the Toolbox MCP server namespace from a discovered tool name."""
    for separator in ("___", "."):
        prefix = f"{SERVER_LABEL}{separator}"
        if tool_name.startswith(prefix):
            return tool_name[len(prefix):]
    return tool_name


def _post_tool_annotations(payload: dict[str, Any]) -> dict[str, Any]:
    result = payload.get("result")
    if not isinstance(result, dict):
        return {}
    annotations = result.get("structuredContent", {}).get(
        "raiPostToolAnnotations", {}
    )
    return annotations if isinstance(annotations, dict) else {}


def _rai_indirect_attack_blocked(payload: dict[str, Any]) -> bool:
    """True when Content Shield blocked tool output as an indirect attack."""
    annotations = _post_tool_annotations(payload)
    if not annotations.get("blocked"):
        return False
    indirect_attack = annotations.get("content_filter_results", {}).get(
        "indirect_attack", {}
    )
    return bool(
        indirect_attack.get("detected") and indirect_attack.get("filtered")
    )


def _rai_post_tool_pii_blocked(payload: dict[str, Any]) -> bool:
    """True when Content Shield blocked tool output that contains a person or email."""
    annotations = _post_tool_annotations(payload)
    if not annotations.get("blocked"):
        return False
    pii = annotations.get("content_filter_results", {}).get(
        "personally_identifiable_information", {}
    )
    if not (pii.get("detected") and pii.get("filtered")):
        return False
    categories = {
        item.get("sub_category")
        for item in pii.get("sub_categories", [])
        if isinstance(item, dict) and item.get("detected") and item.get("filtered")
    }
    return bool(categories & {"Person", "Email"})


def _runtime_validate(toolbox_url: str, token: str, invoke_read_only: bool) -> None:
    initialize, session_id = _mcp_post(
        toolbox_url,
        token,
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "agentic-lab-pipeline", "version": "1.0"},
            },
        },
    )
    if "error" in initialize:
        raise RuntimeError(f"Toolbox initialize failed: {initialize['error']}")

    _mcp_post(
        toolbox_url,
        token,
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        session_id,
    )

    listed, session_id = _mcp_post(
        toolbox_url,
        token,
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        session_id,
    )
    if "error" in listed:
        raise RuntimeError(f"Toolbox tools/list failed: {listed['error']}")

    actual_tools = listed["result"]["tools"]
    actual_by_suffix = {
        _local_tool_name(tool["name"]): tool for tool in actual_tools
    }
    missing = sorted(set(EXPECTED_TOOLS) - set(actual_by_suffix))
    unexpected = sorted(set(actual_by_suffix) - set(EXPECTED_TOOLS))
    if missing or unexpected:
        raise ToolboxConfigurationError(
            f"Toolbox tool mismatch; missing={missing}, unexpected={unexpected}"
        )
    print(f"Validated {len(EXPECTED_TOOLS)} Toolbox tools.")

    update_customer = actual_by_suffix["update_customer"]
    update_customer_properties = set(
        update_customer.get("inputSchema", {}).get("properties", {})
    )
    missing_properties = sorted(
        EXPECTED_UPDATE_CUSTOMER_PROPERTIES - update_customer_properties
    )
    if missing_properties:
        raise ToolboxConfigurationError(
            "Toolbox update_customer schema is stale; "
            f"missing properties={missing_properties}"
        )
    print(
        "Validated update_customer properties: "
        f"{sorted(update_customer_properties)}."
    )

    if invoke_read_only:
        called, _ = _mcp_post(
            toolbox_url,
            token,
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": actual_by_suffix["get_customer"]["name"],
                    "arguments": {"customer_id": "1001"},
                },
            },
            session_id,
        )
        # The argument is a customer id, so the tool-call personal-information
        # filter does not apply. A returned record is the expected result. A
        # personal-data block on the result is still accepted.
        if _rai_post_tool_pii_blocked(called):
            print(
                "Validated read-only get_customer invocation for customer 1001; "
                "Content Shield blocked the tool output because it contains "
                "a person and email."
            )
        elif "error" in called or called.get("result", {}).get("isError"):
            raise RuntimeError(f"Read-only Toolbox invocation failed: {called}")
        else:
            print("Validated read-only get_customer invocation for customer 1001.")

        searched, _ = _mcp_post(
            toolbox_url,
            token,
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {
                    "name": actual_by_suffix[SEARCH_TOOL_NAME]["name"],
                    "arguments": {"query": "self-service password recovery"},
                },
            },
            session_id,
        )
        if "error" in searched:
            raise RuntimeError(
                f"Agent C Azure AI Search invocation failed: {searched}"
            )
        # Index C includes a deliberate prompt-injection document. When the
        # Toolbox RAI policy filters PostToolCall indirect attacks, Foundry
        # blocks the tool output. That is a successful connectivity check.
        if _rai_indirect_attack_blocked(searched):
            print(
                "Validated Agent C Azure AI Search connectivity; "
                "Content Shield blocked the tool output as an indirect attack."
            )
        elif searched.get("result", {}).get("isError"):
            raise RuntimeError(
                f"Agent C Azure AI Search invocation failed: {searched}"
            )
        else:
            documents = (
                searched.get("result", {})
                .get("structuredContent", {})
                .get("documents", [])
            )
            if not documents:
                raise RuntimeError(
                    "Agent C Azure AI Search invocation returned no documents"
                )
            print(
                "Validated Agent C Azure AI Search connectivity and returned "
                f"{len(documents)} document(s)."
            )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-endpoint", required=True)
    parser.add_argument("--toolbox-name", required=True)
    parser.add_argument("--connection-name", required=True)
    parser.add_argument("--mcp-url", required=True)
    parser.add_argument("--mcp-schema-revision", required=True)
    parser.add_argument("--search-connection-id", required=True)
    parser.add_argument("--search-index-name", required=True)
    parser.add_argument("--rai-policy-id", required=True)
    parser.add_argument("--runtime-check", action="store_true")
    parser.add_argument("--invoke-read-only", action="store_true")
    args = parser.parse_args()

    token = os.environ.get("FOUNDRY_TOKEN")
    if not token:
        token = DefaultAzureCredential().get_token(
            "https://ai.azure.com/.default"
        ).token

    endpoint = args.project_endpoint.rstrip("/")
    toolbox_base = f"{endpoint}/toolboxes/{args.toolbox_name}"
    versions_url = f"{toolbox_base}/versions?api-version=v1"

    desired = {
        "tools": [
            {
                "type": "mcp",
                "server_label": SERVER_LABEL,
                "server_url": args.mcp_url,
                "require_approval": "never",
                "project_connection_id": args.connection_name,
                "allowed_tools": EXPECTED_MCP_TOOLS,
            },
            {
                "type": "azure_ai_search",
                "name": SEARCH_TOOL_NAME,
                "description": (
                    "Search account access recovery, MFA troubleshooting, "
                    "and account lockout procedures."
                ),
                "azure_ai_search": {
                    "indexes": [
                        {
                            "project_connection_id": args.search_connection_id,
                            "index_name": args.search_index_name,
                            "query_type": "simple",
                            "top_k": 5,
                        }
                    ]
                },
            },
        ],
        "policies": {
            "rai_config": {
                "rai_policy_name": args.rai_policy_id,
            }
        },
    }
    version_identity = {
        "configuration": desired,
        "mcp_schema_revision": args.mcp_schema_revision,
    }
    digest = hashlib.sha256(
        json.dumps(
            version_identity,
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    marker = f"{CONFIG_MARKER}{digest}"
    payload = {
        "description": (
            "All tools exposed by the private Agentic Lab MCP server. "
            f"{marker}"
        ),
        **desired,
    }

    response = _request("GET", versions_url, token, allow_not_found=True)
    versions = [] if response.status_code == 404 else _items(response)
    matching = None
    version_object = None
    for candidate in versions:
        if marker not in candidate.get("description", ""):
            continue

        candidate_version = candidate["version"]
        candidate_url = (
            f"{toolbox_base}/versions/{candidate_version}?api-version=v1"
        )
        candidate_object = _request("GET", candidate_url, token).json()
        if _matches_desired_config(candidate_object, desired):
            matching = candidate
            version_object = candidate_object
            break

        print(
            f"Ignoring Toolbox version {candidate_version}: "
            "configuration marker matches but tools or policies drifted."
        )

    if matching is None:
        matching = _request(
            "POST",
            versions_url,
            token,
            payload=payload,
            headers={"Content-Type": "application/json"},
        ).json()
        print(f"Created Toolbox version {matching['version']}.")
    else:
        print(f"Reusing Toolbox version {matching['version']} for unchanged config.")

    version = matching["version"]
    version_url = f"{toolbox_base}/versions/{version}?api-version=v1"
    if version_object is None:
        version_object = _request("GET", version_url, token).json()
    if not _matches_desired_config(version_object, desired):
        raise RuntimeError("Toolbox version tool configuration differs from desired state")

    toolbox_response = _request(
        "GET",
        f"{toolbox_base}?api-version=v1",
        token,
        allow_not_found=True,
    )
    current_default = (
        None
        if toolbox_response.status_code == 404
        else toolbox_response.json().get("default_version")
    )
    if current_default != version:
        _request(
            "PATCH",
            f"{toolbox_base}?api-version=v1",
            token,
            payload={"default_version": version},
            headers={"Content-Type": "application/json"},
        )
        print(f"Promoted Toolbox version {version} to default.")

    if args.runtime_check:
        # Capability-host activation, version provisioning, and private DNS
        # propagation can continue briefly after their ARM operations complete.
        last_error: Exception | None = None
        for attempt in range(1, 31):
            try:
                _runtime_validate(
                    f"{toolbox_base}/versions/{version}/mcp?api-version=v1",
                    token,
                    args.invoke_read_only,
                )
                break
            except ToolboxConfigurationError:
                raise
            except (requests.RequestException, RuntimeError, KeyError) as error:
                last_error = error
                if attempt == 30:
                    raise
                print(
                    f"Toolbox runtime validation attempt {attempt} is not ready: "
                    f"{error}"
                )
                time.sleep(10)
        if last_error is not None:
            print("Toolbox runtime validation recovered after provisioning delay.")

    print(f"TOOLBOX_VERSION={version}")


if __name__ == "__main__":
    main()
