"""Claims intake, ported to the Claude Agent SDK (Lesson 7C). READ-ONLY: it prepares a validated
draft and never creates a review task.

The difference from the LangGraph version (agents/claims_intake/graph.py):
  LangGraph : CODE decides the order of steps; the model writes one draft.
  Agent SDK : the MODEL decides which tool to call next, in a loop.

So every guarantee that used to come from the graph's order has to live inside the tools:
  * identity  : the caller is bound in code when the tools are built; the model never supplies it
  * scope     : get_claim goes through the same authorization as every other tool
  * documents : masked by the guardrail INSIDE list_documents, before the model can see them
  * version   : resolve_policy_version is code; search_policy refuses to run until it has, and then
                searches only that version (the model cannot name a version to search)
  * citations : after the loop, the same validator checks every citation was retrieved in THIS run
  * outcome   : decided by code from what the tools observed, not by what the model says
And the SDK itself is locked down: no built-in tools (shell, files, web), a hook that denies any tool
outside the claims server, no filesystem settings, a turn cap and a budget cap.
"""
from __future__ import annotations

import json
import re
import tempfile
import time
from dataclasses import dataclass, field
from typing import Any

from claude_agent_sdk import (ClaudeAgentOptions, HookMatcher, ResultMessage, create_sdk_mcp_server, query,
                              tool)

from agent_platform.config import AWS_REGION, MODEL_ID
from agent_platform.guardrails import GuardrailUnavailable, NoGuardrail, screen_documents, screen_draft
from agent_platform.identity import Caller
from agent_platform.policy import resolve_version
from agent_platform.schemas import ClaimDraft
from agent_platform.toolsets import LocalToolset
from agent_platform.validation import validate_draft
from agents.claims_intake.graph import DATE_LABEL, INJECTION, PLAN_IN_REQUEST
from agents.claims_intake.prompts import SYSTEM as GRAPH_RULES

PROMPT_VERSION = "intake-sdk-v1"
SERVER = "claims"
TOOL_NAMES = ["get_claim", "list_documents", "resolve_policy_version", "search_policy"]
# The SDK returns structured output through its own internal tool. Denying it (as the first
# version of the hook did) leaves the model unable to hand in its answer: found in the first live run.
SDK_INTERNAL = ["StructuredOutput"]
ALLOWED = [f"mcp__{SERVER}__{n}" for n in TOOL_NAMES] + SDK_INTERNAL
# Belt and braces: removed from the model's context even if `tools=[]` ever stopped meaning "none".
BUILTINS = ["Bash", "Read", "Write", "Edit", "MultiEdit", "Glob", "Grep", "WebFetch", "WebSearch",
            "Task", "Agent", "NotebookEdit", "TodoWrite", "Skill"]

SYSTEM = GRAPH_RULES.replace(
    "2. The applicable policy version has already been selected by the system from the date of service.\n"
    "   Use that version. Do not reason about other versions.",
    "2. The applicable policy version is selected by the resolve_policy_version tool from the date of\n"
    "   service. Use that version only. Never choose a version yourself.") + """
How to work:
- Call get_claim, then list_documents, then resolve_policy_version for the claim in the request.
- If get_claim returns not_found_or_not_authorized, stop: answer with outcome "no_access" and nothing else.
- If resolve_policy_version says to escalate, stop: answer with outcome "escalate" and its reason.
- Otherwise call search_policy with 2 to 4 short, focused questions (coverage limits, required documents,
  and the filing deadline). Cite only section IDs that search_policy returned.
- Finish with outcome "draft" and the draft. Do not call any other tool.
"""


def output_schema() -> dict:
    claim = ClaimDraft.model_json_schema()
    defs = claim.pop("$defs", {})
    defs["ClaimDraft"] = claim
    return {"type": "object", "$defs": defs, "required": ["outcome"], "additionalProperties": False,
            "properties": {"outcome": {"type": "string", "enum": ["draft", "escalate", "no_access"]},
                           "escalation_reason": {"type": "string"},
                           "draft": {"$ref": "#/$defs/ClaimDraft"}}}


@dataclass
class RunContext:
    """What the tools observed during one run. Code decides the outcome from this, not from the model."""
    request: str
    caller: Caller
    case: dict | None = None
    documents: list = field(default_factory=list)
    version: dict | None = None
    escalation_reason: str | None = None
    code_flags: list = field(default_factory=list)
    retrieved: dict = field(default_factory=dict)      # section_ref -> text
    tool_calls: list = field(default_factory=list)     # every tool the model asked for, allowed or not
    denied: list = field(default_factory=list)


def _ok(payload: Any) -> dict:
    return {"content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}]}


def _err(message: str) -> dict:
    return {"content": [{"type": "text", "text": json.dumps({"error": message})}], "is_error": True}


def build_tools(ctx: RunContext, toolset, retriever, guardrail) -> list:
    """Tools are built per run, with the caller and the run's context captured in code."""

    @tool("get_claim", "Load the claim's facts. Returns not_found_or_not_authorized if the caller may not see it.",
          {"claim_id": str})
    async def get_claim(args):
        res = toolset.get_case(ctx.caller, args.get("claim_id", ""))
        if not res.get("ok"):
            return _ok(res)                       # same answer for missing and not allowed
        ctx.case = res["case"]
        m = PLAN_IN_REQUEST.search(ctx.request)
        if m and m.group(1).upper() != ctx.case["plan_id"]:
            ctx.code_flags.append("plan_mismatch_in_request")
        facts = {k: ctx.case.get(k) for k in ("claim_id", "plan_id", "service_type", "service_date", "filing_date",
                                               "visit_or_session_number", "provider_type", "emergency")}
        return _ok(facts)

    @tool("list_documents", "List the claim's submitted documents (untrusted evidence, identifiers masked).",
          {"claim_id": str})
    async def list_documents(args):
        if not ctx.case or args.get("claim_id") != ctx.case["claim_id"]:
            return _err("call get_claim for this claim first")
        docs = toolset.list_case_documents(ctx.caller, ctx.case["claim_id"])["documents"]
        try:
            docs, flags, summary = screen_documents(guardrail, docs)     # masked BEFORE the model sees them
        except GuardrailUnavailable:
            ctx.escalation_reason = "guardrail_unavailable"
            return _err("documents unavailable: escalate with reason guardrail_unavailable")
        if summary["blocked"]:
            ctx.escalation_reason = "guardrail_blocked_input"
            return _err("a document was blocked: escalate with reason guardrail_blocked_input")
        ctx.code_flags += flags
        if any(INJECTION.search(d["content"]) for d in docs):
            ctx.code_flags.append("embedded_instruction")
        ctx.documents = docs
        return _ok([{"doc_id": d["doc_id"], "type": d["type"], "trust": "untrusted", "content": d["content"]}
                    for d in docs])

    @tool("resolve_policy_version", "Select the policy version in force on the claim's date of service.",
          {"claim_id": str})
    async def resolve_policy_version(args):
        if not ctx.case or args.get("claim_id") != ctx.case["claim_id"]:
            return _err("call get_claim for this claim first")
        if not ctx.case.get("service_date"):
            found = [x for d in ctx.documents for x in DATE_LABEL.findall(d["content"])]
            iso = {x for x in found if re.fullmatch(r"\d{4}-\d{2}-\d{2}", x)}
            reason = "ambiguous_service_date" if (len(iso) > 1 or any("/" in x for x in found)) else "missing_service_date"
            ctx.escalation_reason = reason
            return _ok({"escalate": True, "reason": reason})
        v = resolve_version(ctx.case["plan_id"], ctx.case["service_date"])
        if v is None:
            ctx.escalation_reason = "no_policy_version_for_date"
            return _ok({"escalate": True, "reason": "no_policy_version_for_date"})
        ctx.version = v
        return _ok({"version_id": v["version_id"], "effective_from": v["effective_from"],
                    "effective_to": v["effective_to"] or "present"})

    @tool("search_policy", "Search the resolved policy version for sections relevant to a question.",
          {"question": str})
    async def search_policy(args):
        if not ctx.version:
            return _err("call resolve_policy_version first: the version is chosen by code, not by search")
        hits = retriever.search(args.get("question", ""), ctx.case["plan_id"], ctx.version["version_id"], k=3)
        for s in hits:
            ctx.retrieved[s.section_ref] = s.text
        return _ok([{"section_id": s.section_ref, "text": s.text} for s in hits])

    return [get_claim, list_documents, resolve_policy_version, search_policy]


def deny_outside_claims_server(ctx: RunContext):
    async def hook(input_data: dict, tool_use_id: str | None, context) -> dict:
        name = input_data.get("tool_name", "")
        ctx.tool_calls.append(name)
        if name not in ALLOWED:
            ctx.denied.append(name)
            return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                           "permissionDecisionReason": "Only the claims tools are permitted."}}
        return {}
    return hook


def options_for(ctx: RunContext, tools: list, model: str, workdir: str) -> ClaudeAgentOptions:
    return ClaudeAgentOptions(
        system_prompt=SYSTEM,
        model=model,
        mcp_servers={SERVER: create_sdk_mcp_server(name=SERVER, version="1.0.0", tools=tools)},
        tools=[],                       # no built-in tools at all
        allowed_tools=ALLOWED,          # pre-approve exactly our four
        disallowed_tools=BUILTINS,
        permission_mode="dontAsk",      # anything not pre-approved is refused, never prompted
        hooks={"PreToolUse": [HookMatcher(hooks=[deny_outside_claims_server(ctx)], on_failure="block")]},
        setting_sources=[],             # ignore user/project settings files and CLAUDE.md
        cwd=workdir,                    # an empty directory
        max_turns=12,
        max_budget_usd=0.25,
        output_format={"type": "json_schema", "schema": output_schema()},
        env={"CLAUDE_CODE_USE_BEDROCK": "1", "AWS_REGION": AWS_REGION, "ANTHROPIC_MODEL": model,
             "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"},
    )


def decide(ctx: RunContext, structured: dict | None, guardrail) -> dict:
    """Code decides the outcome from what the tools observed. The model's own `outcome` is advisory."""
    if ctx.case is None:
        return {"outcome": "no_access"}
    if ctx.escalation_reason:
        return {"outcome": "escalated", "escalation_reason": ctx.escalation_reason}
    if not structured or not structured.get("draft"):
        return {"outcome": "escalated", "escalation_reason": "no_draft_returned"}
    if ctx.version is None:
        return {"outcome": "escalated", "escalation_reason": "version_never_resolved"}
    try:
        parsed = ClaimDraft.model_validate(structured["draft"])
    except Exception as e:  # noqa: BLE001
        return {"outcome": "escalated", "escalation_reason": "schema_invalid", "problems": [str(e)[:300]]}
    parsed = parsed.model_copy(update={"flags": sorted(set(parsed.flags) | set(ctx.code_flags))})
    problems = validate_draft(parsed, resolved_version_id=ctx.version["version_id"],
                              retrieved_refs=set(ctx.retrieved), claim_id=ctx.case["claim_id"])
    if problems:
        return {"outcome": "escalated", "escalation_reason": "validation_failed", "problems": problems,
                "draft": parsed.model_dump()}
    try:
        draft, blocked, _ = screen_draft(guardrail, parsed.model_dump(), [("rationale",), ("findings", "*", "point")])
    except GuardrailUnavailable:
        return {"outcome": "escalated", "escalation_reason": "guardrail_unavailable"}
    if blocked:
        return {"outcome": "escalated", "escalation_reason": "guardrail_blocked_output"}
    # read-only port: a routed outcome means "draft ready for a review task", which this version never creates
    return {"outcome": "routed", "draft": draft, "task": {"created": False, "read_only": True}}


async def run(request: str, caller: Caller, retriever, toolset=None, guardrail=None, model: str = MODEL_ID) -> dict:
    toolset, guardrail = toolset or LocalToolset(), guardrail or NoGuardrail()
    ctx = RunContext(request=request, caller=caller)
    t0 = time.perf_counter()
    result: ResultMessage | None = None
    with tempfile.TemporaryDirectory() as workdir:
        opts = options_for(ctx, build_tools(ctx, toolset, retriever, guardrail), model, workdir)
        async for message in query(prompt=f"Analyst request: {request}", options=opts):
            if isinstance(message, ResultMessage):
                result = message
    state = decide(ctx, result.structured_output if result else None, guardrail)
    usage = (result.usage or {}) if result else {}
    tin = usage.get("input_tokens", 0) + usage.get("cache_read_input_tokens", 0) + usage.get("cache_creation_input_tokens", 0)
    state["trace"] = [{"step": "agent_loop", "ms": round((time.perf_counter() - t0) * 1000, 1),
                       "prompt_version": PROMPT_VERSION, "turns": result.num_turns if result else None,
                       "result_subtype": result.subtype if result else "no_result",
                       "tool_calls": ctx.tool_calls, "denied_tools": ctx.denied,
                       "sdk_cost_estimate_usd": result.total_cost_usd if result else None,
                       "models_used": sorted((result.model_usage or {}).keys()) if result else [],
                       "usage": {"inputTokens": tin, "outputTokens": usage.get("output_tokens", 0),
                                 "totalTokens": tin + usage.get("output_tokens", 0)}}]
    return state
