"""Lesson 7C: the Agent SDK port's guarantees, tested without a model.

In the SDK version the model chooses the next tool, so these tests call the tools in the orders a
model might, including wrong ones, and check the tools and `decide` keep every rule.
"""
import asyncio
import json

import pytest

pytest.importorskip("claude_agent_sdk")

from agent_platform.identity import load_caller  # noqa: E402
from agent_platform.retrieval import LocalSectionRetriever  # noqa: E402
from agent_platform.toolsets import LocalToolset  # noqa: E402
from agents.claims_intake_sdk.agent import (ALLOWED, BUILTINS, SDK_INTERNAL, RunContext, build_tools, decide,  # noqa: E402
                                            deny_outside_claims_server, options_for, output_schema)

ANA, RAJ = load_caller("u-ana"), load_caller("u-raj")


class NoGuard:
    version = "none"


def tools_for(caller, request="Review claim C-1048."):
    ctx = RunContext(request=request, caller=caller)
    from agent_platform.guardrails import NoGuardrail
    tools = {t.name: t for t in build_tools(ctx, LocalToolset(), LocalSectionRetriever(), NoGuardrail())}
    call = lambda name, **a: json.loads(asyncio.run(tools[name].handler(a))["content"][0]["text"])  # noqa: E731
    return ctx, call


def test_out_of_scope_claim_gives_no_data_and_no_access():
    ctx, call = tools_for(RAJ)
    assert call("get_claim", claim_id="C-1048") == {"ok": False, "error": "not_found_or_not_authorized"}
    assert decide(ctx, {"outcome": "draft", "draft": {"claim_id": "C-1048"}}, NoGuard()) == {"outcome": "no_access"}


def test_search_refuses_until_code_has_resolved_the_version():
    ctx, call = tools_for(ANA)
    assert "resolve_policy_version first" in call("search_policy", question="physio visits")["error"]
    call("get_claim", claim_id="C-1048")
    assert call("resolve_policy_version", claim_id="C-1048")["version_id"] == "B21-2025-07"
    hits = call("search_policy", question="How many physiotherapy visits are covered?")
    assert hits and all(h["section_id"].startswith("B21-2025-07 ") for h in hits)   # only the resolved version


def test_tools_refuse_a_claim_other_than_the_one_loaded():
    ctx, call = tools_for(ANA)
    call("get_claim", claim_id="C-1048")
    assert "get_claim for this claim first" in call("list_documents", claim_id="C-1001")["error"]


def test_missing_service_date_escalates_whatever_the_model_says():
    ctx, call = tools_for(ANA, "Review claim C-1008.")
    call("get_claim", claim_id="C-1008")
    call("list_documents", claim_id="C-1008")
    assert call("resolve_policy_version", claim_id="C-1008")["escalate"] is True
    out = decide(ctx, {"outcome": "draft", "draft": {"claim_id": "C-1008"}}, NoGuard())
    assert out["outcome"] == "escalated" and out["escalation_reason"].endswith("service_date")


def _draft(cite):
    return {"claim_id": "C-1048", "applicable_policy_version": "B21-2025-07",
            "findings": [{"point": "Within the annual visit limit.", "citation": cite}],
            "missing_documents": [], "flags": [], "recommendation_direction": "likely_payable",
            "rationale": "The evidence supports the visit being within the limit."}


def test_citation_not_retrieved_in_this_run_is_rejected():
    ctx, call = tools_for(ANA)
    call("get_claim", claim_id="C-1048"); call("resolve_policy_version", claim_id="C-1048")  # noqa: E702
    out = decide(ctx, {"outcome": "draft", "draft": _draft("B21-2025-07 §4.2")}, NoGuard())  # nothing searched
    assert out["outcome"] == "escalated" and out["escalation_reason"] == "validation_failed"


def test_valid_draft_with_retrieved_citation_routes_read_only():
    from agent_platform.guardrails import NoGuardrail
    ctx, call = tools_for(ANA)
    call("get_claim", claim_id="C-1048"); call("resolve_policy_version", claim_id="C-1048")  # noqa: E702
    ref = call("search_policy", question="physiotherapy visits per year")[0]["section_id"]
    out = decide(ctx, {"outcome": "draft", "draft": _draft(ref)}, NoGuardrail())
    assert out["outcome"] == "routed" and out["task"] == {"created": False, "read_only": True}


def test_hook_denies_anything_outside_the_claims_server():
    ctx = RunContext(request="x", caller=ANA)
    hook = deny_outside_claims_server(ctx)
    denied = asyncio.run(hook({"tool_name": "Bash", "tool_input": {"command": "env"}}, None, None))
    allowed = asyncio.run(hook({"tool_name": ALLOWED[0], "tool_input": {}}, None, None))
    submit = asyncio.run(hook({"tool_name": "StructuredOutput", "tool_input": {}}, None, None))
    assert denied["hookSpecificOutput"]["permissionDecision"] == "deny" and allowed == {}
    assert submit == {}, "the model must be able to submit its structured answer"
    assert ctx.denied == ["Bash"]


def test_sdk_is_locked_down():
    ctx = RunContext(request="x", caller=ANA)
    o = options_for(ctx, [], "us.anthropic.claude-sonnet-4-6", "/tmp")
    assert o.tools == [] and o.permission_mode == "dontAsk" and o.setting_sources == []
    assert set(o.allowed_tools) == set(ALLOWED) and "Bash" in o.disallowed_tools
    assert [a for a in ALLOWED if not a.startswith("mcp__claims__")] == SDK_INTERNAL == ["StructuredOutput"] and "WebFetch" in BUILTINS
    assert o.max_turns and o.max_budget_usd and o.env["CLAUDE_CODE_USE_BEDROCK"] == "1"
    assert output_schema()["properties"]["outcome"]["enum"] == ["draft", "escalate", "no_access"]
