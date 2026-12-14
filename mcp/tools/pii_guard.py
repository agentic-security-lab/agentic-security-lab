import json
import logging
import os

import requests


logger = logging.getLogger("mcp.pii")

LANGUAGE_SCOPE = "https://cognitiveservices.azure.com/.default"
LANGUAGE_API_VERSION = "2024-11-01"
BLOCKED_MESSAGE = (
    "Case write blocked because configured personally identifiable "
    "information was detected."
)
UNAVAILABLE_MESSAGE = (
    "Case write blocked because personally identifiable information "
    "could not be inspected."
)

_credential = None


class CaseWriteBlocked(RuntimeError):
    """A customer-case write must not be persisted."""


class PiiServiceError(Exception):
    """The PII service did not return a usable inspection result."""

    def __init__(self, reason: str, status_code: int | None = None):
        super().__init__(reason)
        self.reason = reason
        self.status_code = status_code


def _detection_enabled() -> bool:
    value = os.environ.get("LANGUAGE_PII_DETECTION_ENABLED", "false").strip().lower()
    if value in {"", "0", "false", "no"}:
        return False
    if value in {"1", "true", "yes"}:
        return True
    raise CaseWriteBlocked(UNAVAILABLE_MESSAGE)


def _configured_categories() -> set[str]:
    raw = os.environ.get(
        "LANGUAGE_PII_CATEGORIES",
        "PhoneNumber,DateOfBirth,Date",
    )
    categories = {item.strip() for item in raw.split(",") if item.strip()}
    if not categories:
        raise PiiServiceError("categories_not_configured")
    return categories


def detected_categories(
    payload: dict,
    configured: set[str],
    expected_documents: int,
) -> set[str]:
    """Return configured categories present in a Language PII response.

    Entity text is ignored so callers cannot accidentally log it.
    """
    if not isinstance(payload, dict):
        raise PiiServiceError("invalid_response")
    kind = payload.get("kind")
    if kind is not None and kind != "PiiEntityRecognitionResults":
        raise PiiServiceError("invalid_response")

    results = payload.get("results")
    if not isinstance(results, dict):
        raise PiiServiceError("invalid_response")
    if results.get("errors"):
        raise PiiServiceError("document_error")

    documents = results.get("documents")
    if not isinstance(documents, list) or len(documents) != expected_documents:
        raise PiiServiceError("invalid_response")

    found: set[str] = set()
    for document in documents:
        if not isinstance(document, dict) or document.get("error"):
            raise PiiServiceError("document_error")
        for entity in document.get("entities") or []:
            if not isinstance(entity, dict):
                raise PiiServiceError("invalid_response")
            category = entity.get("category")
            if isinstance(category, str) and category in configured:
                found.add(category)
    return found


def _token() -> str:
    global _credential
    client_id = os.environ.get("AZURE_CLIENT_ID", "").strip()
    if not client_id:
        raise PiiServiceError("managed_identity_not_configured")
    if _credential is None:
        from azure.identity import DefaultAzureCredential

        _credential = DefaultAzureCredential(managed_identity_client_id=client_id)
    try:
        return _credential.get_token(LANGUAGE_SCOPE).token
    except Exception as error:
        raise PiiServiceError(type(error).__name__) from error


def _analyze(documents: list[tuple[str, str]], categories: set[str]) -> set[str]:
    endpoint = os.environ.get("LANGUAGE_PII_ENDPOINT", "").strip().rstrip("/")
    if not endpoint:
        raise PiiServiceError("endpoint_not_configured")

    url = (
        f"{endpoint}/language/:analyze-text"
        f"?api-version={LANGUAGE_API_VERSION}&loggingOptOut=true"
    )
    try:
        response = requests.post(
            url,
            headers={
                "Authorization": f"Bearer {_token()}",
                "Content-Type": "application/json",
            },
            json={
                "kind": "PiiEntityRecognition",
                "parameters": {
                    "modelVersion": "latest",
                    "piiCategories": sorted(categories),
                },
                "analysisInput": {
                    "documents": [
                        {"id": field_name, "language": "en", "text": text}
                        for field_name, text in documents
                    ]
                },
            },
            timeout=10,
        )
    except requests.RequestException as error:
        status_code = None
        response = getattr(error, "response", None)
        if response is not None:
            status_code = response.status_code
        raise PiiServiceError(type(error).__name__, status_code) from None

    if response.status_code != 200:
        raise PiiServiceError("http_error", response.status_code)

    try:
        payload = response.json()
    except ValueError:
        raise PiiServiceError("invalid_response") from None
    return detected_categories(payload, categories, len(documents))


def _security_event(event: str, tool: str, **details) -> None:
    try:
        from telemetry import emit

        emit(event, tool_name=tool, **details)
    except Exception:
        logger.exception("PII security event was not exported")


def _log(event: str, tool: str, **details) -> None:
    logger.info(json.dumps({
        "event": event,
        "tool": tool,
        **details,
    }, sort_keys=True))


def inspect_case_write(tool: str, fields: dict[str, str | None]) -> None:
    """Block a case write when configured PII is present or cannot be inspected."""
    if not _detection_enabled():
        return

    documents = [
        (field_name, value)
        for field_name, value in fields.items()
        if value is not None and value.strip()
    ]
    field_names = [field_name for field_name, _ in documents]
    if not documents:
        return

    try:
        categories = _configured_categories()
        detected = _analyze(documents, categories)
    except CaseWriteBlocked:
        raise
    except PiiServiceError as error:
        _log(
            "pii_inspection_failed",
            tool,
            fields=field_names,
            reason=error.reason,
            status_code=error.status_code,
        )
        _security_event(
            "language_pii.detected",
            tool,
            outcome="unavailable",
            reason=error.reason,
            status_code=error.status_code,
            field_count=len(field_names),
            category_count=0,
        )
        raise CaseWriteBlocked(UNAVAILABLE_MESSAGE) from None
    except Exception as error:
        _log(
            "pii_inspection_failed",
            tool,
            fields=field_names,
            reason=type(error).__name__,
        )
        _security_event(
            "language_pii.detected",
            tool,
            outcome="unavailable",
            reason=type(error).__name__,
            field_count=len(field_names),
            category_count=0,
        )
        raise CaseWriteBlocked(UNAVAILABLE_MESSAGE) from None

    if detected:
        _log(
            "pii_inspection_blocked",
            tool,
            fields=field_names,
            categories=sorted(detected),
        )
        _security_event(
            "language_pii.rejected",
            tool,
            outcome="rejected",
            categories=sorted(detected),
            category_count=len(detected),
            field_count=len(field_names),
        )
        raise CaseWriteBlocked(
            f"{BLOCKED_MESSAGE} Categories: {', '.join(sorted(detected))}."
        )
