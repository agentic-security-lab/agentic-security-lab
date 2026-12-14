#!/usr/bin/env python3
"""Check that Container Apps egress is default-deny through Azure Firewall.

The configuration audit reads Azure and does not change it. Run it after
terraform apply. Data-plane probes are printed for the container consoles
and run only with --probes. Log queries run only with --query-logs.

Usage:
  scripts/firewall/validate_outbound.py --resource-group rg-agenticlab-dev
  scripts/firewall/validate_outbound.py --resource-group rg-agenticlab-dev --probes
  scripts/firewall/validate_outbound.py --resource-group rg-agenticlab-dev --query-logs
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from typing import Any


REQUIRED_SERVICE_TAGS = frozenset(
    {
        "MicrosoftContainerRegistry",
        "AzureFrontDoor.FirstParty",
        "AzureContainerRegistry",
        "AzureActiveDirectory",
        "AzureMonitor",
    }
)

REQUIRED_PLATFORM_FQDNS = frozenset(
    {
        "packages.aks.azure.com",
        "acs-mirror.azureedge.net",
        "auemanaged70.blob.core.windows.net",
    }
)

# These names would re-open broad outbound HTTPS. Exact host allows are
# checked separately.
FORBIDDEN_FQDNS = frozenset(
    {
        "*",
        "*.microsoft.com",
        "*.azure.com",
        "*.windows.net",
        "*.blob.core.windows.net",
        "*.azureedge.net",
        "*.microsoftonline.com",
        "*.azurecontainerapps.io",
        "*.data.mcr.microsoft.com",
    }
)

FORBIDDEN_DESTINATIONS = frozenset(
    {
        "*",
        "0.0.0.0/0",
        "internet",
        "azurecloud",
    }
)

ALLOWED_NETWORK_PORTS = frozenset({"443"})
ALLOWED_DNS_DENY_PORTS = frozenset({"53", "853"})


def audit_firewall_policy(
    groups: list[dict[str, Any]],
    *,
    expected_source: str,
    required_https_fqdns: set[str],
    required_mssql_fqdns: set[str],
) -> list[str]:
    """Return policy problems. An empty list matches the intended allowlist."""
    problems: list[str] = []
    seen_tags: set[str] = set()
    seen_https: set[str] = set()
    seen_mssql: set[str] = set()
    allow_rules = 0

    for group in groups:
        for collection in _collections(group):
            action = _action(collection)
            for rule in collection.get("rules") or []:
                problems.extend(
                    _audit_rule(
                        rule,
                        action=action,
                        group_name=str(group.get("name") or ""),
                        expected_source=expected_source,
                        seen_tags=seen_tags,
                        seen_https=seen_https,
                        seen_mssql=seen_mssql,
                    )
                )
                if action == "Allow":
                    allow_rules += 1

    if allow_rules == 0:
        problems.append("The firewall policy has no allow rules.")

    missing_tags = REQUIRED_SERVICE_TAGS - seen_tags
    if missing_tags:
        problems.append(
            "Missing platform service-tag allows: " + ", ".join(sorted(missing_tags))
        )

    required_https = set(REQUIRED_PLATFORM_FQDNS) | set(required_https_fqdns)
    missing_https = {name.lower() for name in required_https} - seen_https
    if missing_https:
        problems.append(
            "Missing HTTPS allows: " + ", ".join(sorted(missing_https))
        )

    missing_sql = {name.lower() for name in required_mssql_fqdns} - seen_mssql
    if missing_sql:
        problems.append(
            "Missing MSSQL allows: " + ", ".join(sorted(missing_sql))
        )

    return problems


def audit_routes(routes: list[dict[str, Any]], firewall_private_ip: str) -> list[str]:
    problems: list[str] = []
    defaults = [route for route in routes if _prefix(route) == "0.0.0.0/0"]
    if len(defaults) != 1:
        problems.append(
            f"Expected one 0.0.0.0/0 route on the Container Apps subnet, found {len(defaults)}."
        )
    elif _hop(defaults[0]) != "VirtualAppliance" or _hop_ip(defaults[0]) != firewall_private_ip:
        problems.append(
            "The 0.0.0.0/0 route must use next hop VirtualAppliance and the firewall private IP. "
            f"Found {_hop(defaults[0])} {_hop_ip(defaults[0])}."
        )

    extra = [
        _prefix(route)
        for route in routes
        if _prefix(route) != "0.0.0.0/0"
    ]
    if extra:
        problems.append(
            "Unexpected routes on the Container Apps table: " + ", ".join(sorted(extra))
        )
    return problems


def audit_subnet_associations(
    subnets: list[dict[str, Any]],
    aca_route_table_id: str,
) -> list[str]:
    problems: list[str] = []
    protected = {"snet-vm", "snet-foundry-agents", "snet-private-endpoints",
                 "AzureFirewallSubnet", "AzureFirewallManagementSubnet"}
    seen_aca = False
    for subnet in subnets:
        name = str(subnet.get("name") or "")
        table = _route_table_id(subnet)
        if name == "snet-aca":
            seen_aca = True
            if not table or table.lower() != aca_route_table_id.lower():
                problems.append("snet-aca is not associated with the Container Apps route table.")
        elif name in protected and table:
            problems.append(
                f"{name} has a route table. Only snet-aca may be forced through the firewall."
            )
    if not seen_aca:
        problems.append("snet-aca was not found.")
    return problems


def _audit_rule(
    rule: dict[str, Any],
    *,
    action: str,
    group_name: str,
    expected_source: str,
    seen_tags: set[str],
    seen_https: set[str],
    seen_mssql: set[str],
) -> list[str]:
    problems: list[str] = []
    name = str(rule.get("name") or "<unnamed>")
    label = f"{group_name}/{name}"
    sources = {_lower(item) for item in _list(rule, "sourceAddresses", "source_addresses")}
    if not sources:
        problems.append(f"{label} has no source address.")
    elif "*" in sources or "0.0.0.0/0" in sources or "internet" in sources:
        problems.append(f"{label} allows a source of any address.")
    elif expected_source.lower() not in sources:
        problems.append(
            f"{label} source is {sorted(sources)}, expected {expected_source}."
        )

    ports = {str(item) for item in _list(rule, "destinationPorts", "destination_ports")}
    protocols = {_lower(item) for item in _list(rule, "ipProtocols", "ip_protocols", "protocols")}
    raw_destinations = [
        str(item)
        for item in _list(rule, "destinationAddresses", "destination_addresses")
    ]
    destinations = {_lower(item) for item in raw_destinations}
    fqdns = {
        _lower(item)
        for item in _list(rule, "targetFqdns", "destination_fqdns", "fqdns", "destinationFqdns")
    }
    app_protocols = _application_protocols(rule)
    if app_protocols:
        protocols = {protocol for protocol, _port in app_protocols}
        ports = {port for _protocol, port in app_protocols}

    if action == "Deny":
        if ports - ALLOWED_DNS_DENY_PORTS:
            problems.append(
                f"{label} denies ports other than DNS ({', '.join(sorted(ports))}). "
                "A broad network deny is evaluated before application rules and would block approved HTTPS."
            )
        return problems

    if action != "Allow":
        problems.append(f"{label} has unsupported action {action}.")
        return problems

    broad_destinations = [
        item for item in raw_destinations
        if _lower(item) in FORBIDDEN_DESTINATIONS or _lower(item).startswith("azurecloud")
    ]
    if broad_destinations:
        problems.append(
            f"{label} allows a broad destination: {', '.join(sorted(broad_destinations))}."
        )

    approved_tags = {_lower(tag) for tag in REQUIRED_SERVICE_TAGS}
    unknown_tags = [item for item in raw_destinations if _lower(item) not in approved_tags]
    if unknown_tags:
        problems.append(
            f"{label} allows a destination that is not an approved service tag: "
            + ", ".join(sorted(unknown_tags))
        )
    seen_tags.update(
        tag for tag in REQUIRED_SERVICE_TAGS if _lower(tag) in destinations
    )

    if "*" in ports:
        problems.append(f"{label} allows every destination port.")
    if ports - ALLOWED_NETWORK_PORTS and "mssql" not in protocols:
        problems.append(
            f"{label} allows unexpected ports: {', '.join(sorted(ports - ALLOWED_NETWORK_PORTS))}."
        )

    forbidden_names = sorted(name for name in fqdns if name in FORBIDDEN_FQDNS or name.startswith("*."))
    if forbidden_names:
        problems.append(
            f"{label} allows a broad FQDN: {', '.join(forbidden_names)}."
        )
    for host in fqdns:
        if "mssql" in protocols:
            seen_mssql.add(host)
        if "https" in protocols:
            seen_https.add(host)

    network_fqdns = _list(rule, "destinationFqdns")
    if network_fqdns and not app_protocols:
        problems.append(
            f"{label} uses a network-rule FQDN. Basic firewall FQDN filtering belongs on an application rule."
        )
    return problems


def _collections(group: dict[str, Any]) -> list[dict[str, Any]]:
    properties = group.get("properties") if isinstance(group.get("properties"), dict) else {}
    collections = properties.get("ruleCollections") or group.get("ruleCollections") or []
    return [item for item in collections if isinstance(item, dict)]


def _action(collection: dict[str, Any]) -> str:
    action = collection.get("action")
    if isinstance(action, dict):
        value = action.get("type") or action.get("actionType") or ""
    else:
        value = action or ""
    return str(value)


def _application_protocols(rule: dict[str, Any]) -> set[tuple[str, str]]:
    raw = rule.get("protocols")
    if not isinstance(raw, list):
        return set()
    found: set[tuple[str, str]] = set()
    for item in raw:
        if isinstance(item, dict):
            protocol = _lower(item.get("protocolType") or item.get("type") or "")
            port = str(item.get("port") or "")
            if protocol:
                found.add((protocol, port))
        elif isinstance(item, str) and ":" in item:
            protocol, port = item.split(":", 1)
            found.add((_lower(protocol), port))
    return found


def _list(rule: dict[str, Any], *keys: str) -> list[Any]:
    for key in keys:
        value = rule.get(key)
        if isinstance(value, list):
            return value
    return []


def _lower(value: Any) -> str:
    return str(value or "").strip().lower()


def _prefix(route: dict[str, Any]) -> str:
    return str(route.get("addressPrefix") or route.get("address_prefix") or "")


def _hop(route: dict[str, Any]) -> str:
    return str(route.get("nextHopType") or route.get("next_hop_type") or "")


def _hop_ip(route: dict[str, Any]) -> str:
    return str(route.get("nextHopIpAddress") or route.get("next_hop_in_ip_address") or "")


def _route_table_id(subnet: dict[str, Any]) -> str:
    table = subnet.get("routeTable") or subnet.get("route_table") or {}
    if isinstance(table, dict):
        return str(table.get("id") or "")
    return ""


def probe_commands(
    *,
    search_fqdn: str,
    language_fqdn: str,
    sql_fqdn: str,
) -> str:
    """Commands to run inside the named container. A reached HTTP status is a pass.

    Firewall denies of HTTPS usually reset or time out. A 401 or 403 from the
    Azure service is a pass: the packet was allowed and the service answered.
    """
    return f"""
MCP container (ca-<project>-<environment>-mcp, container name mcp), which has curl:

  curl -sS -o /dev/null -w "search %{{http_code}}\\n" --max-time 20 https://{search_fqdn}
  curl -sS -o /dev/null -w "language %{{http_code}}\\n" --max-time 20 https://{language_fqdn}
  curl -sS -o /dev/null -w "entra %{{http_code}}\\n" --max-time 20 https://login.microsoftonline.com
  curl -sS -o /dev/null -w "mcr %{{http_code}}\\n" --max-time 20 https://mcr.microsoft.com
  curl -sS -o /dev/null -w "packages %{{http_code}}\\n" --max-time 20 https://packages.aks.azure.com
  python -c 'import socket; socket.create_connection(("{sql_fqdn}", 1433), 15).close(); print("sql_tcp=ok")'
  python -c 'import socket; print("sql_ips=" + ",".join(sorted({{item[4][0] for item in socket.getaddrinfo("{sql_fqdn}", 1433)}})))'
  python -c 'import os,socket; host=os.environ["CUSTOMER_API_URL"].split("//",1)[1].split("/",1)[0]; infos=socket.getaddrinfo(host,443); ips=sorted({{item[4][0] for item in infos}}); print("customer_api_ips=" + ",".join(ips)); socket.create_connection((ips[0],443),15).close(); print("customer_api_tcp=ok")'
  python -c 'import os,socket; cs=os.environ["APPLICATIONINSIGHTS_CONNECTION_STRING"];
hosts=[]
for part in cs.split(";"):
    key, _, value = part.partition("=")
    if "endpoint" in key.lower() and "://" in value:
        hosts.append(value.split("/")[2])
for host in hosts:
    socket.create_connection((host, 443), 20).close()
    print("telemetry_tcp=" + host)'
  python -c 'import socket; socket.create_connection(("api.loganalytics.io", 443), 20).close(); print("log_analytics_tcp=ok")'

Negative tests from the same container. Each of these must fail:

  curl -sS --max-time 15 https://example.com
  curl -sS --max-time 15 https://news.ycombinator.com
  python -c 'import socket; socket.create_connection(("1.1.1.1", 443), 10)'
  python -c 'import socket; socket.create_connection(("example.com", 8443), 10)'
  python -c 'import socket; s=socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.settimeout(5); s.sendto(b"dns", ("8.8.8.8", 53)); s.recvfrom(512)'
  python -c 'import socket; socket.create_connection(("8.8.8.8", 53), 10)'
  python -c 'import socket; socket.create_connection(("one.one.one.one", 443), 10)'

SQL private path, still from the MCP container. The address must be inside the
private-endpoint subnet (10.50.2.0/27) and the query must return 1:

  python -c 'import database; connection = database.get_connection(); print(connection.cursor().execute("SELECT 1").fetchone())'

Customer agent container (container name agentic-lab). The Foundry address
must be private:

  python -c 'import os,socket; host=os.environ["FOUNDRY_PROJECT_ENDPOINT"].split("//",1)[1].split("/",1)[0]; ips=sorted({{item[4][0] for item in socket.getaddrinfo(host,443)}}); print("foundry_ips=" + ",".join(ips));
assert any(ip.startswith("10.") for ip in ips), "Foundry did not resolve privately";
socket.create_connection((ips[0], 443), 15).close(); print("foundry_tcp=ok")'

Forensic container (container name forensic-analyst). Entra token endpoint:

  python -c 'import os,urllib.request; url="https://login.microsoftonline.com/"+os.environ["FORENSIC_TENANT_ID"]+"/v2.0/.well-known/openid-configuration";
try:
    urllib.request.urlopen(url, timeout=20)
    print("entra_openid=200")
except urllib.error.HTTPError as exc:
    print("entra_openid="+str(exc.code))'

After the probes, query the firewall tables. Ingestion can take several minutes:

  AZFWNetworkRule
  | where TimeGenerated > ago(2h)
  | summarize count() by Action, Rule, DestinationPort

  AZFWApplicationRule
  | where TimeGenerated > ago(2h)
  | summarize count() by Action, Rule, Fqdn

example.com, news.ycombinator.com, 1.1.1.1, and 8.8.8.8 must show Action Deny.
The approved hosts must show Action Allow. SQL SELECT 1 does not appear in
the firewall logs when private DNS returns the private endpoint.
""".strip()


def _az_json(args: list[str]) -> Any:
    completed = subprocess.run(
        ["az", *args, "-o", "json"],
        check=True,
        text=True,
        capture_output=True,
    )
    if not completed.stdout.strip():
        return None
    return json.loads(completed.stdout)


def _first(items: Any, label: str) -> dict[str, Any]:
    if not isinstance(items, list) or not items:
        raise SystemExit(f"No {label} found in the resource group.")
    if not isinstance(items[0], dict):
        raise SystemExit(f"Unexpected Azure CLI response for {label}.")
    return items[0]


def audit_deployment(resource_group: str) -> list[str]:
    problems: list[str] = []
    firewalls = _az_json(["network", "firewall", "list", "-g", resource_group])
    firewall = _first(firewalls, "Azure Firewall")
    sku = ((firewall.get("sku") or {}).get("tier") or "").lower()
    if sku != "basic":
        problems.append(f"Firewall SKU is {sku or 'unset'}, expected Basic.")

    private_ip = ""
    for config in firewall.get("ipConfigurations") or []:
        if config.get("privateIpAddress"):
            private_ip = str(config["privateIpAddress"])
            break
    if not private_ip:
        problems.append("Firewall data NIC has no private IP.")

    policy_id = str((firewall.get("firewallPolicy") or {}).get("id") or "")
    if not policy_id:
        problems.append("Firewall has no policy.")
        return problems
    policy_name = policy_id.rstrip("/").split("/")[-1]
    policy = _az_json(
        ["network", "firewall", "policy", "show", "-g", resource_group, "-n", policy_name]
    ) or {}
    sku = policy.get("sku") or {}
    tier = str(sku.get("tier") or "") if isinstance(sku, dict) else ""
    if tier.lower() != "basic":
        problems.append(f"Firewall policy SKU is {tier or 'unset'}, expected Basic.")
    threat = str(policy.get("threatIntelMode") or policy.get("threatIntelligenceMode") or "")
    if threat.lower() != "alert":
        problems.append(f"Threat intelligence mode is {threat or 'unset'}, expected Alert.")
    dns_settings = policy.get("dnsSettings") or {}
    if dns_settings.get("enableProxy") is True or dns_settings.get("proxyEnabled") is True:
        problems.append("Firewall DNS proxy is enabled. Basic does not support it, and it is not used for private DNS.")
    if dns_settings.get("servers"):
        problems.append("Firewall policy has custom DNS servers. Basic does not support custom DNS.")

    groups = _az_json(
        [
            "network", "firewall", "policy", "rule-collection-group", "list",
            "-g", resource_group,
            "--policy-name", policy_name,
        ]
    ) or []

    vnets = _az_json(["network", "vnet", "list", "-g", resource_group])
    vnet = _first(vnets, "virtual network")
    vnet_name = str(vnet["name"])
    subnets = _az_json(
        ["network", "vnet", "subnet", "list", "-g", resource_group, "--vnet-name", vnet_name]
    ) or []
    aca = next((subnet for subnet in subnets if subnet.get("name") == "snet-aca"), None)
    if aca is None:
        problems.append("snet-aca was not found.")
        return problems
    prefixes = aca.get("addressPrefixes") or ([aca["addressPrefix"]] if aca.get("addressPrefix") else [])
    if len(prefixes) != 1:
        problems.append(f"snet-aca has unexpected prefixes: {prefixes}")
        source = str(prefixes[0]) if prefixes else ""
    else:
        source = str(prefixes[0])

    search_services = _az_json(["search", "service", "list", "-g", resource_group]) or []
    search_fqdns = {f"{item['name']}.search.windows.net" for item in search_services if item.get("name")}
    language_accounts = _az_json(
        ["cognitiveservices", "account", "list", "-g", resource_group]
    ) or []
    language_fqdns = set()
    for account in language_accounts:
        endpoint = str((account.get("properties") or {}).get("endpoint") or "")
        if endpoint and account.get("kind") == "TextAnalytics":
            language_fqdns.add(endpoint.removeprefix("https://").rstrip("/"))
    sql_servers = _az_json(["sql", "server", "list", "-g", resource_group]) or []
    sql_fqdns = {
        str(item.get("fullyQualifiedDomainName") or "")
        for item in sql_servers
        if item.get("fullyQualifiedDomainName")
    }

    problems.extend(
        audit_firewall_policy(
            groups,
            expected_source=source,
            required_https_fqdns=search_fqdns | language_fqdns,
            required_mssql_fqdns=sql_fqdns,
        )
    )

    table = (aca.get("routeTable") or {}).get("id") or ""
    if not table:
        problems.append("snet-aca has no route table. Outbound traffic is not forced through the firewall.")
    else:
        table_name = table.rstrip("/").split("/")[-1]
        routes = _az_json(
            ["network", "route-table", "route", "list", "-g", resource_group, "--route-table-name", table_name]
        ) or []
        if private_ip:
            problems.extend(audit_routes(routes, private_ip))
        problems.extend(audit_subnet_associations(subnets, table))
        table_show = _az_json(
            ["network", "route-table", "show", "-g", resource_group, "-n", table_name]
        ) or {}
        if table_show.get("disableBgpRoutePropagation") is False:
            problems.append("Gateway route propagation is enabled on the Container Apps route table.")

    settings = _az_json(
        ["monitor", "diagnostic-settings", "list", "--resource", str(firewall.get("id") or "")]
    ) or {}
    setting_entries = settings if isinstance(settings, list) else (settings.get("value") or [])
    categories: set[str] = set()
    for setting in setting_entries:
        for entry in setting.get("logs") or []:
            if entry.get("enabled") and entry.get("category"):
                categories.add(str(entry["category"]))
    for required in ("AZFWNetworkRule", "AZFWApplicationRule"):
        if required not in categories:
            problems.append(f"Firewall diagnostic setting is missing {required}.")

    if not problems:
        print("Configuration audit passed.")
        print()
        print(probe_commands(
            search_fqdn=sorted(search_fqdns)[0] if search_fqdns else "<search-fqdn>",
            language_fqdn=sorted(language_fqdns)[0] if language_fqdns else "<language-fqdn>",
            sql_fqdn=sorted(sql_fqdns)[0] if sql_fqdns else "<sql-fqdn>",
        ))
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resource-group", required=True)
    parser.add_argument(
        "--query-logs",
        action="store_true",
        help="Print recent firewall allow and deny summaries from Log Analytics.",
    )
    args = parser.parse_args(argv)

    try:
        problems = audit_deployment(args.resource_group)
    except subprocess.CalledProcessError as error:
        sys.stderr.write(error.stderr or str(error))
        return 1

    if problems:
        print("Configuration audit failed:", file=sys.stderr)
        for problem in problems:
            print(f"- {problem}", file=sys.stderr)
        return 1

    if args.query_logs:
        _print_firewall_logs(args.resource_group)
    return 0


def _print_firewall_logs(resource_group: str) -> None:
    workspaces = _az_json(["monitor", "log-analytics", "workspace", "list", "-g", resource_group]) or []
    if not workspaces:
        print("No Log Analytics workspace found; skipped log query.")
        return
    customer_id = str(workspaces[0].get("customerId") or "")
    if not customer_id:
        print("Log Analytics workspace has no customer ID; skipped log query.")
        return
    for title, query in (
        (
            "Network rules",
            "AZFWNetworkRule | where TimeGenerated > ago(2h) | summarize count() by Action, Rule, DestinationPort",
        ),
        (
            "Application rules",
            "AZFWApplicationRule | where TimeGenerated > ago(2h) | summarize count() by Action, Rule, Fqdn",
        ),
    ):
        print(f"\n{title}")
        completed = subprocess.run(
            [
                "az", "monitor", "log-analytics", "query",
                "-w", customer_id,
                "--analytics-query", query,
                "-o", "table",
            ],
            check=False,
            text=True,
        )
        if completed.returncode != 0:
            print("Log query failed. Ingestion can take several minutes after the first request.")


if __name__ == "__main__":
    raise SystemExit(main())
