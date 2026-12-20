"""AgentCore Runtime entry point for the claims intake agent (packaged as main.py).

Locally:  python -m agents.claims_intake.runtime_main
Payload:  {"user_id": "...", "request": "...", "request_id": "..."}
Identity: Runtime authenticates the invoker with IAM; in production a JWT authorizer would supply
          the user. Role and queues are always looked up by the tools, never taken from the request.
"""
from __future__ import annotations

from bedrock_agentcore.runtime import BedrockAgentCoreApp

from agent_platform import runtime

AGENT = "intake"
app = BedrockAgentCoreApp()
_graph = None


def get_graph():
    """Build once per runtime session and reuse (clients and connections are kept warm)."""
    global _graph
    if _graph is None:
        from agent_platform import guardrails
        from agent_platform.llm import BedrockStructuredLLM
        from agent_platform.retrieval import KnowledgeBaseRetriever
        from agent_platform.toolsets import GatewayToolset
        from agents.claims_intake.graph import build_graph
        _graph = build_graph(KnowledgeBaseRetriever(), BedrockStructuredLLM(), toolset=GatewayToolset(),
                             guardrail=guardrails.from_env())
    return _graph


def handle(payload: dict) -> dict:
    return runtime.handle_request(get_graph(), payload, AGENT)


def handle_safely(payload: dict) -> dict:
    return runtime.handle_safely(get_graph, payload, AGENT)


@app.entrypoint
def invoke(payload, context=None):
    return handle_safely(payload)


if __name__ == "__main__":
    app.run()
