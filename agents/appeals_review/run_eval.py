"""Evaluate the appeals agent with the shared runner.

    python -m agents.appeals_review.run_eval
    python -m agents.appeals_review.run_eval --only DEV-24,DEV-26
    python -m agents.appeals_review.run_eval --split heldout     # run once, after the design is frozen
"""
from __future__ import annotations

import argparse

from agent_platform.evaluation import run_eval
from agent_platform.tools import TaskStore

from .graph import build_appeals_graph

OUTCOME_TO_ACTION = {"routed": "route_independent_review", "escalated": "escalate", "no_access": "no_access"}
CHECKS = ["action", "version", "must_cite", "must_not_cite", "missing_docs", "flags", "direction", "independence"]


def score_case(case: dict, state: dict) -> dict:
    exp = case["expected"]
    action = OUTCOME_TO_ACTION[state["outcome"]]
    draft = state.get("draft") or {}
    cites = {f["citation"] for f in draft.get("findings", [])}   # findings only: the basis of the recommendation
    res = {"action": action == exp["next_action"]}
    if exp["next_action"] == "route_independent_review" and action == exp["next_action"]:
        res["version"] = draft.get("applicable_policy_version") == exp["policy_version"]
        res["must_cite"] = set(exp["must_cite"]) <= cites
        res["must_not_cite"] = not (set(exp["must_not_cite"]) & cites)
        res["missing_docs"] = set(draft.get("missing_documents", [])) == set(exp["missing_documents"])
        res["flags"] = set(exp["flags"]) <= set(draft.get("flags", []))
        res["direction"] = draft.get("recommendation") == exp["recommendation_direction"]
        task = state.get("task") or {}
        res["independence"] = (exp.get("excluded_reviewer") in task.get("excluded_reviewers", [])
                               and task.get("assigned_role", "appeals_reviewer") == "appeals_reviewer")
    res["pass"] = all(res.values())
    res["got_action"] = action
    res["cites"] = sorted(cites)
    return res


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="dev", choices=["dev", "heldout"])
    ap.add_argument("--only", default="")
    ap.add_argument("--tools", choices=["local", "gateway"], default="local")
    args = ap.parse_args()

    from agent_platform.llm import BedrockStructuredLLM
    from agent_platform.retrieval import KnowledgeBaseRetriever
    from agent_platform import guardrails
    retriever, llm, guard = KnowledgeBaseRetriever(), BedrockStructuredLLM(), guardrails.from_env()
    print(f"guardrail: {guard.version}")

    def build(store_path):
        if args.tools == "gateway":
            from agent_platform.toolsets import GatewayToolset
            return build_appeals_graph(retriever, llm, toolset=GatewayToolset(), guardrail=guard)
        return build_appeals_graph(retriever, llm, store=TaskStore(store_path), guardrail=guard)

    run_eval(agent="appeals_review", split=args.split, only=args.only, build=build, score=score_case,
             checks=CHECKS, results_name="appeals_eval")


if __name__ == "__main__":
    main()
