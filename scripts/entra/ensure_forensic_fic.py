"""Create the forensic blueprint federated credential if it is missing.

The credential is attached to the existing agent identity blueprint through
Microsoft Graph's blueprint-specific collection. A credential whose subject is
already the container managed identity is left unchanged.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys

AUDIENCE = "api://AzureADTokenExchange"
CREDENTIAL_NAME = "forensic-container"


def credential_collection_url(blueprint_object_id: str) -> str:
    return (
        "https://graph.microsoft.com/v1.0/applications/"
        f"{blueprint_object_id}/microsoft.graph.agentIdentityBlueprint/"
        "federatedIdentityCredentials"
    )


def desired_credential(tenant_id: str, principal_id: str) -> dict:
    return {
        "name": CREDENTIAL_NAME,
        "issuer": f"https://login.microsoftonline.com/{tenant_id}/v2.0",
        "subject": principal_id,
        "audiences": [AUDIENCE],
        "description": (
            "Container App managed identity may request tokens for the "
            "forensic agent blueprint"
        ),
    }


def credential_action(existing: list, tenant_id: str, principal_id: str) -> dict | None:
    """Return a credential to create, or None when a matching one already exists."""
    for item in existing:
        audiences = item.get("audiences") or []
        if item.get("subject") == principal_id and AUDIENCE in audiences:
            return None
    for item in existing:
        if item.get("name") == CREDENTIAL_NAME:
            raise ValueError(
                f"{CREDENTIAL_NAME} already exists for subject {item.get('subject')}."
            )
    return desired_credential(tenant_id, principal_id)


def _az_json(args: list[str]) -> dict:
    completed = subprocess.run(
        ["az", *args],
        check=True,
        capture_output=True,
        text=True,
    )
    if not completed.stdout.strip():
        return {}
    return json.loads(completed.stdout)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--resource-group", required=True)
    parser.add_argument("--identity-name", required=True)
    parser.add_argument("--blueprint-object-id", required=True)
    args = parser.parse_args(argv)

    identity = _az_json([
        "identity", "show",
        "--resource-group", args.resource_group,
        "--name", args.identity_name,
    ])
    principal_id = identity["principalId"]
    tenant_id = _az_json(["account", "show", "--query", "tenantId", "-o", "json"])
    if isinstance(tenant_id, str):
        tenant = tenant_id
    else:
        tenant = tenant_id.get("tenantId") or tenant_id.get("id")
    if not tenant:
        raise SystemExit("Could not read the Azure tenant ID.")

    url = credential_collection_url(args.blueprint_object_id)
    listed = _az_json([
        "rest", "--method", "GET", "--url", url,
        "--headers", "OData-Version=4.0",
    ])
    action = credential_action(listed.get("value") or [], tenant, principal_id)
    if action is None:
        print(f"Federated credential for {principal_id} already exists.")
        return 0

    _az_json([
        "rest", "--method", "POST", "--url", url,
        "--headers", "OData-Version=4.0", "Content-Type=application/json",
        "--body", json.dumps(action),
    ])
    print(f"Created federated credential {CREDENTIAL_NAME} for {principal_id}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
