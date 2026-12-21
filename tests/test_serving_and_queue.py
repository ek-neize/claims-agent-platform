"""Lesson 5C: the serving contract and the review queue."""
import json
from pathlib import Path
from typing import get_args

import pytest

from agent_platform.identity import Caller
from agent_platform.review_queue import list_review_queue
from agent_platform.schemas import Direction
from ml.features import CATEGORICAL, NOT_SERVABLE, feature_names
from ml.serving import SERVICE_TO_CLAIM_TYPE, feature_matrix, raw_row, unscorable_reason, version_starts

ROOT = Path(__file__).resolve().parents[1]
CLAIMS = {p.stem: json.loads(p.read_text()) for p in (ROOT / "data/claims").glob("C-*.json")}


def test_agent_directions_match_the_agent_schema():
    assert CATEGORICAL["agent_direction"] == list(get_args(Direction))


def test_claims_without_service_date_are_flagged_not_guessed():
    missing = [c for c in CLAIMS.values() if not c.get("service_date")]
    assert missing, "the demo data has claims with no service date"
    for c in missing:
        assert unscorable_reason(c) == "missing_service_date"
        with pytest.raises(ValueError, match="cannot be scored"):
            raw_row(c, {"recommendation_direction": "pend_for_documents"}, version_starts())


def test_every_claim_service_type_maps_to_a_trained_claim_type():
    for claim in CLAIMS.values():
        assert SERVICE_TO_CLAIM_TYPE[claim["service_type"]] in CATEGORICAL["claim_type"]


def test_model_uses_no_feature_the_platform_cannot_supply():
    names = set(feature_names())
    assert not any(n == f or n.startswith(f + "=") for n in names for f in NOT_SERVABLE)


def test_serving_matrix_matches_training_columns():
    draft = {"missing_documents": ["physician_referral"], "flags": [], "recommendation_direction": "pend_for_documents"}
    scorable = [c for c in CLAIMS.values() if unscorable_reason(c) is None]
    X = feature_matrix([(c, draft) for c in scorable])
    assert list(X.columns) == feature_names() and len(X) == len(scorable) >= 25
    assert (X["n_missing_required"] == 1).all() and (X["agent_direction=pend_for_documents"] == 1).all()


class FakeStore:
    def __init__(self, tasks):
        self.tasks = tasks

    def all(self):
        return list(self.tasks)


class FakeRepo:
    def get_claim(self, claim_id):
        return {"C-0001": {"assigned_queue": "Q-EAST"}, "C-0002": {"assigned_queue": "Q-EAST"},
                "C-0003": {"assigned_queue": "Q-EAST"}, "C-0009": {"assigned_queue": "Q-WEST"}}.get(claim_id)


TASKS = [
    {"task_id": "T-a", "claim_id": "C-0001", "created_at": "2026-12-01T10:00:00+00:00", "status": "pending_review",
     "rework_score": 0.12, "rework_model": "claims-rework-score/2", "draft": {"rationale": "secret text"}},
    {"task_id": "T-b", "claim_id": "C-0002", "created_at": "2026-12-01T11:00:00+00:00", "status": "pending_review",
     "rework_score": 0.61, "rework_model": "claims-rework-score/2"},
    {"task_id": "T-c", "claim_id": "C-0003", "created_at": "2026-12-01T09:00:00+00:00", "status": "pending_review"},
    {"task_id": "T-d", "claim_id": "C-0009", "created_at": "2026-12-01T08:00:00+00:00", "status": "pending_review",
     "rework_score": 0.99},
    {"task_id": "T-f", "claim_id": "C-0003", "created_at": "2026-12-01T12:00:00+00:00", "status": "pending_review",
     "rework_unscorable": "missing_service_date"},
    {"task_id": "T-e", "claim_id": "C-0001", "created_at": "2026-12-01T07:00:00+00:00",
     "status": "pending_independent_review", "rework_score": 0.95},
]


def test_queue_orders_by_score_then_unscored_by_arrival():
    sam = Caller("u-sam", "claims_reviewer", ("Q-EAST",))
    r = list_review_queue(sam, store=FakeStore(TASKS), repo=FakeRepo())
    # flagged first, then by score, then never-scored by arrival; Q-WEST and appeal tasks excluded
    assert [i["task_id"] for i in r["queue"]] == ["T-f", "T-b", "T-a", "T-c"]
    assert [i["order_basis"] for i in r["queue"]] == \
        ["missing_data:missing_service_date", "rework_score", "rework_score", "arrival_time"]


def test_queue_returns_no_case_content():
    sam = Caller("u-sam", "claims_reviewer", ("Q-EAST",))
    text = json.dumps(list_review_queue(sam, store=FakeStore(TASKS), repo=FakeRepo()))
    assert "secret text" not in text and "draft" not in text


@pytest.mark.parametrize("caller", [Caller("u-ana", "claims_analyst", ("Q-EAST",)), None])
def test_non_reviewers_get_the_not_found_answer(caller):
    assert list_review_queue(caller, store=FakeStore(TASKS), repo=FakeRepo()) == \
        {"ok": False, "error": "not_found_or_not_authorized"}
