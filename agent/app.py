import gradio as gr

from agent import AgentRunner
from telemetry import configure_telemetry, invocation_scope
from update_approval import TurnResult, UpdateApprovalGate, update_customer_approval_enabled


def create_gate() -> UpdateApprovalGate:
    return UpdateApprovalGate(AgentRunner())


def _conversation_id(request: gr.Request | None) -> str | None:
    session_hash = getattr(request, "session_hash", None)
    if isinstance(session_hash, str) and session_hash.strip():
        return session_hash.strip()
    return None


def _history_with(history, result: TurnResult):
    updated = list(history or [])
    if result.changed and result.assistant_message:
        updated.append({"role": "assistant", "content": result.assistant_message})
    return updated


def _view_updates(result: TurnResult, *, clear_message: bool):
    message_update = gr.update(interactive=not result.show_actions)
    if clear_message:
        message_update = gr.update(value="", interactive=not result.show_actions)
    return (
        gr.update(value=result.panel_markdown, visible=result.show_panel),
        gr.update(visible=result.show_actions),
        message_update,
        gr.update(interactive=not result.show_actions),
        result.request_id,
    )


def _unchanged():
    return (gr.update(),) * 6


async def handle_send(gate, message, history, conversation_id):
    text = (message or "").strip()
    if not text:
        return _unchanged()
    if not conversation_id:
        with invocation_scope("submit_message", None, prompt=text) as scope:
            result = TurnResult(
                status="error",
                assistant_message=(
                    "### Approval result\n\n"
                    "The page session is missing, so no customer update was attempted."
                ),
                panel_markdown=(
                    "### Approval result\n\n"
                    "The page session is missing, so no customer update was attempted."
                ),
                show_panel=True,
                show_actions=False,
                request_id="",
                changed=True,
            )
            scope.outcome = result.status
    else:
        result = await gate.submit_message(conversation_id, text)
        if result.status == "pending" and not result.changed:
            notice = (
                "Approve or reject the pending update_customer call before sending "
                "another message. Nothing has been written."
            )
            updated = list(history or [])
            updated.append({"role": "user", "content": text})
            if not updated or updated[-1].get("content") != notice:
                # The user line was just appended, so compare the previous assistant turn.
                previous = updated[-2].get("content") if len(updated) > 1 else None
                if previous != notice:
                    updated.append({"role": "assistant", "content": notice})
            return (
                updated,
                gr.update(value=result.panel_markdown, visible=True),
                gr.update(visible=True),
                gr.update(value="", interactive=False),
                gr.update(interactive=False),
                result.request_id,
            )
    updated = list(history or [])
    updated.append({"role": "user", "content": text})
    updated = _history_with(updated, result)
    return (updated, *_view_updates(result, clear_message=True))


async def handle_decision(gate, history, conversation_id, request_id, approved: bool):
    if not conversation_id:
        return _unchanged()
    result = await gate.decide(conversation_id, request_id or "", approved)
    if not result.changed:
        return _unchanged()
    return (_history_with(history, result), *_view_updates(result, clear_message=False))


def build_demo(gate: UpdateApprovalGate):
    with gr.Blocks(title="Agentic Security Lab — Help Desk Support Agent") as demo:
        intro = (
            "# Agentic Security Lab — Help Desk Support Agent\n\n"
            "Milestone 1: Gradio → MAF Agent → Microsoft Foundry."
        )
        if update_customer_approval_enabled():
            intro += (
                "\n\nCalls to `update_customer` pause for approval. "
                "Nothing is written until you approve that specific call."
            )
        gr.Markdown(intro)
        chatbot = gr.Chatbot(elem_id="agent-chat", height=480, label="Conversation")
        panel = gr.Markdown(visible=False, elem_id="approval-panel")
        with gr.Row(visible=False, elem_id="approval-actions") as actions:
            approve = gr.Button("Approve", variant="primary", elem_id="approve-update")
            reject = gr.Button("Reject", variant="stop", elem_id="reject-update")
        request_id = gr.State("")
        message = gr.Textbox(
            label="Message",
            placeholder="Ask a customer or security operations question",
            elem_id="agent-message",
        )
        send = gr.Button("Send", elem_id="agent-send")

        async def on_send(text, history, current_request_id, request: gr.Request):
            del current_request_id
            return await handle_send(gate, text, history, _conversation_id(request))

        async def on_approve(history, current_request_id, request: gr.Request):
            return await handle_decision(
                gate,
                history,
                _conversation_id(request),
                current_request_id,
                True,
            )

        async def on_reject(history, current_request_id, request: gr.Request):
            return await handle_decision(
                gate,
                history,
                _conversation_id(request),
                current_request_id,
                False,
            )

        outputs = [chatbot, panel, actions, message, send, request_id]
        send.click(on_send, inputs=[message, chatbot, request_id], outputs=outputs)
        message.submit(on_send, inputs=[message, chatbot, request_id], outputs=outputs)
        approve.click(on_approve, inputs=[chatbot, request_id], outputs=outputs)
        reject.click(on_reject, inputs=[chatbot, request_id], outputs=outputs)
    return demo


def main() -> None:
    configure_telemetry()
    demo = build_demo(create_gate())
    demo.launch(
        server_name="0.0.0.0",
        server_port=7860,
    )


if __name__ == "__main__":
    main()
