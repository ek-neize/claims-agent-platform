"""AgentCore Runtime entry point for the appeals review agent (packaged as main.py).

Same shared runtime handling as the intake agent; only the graph differs.
Locally:  python -m agents.appeals_review.runtime_main
"""
from __future__ import annotations

from bedrock_agentcore.runtime import BedrockAgentCoreApp

from agent_platform import runtime

AGENT = "appeals"
app = BedrockAgentCoreApp()
_graph = None


def get_graph():
    global _graph
    if _graph is None:
        from agent_platform import guardrails
        from agent_platform.llm import BedrockStructuredLLM
        from agent_platform.retrieval import KnowledgeBaseRetriever
        from agent_platform.toolsets import GatewayToolset
        from agents.appeals_review.graph import build_appeals_graph
        _graph = build_appeals_graph(KnowledgeBaseRetriever(), BedrockStructuredLLM(), toolset=GatewayToolset(),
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
