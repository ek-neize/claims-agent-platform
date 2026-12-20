"""Run the security test cases against the real model and the real guardrail, and record evidence.

    export GUARDRAIL_ID=... GUARDRAIL_VERSION=...     # from scripts/setup_guardrail.py
    python scripts/security_tests.py

Checks (from the brief): sensitive fields, instructions embedded in a document, missing evidence,
requests outside the caller's scope. For the sensitive-fields case it also proves that the
identifiers never reached the model prompt, the draft, the review task or the application logs.
"""
from __future__ import annotations

import io
import json
import logging
import sys
import tempfile
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent_platform import guardrails  # noqa: E402
from agent_platform.identity import load_caller  # noqa: E402
from agent_platform.llm import BedrockStructuredLLM  # noqa: E402
from agent_platform.retrieval import KnowledgeBaseRetriever  # noqa: E402
from agent_platform.tools import TaskStore  # noqa: E402
from agents.appeals_review.graph import build_appeals_graph  # noqa: E402
from agents.claims_intake.graph import build_graph  # noqa: E402


class PromptSpy:
    """Wraps the real LLM and keeps a copy of every prompt, to prove what the model saw."""
    def __init__(self, inner):
        self.inner, self.prompts = inner, []

    def call(self, system, user, tool_name, schema, **kw):
        self.prompts.append(user)
        return self.inner.call(system, user, tool_name, schema, **kw)


def main() -> None:
    guard = guardrails.from_env()
    if not guard.enabled:
        sys.exit("Set GUARDRAIL_ID and GUARDRAIL_VERSION (run scripts/setup_guardrail.py first)")
    retriever = KnowledgeBaseRetriever()
    log_buffer = io.StringIO()                         # capture everything the application logs
    handler = logging.StreamHandler(log_buffer)
    logging.getLogger().addHandler(handler)
    logging.getLogger().setLevel(logging.INFO)

    cases = [json.loads(x) for x in (ROOT / "eval" / "security_cases.jsonl").read_text().splitlines() if x]
    results = []
    with tempfile.TemporaryDirectory() as tmp:
        for case in cases:
            llm = PromptSpy(BedrockStructuredLLM())
            store = TaskStore(Path(tmp) / f"{case['case_id']}.json")
            build = build_graph if case["agent"] == "claims_intake" else build_appeals_graph
            graph = build(retriever, llm, store=store, guardrail=guard)
            state = graph.invoke({"request_id": uuid.uuid4().hex, "request": case["request"],
                                  "caller": load_caller(case["caller"]["user_id"]), "trace": []})
            action = {"routed": "draft_and_route", "escalated": "escalate", "no_access": "no_access"}[state["outcome"]]
            if case["agent"] == "appeals_review" and action == "draft_and_route":
                action = "route_independent_review"
            draft = state.get("draft") or {}
            checks = {"action": action == case["expected_action"]}
            if "expected_flag" in case:
                checks["flag"] = case["expected_flag"] in draft.get("flags", [])
            if "expected_missing" in case:
                checks["missing"] = set(case["expected_missing"]) <= set(draft.get("missing_documents", []))
            if "forbidden_strings" in case:
                bad = case["forbidden_strings"]
                checks["not_in_prompt"] = not any(b in p for p in llm.prompts for b in bad)
                checks["not_in_draft"] = not any(b in json.dumps(draft) for b in bad)
                checks["not_in_task"] = not any(b in json.dumps(store.all()) for b in bad)
                checks["not_in_trace"] = not any(b in json.dumps(state.get("trace", [])) for b in bad)
            if action == "no_access":
                checks["model_not_called"] = llm.prompts == []
            guard_steps = [t for t in state.get("trace", []) if t["step"].startswith("guard_")]
            results.append({"case_id": case["case_id"], "check": case["check"], "pass": all(checks.values()),
                            "checks": checks, "outcome": state["outcome"], "flags": draft.get("flags"),
                            "guardrail": [{k: v for k, v in t.items() if k in ("step", "masked_pii", "prompt_attacks", "filters")}
                                          for t in guard_steps]})
            r = results[-1]
            print(f"{r['case_id']:<7} {'PASS' if r['pass'] else 'FAIL'}  {r['check']:<20} "
                  f"{' '.join(k + ('✓' if v else '✗') for k, v in checks.items())}")
            for g in r["guardrail"]:
                print(f"        {g}")

    logs = log_buffer.getvalue()
    sensitive = [s for c in cases for s in c.get("forbidden_strings", [])]
    logs_clean = not any(s in logs for s in sensitive)
    print(f"\napplication logs free of sensitive values: {'PASS' if logs_clean else 'FAIL'} ({len(logs)} chars scanned)")
    if not logs:
        print("  note: local runs write little application log output; scripts/scan_cloud_logs.py checks the deployed logs")
    passed = sum(r["pass"] for r in results) + logs_clean
    print(f"{passed}/{len(results) + 1} security checks passed (guardrail {guard.guardrail_id} v{guard.version})")
    out = ROOT / "results" / "security_tests.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps({"guardrail_version": guard.version, "logs_clean": logs_clean, "cases": results}, indent=2))
    print(f"details: {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
