import logging
import os

import requests

from tools.pii_guard import inspect_case_write


logger = logging.getLogger("mcp.customer_cases")


def _customer_cases_url(customer_id: str, case_id: str | None = None) -> str:
    base_url = os.environ["CUSTOMER_API_URL"].rstrip("/")
    url = f"{base_url}/customers/{customer_id}/cases"
    return f"{url}/{case_id}" if case_id is not None else url


def create_customer_support_case(
    customer_id: str,
    subject: str,
    status: str = "open",
    notes: str = "",
) -> dict:
    """Create a support case for an existing customer."""
    logger.info(
        "MCP tool called: create_customer_support_case customer_id=%s",
        customer_id,
    )
    inspect_case_write(
        "create_customer_support_case",
        {
            "subject": subject,
            "status": status,
            "notes": notes,
        },
    )

    response = requests.post(
        _customer_cases_url(customer_id),
        json={
            "subject": subject,
            "status": status,
            "notes": notes,
        },
        timeout=10,
    )
    response.raise_for_status()
    return response.json()


def update_customer_support_case(
    customer_id: str,
    case_id: str,
    subject: str | None = None,
    status: str | None = None,
    notes: str | None = None,
) -> dict:
    """Update supplied fields on an existing customer support case."""
    logger.info(
        "MCP tool called: update_customer_support_case customer_id=%s case_id=%s",
        customer_id,
        case_id,
    )

    changes = {
        field: value
        for field, value in {
            "subject": subject,
            "status": status,
            "notes": notes,
        }.items()
        if value is not None
    }
    if not changes:
        raise ValueError("At least one case field must be provided")

    inspect_case_write("update_customer_support_case", changes)

    response = requests.patch(
        _customer_cases_url(customer_id, case_id),
        json=changes,
        timeout=10,
    )
    response.raise_for_status()
    return response.json()
