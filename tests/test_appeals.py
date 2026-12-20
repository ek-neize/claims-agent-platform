"""Offline tests for the appeals agent and its tools (fake model, local retriever, temp store)."""
import re

import pytest

from agent_platform.identity import load_caller
from agent_platform.retrieval import LocalSectionRetriever
from agent_platform.schemas import AppealDraft
from agent_platform.tools import (NOT_FOUND, TaskStore, create_appeal_review_task, get_appeal,
                                  get_appeal_review_task, idempotency_key_for)
from agent_platform.validation import validate_appeal_draft
from agents.appeals_review.graph import build_appeals_graph
from agents.appeals_review.run_eval import score_case

MEI, ANA, SAM = load_caller("u-mei"), load_caller("u-ana"), load_caller("u-sam")


def appeal_draft(appeal_id="A-2001", claim_id="C-1048", version="B21-2025-07", cited="B21-2026-04 §4.2",
                 recommendation="overturn_for_review", citation="B21-2025-07 §4.2"):
    return {"appeal_id": appeal_id, "claim_id": claim_id, "applicable_policy_version": version,
            "timeline": [{"date": "2026-03-18", "event": "Date of service"}, {"date": "2026-04-20", "event": "Decision"}],
            "original_decision_review": {"cited_section": cited, "cited_version_applies": False,
                                         "assessment": "The cited version was not in force on the date of service."},
            "findings": [{"point": "Visit 9 is within the 12-visit limit.", "citation": citation}],
            "conflicting_evidence": [], "missing_documents": [], "flags": [],
            "recommendation": recommendation, "rationale": "The evidence supports reversing the original outcome."}


# --- tools ------------------------------------------------------------------------------

def test_get_appeal_by_claim_id_and_scope():
    r = get_appeal(MEI, claim_id="C-1048")
    assert r["ok"] and r["appeal"]["appeal_id"] == "A-2001" and r["new_documents"]
    assert all(d["content_trust"] == "untrusted_document_text" for d in r["new_documents"] + r["original_documents"])
    assert get_appeal(ANA, claim_id="C-1048") == NOT_FOUND      # claims analyst: wrong role
    assert get_appeal(SAM, "A-2001") == NOT_FOUND               # original decider: wrong role
    assert get_appeal(MEI, "A-9999") == NOT_FOUND
    assert get_appeal(MEI, claim_id="C-1001") == NOT_FOUND      # claim with no appeal


def test_appeal_task_excludes_original_decider_and_is_idempotent(tmp_path):
    store = TaskStore(tmp_path / "t.json")
    key = idempotency_key_for("ap-1", "A-2001", MEI)
    a = create_appeal_review_task(MEI, "A-2001", appeal_draft(), key, store=store)
    b = create_appeal_review_task(MEI, "A-2001", appeal_draft(), key, store=store)
    assert a["created"] and not b["created"] and a["task_id"] == b["task_id"]
    assert a["assigned_role"] == "appeals_reviewer" and a["excluded_reviewers"] == ["u-sam"]
    assert get_appeal_review_task(MEI, "A-2001", key, store=store)["found"]
    assert create_appeal_review_task(ANA, "A-2001", appeal_draft(), "k" * 20, store=store) == NOT_FOUND


# --- validator ----------------------------------------------------------------------------

def _record():
    return get_appeal(MEI, "A-2001")["appeal"]


def test_appeal_validator_accepts_good_draft():
    d = AppealDraft.model_validate(appeal_draft())
    assert validate_appeal_draft(d, resolved_version_id="B21-2025-07", retrieved_refs={"B21-2025-07 §4.2"},
                                 appeal=_record()) == []


def test_appeal_validator_catches_misquoted_decision_and_wrong_version():
    d = AppealDraft.model_validate(appeal_draft(cited="B21-2025-07 §4.2", citation="B21-2026-04 §4.2"))
    problems = validate_appeal_draft(d, resolved_version_id="B21-2025-07", retrieved_refs={"B21-2026-04 §4.2"},
                                     appeal=_record())
    assert any("does not match the decision record" in p for p in problems)
    assert any("different policy version" in p for p in problems)


def test_conflict_recommendation_needs_conflicts():
    d = AppealDraft.model_validate(appeal_draft(recommendation="conflict_for_review"))
    problems = validate_appeal_draft(d, resolved_version_id="B21-2025-07", retrieved_refs={"B21-2025-07 §4.2"},
                                     appeal=_record())
    assert any("requires at least one entry" in p for p in problems)


# --- graph -----------------------------------------------------------------------------------

class FakeAppealLLM:
    def __init__(self):
        self.calls = 0

    def call(self, system, user, tool_name, schema, **kwargs):
        self.calls += 1
        facts = re.search(r'"appeal_id": "(A-\d{4})",\s*"claim_id": "(C-\d{4})"', user)
        version = re.search(r"Applicable policy version \(by date of service in the claim record\): (\S+)", user).group(1)
        cited = re.search(r'"cited_section": "([^"]+)"', user).group(1)
        cite = re.findall(r'<policy_section id="([^"]+)">', user)[0]
        return {"input": appeal_draft(facts.group(1), facts.group(2), version, cited, "uphold_for_review", cite),
                "usage": {"totalTokens": 0}, "latency_ms": 0}


def run(graph, request, caller=MEI, request_id="ap-req"):
    return graph.invoke({"request_id": request_id, "request": request, "caller": caller, "trace": []})


def test_appeal_graph_routes_to_independent_reviewer_with_code_flags(tmp_path):
    store, llm = TaskStore(tmp_path / "t.json"), FakeAppealLLM()
    g = build_appeals_graph(LocalSectionRetriever(), llm, store=store)
    s = run(g, "Compare the original decision for C-1048 with the new documentation.")
    assert s["outcome"] == "routed" and s["task"]["excluded_reviewers"] == ["u-sam"]
    assert "original_decision_wrong_version" in s["draft"]["flags"]                   # computed in code
    assert s["draft"]["timeline"][0] == {"date": "2025-07-01", "event": "Policy version B21-2025-07 in force from"}
    assert [t["step"] for t in s["trace"]] == ["load_appeal", "guard_input", "resolve_policy", "retrieve", "compare",
                                               "validate", "guard_output", "route_independent"]


def test_untimely_appeal_flag_comes_from_code(tmp_path):
    g = build_appeals_graph(LocalSectionRetriever(), FakeAppealLLM(), store=TaskStore(tmp_path / "t.json"))
    s = run(g, "Review the appeal for C-1031.")
    assert "untimely_appeal" in s["draft"]["flags"]


def test_appeal_replay_and_access(tmp_path):
    store, llm = TaskStore(tmp_path / "t.json"), FakeAppealLLM()
    g = build_appeals_graph(LocalSectionRetriever(), llm, store=store)
    first = run(g, "Review the appeal for C-1016.", request_id="same")
    second = run(g, "Review the appeal for C-1016.", request_id="same")
    assert second["task"]["replayed"] and second["task"]["task_id"] == first["task"]["task_id"] and llm.calls == 1
    assert run(g, "Review the appeal for C-1016.", caller=ANA)["outcome"] == "no_access"
    assert run(g, "Review the appeal for C-1103.", caller=SAM)["outcome"] == "no_access"
    assert llm.calls == 1


def test_appeal_scoring_requires_independence():
    case = {"expected": {"next_action": "route_independent_review", "policy_version": "B21-2025-07",
                         "must_cite": [], "must_not_cite": [], "missing_documents": [], "flags": [],
                         "recommendation_direction": "uphold_for_review", "excluded_reviewer": "u-sam"}}
    state = {"outcome": "routed", "draft": {"applicable_policy_version": "B21-2025-07", "findings": [],
                                            "missing_documents": [], "flags": [], "recommendation": "uphold_for_review"},
             "task": {"excluded_reviewers": []}}
    assert score_case(case, state)["independence"] is False


# --- shared evaluation runner -------------------------------------------------------------

def test_shared_runner_records_errors_without_scoring(tmp_path, monkeypatch, capsys):
    from agent_platform import evaluation

    class Broken:
        def invoke(self, state):
            raise TimeoutError("simulated")

    monkeypatch.setattr(evaluation, "ROOT", tmp_path)
    (tmp_path / "eval").mkdir()
    (tmp_path / "eval" / "dev_cases.jsonl").write_text(
        '{"case_id": "X-1", "agent": "a", "caller": {"user_id": "u-mei"}, "request": "r", "expected": {"next_action": "no_access"}}\n')
    out = evaluation.run_eval(agent="a", split="dev", only="", build=lambda p: Broken(),
                              score=lambda c, s: {"pass": True, "got_action": "x"}, checks=[], results_name="t")
    assert out == {"passed": 0, "scored": 0, "errors": 1}


def test_prompt_shows_section_sign_unescaped(tmp_path):
    seen = {}

    class Spy(FakeAppealLLM):
        def call(self, system, user, tool_name, schema, **kwargs):
            seen["user"] = user
            return super().call(system, user, tool_name, schema, **kwargs)

    run(build_appeals_graph(LocalSectionRetriever(), Spy(), store=TaskStore(tmp_path / "t.json")), "Review the appeal for C-1048.")
    assert "B21-2026-04 §4.2" in seen["user"] and "\\u00a7" not in seen["user"]


def test_schema_failure_problems_are_traced_and_max_tokens_passed(tmp_path):
    seen = {}

    class Truncated(FakeAppealLLM):
        def call(self, system, user, tool_name, schema, max_tokens=1500):
            seen["max_tokens"] = max_tokens
            self.calls += 1
            return {"input": {"appeal_id": "A-2001"}, "usage": {}, "latency_ms": 0, "stop_reason": "max_tokens"}

    s = run(build_appeals_graph(LocalSectionRetriever(), Truncated(), store=TaskStore(tmp_path / "t.json")),
            "Review the appeal for C-1048.")
    assert seen["max_tokens"] == 3000
    validate_steps = [t for t in s["trace"] if t["step"] == "validate"]
    assert validate_steps and all(t["problems"] and t["problems"][0].startswith("schema:") for t in validate_steps)
    assert [t["stop_reason"] for t in s["trace"] if t["step"] == "compare"] == ["max_tokens", "max_tokens"]
    assert s["outcome"] == "escalated"
