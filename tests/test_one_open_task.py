"""Lesson 6B: at most one open review task per claim (found in the Lesson 5C live queue:
9 tasks for C-1048, one per agent run). Same contract for the file store and DynamoDB."""
import pytest

from agent_platform.identity import load_caller
from agent_platform.tools import TaskStore, create_review_task, idempotency_key_for
from tests.test_dynamo_backend import call, good_draft, lambda_module  # noqa: F401  (fixture)

ANA = load_caller("u-ana")


def test_second_request_for_same_claim_returns_the_open_task(tmp_path):
    store = TaskStore(tmp_path / "t.json")
    first = create_review_task(ANA, "C-1048", good_draft(), idempotency_key_for("run-1", "C-1048", ANA), store=store)
    second = create_review_task(ANA, "C-1048", good_draft(), idempotency_key_for("run-2", "C-1048", ANA), store=store)
    assert first["created"] is True and "existing_open_task" not in first
    assert second == {"ok": True, "task_id": first["task_id"], "created": False,
                      "status": "pending_review", "existing_open_task": True}
    assert len(store.all()) == 1  # the lock record is bookkeeping, never a task


def test_replay_still_behaves_as_before(tmp_path):
    store = TaskStore(tmp_path / "t.json")
    key = idempotency_key_for("run-1", "C-1048", ANA)
    a = create_review_task(ANA, "C-1048", good_draft(), key, store=store)
    b = create_review_task(ANA, "C-1048", good_draft(), key, store=store)
    assert b["created"] is False and b["task_id"] == a["task_id"] and "existing_open_task" not in b


def test_different_claims_are_independent(tmp_path):
    store = TaskStore(tmp_path / "t.json")
    a = create_review_task(ANA, "C-1048", good_draft("C-1048"), idempotency_key_for("r", "C-1048", ANA), store=store)
    b = create_review_task(ANA, "C-1060", good_draft("C-1060"), idempotency_key_for("r", "C-1060", ANA), store=store)
    assert a["created"] and b["created"] and a["task_id"] != b["task_id"]


def test_dynamodb_one_open_task_per_claim(lambda_module):  # noqa: F811
    args = dict(claim_id="C-1048", draft=good_draft())
    r1 = call(lambda_module, "create_review_task", "u-ana", idempotency_key="k" * 20, **args)
    r2 = call(lambda_module, "create_review_task", "u-ana", idempotency_key="j" * 20, **args)
    r3 = call(lambda_module, "create_review_task", "u-ana", idempotency_key="k" * 20, **args)  # replay
    assert r1["created"] is True
    assert r2["created"] is False and r2["existing_open_task"] is True and r2["task_id"] == r1["task_id"]
    assert r3["created"] is False and "existing_open_task" not in r3 and r3["task_id"] == r1["task_id"]
    from agent_platform.repository import DynamoTaskStore
    assert [t["task_id"] for t in DynamoTaskStore().all()] == [r1["task_id"]]


# NOTE: no concurrency test here on purpose. moto (the fake DynamoDB) is not thread-safe: an
# 8-thread version crashed inside moto, and passed only because the crashed thread recorded no
# result. Concurrent creation is tested against real DynamoDB in the Lesson 6C load test.
