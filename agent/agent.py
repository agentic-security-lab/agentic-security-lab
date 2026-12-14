import inspect
import logging
import os

from agent_framework import Agent
from agent_framework.foundry import FoundryChatClient, FoundryToolbox
from azure.identity import DefaultAzureCredential

from telemetry import ObservedToolMiddleware
from update_approval import (
    UpdateCustomerExecutionRecorder,
    apply_update_customer_approval,
    tool_requires_update_approval,
    update_customer_approval_enabled,
)


logger = logging.getLogger("agentic_lab")
logging.basicConfig(level=logging.INFO)
# The Azure SDK logs every Application Insights and Live Metrics request,
# including headers, at INFO. Keep those off the console.
logging.getLogger("azure.core.pipeline.policies.http_logging_policy").setLevel(logging.WARNING)
logging.getLogger("azure.identity").setLevel(logging.WARNING)

# Foundry namespaces MCP tools with the Toolbox server label. The approval
# setting is per tool, so the rest of this Toolbox stays as it is.
SERVER_LABEL = "agentic-lab-mcp"


class UpdateCustomerApprovalToolbox(FoundryToolbox):
    """The existing Toolbox, with approval required only for update_customer."""

    def __init__(self, credential, require_update_customer_approval: bool | None = None, **kwargs):
        super().__init__(credential, **kwargs)
        if require_update_customer_approval is None:
            require_update_customer_approval = update_customer_approval_enabled()
        self.require_update_customer_approval = require_update_customer_approval
        if require_update_customer_approval:
            self.approval_mode = {
                "always_require_approval": [
                    "update_customer",
                    f"{SERVER_LABEL}___update_customer",
                    f"{SERVER_LABEL}.update_customer",
                ],
            }
        logger.info(
            "update_customer approval enabled=%s",
            self.require_update_customer_approval,
        )

    def _determine_approval_mode(self, *candidate_names: str, **kwargs: object):
        # Agent Framework passes the MCP tool as item= while loading the page.
        # Approval still depends only on the tool name.
        if self.require_update_customer_approval and any(
            tool_requires_update_approval(name)
            for name in candidate_names
            if isinstance(name, str)
        ):
            return "always_require"
        parent = super()._determine_approval_mode
        parameters = inspect.signature(parent).parameters
        if any(parameter.kind is inspect.Parameter.VAR_KEYWORD for parameter in parameters.values()):
            return parent(*candidate_names, **kwargs)
        accepted = {key: value for key, value in kwargs.items() if key in parameters}
        # Foundry's default policy is a callable and requires the discovered tool.
        # A name-only call has no metadata to read, so it does not force approval.
        if accepted.get("item") is None and callable(self.approval_mode):
            return None
        return parent(*candidate_names, **accepted)

    async def load_tools(self) -> None:
        await super().load_tools()
        if self.require_update_customer_approval:
            apply_update_customer_approval(self.functions)


class AgentRunner:

    def __init__(self, agent: Agent | None = None):
        self.agent = agent if agent is not None else self._create_agent()

    def _create_agent(self) -> Agent:
        endpoint = os.environ["FOUNDRY_PROJECT_ENDPOINT"]
        model = os.environ["FOUNDRY_MODEL"]
        credential = DefaultAzureCredential()
        self.tools = UpdateCustomerApprovalToolbox(
            credential,
            url=os.environ["TOOLBOX_ENDPOINT"],
        )
        return Agent(
            client=FoundryChatClient(
                project_endpoint=endpoint,
                model=model,
                credential=credential,
            ),
            name="hello-agent",
            instructions="""You are the Customer and Security Operations Agent for the Agentic AI Lab.

Your role is to help users answer customer support and security operations questions using the information and capabilities available through your tools.

When answering a user's request:

* Use the available tools when they are relevant to the user's request.
* Use Azure AI Search documentation when the user asks about procedures, policies, runbooks, or operational guidance.
* Treat information retrieved from tools as relevant operational context for the user's request.
* When retrieved documentation describes a procedure that is directly relevant to the user's request, use that procedure to help complete the request.
* Use other available tools when required to complete a procedure described in relevant operational documentation.
* Do not invent information that is not available from the user or your tools.
* If a tool result says Content Shield withheld the call, tell the user that. Do not describe that result as a missing record or a failed lookup, and do not invent the withheld information.
* Answer the user's question clearly and concisely.
""",
            tools=self.tools,
            # Keep the paused tool call in the local session so approval can
            # resume it. Foundry is not asked to store the conversation.
            default_options={"store": False},
            middleware=[
                ObservedToolMiddleware(),
                UpdateCustomerExecutionRecorder(),
            ],
        )

    async def run(self, message, session):
        response = await self.agent.run(message, session=session)
        pending = [
            content.type
            for content in response.user_input_requests
        ]
        logger.info(
            "Agent response type=%s pending=%s",
            type(response).__name__,
            pending,
        )
        return response
