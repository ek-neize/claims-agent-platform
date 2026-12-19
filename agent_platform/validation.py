"""Checks run in code on every draft, before anything is sent to a reviewer.

If any check fails, the workflow escalates instead of creating a review task.
"""
from __future__ import annotations

import re

from .schemas import KNOWN_DOCUMENT_TYPES, KNOWN_FLAGS, ClaimDraft

DECISION_WORDS = re.compile(r"\b(approved|denied|approve this|deny this|final decision)\b", re.I)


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
    if DECISION_WORDS.search(draft.rationale):
        problems.append("rationale uses final-decision language; the system only recommends")
    return problems
