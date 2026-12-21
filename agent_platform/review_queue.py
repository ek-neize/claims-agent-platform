"""The claims review queue, ordered by rework score (ADR-0003: the score orders work, nothing more).

Rules:
  * Only claims reviewers see the queue, and only for claims in their own queues.
  * The response carries IDs, timestamps and the score: no case content, no draft text.
  * Tasks the model could NOT score because data is missing go FIRST: missing data is itself
    a strong sign of rework, and a guessed score would hide them.
  * Never-scored tasks are not hidden: they follow the scored ones in arrival order, so a
    scoring outage degrades to first-in-first-out instead of losing work.
"""
from __future__ import annotations

from .identity import Caller
from .repository import FileRepository, FileTaskStore

QUEUE_ROLES = {"claims_reviewer"}
NOT_FOUND = {"ok": False, "error": "not_found_or_not_authorized"}
NOTE = "Order only. The rework score is not a coverage decision and is not shown to members."


def list_review_queue(caller: Caller | None, store=None, repo=None, limit: int = 50) -> dict:
    store = store or FileTaskStore()
    repo = repo or FileRepository()
    if caller is None or caller.role not in QUEUE_ROLES:
        return NOT_FOUND
    visible = []
    for task in store.all():
        if task.get("status") != "pending_review":
            continue
        claim = repo.get_claim(task["claim_id"])
        if claim is None or claim["assigned_queue"] not in caller.queues:
            continue
        visible.append(task)

    flagged = sorted((t for t in visible if t.get("rework_unscorable")), key=lambda t: t["created_at"])
    rest = [t for t in visible if not t.get("rework_unscorable")]
    scored = sorted((t for t in rest if t.get("rework_score") is not None),
                    key=lambda t: (-float(t["rework_score"]), t["created_at"]))
    unscored = sorted((t for t in rest if t.get("rework_score") is None), key=lambda t: t["created_at"])
    queue = []
    for t in (flagged + scored + unscored)[:limit]:
        has_score = t.get("rework_score") is not None
        queue.append({
            "task_id": t["task_id"],
            "claim_id": t["claim_id"],
            "created_at": t["created_at"],
            "rework_score": round(float(t["rework_score"]), 3) if has_score else None,
            "rework_model": t.get("rework_model"),
            "order_basis": (f"missing_data:{t['rework_unscorable']}" if t.get("rework_unscorable")
                            else "rework_score" if has_score else "arrival_time"),
        })
    return {"ok": True, "queue": queue, "total_visible": len(visible), "note": NOTE}
