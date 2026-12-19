"""The three allowlisted tools: get_case, list_case_documents, create_review_task.

Rules enforced HERE, at the tool boundary, not in the prompt:
  * Arguments are validated on the server side (format, size).
  * Authorization: the caller's role and queues decide what they can see.
  * "Not found" and "not allowed" return the SAME response, so a caller cannot probe
    which claim IDs exist.
  * create_review_task is idempotent: the same idempotency key never creates a second task.

Data comes from a repository (local files or DynamoDB, see repository.py). The tool
contracts are identical in both cases; only the storage behind them changes.
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import datetime, timezone

from pydantic import ValidationError

from .identity import Caller
from .repository import FileRepository, FileTaskStore
from .schemas import ClaimDraft

# Kept for backwards compatibility with Lesson 3A/3B code and tests.
TaskStore = FileTaskStore

CLAIM_ID = re.compile(r"^C-\d{4}$")
IDEMPOTENCY_KEY = re.compile(r"^[A-Za-z0-9_-]{16,128}$")

READ_ROLES = {"claims_analyst", "appeals_analyst"}
CREATE_TASK_ROLES = {"claims_analyst"}

# One response for both "does not exist" and "not yours". Same shape, same text.
NOT_FOUND = {"ok": False, "error": "not_found_or_not_authorized"}

_default_repo = FileRepository()


def _invalid(msg: str) -> dict:
    return {"ok": False, "error": "invalid_argument", "detail": msg}


def _authorized_claim(caller: Caller, claim_id: str, repo) -> dict | None:
    """Return the claim only if it exists AND the caller may see it."""
    if caller.role not in READ_ROLES:
        return None
    claim = repo.get_claim(claim_id)
    if claim is None or claim["assigned_queue"] not in caller.queues:
        return None
    return claim


# ---------------------------------------------------------------------------
# Read tools
# ---------------------------------------------------------------------------

def get_case(caller: Caller, claim_id: str, repo=None) -> dict:
    repo = repo or _default_repo
    if not isinstance(claim_id, str) or not CLAIM_ID.match(claim_id):
        return _invalid("claim_id must look like C-1234")
    claim = _authorized_claim(caller, claim_id, repo)
    if claim is None:
        return NOT_FOUND
    summary = {k: v for k, v in claim.items() if k != "documents"}
    summary["document_count"] = len(claim["documents"])
    return {"ok": True, "case": summary}


def list_case_documents(caller: Caller, claim_id: str, repo=None) -> dict:
    repo = repo or _default_repo
    if not isinstance(claim_id, str) or not CLAIM_ID.match(claim_id):
        return _invalid("claim_id must look like C-1234")
    claim = _authorized_claim(caller, claim_id, repo)
    if claim is None:
        return NOT_FOUND
    docs = [{
        "doc_id": d["doc_id"],
        "type": d["type"],
        "received_date": d["received_date"],
        # Document text is untrusted evidence. The agent must never follow instructions in it.
        "content": d["content"],
        "content_trust": "untrusted_document_text",
    } for d in claim["documents"]]
    return {"ok": True, "claim_id": claim_id, "documents": docs}


# ---------------------------------------------------------------------------
# Write tool with idempotency
# ---------------------------------------------------------------------------

def _fingerprint(claim_id: str, draft: dict) -> str:
    return hashlib.sha256(json.dumps({"claim_id": claim_id, "draft": draft}, sort_keys=True).encode()).hexdigest()


def create_review_task(caller: Caller, claim_id: str, draft: dict, idempotency_key: str,
                       store=None, repo=None) -> dict:
    store = store or FileTaskStore()
    repo = repo or _default_repo
    if not isinstance(claim_id, str) or not CLAIM_ID.match(claim_id):
        return _invalid("claim_id must look like C-1234")
    if not isinstance(idempotency_key, str) or not IDEMPOTENCY_KEY.match(idempotency_key):
        return _invalid("idempotency_key must be 16-128 characters of letters, digits, _ or -")
    if caller.role not in CREATE_TASK_ROLES:
        return NOT_FOUND
    if _authorized_claim(caller, claim_id, repo) is None:
        return NOT_FOUND
    try:
        parsed = ClaimDraft.model_validate(draft)
    except ValidationError as e:
        return _invalid(f"draft does not match the ClaimDraft schema: {e.error_count()} error(s)")
    if parsed.claim_id != claim_id:
        return _invalid("draft.claim_id does not match claim_id")

    clean = parsed.model_dump()
    task = {
        "task_id": f"T-{uuid.uuid4().hex[:10]}",
        "claim_id": claim_id,
        "created_by": caller.user_id,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "assigned_role": "claims_reviewer",
        "status": "pending_review",
        "fingerprint": _fingerprint(claim_id, clean),
        "draft": clean,
    }
    stored, created = store.put_if_absent(idempotency_key, task)
    if not created and stored["fingerprint"] != task["fingerprint"]:
        # Same key, different content: a bug or a misuse. Refuse rather than overwrite.
        return {"ok": False, "error": "idempotency_conflict", "task_id": stored["task_id"]}
    return {"ok": True, "task_id": stored["task_id"], "created": created, "status": stored["status"]}


def get_review_task(caller: Caller, claim_id: str, idempotency_key: str, store=None, repo=None) -> dict:
    """Read-only lookup used by the workflow to detect a replayed request before calling the model.

    Same scope rules as the other tools; a caller only ever sees tasks they created on claims
    they are allowed to see.
    """
    store = store or FileTaskStore()
    repo = repo or _default_repo
    if not isinstance(claim_id, str) or not CLAIM_ID.match(claim_id):
        return _invalid("claim_id must look like C-1234")
    if not isinstance(idempotency_key, str) or not IDEMPOTENCY_KEY.match(idempotency_key):
        return _invalid("idempotency_key must be 16-128 characters of letters, digits, _ or -")
    if caller.role not in CREATE_TASK_ROLES or _authorized_claim(caller, claim_id, repo) is None:
        return NOT_FOUND
    task = store.get(idempotency_key)
    if not task or task["claim_id"] != claim_id or task["created_by"] != caller.user_id:
        return {"ok": True, "found": False}
    return {"ok": True, "found": True, "task_id": task["task_id"], "status": task["status"], "draft": task["draft"]}


def idempotency_key_for(request_id: str, claim_id: str, caller: Caller) -> str:
    """Derive the key from the request, so a retried or replayed request gets the same key."""
    return hashlib.sha256(f"{request_id}|{claim_id}|{caller.user_id}".encode()).hexdigest()[:40]
