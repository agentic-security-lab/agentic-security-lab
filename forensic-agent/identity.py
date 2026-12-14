"""Acquire an Entra agent-identity token for the forensic agent.

The container's managed identity is only the federated credential that proves
the process may act as the agent blueprint. The MCP token is then requested
as the child agent identity, and that identity is what MCP authorises.
"""

from __future__ import annotations

import os

import requests

TOKEN_EXCHANGE_SCOPE = "api://AzureADTokenExchange/.default"
_ASSERTION_TYPE = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"


class AgentIdentityConfiguration:
    def __init__(
        self,
        *,
        tenant_id: str,
        blueprint_client_id: str,
        agent_identity_client_id: str,
        managed_identity_client_id: str,
    ):
        self.tenant_id = tenant_id
        self.blueprint_client_id = blueprint_client_id
        self.agent_identity_client_id = agent_identity_client_id
        self.managed_identity_client_id = managed_identity_client_id

    @classmethod
    def from_env(cls) -> "AgentIdentityConfiguration":
        return cls(
            tenant_id=os.environ["FORENSIC_TENANT_ID"],
            blueprint_client_id=os.environ["FORENSIC_BLUEPRINT_CLIENT_ID"],
            agent_identity_client_id=os.environ["FORENSIC_AGENT_IDENTITY_CLIENT_ID"],
            managed_identity_client_id=os.environ["AZURE_CLIENT_ID"],
        )

    @property
    def token_url(self) -> str:
        return f"https://login.microsoftonline.com/{self.tenant_id}/oauth2/v2.0/token"


def acquire_agent_identity_token(
    scope: str,
    *,
    configuration: AgentIdentityConfiguration | None = None,
    assertion: str | None = None,
    post=None,
) -> str:
    """Exchange the blueprint assertion for an agent-identity access token.

    `post` and `assertion` exist so tests can run without Azure. Production
    obtains the assertion from the container managed identity and posts to Entra.
    """
    configuration = configuration or AgentIdentityConfiguration.from_env()
    if assertion is None:
        from azure.identity import ManagedIdentityCredential

        credential = ManagedIdentityCredential(
            client_id=configuration.managed_identity_client_id,
        )
        assertion = credential.get_token(TOKEN_EXCHANGE_SCOPE).token
    sender = post or requests.post

    if configuration.agent_identity_client_id == configuration.blueprint_client_id:
        raise ValueError(
            "FORENSIC_AGENT_IDENTITY_CLIENT_ID must be the child agent identity, "
            "not the blueprint client ID."
        )

    blueprint = sender(
        configuration.token_url,
        data={
            "client_id": configuration.blueprint_client_id,
            "scope": TOKEN_EXCHANGE_SCOPE,
            "grant_type": "client_credentials",
            "client_assertion_type": _ASSERTION_TYPE,
            "client_assertion": assertion,
            "fmi_path": configuration.agent_identity_client_id,
        },
        timeout=20,
    )
    blueprint.raise_for_status()
    blueprint_token = blueprint.json()["access_token"]

    agent = sender(
        configuration.token_url,
        data={
            "client_id": configuration.agent_identity_client_id,
            "scope": scope,
            "grant_type": "client_credentials",
            "client_assertion_type": _ASSERTION_TYPE,
            "client_assertion": blueprint_token,
        },
        timeout=20,
    )
    agent.raise_for_status()
    return agent.json()["access_token"]
