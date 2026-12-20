"""Run the claims intake agent on one request.

    python -m agents.claims_intake.run --user u-ana --request-id demo-1 \
        --request "Review claim C-1048 under plan B-21 using the service date."

Run the same command twice with the same --request-id to see the replay return the same task.
"""
from __future__ import annotations

import argparse
import json
import sys
import uuid

from agent_platform import guardrails
from agent_platform.identity import load_caller
from agent_platform.llm import BedrockStructuredLLM
from agent_platform.retrieval import KnowledgeBaseRetriever

from .graph import build_graph


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--user", required=True, help="caller user ID, e.g. u-ana (stands in for a verified login)")
    ap.add_argument("--request", required=True)
    ap.add_argument("--request-id", default=None, help="reuse to simulate a retried request")
    ap.add_argument("--tools", choices=["local", "gateway"], default="local",
                    help="local Python tools, or the deployed tools via AgentCore Gateway")
    args = ap.parse_args()

    caller = load_caller(args.user)
    if caller is None:
        sys.exit(f"unknown user {args.user}")
    toolset = None
    if args.tools == "gateway":
        from agent_platform.toolsets import GatewayToolset
        toolset = GatewayToolset()
    graph = build_graph(KnowledgeBaseRetriever(), BedrockStructuredLLM(), toolset=toolset, guardrail=guardrails.from_env())
    print(f"tools: {args.tools}")
    state = graph.invoke({"request_id": args.request_id or uuid.uuid4().hex, "request": args.request,
                          "caller": caller, "trace": []})

    print(f"\nOUTCOME: {state['outcome']}")
    if state.get("escalation_reason"):
        print(f"ESCALATION REASON: {state['escalation_reason']}")
    if state.get("task"):
        print(f"REVIEW TASK: {json.dumps(state['task'])}")
    if state.get("draft"):
        print("\nDRAFT:")
        print(json.dumps(state["draft"], indent=2, ensure_ascii=False))
    print("\nTRACE:")
    for t in state["trace"]:
        detail = {k: v for k, v in t.items() if k not in ("step", "ms")}
        print(f"  {t['step']:<15} {t['ms']:>8.1f} ms  {json.dumps(detail, ensure_ascii=False)[:160]}")


if __name__ == "__main__":
    main()
