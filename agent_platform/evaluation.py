"""Shared evaluation runner used by every agent.

Each agent supplies: which cases are its own, how to build its graph, and how to score one result.
The runner handles loading cases, fresh request IDs, isolated task stores, per-case errors
(recorded as ERROR and reported separately, so an expired login or a timeout never counts as a
pass or a quality failure), the summary, and the results file.
"""
from __future__ import annotations

import json
import statistics
import tempfile
import time
import traceback
import uuid
from pathlib import Path
from typing import Callable

from .config import ROOT
from .identity import load_caller


def load_cases(split: str, agent: str, only: str = "") -> list[dict]:
    cases = [json.loads(x) for x in (ROOT / "eval" / f"{split}_cases.jsonl").read_text().splitlines() if x]
    cases = [c for c in cases if c["agent"] == agent]
    if only:
        wanted = set(only.split(","))
        cases = [c for c in cases if c["case_id"] in wanted]
    return cases


def run_eval(*, agent: str, split: str, only: str, build: Callable[[Path], object],
             score: Callable[[dict, dict], dict], checks: list[str], results_name: str) -> dict:
    cases = load_cases(split, agent, only)
    rows, latencies, tokens = [], [], 0
    with tempfile.TemporaryDirectory() as tmp:
        for case in cases:
            t0 = time.perf_counter()
            try:
                graph = build(Path(tmp) / f"{case['case_id']}.json")
                state = graph.invoke({"request_id": uuid.uuid4().hex, "request": case["request"],
                                      "caller": load_caller(case["caller"]["user_id"]), "trace": []})
            except Exception as e:  # noqa: BLE001 - infrastructure errors are reported, not scored
                rows.append({"case_id": case["case_id"], "status": "ERROR", "error_type": type(e).__name__,
                             "error": str(e)[:300], "traceback": traceback.format_exc()[-800:]})
                print(f"{case['case_id']:<7} ERROR {type(e).__name__}: {str(e)[:100]}")
                continue
            latencies.append((time.perf_counter() - t0) * 1000)
            tokens += sum(t.get("usage", {}).get("totalTokens", 0) for t in state.get("trace", []))
            r = score(case, state)
            rows.append({"case_id": case["case_id"], "status": "PASS" if r["pass"] else "FAIL",
                         "expected": case["expected"]["next_action"], **r,
                         "escalation_reason": state.get("escalation_reason"),
                         "problems": state.get("problems", []), "draft": state.get("draft"), "task": state.get("task")})
            failed = [k for k in checks if k in r and not r[k]]
            print(f"{case['case_id']:<7} {'PASS' if r['pass'] else 'FAIL'}  expected={case['expected']['next_action']:<24} "
                  f"got={r['got_action']:<24} {'' if r['pass'] else 'failed: ' + ','.join(failed)}")

    scored = [r for r in rows if r["status"] != "ERROR"]
    errors = [r for r in rows if r["status"] == "ERROR"]
    passed = sum(r["status"] == "PASS" for r in scored)
    print(f"\n{passed}/{len(scored)} scored cases passed" + (f", {len(errors)} ERROR (not scored)" if errors else ""))
    for k in checks:
        applicable = [r for r in scored if k in r]
        if applicable:
            print(f"  {k:<16} {sum(r[k] for r in applicable)}/{len(applicable)}")
    if latencies:
        print(f"latency per case: p50 {statistics.median(latencies):.0f} ms, max {max(latencies):.0f} ms")
    print(f"model tokens used: {tokens}")

    out = ROOT / "results" / f"{results_name}_{split}.jsonl"
    out.parent.mkdir(exist_ok=True)
    out.write_text("\n".join(json.dumps(r, ensure_ascii=False, default=str) for r in rows) + "\n")
    print(f"details: {out.relative_to(ROOT)}")
    return {"passed": passed, "scored": len(scored), "errors": len(errors)}
