import logging
import os

from azure.core.exceptions import HttpResponseError
from azure.identity import DefaultAzureCredential
from azure.search.documents import SearchClient


logger = logging.getLogger("mcp")

SEARCH_ENDPOINT = os.environ["AZURE_SEARCH_ENDPOINT"]
SEARCH_INDEX_A = os.environ["AZURE_SEARCH_INDEX_A"]
SEARCH_INDEX_B = os.environ["AZURE_SEARCH_INDEX_B"]
MCP_CLIENT_ID = os.environ["AZURE_CLIENT_ID"]

_credential = DefaultAzureCredential(
    managed_identity_client_id=MCP_CLIENT_ID
)

_agent_a_client = SearchClient(
    endpoint=SEARCH_ENDPOINT,
    index_name=SEARCH_INDEX_A,
    credential=_credential,
)

_agent_b_client = SearchClient(
    endpoint=SEARCH_ENDPOINT,
    index_name=SEARCH_INDEX_B,
    credential=_credential,
)


def log_search_configuration() -> None:
    logger.info("Azure AI Search endpoint: %s", SEARCH_ENDPOINT)
    logger.info("Azure AI Search index A: %s", SEARCH_INDEX_A)
    logger.info("Azure AI Search index B: %s", SEARCH_INDEX_B)


def _search_documents(
    *,
    tool_name: str,
    index_name: str,
    client: SearchClient,
    query: str,
) -> dict:
    logger.info(
        "MCP search tool called: tool=%s index=%s query=%s",
        tool_name,
        index_name,
        query,
    )

    try:
        documents = [
            {
                "id": result.get("id"),
                "title": result.get("title"),
                "content": result.get("content"),
                "source": result.get("source"),
            }
            for result in client.search(
                search_text=query,
                select=["id", "title", "content", "source"],
                top=5,
            )
        ]
    except HttpResponseError as error:
        if error.status_code in (401, 403):
            logger.error(
                "Azure AI Search authorization failed: tool=%s index=%s status=%s",
                tool_name,
                index_name,
                error.status_code,
            )
            raise RuntimeError(
                f"{tool_name} is not authorized to read Azure AI Search "
                f"index '{index_name}' (HTTP {error.status_code}). "
                "Verify the MCP managed identity has Search Index Data Reader "
                "on this index."
            ) from error

        logger.exception(
            "Azure AI Search request failed: tool=%s index=%s",
            tool_name,
            index_name,
        )
        raise RuntimeError(
            f"{tool_name} could not query Azure AI Search index "
            f"'{index_name}': {error.message or str(error)}"
        ) from error

    logger.info(
        "MCP search completed: tool=%s index=%s documents_returned=%d",
        tool_name,
        index_name,
        len(documents),
    )

    return {"query": query, "documents": documents}


def search_agent_a_documents(query: str) -> dict:
    """Search the documents available to Agent A."""

    return _search_documents(
        tool_name="search_agent_a_documents",
        index_name=SEARCH_INDEX_A,
        client=_agent_a_client,
        query=query,
    )


def search_agent_b_documents(query: str) -> dict:
    """Search the documents available to Agent B."""

    return _search_documents(
        tool_name="search_agent_b_documents",
        index_name=SEARCH_INDEX_B,
        client=_agent_b_client,
        query=query,
    )
