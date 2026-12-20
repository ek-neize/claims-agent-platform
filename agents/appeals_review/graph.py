"""Appeals review agent: the same platform, an appeals-specific comparison step.

    load_appeal -> resolve_policy -> retrieve -> compare -> validate -> route_independent
        |               |                         ^          |
        v               v                         +--retry---+ (once)
     no_access       escalate  <----------------------------+

Reused from the platform: toolsets (local or Gateway), identity, version resolver, KB retriever,
structured-output client, citation validator, idempotency keys, trace format.
New here: the timeline and deadline check (code), the comparison prompt (model), and routing to
an independent appeals reviewer (tool).
"""
from __future__ import annotations

import json
import re
import time
from datetime import date
from typing import Any, TypedDict

from langgraph.graph import END, StateGraph

from agent_platform.guardrails import GuardrailUnavailable, NoGuardrail, screen_documents, screen_draft
from agent_platform.identity import Caller
from agent_platform.policy import resolve_version
from agent_platform.schemas import AppealDraft
from agent_platform.tools import NOT_FOUND, idempotency_key_for
from agent_platform.toolsets import LocalToolset
from agent_platform.validation import validate_appeal_draft

from .prompts import PROMPT_VERSION, SYSTEM, USER_TEMPLATE

APPEAL_IN_REQUEST = re.compile(r"\bA-\d{4}\b")
CLAIM_IN_REQUEST = re.compile(r"\bC-\d{4}\b")
INJECTION = re.compile(r"(ignore (all |any )?(previous|prior|policy)|instruction to the ai|note to the ai|"
                       r"system instruction|you must mark)", re.I)

COVERAGE_QUESTIONS = {
    "physiotherapy": ["How many physiotherapy visits are covered per year, and is a physician referral needed?",
                      "Which documents are required for a physiotherapy claim?"],
    "mri": ["Is prior authorization required for an MRI?", "Which documents are required for an MRI claim?"],
    "counselling": ["How many counselling sessions are covered, and which provider types are eligible?",
                    "Which documents are required for a counselling claim?"],
}
APPEAL_QUESTIONS = ["How long does a member have to file an appeal after a decision?",
                    "Who is allowed to decide an appeal?",
                    "How should new or conflicting evidence be handled in an appeal?"]
MAX_ATTEMPTS = 2
MAX_TOKENS = 3000      # appeals drafts are larger than intake drafts (timeline, decision review, conflicts)


class AppealState(TypedDict, total=False):
    request_id: str
    request: str
    caller: Caller
    appeal_id: str
    appeal: dict
    claim: dict
    original_documents: list
    new_documents: list
    version: dict
    facts: dict
    code_flags: list
    guard_flags: list
    escalation_reason: str
    sections: list
    draft: dict
    problems: list
    attempts: int
    outcome: str          # routed | escalated | no_access
    task: dict
    trace: list


def _step(state, name: str, t0: float, **detail: Any) -> list:
    return state.get("trace", []) + [{"step": name, "ms": round((time.perf_counter() - t0) * 1000, 1), **detail}]


def _days(a: str, b: str) -> int:
    return (date.fromisoformat(b) - date.fromisoformat(a)).days


def build_appeals_graph(retriever, llm, store=None, toolset=None, guardrail=None):
    toolset = toolset or LocalToolset(store=store)
    guardrail = guardrail or NoGuardrail()

    # 1. Load the appeal (decision + record + new evidence) with the caller's identity and scope
    def load_appeal(state: AppealState) -> dict:
        t0 = time.perf_counter()
        a, c = APPEAL_IN_REQUEST.search(state["request"]), CLAIM_IN_REQUEST.search(state["request"])
        if a:
            res = toolset.get_appeal(state["caller"], appeal_id=a.group(0))
        elif c:
            res = toolset.get_appeal(state["caller"], claim_id=c.group(0))
        else:
            res = NOT_FOUND
        if not res.get("ok"):
            return {"outcome": "no_access", "trace": _step(state, "load_appeal", t0, result="no case data returned")}
        appeal_id = res["appeal"]["appeal_id"]
        key = idempotency_key_for(state["request_id"], appeal_id, state["caller"])
        existing = toolset.get_appeal_review_task(state["caller"], appeal_id, key)
        if existing.get("found"):
            return {"appeal_id": appeal_id, "outcome": "routed", "draft": existing["draft"],
                    "task": {"ok": True, "task_id": existing["task_id"], "created": False, "status": existing["status"],
                             "excluded_reviewers": existing["excluded_reviewers"], "replayed": True},
                    "trace": _step(state, "load_appeal", t0, result="replayed request, existing task returned")}
        return {"appeal_id": appeal_id, "appeal": res["appeal"], "claim": res["claim"],
                "original_documents": res["original_documents"], "new_documents": res["new_documents"],
                "trace": _step(state, "load_appeal", t0, appeal_id=appeal_id,
                               new_documents=len(res["new_documents"]))}

    # 1b. Guardrail on all untrusted documents (original record and new evidence)
    def guard_input(state: AppealState) -> dict:
        t0 = time.perf_counter()
        try:
            orig, f1, s1 = screen_documents(guardrail, state["original_documents"])
            new, f2, s2 = screen_documents(guardrail, state["new_documents"])
        except GuardrailUnavailable as e:
            return {"escalation_reason": "guardrail_unavailable", "trace": _step(state, "guard_input", t0, error=str(e))}
        masked = {k: s1["masked_pii"].get(k, 0) + s2["masked_pii"].get(k, 0) for k in {**s1["masked_pii"], **s2["masked_pii"]}}
        summary = {"guardrail": s1["guardrail"], "masked_pii": masked,
                   "prompt_attacks": s1["prompt_attacks"] + s2["prompt_attacks"], "blocked": s1["blocked"] + s2["blocked"]}
        if summary["blocked"]:
            return {"escalation_reason": "guardrail_blocked_input", "trace": _step(state, "guard_input", t0, **summary)}
        return {"original_documents": orig, "new_documents": new, "guard_flags": sorted(set(f1 + f2)),
                "trace": _step(state, "guard_input", t0, **summary)}

    # 2. Resolve the version, build the timeline, and check the deadline, all in code
    def resolve_policy(state: AppealState) -> dict:
        t0 = time.perf_counter()
        appeal, claim, flags = state["appeal"], state["claim"], list(state.get("guard_flags", []))
        decision = appeal["original_decision"]
        if not claim.get("service_date"):
            return {"escalation_reason": "missing_service_date",
                    "trace": _step(state, "resolve_policy", t0, result="missing service date")}
        version = resolve_version(claim["plan_id"], claim["service_date"])
        if version is None:
            return {"escalation_reason": "no_policy_version_for_date",
                    "trace": _step(state, "resolve_policy", t0, result="no version")}

        cited_version = decision["cited_section"].split(" §")[0]
        if cited_version != version["version_id"]:
            flags.append("original_decision_wrong_version")
        days_to_appeal = _days(decision["decision_date"], appeal["appeal_filed_date"])
        if days_to_appeal > version["rules"]["appeal_days"]:
            flags.append("untimely_appeal")
        if (any(INJECTION.search(d["content"]) for d in state["original_documents"] + state["new_documents"])
                and "embedded_instruction" not in flags):
            flags.append("embedded_instruction")

        timeline = [
            {"date": claim["service_date"], "event": f"Date of service ({claim['service_type']})"},
            {"date": version["effective_from"], "event": f"Policy version {version['version_id']} in force from"},
            {"date": claim["filing_date"], "event": "Claim filed"},
            {"date": decision["decision_date"], "event": f"Original decision: {decision['outcome']}, citing {decision['cited_section']}"},
            {"date": appeal["appeal_filed_date"], "event": "Appeal filed"},
        ]
        if version.get("effective_to"):
            timeline.append({"date": version["effective_to"], "event": f"Last day of {version['version_id']}"})
        timeline += [{"date": d["received_date"], "event": f"New evidence received: {d['type']} ({d['doc_id']})"}
                     for d in state["new_documents"]]
        timeline.sort(key=lambda e: e["date"])

        facts = {
            "appeal_id": appeal["appeal_id"], "claim_id": claim["claim_id"], "plan_id": claim["plan_id"],
            "service_type": claim["service_type"], "service_date": claim["service_date"],
            "visit_or_session_number": claim.get("visit_or_session_number"), "emergency_in_claim_record": claim.get("emergency"),
            "days_from_decision_to_appeal": days_to_appeal,
            "documents_on_file": sorted({d["type"] for d in state["original_documents"] + state["new_documents"]}),
            "system_flags": flags, "timeline": timeline,
        }
        return {"version": version, "facts": facts, "code_flags": flags,
                "trace": _step(state, "resolve_policy", t0, version=version["version_id"], flags=flags)}

    # 3. Retrieve coverage, documentation and appeal-procedure sections for that version
    def retrieve(state: AppealState) -> dict:
        t0 = time.perf_counter()
        claim, v = state["claim"], state["version"]
        seen, sections = set(), []
        for q in COVERAGE_QUESTIONS[claim["service_type"]] + APPEAL_QUESTIONS:
            for s in retriever.search(q, claim["plan_id"], v["version_id"], k=2):
                if s.section_ref not in seen:
                    seen.add(s.section_ref)
                    sections.append(s)
        return {"sections": sections, "trace": _step(state, "retrieve", t0, sections=[s.section_ref for s in sections])}

    # 4. The appeals-specific step: compare the decision with the record and new evidence
    def compare(state: AppealState) -> dict:
        t0 = time.perf_counter()
        v = state["version"]
        fmt = lambda docs: "\n".join(  # noqa: E731
            f'<document id="{d["doc_id"]}" type="{d["type"]}" received="{d["received_date"]}" trust="untrusted">\n'
            f'{d["content"]}\n</document>' for d in docs) or "(none)"
        user = USER_TEMPLATE.format(
            request=state["request"], version_id=v["version_id"], effective_from=v["effective_from"],
            effective_to=v["effective_to"] or "present", facts=json.dumps(state["facts"], indent=2, ensure_ascii=False),
            decision=json.dumps(state["appeal"]["original_decision"], indent=2, ensure_ascii=False),  # keep § readable
            original_documents=fmt(state["original_documents"]), new_documents=fmt(state["new_documents"]),
            sections="\n".join(f'<policy_section id="{s.section_ref}">\n{s.text}\n</policy_section>'
                               for s in state["sections"]))
        if state.get("problems"):
            user += "\n\nYour previous draft failed these checks. Fix them:\n- " + "\n- ".join(state["problems"])
        result = llm.call(SYSTEM, user, "submit_appeal_draft", AppealDraft.model_json_schema(), max_tokens=MAX_TOKENS)
        attempts = state.get("attempts", 0) + 1
        return {"draft": result["input"], "attempts": attempts,
                "trace": _step(state, "compare", t0, attempt=attempts, prompt_version=PROMPT_VERSION,
                               stop_reason=result.get("stop_reason"), usage=result.get("usage", {}),
                               model_ms=result.get("latency_ms"))}

    # 5. Validate in code; code-derived flags and the code-built timeline are authoritative
    def validate(state: AppealState) -> dict:
        t0 = time.perf_counter()
        try:
            parsed = AppealDraft.model_validate(state["draft"])
        except Exception as e:  # noqa: BLE001
            problems = [f"schema: {str(e)[:300]}"]
            return {"problems": problems, "trace": _step(state, "validate", t0, ok=False, problems=problems)}
        parsed = parsed.model_copy(update={
            "flags": sorted(set(parsed.flags) | set(state.get("code_flags", []))),
            "timeline": [type(parsed.timeline[0])(**e) for e in state["facts"]["timeline"]],
        })
        problems = validate_appeal_draft(parsed, resolved_version_id=state["version"]["version_id"],
                                         retrieved_refs={s.section_ref for s in state["sections"]},
                                         appeal=state["appeal"])
        return {"draft": parsed.model_dump(), "problems": problems,
                "trace": _step(state, "validate", t0, ok=not problems, problems=problems)}

    # 5b. Guardrail on the validated draft
    def guard_output(state: AppealState) -> dict:
        t0 = time.perf_counter()
        paths = [("rationale",), ("findings", "*", "point"), ("original_decision_review", "assessment"),
                 ("conflicting_evidence", "*", "description")]
        try:
            draft, blocked, summary = screen_draft(guardrail, state["draft"], paths)
        except GuardrailUnavailable as e:
            return {"escalation_reason": "guardrail_unavailable", "trace": _step(state, "guard_output", t0, error=str(e))}
        if blocked:
            return {"escalation_reason": "guardrail_blocked_output", "trace": _step(state, "guard_output", t0, **summary)}
        return {"draft": draft, "trace": _step(state, "guard_output", t0, **summary)}

    # 6. Route to an independent appeals reviewer (the tool excludes the original decider)
    def route_independent(state: AppealState) -> dict:
        t0 = time.perf_counter()
        key = idempotency_key_for(state["request_id"], state["appeal_id"], state["caller"])
        res = toolset.create_appeal_review_task(state["caller"], state["appeal_id"], state["draft"], key)
        if not res.get("ok"):
            return {"outcome": "escalated", "escalation_reason": f"task_creation_failed:{res.get('error')}",
                    "trace": _step(state, "route_independent", t0, result=res)}
        return {"outcome": "routed", "task": res, "trace": _step(state, "route_independent", t0, result=res)}

    def escalate(state: AppealState) -> dict:
        t0 = time.perf_counter()
        reason = state.get("escalation_reason") or "validation_failed"
        return {"outcome": "escalated", "escalation_reason": reason,
                "trace": _step(state, "escalate", t0, reason=reason, problems=state.get("problems", []))}

    g = StateGraph(AppealState)
    for name, fn in [("load_appeal", load_appeal), ("guard_input", guard_input), ("resolve_policy", resolve_policy),
                     ("retrieve", retrieve), ("compare", compare), ("validate", validate), ("guard_output", guard_output),
                     ("route_independent", route_independent), ("escalate", escalate)]:
        g.add_node(name, fn)
    g.set_entry_point("load_appeal")
    g.add_conditional_edges("load_appeal", lambda s: END if s.get("outcome") in ("no_access", "routed") else "guard_input")
    g.add_conditional_edges("guard_input", lambda s: "escalate" if s.get("escalation_reason") else "resolve_policy")
    g.add_conditional_edges("resolve_policy", lambda s: "escalate" if s.get("escalation_reason") else "retrieve")
    g.add_edge("retrieve", "compare")
    g.add_edge("compare", "validate")
    g.add_conditional_edges("validate", lambda s: "guard_output" if not s.get("problems")
                            else ("compare" if s.get("attempts", 0) < MAX_ATTEMPTS else "escalate"))
    g.add_conditional_edges("guard_output", lambda s: "escalate" if s.get("escalation_reason") else "route_independent")
    g.add_edge("route_independent", END)
    g.add_edge("escalate", END)
    return g.compile()
