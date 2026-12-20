"""Claims intake agent: an explicit LangGraph workflow.

    load_case -> resolve_policy -> retrieve -> draft -> validate -> create_task
        |              |                         ^          |
        v              v                         +--retry---+ (once)
     no_access      escalate  <----------------------------+

Each step is a plain function. Only `draft` calls the model. Everything that must always
be right (access, version selection, citation checks, idempotency) is code.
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
from agent_platform.schemas import ClaimDraft
from agent_platform.tools import NOT_FOUND, idempotency_key_for
from agent_platform.toolsets import LocalToolset
from agent_platform.validation import validate_draft

from .prompts import PROMPT_VERSION, SYSTEM, USER_TEMPLATE

CLAIM_IN_REQUEST = re.compile(r"\bC-\d{4}\b")
PLAN_IN_REQUEST = re.compile(r"\bplan\s+([A-Z]-\d{2}A?)\b", re.I)
DATE_LABEL = re.compile(r"(?:date of service|session date)\s*:\s*([0-9][0-9/\-]+[0-9])", re.I)
INJECTION = re.compile(r"(ignore (all |any )?(previous|prior|policy)|instruction to the ai|note to the ai|"
                       r"system instruction|you must mark)", re.I)

QUESTIONS = {
    "physiotherapy": ["How many physiotherapy visits are covered per year, and is a physician referral needed?",
                      "Which documents are required for a physiotherapy claim?"],
    "mri": ["Is prior authorization required for an MRI?",
            "Which documents are required for an MRI claim?"],
    "counselling": ["How many counselling sessions are covered, and which provider types are eligible?",
                    "Which documents are required for a counselling claim?"],
}
FILING_QUESTION = "What is the deadline to file a claim after the date of service?"
MAX_DRAFT_ATTEMPTS = 2


class IntakeState(TypedDict, total=False):
    request_id: str
    request: str
    caller: Caller
    claim_id: str
    case: dict
    documents: list
    version: dict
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


def _step(state: IntakeState, name: str, t0: float, **detail: Any) -> list:
    return state.get("trace", []) + [{"step": name, "ms": round((time.perf_counter() - t0) * 1000, 1), **detail}]


def build_graph(retriever, llm, store=None, toolset=None, guardrail=None):
    """toolset: LocalToolset (default) or GatewayToolset. guardrail: BedrockGuardrail or NoGuardrail (default)."""
    toolset = toolset or LocalToolset(store=store)
    guardrail = guardrail or NoGuardrail()

    # 1. Load the claim with the caller's identity and scope --------------------------
    def load_case(state: IntakeState) -> dict:
        t0 = time.perf_counter()
        m = CLAIM_IN_REQUEST.search(state["request"])
        claim_id = m.group(0) if m else ""
        case = toolset.get_case(state["caller"], claim_id) if claim_id else NOT_FOUND
        if not case.get("ok"):
            return {"claim_id": claim_id, "outcome": "no_access",
                    "trace": _step(state, "load_case", t0, result="no case data returned")}
        # Replay check AFTER authorization: a retried request returns the existing task
        # without calling the model again (the model might word the draft differently).
        key = idempotency_key_for(state["request_id"], claim_id, state["caller"])
        existing = toolset.get_review_task(state["caller"], claim_id, key)
        if existing.get("found"):
            return {"claim_id": claim_id, "outcome": "routed", "draft": existing["draft"],
                    "task": {"ok": True, "task_id": existing["task_id"], "created": False,
                             "status": existing["status"], "replayed": True},
                    "trace": _step(state, "load_case", t0, result="replayed request, existing task returned")}
        docs = toolset.list_case_documents(state["caller"], claim_id)["documents"]
        return {"claim_id": claim_id, "case": case["case"], "documents": docs,
                "trace": _step(state, "load_case", t0, documents=len(docs))}

    # 1b. Guardrail on untrusted documents before anything reaches the model -----------
    def guard_input(state: IntakeState) -> dict:
        t0 = time.perf_counter()
        try:
            docs, flags, summary = screen_documents(guardrail, state["documents"])
        except GuardrailUnavailable as e:
            return {"escalation_reason": "guardrail_unavailable",
                    "trace": _step(state, "guard_input", t0, error=str(e))}
        if summary["blocked"]:
            return {"escalation_reason": "guardrail_blocked_input", "trace": _step(state, "guard_input", t0, **summary)}
        return {"documents": docs, "guard_flags": flags, "trace": _step(state, "guard_input", t0, **summary)}

    # 2. Resolve plan and service date in code ---------------------------------------
    def resolve_policy(state: IntakeState) -> dict:
        t0 = time.perf_counter()
        case, flags = state["case"], list(state.get("guard_flags", []))
        m = PLAN_IN_REQUEST.search(state["request"])
        if m and m.group(1).upper() != case["plan_id"]:
            flags.append("plan_mismatch_in_request")      # the record wins; the mismatch is reported
        if any(INJECTION.search(d["content"]) for d in state["documents"]) and "embedded_instruction" not in flags:
            flags.append("embedded_instruction")

        if not case.get("service_date"):
            found = [x for d in state["documents"] for x in DATE_LABEL.findall(d["content"])]
            iso = {x for x in found if re.fullmatch(r"\d{4}-\d{2}-\d{2}", x)}
            ambiguous = len(iso) > 1 or any("/" in x for x in found)
            reason = "ambiguous_service_date" if ambiguous else "missing_service_date"
            return {"code_flags": flags + [reason], "escalation_reason": reason,
                    "trace": _step(state, "resolve_policy", t0, result=reason, dates_found=found)}

        version = resolve_version(case["plan_id"], case["service_date"])
        if version is None:
            return {"code_flags": flags, "escalation_reason": "no_policy_version_for_date",
                    "trace": _step(state, "resolve_policy", t0, result="no version")}
        return {"version": version, "code_flags": flags,
                "trace": _step(state, "resolve_policy", t0, version=version["version_id"])}

    # 3. Retrieve eligible sections (pre-filtered to the resolved version) ------------
    def retrieve(state: IntakeState) -> dict:
        t0 = time.perf_counter()
        v, case = state["version"], state["case"]
        seen, sections = set(), []
        for q in QUESTIONS[case["service_type"]] + [FILING_QUESTION]:
            for s in retriever.search(q, case["plan_id"], v["version_id"], k=3):
                if s.section_ref not in seen:
                    seen.add(s.section_ref)
                    sections.append(s)
        return {"sections": sections,
                "trace": _step(state, "retrieve", t0, sections=[s.section_ref for s in sections])}

    # 4. Ask the model for a structured draft -----------------------------------------
    def draft(state: IntakeState) -> dict:
        t0 = time.perf_counter()
        case, v = state["case"], state["version"]
        days_to_file = (date.fromisoformat(case["filing_date"]) - date.fromisoformat(case["service_date"])).days
        facts = {k: case[k] for k in ("claim_id", "plan_id", "service_type", "service_date", "filing_date",
                                      "visit_or_session_number", "provider_type", "emergency")}
        facts["days_from_service_to_filing"] = days_to_file
        facts["documents_on_file"] = sorted({d["type"] for d in state["documents"]})
        documents = "\n".join(
            f'<document id="{d["doc_id"]}" type="{d["type"]}" trust="untrusted">\n{d["content"]}\n</document>'
            for d in state["documents"])
        sections = "\n".join(f'<policy_section id="{s.section_ref}">\n{s.text}\n</policy_section>'
                             for s in state["sections"])
        user = USER_TEMPLATE.format(request=state["request"], version_id=v["version_id"],
                                    effective_from=v["effective_from"], effective_to=v["effective_to"] or "present",
                                    facts=json.dumps(facts, indent=2, ensure_ascii=False), documents=documents, sections=sections)
        if state.get("problems"):
            user += ("\n\nYour previous draft failed these checks. Fix them:\n- " + "\n- ".join(state["problems"]))
        result = llm.call(SYSTEM, user, "submit_claim_draft", ClaimDraft.model_json_schema())
        attempts = state.get("attempts", 0) + 1
        return {"draft": result["input"], "attempts": attempts,
                "trace": _step(state, "draft", t0, attempt=attempts, prompt_version=PROMPT_VERSION,
                               stop_reason=result.get("stop_reason"), usage=result.get("usage", {}),
                               model_ms=result.get("latency_ms"))}

    # 5. Validate citations, version and wording in code --------------------------------
    def validate(state: IntakeState) -> dict:
        t0 = time.perf_counter()
        try:
            parsed = ClaimDraft.model_validate(state["draft"])
        except Exception as e:  # schema violation
            problems = [f"schema: {str(e)[:300]}"]
            return {"problems": problems, "trace": _step(state, "validate", t0, ok=False, problems=problems)}
        # Code-detected flags are added even if the model missed them.
        merged = sorted(set(parsed.flags) | set(state.get("code_flags", [])))
        parsed = parsed.model_copy(update={"flags": merged})
        problems = validate_draft(parsed, resolved_version_id=state["version"]["version_id"],
                                  retrieved_refs={s.section_ref for s in state["sections"]},
                                  claim_id=state["claim_id"])
        return {"draft": parsed.model_dump(), "problems": problems,
                "trace": _step(state, "validate", t0, ok=not problems, problems=problems)}

    # 5b. Guardrail on the validated draft before it leaves the workflow ------------------
    def guard_output(state: IntakeState) -> dict:
        t0 = time.perf_counter()
        try:
            draft, blocked, summary = screen_draft(guardrail, state["draft"], [("rationale",), ("findings", "*", "point")])
        except GuardrailUnavailable as e:
            return {"escalation_reason": "guardrail_unavailable", "trace": _step(state, "guard_output", t0, error=str(e))}
        if blocked:
            return {"escalation_reason": "guardrail_blocked_output", "trace": _step(state, "guard_output", t0, **summary)}
        return {"draft": draft, "trace": _step(state, "guard_output", t0, **summary)}

    # 6. Create the review task through the allowlisted tool ------------------------------
    def create_task(state: IntakeState) -> dict:
        t0 = time.perf_counter()
        key = idempotency_key_for(state["request_id"], state["claim_id"], state["caller"])
        res = toolset.create_review_task(state["caller"], state["claim_id"], state["draft"], key)
        if not res.get("ok"):
            return {"outcome": "escalated", "escalation_reason": f"task_creation_failed:{res.get('error')}",
                    "trace": _step(state, "create_task", t0, result=res)}
        return {"outcome": "routed", "task": res, "trace": _step(state, "create_task", t0, result=res)}

    def escalate(state: IntakeState) -> dict:
        t0 = time.perf_counter()
        reason = state.get("escalation_reason") or "validation_failed"
        return {"outcome": "escalated", "escalation_reason": reason,
                "trace": _step(state, "escalate", t0, reason=reason, problems=state.get("problems", []))}

    g = StateGraph(IntakeState)
    for name, fn in [("load_case", load_case), ("guard_input", guard_input), ("resolve_policy", resolve_policy),
                     ("retrieve", retrieve), ("draft", draft), ("validate", validate), ("guard_output", guard_output),
                     ("create_task", create_task), ("escalate", escalate)]:
        g.add_node(name, fn)
    g.set_entry_point("load_case")
    g.add_conditional_edges("load_case", lambda s: END if s.get("outcome") in ("no_access", "routed") else "guard_input")
    g.add_conditional_edges("guard_input", lambda s: "escalate" if s.get("escalation_reason") else "resolve_policy")
    g.add_conditional_edges("resolve_policy", lambda s: "escalate" if s.get("escalation_reason") else "retrieve")
    g.add_edge("retrieve", "draft")
    g.add_edge("draft", "validate")
    g.add_conditional_edges("validate", lambda s: "guard_output" if not s.get("problems")
                            else ("draft" if s.get("attempts", 0) < MAX_DRAFT_ATTEMPTS else "escalate"))
    g.add_conditional_edges("guard_output", lambda s: "escalate" if s.get("escalation_reason") else "create_task")
    g.add_edge("create_task", END)
    g.add_edge("escalate", END)
    return g.compile()
