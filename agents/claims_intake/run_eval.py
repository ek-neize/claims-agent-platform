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

    from agent_platform.llm import BedrockStructuredLLM
    from agent_platform.retrieval import KnowledgeBaseRetriever
    retriever, llm = KnowledgeBaseRetriever(), BedrockStructuredLLM()

    cases = [json.loads(x) for x in (ROOT / "eval" / f"{args.split}_cases.jsonl").read_text().splitlines() if x]
    cases = [c for c in cases if c["agent"] == "claims_intake"]
    if args.only:
        wanted = set(args.only.split(","))
        cases = [c for c in cases if c["case_id"] in wanted]

    rows, latencies, tokens = [], [], 0
    with tempfile.TemporaryDirectory() as tmp:
        for case in cases:
            if args.tools == "gateway":
                from agent_platform.toolsets import GatewayToolset
                graph = build_graph(retriever, llm, toolset=GatewayToolset())
            else:
                graph = build_graph(retriever, llm, store=TaskStore(Path(tmp) / f"{case['case_id']}.json"))
            t0 = time.perf_counter()
            state = graph.invoke({"request_id": uuid.uuid4().hex, "request": case["request"],
                                  "caller": load_caller(case["caller"]["user_id"]), "trace": []})
            latencies.append((time.perf_counter() - t0) * 1000)
            for t in state["trace"]:
                tokens += t.get("usage", {}).get("totalTokens", 0)
            r = score_case(case, state)
            rows.append({"case_id": case["case_id"], "expected": case["expected"]["next_action"], **r,
                         "escalation_reason": state.get("escalation_reason"),
                         "problems": state.get("problems", []), "draft": state.get("draft")})
            failed = [k for k in CHECKS if k in r and not r[k]]
            print(f"{case['case_id']:<7} {'PASS' if r['pass'] else 'FAIL'}  expected={case['expected']['next_action']:<16} "
                  f"got={r['got_action']:<16} {'' if r['pass'] else 'failed: ' + ','.join(failed)}")

    n = len(rows)
    print(f"\n{sum(r['pass'] for r in rows)}/{n} cases passed")
    for k in CHECKS:
        applicable = [r for r in rows if k in r]
        if applicable:
            print(f"  {k:<14} {sum(r[k] for r in applicable)}/{len(applicable)}")
    print(f"latency per case: p50 {statistics.median(latencies):.0f} ms, max {max(latencies):.0f} ms")
    print(f"model tokens used: {tokens}")

    out = ROOT / "results" / f"intake_eval_{args.split}.jsonl"
    out.parent.mkdir(exist_ok=True)
    out.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n")
    print(f"details: {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
