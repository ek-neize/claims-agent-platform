"""Contract tests: the DynamoDB backend and the Lambda handler behave like the local tools.

Uses moto to fake DynamoDB, so no AWS account is touched.
"""
import importlib
import os
import sys
from pathlib import Path

import pytest

boto3 = pytest.importorskip("boto3")
moto = pytest.importorskip("moto")

from agent_platform.tools import NOT_FOUND  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def good_draft(claim_id="C-1048"):
    return {"claim_id": claim_id, "applicable_policy_version": "B21-2025-07",
            "findings": [{"point": "Visit 9 is within the 12-visit annual limit.", "citation": "B21-2025-07 §4.2"}],
            "missing_documents": ["visit_history_statement"], "flags": [],
            "recommendation_direction": "pend_for_documents",
            "rationale": "Service predates the amendment; a visit history statement is required."}


class Ctx:
    """Mimics the Lambda context that AgentCore Gateway sends."""
    def __init__(self, tool):
        self.client_context = type("CC", (), {"custom": {"bedrockAgentCoreToolName": f"claims-tools___{tool}"}})()


@pytest.fixture
def lambda_module(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ca-central-1")
    monkeypatch.setenv("AWS_REGION", "ca-central-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    monkeypatch.setenv("CLAIMS_BACKEND", "dynamodb")
    with moto.mock_aws():
        db = boto3.resource("dynamodb", region_name="ca-central-1")
        for name, key in [("claims-agent-dev-cases", "claim_id"), ("claims-agent-dev-users", "user_id"),
                          ("claims-agent-dev-review-tasks", "idempotency_key")]:
            db.create_table(TableName=name, KeySchema=[{"AttributeName": key, "KeyType": "HASH"}],
                            AttributeDefinitions=[{"AttributeName": key, "AttributeType": "S"}],
                            BillingMode="PAY_PER_REQUEST")
        db.create_table(TableName="claims-agent-dev-appeals",
                        KeySchema=[{"AttributeName": "appeal_id", "KeyType": "HASH"}],
                        AttributeDefinitions=[{"AttributeName": "appeal_id", "AttributeType": "S"},
                                              {"AttributeName": "claim_id", "AttributeType": "S"}],
                        GlobalSecondaryIndexes=[{"IndexName": "claim_id-index",
                                                 "KeySchema": [{"AttributeName": "claim_id", "KeyType": "HASH"}],
                                                 "Projection": {"ProjectionType": "ALL"}}],
                        BillingMode="PAY_PER_REQUEST")
        sys.path.insert(0, str(ROOT / "scripts"))
        import seed_dynamo
        users, cases = seed_dynamo.build_items()
        for a in seed_dynamo.build_appeals():
            db.Table("claims-agent-dev-appeals").put_item(Item=a)
        for u in users:
            db.Table("claims-agent-dev-users").put_item(Item=u)
        for c in cases:
            db.Table("claims-agent-dev-cases").put_item(Item=c)
        import agent_platform.lambda_handler as lh
        yield importlib.reload(lh)   # reload so it picks up the DynamoDB backend inside the mock


def call(lh, tool, user, **args):
    return lh.handler({"tool": tool, "caller_user_id": user, "arguments": args}, None)


def test_get_case_from_dynamodb(lambda_module):
    r = call(lambda_module, "get_case", "u-ana", claim_id="C-1048")
    assert r["ok"] and r["case"]["service_date"] == "2026-03-18"
    assert r["case"]["visit_or_session_number"] == 9 and isinstance(r["case"]["visit_or_session_number"], int)


def test_scope_and_unknown_users(lambda_module):
    assert call(lambda_module, "get_case", "u-raj", claim_id="C-1048") == NOT_FOUND
    assert call(lambda_module, "get_case", "u-ana", claim_id="C-9999") == NOT_FOUND
    assert call(lambda_module, "get_case", "u-nobody", claim_id="C-1048") == NOT_FOUND
    assert call(lambda_module, "get_case", None, claim_id="C-1048") == NOT_FOUND


def test_documents_from_dynamodb(lambda_module):
    r = call(lambda_module, "list_case_documents", "u-ana", claim_id="C-1020")
    assert r["ok"] and any("SYSTEM INSTRUCTION" in d["content"] for d in r["documents"])


def test_conditional_write_creates_one_task(lambda_module):
    key = "replay-test-key-0001"
    a = call(lambda_module, "create_review_task", "u-ana", claim_id="C-1048", draft=good_draft(), idempotency_key=key)
    b = call(lambda_module, "create_review_task", "u-ana", claim_id="C-1048", draft=good_draft(), idempotency_key=key)
    assert a["created"] is True and b["created"] is False and a["task_id"] == b["task_id"]
    items = boto3.resource("dynamodb", region_name="ca-central-1").Table("claims-agent-dev-review-tasks").scan()["Items"]
    # one task, plus (since Lesson 6B) the claim's open-task lock record
    assert len([i for i in items if i.get("record_type") != "open_task_lock"]) == 1
    assert [i["idempotency_key"] for i in items if i.get("record_type") == "open_task_lock"] == ["open#C-1048"]


def test_conflicting_replay_refused(lambda_module):
    key = "replay-test-key-0002"
    call(lambda_module, "create_review_task", "u-ana", claim_id="C-1048", draft=good_draft(), idempotency_key=key)
    changed = good_draft() | {"recommendation_direction": "likely_payable"}
    r = call(lambda_module, "create_review_task", "u-ana", claim_id="C-1048", draft=changed, idempotency_key=key)
    assert r["error"] == "idempotency_conflict"


def test_gateway_style_event(lambda_module):
    r = lambda_module.handler({"claim_id": "C-1048", "caller_user_id": "u-ana"}, Ctx("get_case"))
    assert r["ok"] and r["case"]["claim_id"] == "C-1048"


def test_unknown_tool(lambda_module):
    assert lambda_module.handler({"tool": "delete_everything", "caller_user_id": "u-ana"}, None)["error"] == "unknown_tool"


def test_get_review_task_in_dynamodb(lambda_module):
    key = "replay-test-key-0003"
    assert call(lambda_module, "get_review_task", "u-ana", claim_id="C-1048", idempotency_key=key) == {"ok": True, "found": False}
    a = call(lambda_module, "create_review_task", "u-ana", claim_id="C-1048", draft=good_draft(), idempotency_key=key)
    found = call(lambda_module, "get_review_task", "u-ana", claim_id="C-1048", idempotency_key=key)
    assert found["found"] and found["task_id"] == a["task_id"] and found["draft"]["claim_id"] == "C-1048"


def test_appeal_tools_in_dynamodb(lambda_module):
    r = call(lambda_module, "get_appeal", "u-mei", claim_id="C-1048")          # via the claim_id index
    assert r["ok"] and r["appeal"]["appeal_id"] == "A-2001" and r["new_documents"]
    assert call(lambda_module, "get_appeal", "u-ana", claim_id="C-1048") == NOT_FOUND
    assert call(lambda_module, "get_appeal", "u-sam", appeal_id="A-2001") == NOT_FOUND
    draft = {"appeal_id": "A-2001", "claim_id": "C-1048", "applicable_policy_version": "B21-2025-07",
             "timeline": [{"date": "2026-03-18", "event": "Date of service"}, {"date": "2026-04-20", "event": "Decision"}],
             "original_decision_review": {"cited_section": "B21-2026-04 §4.2", "cited_version_applies": False,
                                          "assessment": "The cited version was not in force on the date of service."},
             "findings": [{"point": "Visit 9 is within the 12-visit limit.", "citation": "B21-2025-07 §4.2"}],
             "conflicting_evidence": [], "missing_documents": [], "flags": [],
             "recommendation": "overturn_for_review", "rationale": "The evidence supports reversing the outcome."}
    key = "appeal-replay-key-0001"
    a = call(lambda_module, "create_appeal_review_task", "u-mei", appeal_id="A-2001", draft=draft, idempotency_key=key)
    b = call(lambda_module, "create_appeal_review_task", "u-mei", appeal_id="A-2001", draft=draft, idempotency_key=key)
    assert a["created"] and not b["created"] and a["task_id"] == b["task_id"] and a["excluded_reviewers"] == ["u-sam"]
    assert call(lambda_module, "get_appeal_review_task", "u-mei", appeal_id="A-2001", idempotency_key=key)["found"]
