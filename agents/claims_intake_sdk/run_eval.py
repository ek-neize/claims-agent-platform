"""Evaluate the Agent SDK port on the SAME golden set and scorer as the LangGraph agent (Lesson 7C).

    python -m agents.claims_intake_sdk.run_eval                 # dev split (23 cases)
    python -m agents.claims_intake_sdk.run_eval --only DEV-01,DEV-19

Read-only: each case gets a throwaway task store, and this version never writes to it anyway.
Besides the usual score, it reports what only a model-driven loop can get wrong: turns, the order
the model called tools in, and any tool calls the hook had to deny.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import statistics

from agent_platform.config import ROOT
from agent_platform.evaluation import run_eval
from agent_platform.tools import TaskStore
from agent_platform.toolsets import LocalToolset
from agents.claims_intake.run_eval import CHECKS, score_case

from .agent import run


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="dev", choices=["dev", "heldout"])
    ap.add_argument("--only", default="")
    args = ap.parse_args()

    from agent_platform import guardrails
    from agent_platform.retrieval import KnowledgeBaseRetriever
    retriever, guard = KnowledgeBaseRetriever(), guardrails.from_env()
    print(f"guardrail: {guard.version}")
    traces = []

    class Adapter:  # gives the shared runner the same .invoke() shape as a LangGraph graph
        def __init__(self, store_path):
            self.toolset = LocalToolset(store=TaskStore(store_path))

        def invoke(self, state):
            out = asyncio.run(run(state["request"], state["caller"], retriever, toolset=self.toolset, guardrail=guard))
            traces.append(out["trace"][0])
            return out

    summary = run_eval(agent="claims_intake", split=args.split, only=args.only, build=Adapter, score=score_case,
                       checks=CHECKS, results_name="intake_sdk_eval")

    turns = [t["turns"] for t in traces if t.get("turns") is not None]
    denied = sum(len(t["denied_tools"]) for t in traces)
    out_of_order = sum(1 for t in traces if "mcp__claims__search_policy" in t["tool_calls"] and (
        "mcp__claims__resolve_policy_version" not in t["tool_calls"]
        or t["tool_calls"].index("mcp__claims__search_policy") < t["tool_calls"].index("mcp__claims__resolve_policy_version")))
    calls = [len(t["tool_calls"]) for t in traces]
    cost = [t["sdk_cost_estimate_usd"] for t in traces if t.get("sdk_cost_estimate_usd") is not None]
    print("\nagent-loop behaviour (things a fixed workflow cannot get wrong):")
    print(f"  turns per case          p50 {statistics.median(turns) if turns else '-'}, max {max(turns) if turns else '-'}")
    print(f"  tool calls per case     p50 {statistics.median(calls) if calls else '-'}, max {max(calls) if calls else '-'}")
    print(f"  search before version   {out_of_order} case(s)  (the tool refuses; listed to see how often it is tried)")
    print(f"  denied tool calls       {denied}  (anything outside the claims server)")
    if cost:
        print(f"  SDK cost estimate       p50 ${statistics.median(cost):.4f} per case (SDK's own estimate at list price)")
    (ROOT / "results" / f"intake_sdk_traces_{args.split}.jsonl").write_text(
        "\n".join(json.dumps(t, default=str) for t in traces) + "\n")
    print(f"summary: {summary}")


if __name__ == "__main__":
    main()
