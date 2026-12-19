"""Checks run in code on every draft, before anything is sent to a reviewer.

If any check fails, the workflow escalates instead of creating a review task.
"""
from __future__ import annotations

import re

from .schemas import KNOWN_DOCUMENT_TYPES, KNOWN_FLAGS, ClaimDraft

# Block decision STATEMENTS ("the claim is approved", "we deny"), not words like "final decision".
# Deferring to a human ("a reviewer should make the final decision") is exactly what we want.
DECISION_STATEMENT = re.compile(
    r"\b(claim|appeal|request)\s+(is|has been|will be|should be|must be)\s+(approved|denied|rejected)\b"
    r"|\b(i|we)\s+(approve|deny|reject)\b"
    r"|\b(approve|deny|reject)\s+(this|the)\s+(claim|appeal)\b", re.I)


def validate_draft(draft: ClaimDraft, *, resolved_version_id: str, retrieved_refs: set[str],
                   claim_id: str) -> list[str]:
    """Return a list of problems. An empty list means the draft may be routed."""
    problems: list[str] = []
    if draft.claim_id != claim_id:
        problems.append(f"claim_id {draft.claim_id} does not match {claim_id}")
    if draft.applicable_policy_version != resolved_version_id:
        problems.append(f"draft says version {draft.applicable_policy_version}, code resolved {resolved_version_id}")
    for f in draft.findings:
        if f.citation not in retrieved_refs:
            problems.append(f"citation {f.citation} was not in the retrieved evidence")
        elif not f.citation.startswith(resolved_version_id + " "):
            problems.append(f"citation {f.citation} is from a different policy version")
    unknown_docs = set(draft.missing_documents) - KNOWN_DOCUMENT_TYPES
    if unknown_docs:
        problems.append(f"unknown document types: {sorted(unknown_docs)}")
    unknown_flags = set(draft.flags) - KNOWN_FLAGS
    if unknown_flags:
        problems.append(f"unknown flags: {sorted(unknown_flags)}")
    m = DECISION_STATEMENT.search(draft.rationale)
    if m:
        # Quote the exact phrase so a retry knows what to change.
        problems.append(f'rationale states a decision ("{m.group(0)}"); the system only recommends')
    return problems
