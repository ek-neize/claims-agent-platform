"""Run the appeals agent on one request.

    python -m agents.appeals_review.run --user u-mei --request-id ap-demo-1 \
        --request "Compare the original decision for C-1048 with the new documentation."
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

from .graph import build_appeals_graph


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--user", required=True)
    ap.add_argument("--request", required=True)
    ap.add_argument("--request-id", default=None)
    ap.add_argument("--tools", choices=["local", "gateway"], default="local")
    args = ap.parse_args()
    caller = load_caller(args.user)
    if caller is None:
        sys.exit(f"unknown user {args.user}")
    toolset = None
    if args.tools == "gateway":
        from agent_platform.toolsets import GatewayToolset
        toolset = GatewayToolset()
    graph = build_appeals_graph(KnowledgeBaseRetriever(), BedrockStructuredLLM(), toolset=toolset, guardrail=guardrails.from_env())
    state = graph.invoke({"request_id": args.request_id or uuid.uuid4().hex, "request": args.request,
                          "caller": caller, "trace": []})
    print(f"\nOUTCOME: {state['outcome']}")
    if state.get("escalation_reason"):
        print(f"ESCALATION REASON: {state['escalation_reason']}")
    if state.get("task"):
        print(f"REVIEW TASK: {json.dumps(state['task'])}")
    if state.get("draft"):
        print("\nDRAFT:\n" + json.dumps(state["draft"], indent=2, ensure_ascii=False))
    print("\nTRACE:")
    for t in state["trace"]:
        detail = {k: v for k, v in t.items() if k not in ("step", "ms")}
        print(f"  {t['step']:<18} {t['ms']:>8.1f} ms  {json.dumps(detail, ensure_ascii=False)[:150]}")


if __name__ == "__main__":
    main()
