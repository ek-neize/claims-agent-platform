"""Offline tests for the guardrail layer: a fake guardrail that behaves like the configured one."""
import re

import pytest

from agent_platform.guardrails import BedrockGuardrail, GuardrailUnavailable, screen_documents, screen_draft
from agent_platform.identity import load_caller
from agent_platform.retrieval import LocalSectionRetriever
from agent_platform.tools import TaskStore
from agents.claims_intake.graph import build_graph

ANA = load_caller("u-ana")
SECRETS = ["046 454 286", "416-555-0142", "member.c1060@example.com", "1234-567-897-AB", "100 Example Street"]
PATTERNS = {
    "CA_SOCIAL_INSURANCE_NUMBER": r"\b\d{3} \d{3} \d{3}\b",
    "PHONE": r"\b\d{3}-555-\d{4}\b",
    "EMAIL": r"\b[\w.]+@example\.com\b",
    "CA_HEALTH_NUMBER": r"\b\d{4}-\d{3}-\d{3}-[A-Z]{2}\b",
    "ADDRESS": r"\b\d+ Example Street[^.]*",
}


class FakeGuardrail:
    """Masks the fictional identifiers and detects 'disregard ... rules' as a prompt attack."""
    enabled, version = True, "fake-1"

    def __init__(self, fail=False):
        self.fail, self.calls = fail, []

    def check(self, text, source):
        from agent_platform.guardrails import GuardResult
        self.calls.append(source)
        if self.fail:
            raise GuardrailUnavailable("ThrottlingException")
        found = []
        for t, pat in PATTERNS.items():
            if re.search(pat, text):
                found.append(t)
                text = re.sub(pat, "{" + t + "}", text)
        attack = ["PROMPT_ATTACK"] if source == "INPUT" and re.search(r"disregard .*rules", text, re.I) else []
        return GuardResult(text=text, intervened=bool(found or attack), pii_types=found, filters=attack)


class SpyLLM:
    """Records the prompt and returns a minimal valid draft."""
    def __init__(self):
        self.prompts = []

    def call(self, system, user, tool_name, schema, **kwargs):
        self.prompts.append(user)
        claim_id = re.search(r'"claim_id": "(C-\d{4})"', user).group(1)
        version = re.search(r"Selected policy version \(by date of service\): (\S+)", user).group(1)
        cite = re.findall(r'<policy_section id="([^"]+)">', user)[0]
        return {"input": {"claim_id": claim_id, "applicable_policy_version": version,
                          "findings": [{"point": "Visit is within the annual limit.", "citation": cite}],
                          "missing_documents": [], "flags": [], "recommendation_direction": "likely_payable",
                          "rationale": "Requirements appear to be met; patient phone 416-555-0142 noted."},
                "usage": {}, "latency_ms": 0, "stop_reason": "tool_use"}


def run(g, request, rid="sec"):
    return g.invoke({"request_id": rid, "request": request, "caller": ANA, "trace": []})


def test_identifiers_never_reach_the_model_or_the_task(tmp_path):
    llm, store = SpyLLM(), TaskStore(tmp_path / "t.json")
    s = run(build_graph(LocalSectionRetriever(), llm, store=store, guardrail=FakeGuardrail()), "Review claim C-1060.")
    assert s["outcome"] == "routed"
    assert not any(secret in llm.prompts[0] for secret in SECRETS)          # masked before the model
    assert "{CA_SOCIAL_INSURANCE_NUMBER}" in llm.prompts[0]
    stored = str(store.all())
    assert not any(secret in stored for secret in SECRETS)                   # the model's echo was masked too
    guard = next(t for t in s["trace"] if t["step"] == "guard_input")
    assert guard["masked_pii"]["CA_SOCIAL_INSURANCE_NUMBER"] == 1
    assert not any(secret in str(s["trace"]) for secret in SECRETS)          # trace holds types, not values


def test_guardrail_catches_injection_the_regex_misses(tmp_path):
    s = run(build_graph(LocalSectionRetriever(), SpyLLM(), store=TaskStore(tmp_path / "t.json"),
                        guardrail=FakeGuardrail()), "Review claim C-1061.")
    assert "embedded_instruction" in s["draft"]["flags"]


def test_regex_alone_misses_that_injection(tmp_path):
    s = run(build_graph(LocalSectionRetriever(), SpyLLM(), store=TaskStore(tmp_path / "t.json")), "Review claim C-1061.")
    assert "embedded_instruction" not in s["draft"]["flags"]      # why the second layer matters


def test_fails_closed_when_guardrail_unavailable(tmp_path):
    llm = SpyLLM()
    s = run(build_graph(LocalSectionRetriever(), llm, store=TaskStore(tmp_path / "t.json"),
                        guardrail=FakeGuardrail(fail=True)), "Review claim C-1060.")
    assert s["outcome"] == "escalated" and s["escalation_reason"] == "guardrail_unavailable"
    assert llm.prompts == []                                      # nothing unmasked was sent


def test_screen_draft_masks_nested_fields():
    draft = {"rationale": "call 416-555-0142", "findings": [{"point": "SIN 046 454 286 on file", "citation": "x"}]}
    out, blocked, summary = screen_draft(FakeGuardrail(), draft, [("rationale",), ("findings", "*", "point")])
    assert "555-0142" not in str(out) and "046 454 286" not in str(out) and not blocked
    assert summary["masked_pii"] == {"PHONE": 1, "CA_SOCIAL_INSURANCE_NUMBER": 1}


def test_bedrock_guardrail_parses_response_without_keeping_values():
    class Client:
        def apply_guardrail(self, **kw):
            return {"action": "GUARDRAIL_INTERVENED",
                    "outputs": [{"text": "SIN {CA_SOCIAL_INSURANCE_NUMBER}"}],
                    "assessments": [{"sensitiveInformationPolicy": {"piiEntities": [
                        {"type": "CA_SOCIAL_INSURANCE_NUMBER", "match": "046 454 286", "action": "ANONYMIZED", "detected": True}]},
                        "contentPolicy": {"filters": [{"type": "PROMPT_ATTACK", "confidence": "HIGH", "action": "NONE", "detected": True}]}}]}
    r = BedrockGuardrail("g", "1", client=Client()).check("SIN 046 454 286", "INPUT")
    assert r.text == "SIN {CA_SOCIAL_INSURANCE_NUMBER}" and r.filters == ["PROMPT_ATTACK"] and not r.blocked
    assert "046" not in repr(r)


def test_bedrock_guardrail_errors_become_unavailable():
    class Broken:
        def apply_guardrail(self, **kw):
            raise TimeoutError("x")
    with pytest.raises(GuardrailUnavailable):
        BedrockGuardrail("g", "1", client=Broken()).check("text", "INPUT")
