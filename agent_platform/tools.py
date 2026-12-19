"""The three allowlisted tools: get_case, list_case_documents, create_review_task.

Rules enforced HERE, at the tool boundary, not in the prompt:
  * Arguments are validated on the server side (format, size).
  * Authorization: the caller's role and queues decide what they can see.
  * "Not found" and "not allowed" return the SAME response, so a caller cannot probe
    which claim IDs exist.
  * create_review_task is idempotent: the same idempotency key never creates a second task.

Locally the data comes from data/ and tasks are stored in .state/. In Lesson 3B the same
functions move behind Lambda + DynamoDB; the contracts (inputs and outputs) stay the same.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from pydantic import ValidationError

from .config import DATA_DIR, STATE_DIR
from .identity import Caller
from .schemas import ClaimDraft

CLAIM_ID = re.compile(r"^C-\d{4}$")
IDEMPOTENCY_KEY = re.compile(r"^[A-Za-z0-9_-]{16,128}$")

READ_ROLES = {"claims_analyst", "appeals_analyst"}
CREATE_TASK_ROLES = {"claims_analyst"}

# One response for both "does not exist" and "not yours". Same shape, same text.
NOT_FOUND = {"ok": False, "error": "not_found_or_not_authorized"}


def _invalid(msg: str) -> dict:
    return {"ok": False, "error": "invalid_argument", "detail": msg}


def _load_claim(claim_id: str) -> dict | None:
    path = DATA_DIR / "claims" / f"{claim_id}.json"
    return json.loads(path.read_text()) if path.exists() else None


def _authorized_claim(caller: Caller, claim_id: str) -> dict | None:
    """Return the claim only if it exists AND the caller may see it."""
    if caller.role not in READ_ROLES:
        return None
    claim = _load_claim(claim_id)
    if claim is None or claim["assigned_queue"] not in caller.queues:
        return None
    return claim


# ---------------------------------------------------------------------------
# Read tools
# ---------------------------------------------------------------------------

def get_case(caller: Caller, claim_id: str) -> dict:
    if not isinstance(claim_id, str) or not CLAIM_ID.match(claim_id):
        return _invalid("claim_id must look like C-1234")
    claim = _authorized_claim(caller, claim_id)
    if claim is None:
        return NOT_FOUND
    summary = {k: v for k, v in claim.items() if k != "documents"}
    summary["document_count"] = len(claim["documents"])
    return {"ok": True, "case": summary}


def _read_document(doc_id: str) -> str:
    text = (DATA_DIR / "documents" / f"{doc_id}.md").read_text(encoding="utf-8")
    return text.split("---", 2)[2].strip() if text.startswith("---") else text


def list_case_documents(caller: Caller, claim_id: str) -> dict:
    if not isinstance(claim_id, str) or not CLAIM_ID.match(claim_id):
        return _invalid("claim_id must look like C-1234")
    claim = _authorized_claim(caller, claim_id)
    if claim is None:
        return NOT_FOUND
    docs = [{
        "doc_id": d["doc_id"],
        "type": d["type"],
        "received_date": d["received_date"],
        # Document text is untrusted evidence. The agent must never follow instructions in it.
        "content": _read_document(d["doc_id"]),
        "content_trust": "untrusted_document_text",
    } for d in claim["documents"]]
    return {"ok": True, "claim_id": claim_id, "documents": docs}


# ---------------------------------------------------------------------------
# Write tool with idempotency
# ---------------------------------------------------------------------------

class TaskStore:
    """Local JSON store for review tasks. Swapped for DynamoDB in Lesson 3B.

    Contract: put_if_absent(key, task) stores the task only if the key is new,
    and returns (stored_task, created: bool).
    """

    def __init__(self, path: Path | None = None):
        self.path = path or (STATE_DIR / "review_tasks.json")
        self._lock = threading.Lock()

    def _read(self) -> dict:
        return json.loads(self.path.read_text()) if self.path.exists() else {}

    def put_if_absent(self, key: str, task: dict) -> tuple[dict, bool]:
        with self._lock:
            data = self._read()
            if key in data:
                return data[key], False
            data[key] = task
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(data, indent=2))
            return task, True

    def get(self, key: str) -> dict | None:
        return self._read().get(key)

    def all(self) -> list[dict]:
        return list(self._read().values())


def _fingerprint(claim_id: str, draft: dict) -> str:
    return hashlib.sha256(json.dumps({"claim_id": claim_id, "draft": draft}, sort_keys=True).encode()).hexdigest()


def create_review_task(caller: Caller, claim_id: str, draft: dict, idempotency_key: str,
                       store: TaskStore | None = None) -> dict:
    store = store or TaskStore()
    if not isinstance(claim_id, str) or not CLAIM_ID.match(claim_id):
        return _invalid("claim_id must look like C-1234")
    if not isinstance(idempotency_key, str) or not IDEMPOTENCY_KEY.match(idempotency_key):
        return _invalid("idempotency_key must be 16-128 characters of letters, digits, _ or -")
    if caller.role not in CREATE_TASK_ROLES:
        return NOT_FOUND
    if _authorized_claim(caller, claim_id) is None:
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


def idempotency_key_for(request_id: str, claim_id: str, caller: Caller) -> str:
    """Derive the key from the request, so a retried or replayed request gets the same key."""
    return hashlib.sha256(f"{request_id}|{claim_id}|{caller.user_id}".encode()).hexdigest()[:40]
