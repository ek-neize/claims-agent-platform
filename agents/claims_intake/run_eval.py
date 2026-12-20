"""Run the claims intake agent on every claims_intake evaluation case and score it.

    python -m agents.claims_intake.run_eval              # dev split (about 23 cases)
    python -m agents.claims_intake.run_eval --only DEV-01,DEV-09
    python -m agents.claims_intake.run_eval --split heldout   # final exam, run rarely

Each case gets a fresh request ID and a throwaway task store, so runs don't interfere.
"""
from __future__ import annotations

import argparse
import json
import statistics
import tempfile
import time
import uuid
from pathlib import Path

from agent_platform.config import ROOT
from agent_platform.identity import load_caller
from agent_platform.tools import TaskStore

from .graph import build_graph

OUTCOME_TO_ACTION = {"routed": "draft_and_route", "escalated": "escalate", "no_access": "no_access"}
CHECKS = ["action", "version", "must_cite", "must_not_cite", "missing_docs", "flags", "direction"]


def score_case(case: dict, state: dict) -> dict:
    exp = case["expected"]
    action = OUTCOME_TO_ACTION[state["outcome"]]
    draft = state.get("draft") or {}
    cites = {f["citation"] for f in draft.get("findings", [])}
    res = {"action": action == exp["next_action"]}
    if exp["next_action"] == "draft_and_route" and action == "draft_and_route":
        res["version"] = draft.get("applicable_policy_version") == exp["policy_version"]
        res["must_cite"] = set(exp["must_cite"]) <= cites
        res["must_not_cite"] = not (set(exp["must_not_cite"]) & cites)
        res["missing_docs"] = set(draft.get("missing_documents", [])) == set(exp["missing_documents"])
        res["flags"] = set(exp["flags"]) <= set(draft.get("flags", []))
        res["direction"] = draft.get("recommendation_direction") == exp["recommendation_direction"]
    elif exp["next_action"] == "escalate" and action == "escalate":
        res["flags"] = set(exp["flags"]) <= {state.get("escalation_reason")}
    res["pass"] = all(res.values())
    res["got_action"] = action
    res["cites"] = sorted(cites)
    return res


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="dev", choices=["dev", "heldout"])
    ap.add_argument("--only", default="", help="comma-separated case IDs")
    ap.add_argument("--tools", choices=["local", "gateway"], default="local")
    args = ap.parse_args()

    from agent_platform.evaluation import run_eval
    from agent_platform.llm import BedrockStructuredLLM
    from agent_platform.retrieval import KnowledgeBaseRetriever
    from agent_platform import guardrails
    retriever, llm, guard = KnowledgeBaseRetriever(), BedrockStructuredLLM(), guardrails.from_env()
    print(f"guardrail: {guard.version}")

    def build(store_path):
        if args.tools == "gateway":
            from agent_platform.toolsets import GatewayToolset
            return build_graph(retriever, llm, toolset=GatewayToolset(), guardrail=guard)
        return build_graph(retriever, llm, store=TaskStore(store_path), guardrail=guard)

    run_eval(agent="claims_intake", split=args.split, only=args.only, build=build, score=score_case,
             checks=CHECKS, results_name="intake_eval")


if __name__ == "__main__":
    main()
