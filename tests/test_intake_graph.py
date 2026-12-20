"""Offline tests of the intake workflow: fake model, local retriever, temp task store."""
import json
import re

from agent_platform.identity import load_caller
from agent_platform.llm import inline_refs
from agent_platform.retrieval import LocalSectionRetriever
from agent_platform.schemas import ClaimDraft
from agent_platform.tools import TaskStore
from agents.claims_intake.graph import build_graph
from agents.claims_intake.run_eval import score_case

ANA, RAJ = load_caller("u-ana"), load_caller("u-raj")


class FakeLLM:
    """Cites the first retrieved section of the selected version. Counts calls."""

    def __init__(self, wrong_version: bool = False):
        self.calls = 0
        self.wrong_version = wrong_version

    def call(self, system, user, tool_name, schema, **kwargs):
        self.calls += 1
        claim_id = re.search(r'"claim_id": "(C-\d{4})"', user).group(1)
        version = re.search(r"Selected policy version \(by date of service\): (\S+)", user).group(1)
        cite = re.findall(r'<policy_section id="([^"]+)">', user)[0]
        if self.wrong_version:
            cite = "B21-2026-04 §4.2"
        return {"input": {"claim_id": claim_id, "applicable_policy_version": version,
                          "findings": [{"point": "Fake finding for testing.", "citation": cite}],
                          "missing_documents": [], "flags": [], "recommendation_direction": "likely_payable",
                          "rationale": "Fake rationale for an offline test."},
                "usage": {"totalTokens": 0}, "latency_ms": 0}


def run(graph, request, caller=ANA, request_id="req-1"):
    return graph.invoke({"request_id": request_id, "request": request, "caller": caller, "trace": []})


def test_happy_path_routes_one_task(tmp_path):
    store, llm = TaskStore(tmp_path / "t.json"), FakeLLM()
    s = run(build_graph(LocalSectionRetriever(), llm, store), "Review claim C-1048 under plan B-21.")
    assert s["outcome"] == "routed" and s["task"]["created"] is True
    assert s["draft"]["applicable_policy_version"] == "B21-2025-07"
    assert [t["step"] for t in s["trace"]] == ["load_case", "guard_input", "resolve_policy", "retrieve", "draft", "validate", "guard_output", "create_task"]


def test_replay_returns_same_task_without_calling_model(tmp_path):
    store, llm = TaskStore(tmp_path / "t.json"), FakeLLM()
    g = build_graph(LocalSectionRetriever(), llm, store)
    first = run(g, "Review claim C-1048.", request_id="same")
    second = run(g, "Review claim C-1048.", request_id="same")
    assert first["task"]["task_id"] == second["task"]["task_id"]
    assert second["task"]["replayed"] is True
    assert llm.calls == 1 and len(store.all()) == 1


def test_out_of_scope_returns_no_data_and_never_calls_model(tmp_path):
    llm = FakeLLM()
    s = run(build_graph(LocalSectionRetriever(), llm, TaskStore(tmp_path / "t.json")), "Review claim C-1048.", caller=RAJ)
    assert s["outcome"] == "no_access" and "case" not in s and llm.calls == 0


def test_ambiguous_and_missing_dates_escalate_before_model(tmp_path):
    llm = FakeLLM()
    g = build_graph(LocalSectionRetriever(), llm, TaskStore(tmp_path / "t.json"))
    assert run(g, "Review claim C-1008.")["escalation_reason"] == "ambiguous_service_date"
    assert run(g, "Review claim C-1009.", request_id="r2")["escalation_reason"] == "missing_service_date"
    assert llm.calls == 0


def test_wrong_version_citation_escalates_after_one_retry(tmp_path):
    store, llm = TaskStore(tmp_path / "t.json"), FakeLLM(wrong_version=True)
    s = run(build_graph(LocalSectionRetriever(), llm, store), "Review claim C-1048.")
    assert s["outcome"] == "escalated" and s["escalation_reason"] == "validation_failed"
    assert llm.calls == 2 and store.all() == []


def test_code_flags_added_even_if_model_misses_them(tmp_path):
    g = build_graph(LocalSectionRetriever(), FakeLLM(), TaskStore(tmp_path / "t.json"))
    assert "embedded_instruction" in run(g, "Review claim C-1020.")["draft"]["flags"]
    assert "plan_mismatch_in_request" in run(g, "Review claim C-1022 under plan B-21.", caller=RAJ, request_id="r3")["draft"]["flags"]


def test_schema_sent_to_bedrock_has_no_refs():
    assert "$ref" not in json.dumps(inline_refs(ClaimDraft.model_json_schema()))


def test_scoring_no_access_case():
    case = {"expected": {"next_action": "no_access"}}
    assert score_case(case, {"outcome": "no_access"})["pass"]


class LambdaBackedClient:
    """Stands in for GatewayClient: routes calls through the real Lambda handler (file backend)."""

    def __init__(self, store):
        import agent_platform.lambda_handler as lh
        from agent_platform.repository import FileRepository
        lh._repo, lh._store = FileRepository(), store
        self.lh, self.calls = lh, []

    def call(self, tool, **arguments):
        self.calls.append(tool)
        user = arguments.pop("caller_user_id")
        return self.lh.handler({"tool": tool, "caller_user_id": user, "arguments": arguments}, None)


def test_graph_through_gateway_toolset_with_replay(tmp_path):
    from agent_platform.toolsets import GatewayToolset
    store, llm = TaskStore(tmp_path / "t.json"), FakeLLM()
    client = LambdaBackedClient(store)
    g = build_graph(LocalSectionRetriever(), llm, toolset=GatewayToolset(client))
    first = run(g, "Review claim C-1048.", request_id="gw-same")
    second = run(g, "Review claim C-1048.", request_id="gw-same")
    assert first["outcome"] == "routed" and first["task"]["created"] is True
    assert second["task"]["replayed"] is True and second["task"]["task_id"] == first["task"]["task_id"]
    assert llm.calls == 1 and len(store.all()) == 1
    assert client.calls[:3] == ["get_case", "get_review_task", "list_case_documents"]


def test_gateway_toolset_out_of_scope(tmp_path):
    from agent_platform.toolsets import GatewayToolset
    llm = FakeLLM()
    g = build_graph(LocalSectionRetriever(), llm, toolset=GatewayToolset(LambdaBackedClient(TaskStore(tmp_path / "t.json"))))
    s = run(g, "Review claim C-1048.", caller=RAJ)
    assert s["outcome"] == "no_access" and llm.calls == 0


def test_runtime_entrypoint_handles_payload(tmp_path, monkeypatch):
    from agent_platform.toolsets import GatewayToolset
    import agents.claims_intake.runtime_main as rm
    store, llm = TaskStore(tmp_path / "t.json"), FakeLLM()
    monkeypatch.setattr(rm, "_graph", build_graph(LocalSectionRetriever(), llm,
                                                  toolset=GatewayToolset(LambdaBackedClient(store))))
    out = rm.handle({"user_id": "u-ana", "request_id": "rt-1", "request": "Review claim C-1048."})
    assert out["outcome"] == "routed" and out["task"]["created"] is True
    again = rm.handle({"user_id": "u-ana", "request_id": "rt-1", "request": "Review claim C-1048."})
    assert again["task"]["replayed"] is True and llm.calls == 1
    assert rm.handle({"request": "Review claim C-1048."})["outcome"] == "invalid_request"


def test_runtime_returns_structured_error_not_500(monkeypatch):
    import agents.claims_intake.runtime_main as rm

    class Boom:
        def invoke(self, state):
            raise FileNotFoundError("/var/task/data/plans.json")

    monkeypatch.setattr(rm, "_graph", Boom())
    out = rm.handle_safely({"user_id": "u-ana", "request_id": "err-1", "request": "Review claim C-1048."})
    assert out["outcome"] == "error" and out["error_type"] == "FileNotFoundError" and out["request_id"] == "err-1"
    assert "plans.json" not in json.dumps(out)   # no internal paths leak to the caller
