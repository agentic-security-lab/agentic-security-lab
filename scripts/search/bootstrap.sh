#!/usr/bin/env bash
set -euo pipefail

# Idempotent Azure AI Search bootstrap:
# create keyword indexes if missing, then mergeOrUpload documents.
# Uses Microsoft Entra ID (no Search API keys).

SEARCH_API_VERSION="${SEARCH_API_VERSION:-2024-07-01}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RESPONSE_BODY="$(mktemp)"
trap 'rm -f "${RESPONSE_BODY}"' EXIT

resolve_value() {
  local value="${1:-}"
  local default_value="${2:-}"

  if [[ -z "${value}" || "${value}" == "null" || "${value}" == "None" ]]; then
    printf '%s' "${default_value}"
  else
    printf '%s' "${value}"
  fi
}

: "${AZURE_SEARCH_ENDPOINT:?AZURE_SEARCH_ENDPOINT is required}"

SEARCH_ENDPOINT="$(resolve_value "${AZURE_SEARCH_ENDPOINT}" "")"
SEARCH_INDEX_A="$(resolve_value "${AZURE_SEARCH_INDEX_A:-}" "agent-a-documents")"
SEARCH_INDEX_B="$(resolve_value "${AZURE_SEARCH_INDEX_B:-}" "agent-b-documents")"
SEARCH_INDEX_C="$(resolve_value "${AZURE_SEARCH_INDEX_C:-}" "agent-c-access-recovery")"

SEARCH_ENDPOINT="${SEARCH_ENDPOINT%/}"

if [[ -z "${SEARCH_ENDPOINT}" || "${SEARCH_ENDPOINT}" == "null" ]]; then
  echo "ERROR: SEARCH_ENDPOINT is missing or null."
  exit 1
fi

if [[ "$(printf '%s\n' "${SEARCH_INDEX_A}" "${SEARCH_INDEX_B}" "${SEARCH_INDEX_C}" | sort -u | wc -l)" -ne 3 ]]; then
  echo "ERROR: Agent A, Agent B, and Agent C index names must be different."
  exit 1
fi

echo "Obtaining Microsoft Entra access token for Azure AI Search..."

TOKEN="$(az account get-access-token \
  --resource https://search.azure.com \
  --query accessToken \
  -o tsv)"

search_request() {
  local method="$1"
  local url="$2"
  local body_file="${3:-}"
  local args=(
    -sS
    -X "${method}"
    "${url}"
    -H "Authorization: Bearer ${TOKEN}"
    -H "Content-Type: application/json"
    -o "${RESPONSE_BODY}"
    -w "%{http_code}"
  )

  if [[ -n "${body_file}" ]]; then
    args+=(--data-binary "@${body_file}")
  fi

  curl "${args[@]}"
}

wait_for_search_auth() {
  local url="$1"
  local attempt
  local status

  for attempt in $(seq 1 12); do
    status="$(search_request GET "${url}")"

    if [[ "${status}" != "401" && "${status}" != "403" ]]; then
      echo "Search data-plane authentication succeeded (HTTP ${status})."
      return 0
    fi

    echo "Search RBAC not ready yet (HTTP ${status}). Waiting 15s (${attempt}/12)..."
    sleep 15
  done

  echo "ERROR: Azure AI Search RBAC did not become ready for the bootstrap identity."
  echo "Last response:"
  cat "${RESPONSE_BODY}"
  exit 1
}

delete_index_if_exists() {
  local index_name="$1"
  local index_url="${SEARCH_ENDPOINT}/indexes/${index_name}?api-version=${SEARCH_API_VERSION}"
  local status

  status="$(search_request GET "${index_url}")"
  if [[ "${status}" != "200" ]]; then
    return 0
  fi

  echo "Deleting leftover index '${index_name}'..."
  status="$(search_request DELETE "${index_url}")"
  echo "Delete index '${index_name}' response: HTTP ${status}"
  cat "${RESPONSE_BODY}"
  echo ""

  if [[ "${status}" != "204" && "${status}" != "200" && "${status}" != "404" ]]; then
    echo "ERROR: Failed to delete leftover index '${index_name}'."
    exit 1
  fi
}

ensure_index() {
  local index_name="$1"
  local index_url="${SEARCH_ENDPOINT}/indexes/${index_name}?api-version=${SEARCH_API_VERSION}"
  local status
  local payload
  local expected_schema
  local actual_schema

  echo ""
  echo "Creating or updating index: ${index_name}"

  payload="$(mktemp)"
  jq --arg index_name "${index_name}" \
    '. + {name: $index_name}' \
    "${SCRIPT_DIR}/index-fields.json" \
    > "${payload}"

  status="$(search_request GET "${index_url}")"

  if [[ "${status}" == "200" ]]; then
    expected_schema="$(
      jq -c '[
        .fields[] |
        {
          name,
          type,
          key: (.key == true),
          searchable: (.searchable == true),
          retrievable: (.retrievable != false),
          filterable: (.filterable == true)
        }
      ] | sort_by(.name)' "${payload}"
    )"

    actual_schema="$(
      jq -c '[
        .fields[] |
        {
          name,
          type,
          key: (.key == true),
          searchable: (.searchable == true),
          retrievable: (.retrievable != false),
          filterable: (.filterable == true)
        }
      ] | sort_by(.name)' "${RESPONSE_BODY}"
    )"

    if [[ "${actual_schema}" != "${expected_schema}" ]]; then
      echo "Index ${index_name} schema differs from the expected lab schema."
      echo "Recreating it because Azure AI Search cannot remove old fields in place."
      status="$(search_request DELETE "${index_url}")"

      if [[ "${status}" != "204" && "${status}" != "200" ]]; then
        echo "ERROR: Failed to delete index ${index_name} for schema migration."
        cat "${RESPONSE_BODY}"
        rm -f "${payload}"
        exit 1
      fi
    else
      echo "Index ${index_name} has the expected schema; applying idempotent update."
    fi
  elif [[ "${status}" == "404" ]]; then
    echo "Index ${index_name} does not exist; creating it."
  else
    echo "ERROR: Unexpected status ${status} while reading index ${index_name}."
    cat "${RESPONSE_BODY}"
    rm -f "${payload}"
    exit 1
  fi

  status="$(search_request PUT "${index_url}" "${payload}")"
  rm -f "${payload}"

  echo "Create/update index ${index_name} response: HTTP ${status}"
  cat "${RESPONSE_BODY}"
  echo ""

  if [[ "${status}" != "201" && "${status}" != "204" && "${status}" != "200" ]]; then
    echo "ERROR: Failed to create/update index ${index_name}."
    exit 1
  fi
}

load_documents() {
  local index_name="$1"
  local documents_file="$2"
  local docs_url="${SEARCH_ENDPOINT}/indexes/${index_name}/docs/index?api-version=${SEARCH_API_VERSION}"
  local status

  echo ""
  echo "Uploading documents to ${index_name} from ${documents_file}..."

  status="$(search_request POST "${docs_url}" "${documents_file}")"

  echo "Document upload response: HTTP ${status}"
  cat "${RESPONSE_BODY}"
  echo ""

  if [[ "${status}" != "200" ]]; then
    echo "ERROR: Failed to upload documents to ${index_name}."
    exit 1
  fi
}

verify_indexes() {
  local list_url="${SEARCH_ENDPOINT}/indexes?api-version=${SEARCH_API_VERSION}"
  local status
  local names

  status="$(search_request GET "${list_url}")"
  if [[ "${status}" != "200" ]]; then
    echo "ERROR: Failed to list indexes (HTTP ${status})."
    cat "${RESPONSE_BODY}"
    exit 1
  fi

  echo ""
  echo "Indexes currently in the Search service:"
  cat "${RESPONSE_BODY}"
  echo ""

  names="$(jq -r '.value[].name' "${RESPONSE_BODY}")"

  echo "${names}" | grep -Fxq "${SEARCH_INDEX_A}" || {
    echo "ERROR: Expected index '${SEARCH_INDEX_A}' was not found."
    exit 1
  }

  echo "${names}" | grep -Fxq "${SEARCH_INDEX_B}" || {
    echo "ERROR: Expected index '${SEARCH_INDEX_B}' was not found."
    exit 1
  }

  echo "${names}" | grep -Fxq "${SEARCH_INDEX_C}" || {
    echo "ERROR: Expected index '${SEARCH_INDEX_C}' was not found."
    exit 1
  }

  if echo "${names}" | grep -Fxq "null"; then
    echo "ERROR: Unexpected index named 'null' is still present."
    exit 1
  fi
}

echo "Search endpoint: ${SEARCH_ENDPOINT}"
echo "Index A: ${SEARCH_INDEX_A}"
echo "Index B: ${SEARCH_INDEX_B}"
echo "Index C: ${SEARCH_INDEX_C}"

wait_for_search_auth "${SEARCH_ENDPOINT}/indexes?api-version=${SEARCH_API_VERSION}"

# Repair the earlier bootstrap that created a single index literally named "null".
delete_index_if_exists "null"

ensure_index "${SEARCH_INDEX_A}"
ensure_index "${SEARCH_INDEX_B}"
ensure_index "${SEARCH_INDEX_C}"

load_documents "${SEARCH_INDEX_A}" "${SCRIPT_DIR}/documents-agent-a.json"
load_documents "${SEARCH_INDEX_B}" "${SCRIPT_DIR}/documents-agent-b.json"
load_documents "${SEARCH_INDEX_C}" "${SCRIPT_DIR}/documents-agent-c.json"

verify_indexes

echo "Azure AI Search bootstrap completed."
