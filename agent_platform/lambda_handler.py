"""AWS Lambda entry point for the three tools.

Two ways to call it:

1. Direct invoke (testing):
       {"tool": "get_case", "caller_user_id": "u-ana", "arguments": {"claim_id": "C-1048"}}

2. Through AgentCore Gateway (Lesson 3C step 3): the event is the tool's arguments, and the
   tool name arrives in context.client_context.custom["bedrockAgentCoreToolName"] as
   "<target>___<tool>". caller_user_id is then one of the arguments.

Trust boundary: caller_user_id is supplied by the agent's workflow code (which got it from a
verified login), never by the model. Only the user ID is accepted; role and queues are
always read from the users table.
"""
from __future__ import annotations

import json
import logging
import time

from .identity import load_caller
from .repository import default_backend
from .tools import (NOT_FOUND, create_appeal_review_task, create_review_task, get_appeal,
                    get_appeal_review_task, get_case, get_review_task, list_case_documents)

log = logging.getLogger()
log.setLevel(logging.INFO)

_repo, _store = default_backend()   # created once per Lambda container, reused across calls

TOOLS = {"get_case", "list_case_documents", "get_review_task", "create_review_task",
         "get_appeal", "get_appeal_review_task", "create_appeal_review_task"}


def _tool_name(event: dict, context) -> str | None:
    if "tool" in event:
        return event["tool"]
    custom = getattr(getattr(context, "client_context", None), "custom", None) or {}
    name = custom.get("bedrockAgentCoreToolName", "")
    return name.split("___")[-1] if name else None


def handler(event, context):
    t0 = time.perf_counter()
    tool = _tool_name(event, context)
    args = dict(event.get("arguments", event)) if "tool" in event else dict(event)
    user_id = event.get("caller_user_id") if "tool" in event else args.pop("caller_user_id", None)
    args.pop("tool", None)

    if tool not in TOOLS:
        result = {"ok": False, "error": "unknown_tool"}
    else:
        caller = load_caller(user_id, repo=_repo)
        if caller is None:
            result = NOT_FOUND
        elif tool == "get_case":
            result = get_case(caller, args.get("claim_id"), repo=_repo)
        elif tool == "list_case_documents":
            result = list_case_documents(caller, args.get("claim_id"), repo=_repo)
        elif tool == "get_review_task":
            result = get_review_task(caller, args.get("claim_id"), args.get("idempotency_key"),
                                     store=_store, repo=_repo)
        elif tool == "create_review_task":
            result = create_review_task(caller, args.get("claim_id"), args.get("draft") or {},
                                        args.get("idempotency_key"), store=_store, repo=_repo)
        elif tool == "get_appeal":
            result = get_appeal(caller, args.get("appeal_id"), repo=_repo, claim_id=args.get("claim_id"))
        elif tool == "get_appeal_review_task":
            result = get_appeal_review_task(caller, args.get("appeal_id"), args.get("idempotency_key"),
                                            store=_store, repo=_repo)
        else:
            result = create_appeal_review_task(caller, args.get("appeal_id"), args.get("draft") or {},
                                               args.get("idempotency_key"), store=_store, repo=_repo)

    # Structured audit event: who, what, outcome. No case content or document text in logs.
    log.info(json.dumps({
        "event": "tool_call", "tool": tool, "caller": user_id, "claim_id": args.get("claim_id"),
        "appeal_id": args.get("appeal_id"),
        "ok": result.get("ok"), "error": result.get("error"), "task_id": result.get("task_id"),
        "created": result.get("created"), "found": result.get("found"), "ms": round((time.perf_counter() - t0) * 1000, 1),
    }))
    return result
