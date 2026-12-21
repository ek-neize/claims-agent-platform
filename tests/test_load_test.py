"""Lesson 6C-3: the load-test script's draft is a valid tool input, and its statistics are right."""
from scripts.load_test import RACE_CLAIM, percentile, race_draft
from tests.test_dynamo_backend import call, lambda_module  # noqa: F401  (fixture)


def test_percentile_nearest_rank():
    assert percentile([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 50) == 5
    assert percentile([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 95) == 10
    assert percentile([7], 95) == 7


def test_race_payload_is_accepted_by_the_real_handler(lambda_module):  # noqa: F811
    keys = ["loadtest-1-00-aaaaaaaaaaaa", "loadtest-1-01-bbbbbbbbbbbb"]
    a = call(lambda_module, "create_review_task", "u-ana", claim_id=RACE_CLAIM, idempotency_key=keys[0], draft=race_draft())
    b = call(lambda_module, "create_review_task", "u-ana", claim_id=RACE_CLAIM, idempotency_key=keys[1], draft=race_draft())
    assert a["ok"] and a["created"] is True
    assert b["ok"] and b["created"] is False and b["task_id"] == a["task_id"]
