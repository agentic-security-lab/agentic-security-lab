import gradio as gr

from agent import ForensicAgentRunner


def create_runner() -> ForensicAgentRunner:
    return ForensicAgentRunner()


def build_demo(runner: ForensicAgentRunner):
    with gr.Blocks(title="Agentic Security Lab — Forensic Analyst") as demo:
        gr.Markdown(
            "# Agentic Lab — Forensic Analyst\n\n"
            "Investigates logs through the MCP log-search tool. "
            "Customer-service tools are not available to this agent."
        )
        chatbot = gr.Chatbot(elem_id="forensic-chat", height=480, label="Investigation")
        message = gr.Textbox(
            label="Question",
            placeholder="Describe the investigation",
            elem_id="forensic-message",
        )
        send = gr.Button("Send", elem_id="forensic-send")

        async def on_send(text, history):
            question = (text or "").strip()
            if not question:
                return gr.update(), gr.update()
            updated = list(history or [])
            updated.append({"role": "user", "content": question})
            try:
                answer = await runner.run(question)
            except Exception:
                answer = "The investigation request failed before a conclusion was reached."
            updated.append({"role": "assistant", "content": answer or "No response was returned."})
            return updated, gr.update(value="")

        send.click(on_send, inputs=[message, chatbot], outputs=[chatbot, message])
        message.submit(on_send, inputs=[message, chatbot], outputs=[chatbot, message])
    return demo


def main() -> None:
    demo = build_demo(create_runner())
    demo.launch(server_name="0.0.0.0", server_port=7860)


if __name__ == "__main__":
    main()
