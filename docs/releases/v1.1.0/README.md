# Release v.1.1.0

This folder is the documentation for the second release v1.1.0. The diagrams and pages here describe only what that release contains. Later releases are documented in their own folders and do not change these pages.

## Architecture Overview

### High-level architecture of this release

![High-level architecture](images/High-level_architecture.drawio.png)

The main architectural components include:

- **Frontend & Agent:** these 2 components are hosted in the same container in this releas. The agents orchestrate conversations, interact with AI models and determine when external tools are required.
- **MCP server:** Exposes application capabilities and integrations to agents through the Model Context Protocol (MCP).
- **Azure AI Foundry:** Provides access to the underlying AI models and agent-related services.
- **Data services:** Provide access to application data, document retrieval, storage and other supporting resources.
- **Observability services:** Collect application telemetry and provide visibility into agent execution and system activity.
- **Supporting infrastructure** - **(NEW)** This now includes Azure Firewall for outbound access control.

The architecture also incorporates Azure networking and identity services to establish boundaries between components and control access to resources.

## Main Components

Agentic Security Lab consists of several independently deployable components.

### Help Desk Support Agent

An AI-powered agent designed to interact with customer-related information and perform selected customer service operations.

Capabilities include:

- Retrieving customer information.
- Updating customer records, subject to configured approval requirements.
- Searching knowledge sources.
- Retrieving documents and other supporting information.
- Interacting with backend services through MCP tools.

The customer service agent provides a practical example of how an AI agent can interact with business systems and why tool-level authorization and human oversight are important.

### Forensic Analyst Agent

A dedicated agent designed to assist with security investigation and analysis.

The forensic analyst uses Azure Log Analytics data as an investigation source and can formulate and execute KQL queries to investigate application and infrastructure activity.

The objective is to explore how an AI agent can assist security analysts with log investigation, event correlation and identifying potentially suspicious behaviour, while keeping access to monitoring data within defined boundaries.

### MCP Server

The MCP server provides a standardised interface through which AI agents can discover and invoke external tools.

It acts as an integration layer between the agents and supporting services, exposing selected capabilities rather than giving agents unrestricted access to underlying infrastructure.

Available tools cover areas such as customer information, document retrieval, storage access and Azure resource information.

### Supporting Infrastructure

The environment uses Azure services to support application hosting, data access, AI integration, identity and monitoring.

These include:

- Azure Container Apps.
- Azure AI Foundry.
- Microsoft Entra ID and managed identities.
- Azure AI Search.
- Azure Storage.
- Azure Log Analytics.
- Application Insights and OpenTelemetry.
- Azure Container Registry.
- Azure Firewall (NEW)



## Security Capabilities and Controls

The project explores security controls across multiple layers rather than relying exclusively on model-level protections.

### AI Security

- Prompt injection and indirect prompt injection testing.
- Exploration of Microsoft Prompt Shields and content safety capabilities.
- Investigation of how retrieved content can influence agent behaviour.
- Evaluation of security controls around agent instructions and tool invocation.



### Identity and Access Management

- Microsoft Entra ID authentication.
- Azure managed identities for workload authentication.
- Application roles and API authorization.
- Least-privilege access to supporting Azure resources.



### Tool Execution Security

- Explicit separation between agent reasoning and tool execution.
- Controlled access to MCP-exposed capabilities.
- Human approval requirements for selected sensitive operations.
- Restrictions on which operations agents can perform.



### Network Security

- Separation of application components.
- Controlled communication between frontend, agent and MCP services.
- Internal MCP ingress to restrict direct external access.
- Azure network boundaries and connectivity controls.
- Restricted outbound network access from the Azure Container Environment **(NEW)**



### Observability and Investigation

- Application instrumentation using OpenTelemetry.
- Application Insights and Log Analytics integration.
- Visibility into agent and MCP execution.
- Security investigation using KQL.
- Exploration of agent-assisted forensic analysis.
- Azure Firewall network and application level (URL) telemetry for outbound connections **(NEW)**



## Documentation

Editable diagram sources are in `diagrams/`. The pages below embed the exported pictures in `images/`.


| Documentation                                                         | Description                                                                                                      |
| --------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------- |
| [High-level architecture (UPDATED)](high-level-architecture.md)       | Components of the lab and how they connect.                                                                      |
| [Network infrastructure (UPDATED)](network-infrastructure.md)         | Virtual network, subnets, private endpoints, and the operator path.                                              |
| [IAM main controls](iam-main-controls.md)                             | Identities, app roles, and the main access boundaries.                                                           |
| [IAM detailed architecture](iam-detailed.md)                          | Identity assignments behind those boundaries.                                                                    |
| [Defence in depth (UPDATED)](defence-in-depth.md)                     | Control layers and the threats they address.                                                                     |
| [Prompt Shield and Language PII](prompt-shield-and-pii.md)            | Where Prompt Shield and Azure AI Language PII detection are enabled, and which pipeline parameters control them. |
| [Agent tool access](agent-tool-access.md)                             | Which tools each agent can call.                                                                                 |
| [Search index access](search-index-access.md)                         | Which agent path reaches each search index.                                                                      |
| [Deployment and CI/CD (UPDATED)](deployment-cicd.md)                  | Pipeline stages and what must exist before a run.                                                                |
| [Observability and monitoring (UPDATED)](observability-monitoring.md) | Telemetry path from the agents into Log Analytics.                                                               |
| [Application telemetry](application-telemetry.md)                     | Security events, traces, and the identifiers that join them.                                                     |
| [Forensic analyst agent](forensic-analyst-agent.md)                   | How the forensic agent authenticates and which logs it can search.                                               |




## Cost

The lab was designed to be relatively cheap to run.

Components shared with the previous release;

- When all infrastructure was deployed and not removed after use with the Browser VM and Container Apps turned off, the cost was about $1.5 USD per day in my region.
- When I kept all infrastructure and turned the Browser VM and Container Apps on for a few hours the highest daily cost was about $3.5 USD.

New component:

- Azure Firewall adds about $6-8 USD per day, if it's left deployed for the entire day.

![The Cost of Running the Lab](images/cost-analysis.png)