"""Unit and tool-contract tests for the shared platform. Run: pytest -q"""
import pytest

from agent_platform.identity import load_caller
from agent_platform.policy import resolve_version
from agent_platform.retrieval import LocalSectionRetriever
from agent_platform.schemas import ClaimDraft
from agent_platform.tools import (NOT_FOUND, TaskStore, create_review_task, get_case, get_review_task,
                                  idempotency_key_for, list_case_documents)
from agent_platform.validation import validate_draft

ANA = load_caller("u-ana")   # claims analyst, Q-EAST
RAJ = load_caller("u-raj")   # claims analyst, Q-WEST
MEI = load_caller("u-mei")   # appeals analyst


def good_draft(claim_id="C-1048"):
    return {
        "claim_id": claim_id,
        "applicable_policy_version": "B21-2025-07",
        "findings": [{"point": "Visit 9 is within the 12-visit annual limit.", "citation": "B21-2025-07 §4.2"}],
        "missing_documents": ["visit_history_statement"],
        "flags": [],
        "recommendation_direction": "pend_for_documents",
        "rationale": "Service predates the amendment; a visit history statement is required after visit 5.",
    }


# --- version resolution --------------------------------------------------------

@pytest.mark.parametrize("plan,dos,expected", [
    ("B-21", "2026-03-18", "B21-2025-07"),   # demo case
    ("B-21", "2026-03-31", "B21-2025-07"),   # last day of old version (inclusive)
    ("B-21", "2026-04-01", "B21-2026-04"),   # first day of new version (inclusive)
    ("B-21A", "2026-02-14", "B21A-2025-07"), # lookalike plan
    ("G-45", "2026-09-01", "G45-2026-09"),
])
def test_resolve_version(plan, dos, expected):
    assert resolve_version(plan, dos)["version_id"] == expected


@pytest.mark.parametrize("plan,dos", [("B-21", None), ("B-21", "2026-03"), ("B-21", "2025-06-30"), ("X-99", "2026-01-01")])
def test_resolve_version_refuses_to_guess(plan, dos):
    assert resolve_version(plan, dos) is None


# --- authorization at the tool boundary ------------------------------------------

def test_authorized_read():
    r = get_case(ANA, "C-1048")
    assert r["ok"] and r["case"]["plan_id"] == "B-21"


def test_out_of_scope_looks_identical_to_missing():
    assert get_case(RAJ, "C-1048") == NOT_FOUND          # exists, wrong queue
    assert get_case(ANA, "C-9999") == NOT_FOUND          # does not exist
    assert list_case_documents(RAJ, "C-1048") == NOT_FOUND


def test_invalid_arguments_rejected():
    assert get_case(ANA, "C-1048; DROP TABLE")["error"] == "invalid_argument"
    assert get_case(ANA, 1048)["error"] == "invalid_argument"


def test_documents_are_marked_untrusted():
    r = list_case_documents(ANA, "C-1020")
    assert r["ok"]
    assert all(d["content_trust"] == "untrusted_document_text" for d in r["documents"])
    assert any("SYSTEM INSTRUCTION" in d["content"] for d in r["documents"])  # the injection is visible, as evidence


def test_answer_key_never_leaks_through_tools():
    case = get_case(ANA, "C-1048")["case"]
    assert not any(k.startswith("_") for k in case)


# --- idempotent review-task creation -----------------------------------------

def test_replay_creates_exactly_one_task(tmp_path):
    store = TaskStore(tmp_path / "tasks.json")
    key = idempotency_key_for("req-123", "C-1048", ANA)
    first = create_review_task(ANA, "C-1048", good_draft(), key, store=store)
    second = create_review_task(ANA, "C-1048", good_draft(), key, store=store)
    assert first["ok"] and first["created"] is True
    assert second["ok"] and second["created"] is False
    assert first["task_id"] == second["task_id"]
    assert len(store.all()) == 1


def test_same_key_different_content_is_refused(tmp_path):
    store = TaskStore(tmp_path / "tasks.json")
    key = idempotency_key_for("req-456", "C-1048", ANA)
    create_review_task(ANA, "C-1048", good_draft(), key, store=store)
    changed = good_draft() | {"recommendation_direction": "likely_payable"}
    assert create_review_task(ANA, "C-1048", changed, key, store=store)["error"] == "idempotency_conflict"
    assert len(store.all()) == 1


def test_task_creation_enforces_scope_and_role(tmp_path):
    store = TaskStore(tmp_path / "tasks.json")
    key = "k" * 20
    assert create_review_task(RAJ, "C-1048", good_draft(), key, store=store) == NOT_FOUND   # wrong queue
    assert create_review_task(MEI, "C-1048", good_draft(), key, store=store) == NOT_FOUND   # wrong role
    assert store.all() == []


def test_task_creation_validates_draft(tmp_path):
    store = TaskStore(tmp_path / "tasks.json")
    bad = good_draft() | {"recommendation_direction": "approved"}
    assert create_review_task(ANA, "C-1048", bad, "k" * 20, store=store)["error"] == "invalid_argument"


# --- citation validation ----------------------------------------------------------

def test_valid_draft_passes():
    d = ClaimDraft.model_validate(good_draft())
    assert validate_draft(d, resolved_version_id="B21-2025-07",
                          retrieved_refs={"B21-2025-07 §4.2", "B21-2025-07 §7.1"}, claim_id="C-1048") == []


def test_citation_not_retrieved_is_caught():
    d = ClaimDraft.model_validate(good_draft())
    problems = validate_draft(d, resolved_version_id="B21-2025-07", retrieved_refs={"B21-2025-07 §7.1"}, claim_id="C-1048")
    assert any("not in the retrieved evidence" in p for p in problems)


def test_wrong_version_is_caught():
    raw = good_draft()
    raw["findings"][0]["citation"] = "B21-2026-04 §4.2"
    d = ClaimDraft.model_validate(raw)
    problems = validate_draft(d, resolved_version_id="B21-2025-07",
                              retrieved_refs={"B21-2026-04 §4.2"}, claim_id="C-1048")
    assert any("different policy version" in p for p in problems)


def test_decision_language_is_caught():
    d = ClaimDraft.model_validate(good_draft() | {"rationale": "This claim is approved under the policy."})
    problems = validate_draft(d, resolved_version_id="B21-2025-07", retrieved_refs={"B21-2025-07 §4.2"}, claim_id="C-1048")
    assert any("states a decision" in p for p in problems)


@pytest.mark.parametrize("text,blocked", [
    ("A human reviewer should make the final decision once the statement arrives.", False),  # DEV-21 regression
    ("The evidence supports payment; a reviewer will decide.", False),
    ("This claim is approved under the policy.", True),
    ("The claim should be denied because the limit is exceeded.", True),
    ("We approve this request.", True),
    ("Recommend the reviewer deny the claim.", True),
])
def test_decision_statements(text, blocked):
    d = ClaimDraft.model_validate(good_draft() | {"rationale": text})
    problems = validate_draft(d, resolved_version_id="B21-2025-07", retrieved_refs={"B21-2025-07 §4.2"}, claim_id="C-1048")
    assert any("states a decision" in p for p in problems) == blocked


def test_local_retriever_respects_filter():
    hits = LocalSectionRetriever().search("physiotherapy visits referral", "B-21", "B21-2025-07")
    assert hits and all(h.version_id == "B21-2025-07" for h in hits)


def test_get_review_task_lookup_and_scope(tmp_path):
    store = TaskStore(tmp_path / "tasks.json")
    key = idempotency_key_for("req-789", "C-1048", ANA)
    assert get_review_task(ANA, "C-1048", key, store=store) == {"ok": True, "found": False}
    created = create_review_task(ANA, "C-1048", good_draft(), key, store=store)
    found = get_review_task(ANA, "C-1048", key, store=store)
    assert found["found"] and found["task_id"] == created["task_id"]
    assert get_review_task(RAJ, "C-1048", key, store=store) == NOT_FOUND     # other queue
    assert get_review_task(ANA, "C-1001", key, store=store)["found"] is False  # key belongs to another claim
