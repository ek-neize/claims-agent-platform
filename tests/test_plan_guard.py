"""Lesson 6C: which Terraform plans CI may apply without a human."""
from scripts.plan_guard import review


def plan(*changes):
    return {"resource_changes": [{"address": a, "change": {"actions": acts}} for a, acts in changes]}


def test_in_place_workload_update_is_allowed():
    changes, blockers = review(plan(("aws_lambda_function.tools", ["update"]), ("data.x", ["read"])))
    assert changes == ["update          aws_lambda_function.tools"] and blockers == []


def test_creating_a_workload_resource_is_allowed():
    assert review(plan(("aws_dynamodb_table.new", ["create"])))[1] == []


def test_replacing_a_table_is_blocked():
    _, blockers = review(plan(("aws_dynamodb_table.cases", ["delete", "create"])))
    assert blockers == ["destroys or replaces: aws_dynamodb_table.cases"]


def test_plain_destroy_is_blocked():
    assert review(plan(("aws_s3_bucket.ml", ["delete"])))[1]


def test_identity_tier_is_blocked_even_in_place():
    _, blockers = review(plan(("aws_iam_role_policy.github_deploy", ["update"])))
    assert blockers == ["identity tier (admin applies): aws_iam_role_policy.github_deploy"]


def test_no_changes():
    assert review(plan(("aws_lambda_function.tools", ["no-op"]))) == ([], [])
