"""Shared AgentCore Runtime request handling for every agent.

Each agent's runtime_main.py supplies a graph builder and a name; this module does the rest:
payload validation, request IDs, caller construction, structured audit logging (identifiers and
outcomes only, never case content), and structured errors instead of bare 500s.
"""
from __future__ import annotations

import json
import logging
import uuid
from typing import Callable

from .identity import Caller

log = logging.getLogger("agent_runtime")
log.setLevel(logging.INFO)


def handle_request(graph, payload: dict, agent: str) -> dict:
    user_id, request = payload.get("user_id"), payload.get("request")
    if not isinstance(user_id, str) or not isinstance(request, str) or not request.strip():
        return {"outcome": "invalid_request", "detail": "payload needs user_id and request"}
    request_id = payload.get("request_id") or uuid.uuid4().hex
    # Only the user ID travels with the request; the tools resolve role and queues themselves.
    caller = Caller(user_id=user_id, role="resolved_by_tools", queues=())
    state = graph.invoke({"request_id": request_id, "request": request, "caller": caller, "trace": []})
    result = {"agent": agent, "request_id": request_id, "outcome": state["outcome"],
              "escalation_reason": state.get("escalation_reason"), "task": state.get("task"),
              "draft": state.get("draft"), "trace": state.get("trace", [])}
    log.info(json.dumps({"event": f"{agent}_request", "request_id": request_id, "caller": user_id,
                         "claim_id": state.get("claim_id"), "appeal_id": state.get("appeal_id"),
                         "outcome": state["outcome"], "escalation_reason": state.get("escalation_reason"),
                         "task_id": (state.get("task") or {}).get("task_id"),
                         "steps": [t["step"] for t in state.get("trace", [])]}))
    return result


def handle_safely(get_graph: Callable, payload: dict, agent: str) -> dict:
    """Never let an exception become a bare 500. Log the detail; return a safe, structured error."""
    request_id = (payload or {}).get("request_id") or uuid.uuid4().hex
    try:
        return handle_request(get_graph(), {**(payload or {}), "request_id": request_id}, agent)
    except Exception as e:  # noqa: BLE001 - last line of defence at the service boundary
        log.exception(json.dumps({"event": f"{agent}_error", "request_id": request_id, "error_type": type(e).__name__}))
        return {"agent": agent, "request_id": request_id, "outcome": "error", "error_type": type(e).__name__,
                "detail": "The request could not be completed and has not created a review task. "
                          "Check the agent logs for this request_id."}
