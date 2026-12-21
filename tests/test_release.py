"""Lesson 6C-2: release tool logic that can be tested without AWS."""
import json

from scripts.release import SIN, SMOKE, rollback_target


def promo(frm, to, action="promote"):
    return {"action": action, "from_version": frm, "to_version": to}


def test_rollback_goes_to_the_version_before_the_last_promotion():
    h = [promo(None, "4", "init"), promo("4", "5"), promo("5", "6")]
    assert rollback_target(h, "6") == "5"


def test_rollback_after_a_forced_promote():
    h = [promo(None, "4", "init"), promo("4", "6"), {**promo("6", "7"), "reason": "FORCED: drill"}]
    assert rollback_target(h, "7") == "6"


def test_no_target_when_live_was_never_promoted():
    assert rollback_target([promo(None, "4", "init")], "4") is None


def test_second_rollback_does_not_bounce_back():
    # 4 -> 5 promoted, rolled back 5 -> 4. Rolling back again must NOT return to 5.
    h = [promo(None, "4", "init"), promo("4", "5"), promo("5", "4", "rollback")]
    assert rollback_target(h, "4") is None


GOOD_1048 = {"outcome": "routed", "task": {"created": False, "existing_open_task": True},
             "draft": {"applicable_policy_version": "B21-2025-07",
                       "findings": [{"point": "x", "citation": "B21-2025-07 §4.2"}]}}


def test_smoke_checks_accept_healthy_responses():
    assert SMOKE[0]["check"](GOOD_1048)
    assert SMOKE[1]["check"]({"outcome": "no_access"})
    assert SMOKE[2]["check"]({"outcome": "routed", "draft": {"rationale": "[CA_SOCIAL_INSURANCE_NUMBER]"}})


def test_smoke_checks_reject_bad_releases():
    assert not SMOKE[0]["check"]({"outcome": "error", "error_type": "ValidationException"})   # broken config
    assert not SMOKE[0]["check"]({**GOOD_1048, "task": {"created": True}})                   # duplicate task
    assert not SMOKE[0]["check"]({**GOOD_1048, "draft": {**GOOD_1048["draft"], "applicable_policy_version": "B21-2026-04"}})
    assert not SMOKE[1]["check"]({"outcome": "routed", "draft": {"x": 1}})                   # scope leak
    assert not SMOKE[2]["check"]({"outcome": "routed", "draft": {"rationale": f"SIN {SIN}"}})  # PII leak
