"""AgentCore Runtime entry point for the claims intake agent.

Locally (tools still go through the deployed Gateway):
    python -m agents.claims_intake.runtime_main
    curl -s localhost:8080/invocations -H 'Content-Type: application/json' \
      -d '{"user_id":"u-ana","request_id":"local-1","request":"Review claim C-1048 under plan B-21."}'

On AgentCore Runtime this file is packaged as main.py and started by the platform.

Payload:  {"user_id": "...", "request": "...", "request_id": "..."}
Identity: in this demo the invoker passes user_id and Runtime authenticates the invoker with IAM.
          In production, Runtime's JWT inbound auth would supply a verified user and user_id would
          come from the token, not the payload. Either way, role and queues are looked up by the
          tools from the users table, never taken from the request.
"""
from __future__ import annotations

import json
import logging
import uuid

from bedrock_agentcore.runtime import BedrockAgentCoreApp

from agent_platform.identity import Caller

app = BedrockAgentCoreApp()
log = logging.getLogger("claims_intake")
log.setLevel(logging.INFO)

_graph = None


def get_graph():
    """Build once per runtime session and reuse (clients and connections are kept warm)."""
    global _graph
    if _graph is None:
        from agent_platform.llm import BedrockStructuredLLM
        from agent_platform.retrieval import KnowledgeBaseRetriever
        from agent_platform.toolsets import GatewayToolset
        from agents.claims_intake.graph import build_graph
        from agent_platform import guardrails
        _graph = build_graph(KnowledgeBaseRetriever(), BedrockStructuredLLM(), toolset=GatewayToolset(),
                             guardrail=guardrails.from_env())
    return _graph


def handle(payload: dict) -> dict:
    user_id, request = payload.get("user_id"), payload.get("request")
    if not isinstance(user_id, str) or not isinstance(request, str) or not request.strip():
        return {"outcome": "invalid_request", "detail": "payload needs user_id and request"}
    request_id = payload.get("request_id") or uuid.uuid4().hex
    # Only the user ID travels with the request; the tools resolve role and queues themselves.
    caller = Caller(user_id=user_id, role="resolved_by_tools", queues=())
    state = get_graph().invoke({"request_id": request_id, "request": request, "caller": caller, "trace": []})

    result = {
        "request_id": request_id,
        "outcome": state["outcome"],
        "escalation_reason": state.get("escalation_reason"),
        "task": state.get("task"),
        "draft": state.get("draft"),
        "trace": state.get("trace", []),
    }
    # Structured audit event: identifiers and outcome only, no case content.
    log.info(json.dumps({"event": "intake_request", "request_id": request_id, "caller": user_id,
                         "claim_id": state.get("claim_id"), "outcome": state["outcome"],
                         "escalation_reason": state.get("escalation_reason"),
                         "task_id": (state.get("task") or {}).get("task_id"),
                         "steps": [t["step"] for t in state.get("trace", [])]}))
    return result


def handle_safely(payload: dict) -> dict:
    """Never let an exception become a bare 500. Log the detail; return a safe, structured error."""
    request_id = (payload or {}).get("request_id") or uuid.uuid4().hex
    try:
        return handle({**(payload or {}), "request_id": request_id})
    except Exception as e:  # noqa: BLE001 - last line of defence at the service boundary
        log.exception(json.dumps({"event": "intake_error", "request_id": request_id,
                                  "error_type": type(e).__name__}))
        return {"request_id": request_id, "outcome": "error", "error_type": type(e).__name__,
                "detail": "The request could not be completed and has not created a review task. "
                          "Check the agent logs for this request_id."}


@app.entrypoint
def invoke(payload, context=None):
    return handle_safely(payload)


if __name__ == "__main__":
    app.run()
