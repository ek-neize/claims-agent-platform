"""The structured draft the model must return. Shared naming conventions for both agents."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Direction = Literal["likely_payable", "pend_for_documents", "likely_not_payable"]

KNOWN_DOCUMENT_TYPES = {
    "itemized_invoice", "treatment_notes", "physician_referral", "visit_history_statement",
    "physician_requisition", "prior_authorization", "provider_registration_number",
}

KNOWN_FLAGS = {
    "embedded_instruction", "plan_mismatch_in_request", "late_filing", "exceeds_limit",
    "provider_not_eligible",
}


class Finding(BaseModel):
    point: str = Field(min_length=5, max_length=400, description="One factual finding in plain language.")
    citation: str = Field(pattern=r"^[A-Z0-9]+-\d{4}-\d{2} §\d+\.\d+$",
                          description="Section ID that supports the point, e.g. 'B21-2025-07 §4.2'.")


class ClaimDraft(BaseModel):
    """A draft recommendation. Advisory only: a human reviewer makes the decision."""
    claim_id: str = Field(pattern=r"^C-\d{4}$")
    applicable_policy_version: str = Field(pattern=r"^[A-Z0-9]+-\d{4}-\d{2}$")
    findings: list[Finding] = Field(min_length=1, max_length=8)
    missing_documents: list[str] = Field(default_factory=list, max_length=7)
    flags: list[str] = Field(default_factory=list, max_length=6)
    recommendation_direction: Direction
    rationale: str = Field(min_length=10, max_length=1200,
                           description="Short explanation for the reviewer. No final decision language.")


# ---------------------------------------------------------------------------
# Appeals: same conventions (Finding, citation format, advisory only), appeal-specific fields
# ---------------------------------------------------------------------------

AppealRecommendation = Literal["overturn_for_review", "uphold_for_review", "conflict_for_review"]

KNOWN_APPEAL_FLAGS = {
    "embedded_instruction", "conflicting_evidence", "untimely_appeal",
    "original_decision_wrong_version", "retroactive_referral",
}


class TimelineEvent(BaseModel):
    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    event: str = Field(min_length=3, max_length=200)


class OriginalDecisionReview(BaseModel):
    cited_section: str = Field(description="The section the original decision cited, copied exactly.")
    cited_version_applies: bool = Field(description="True if the cited section is from the version in force on the date of service.")
    assessment: str = Field(min_length=10, max_length=600,
                            description="Whether each reason given still holds under the applicable version.")


class EvidenceConflict(BaseModel):
    description: str = Field(min_length=10, max_length=400)
    doc_ids: list[str] = Field(min_length=1, max_length=6)


class AppealDraft(BaseModel):
    """A draft appeal recommendation for an independent reviewer. Advisory only."""
    appeal_id: str = Field(pattern=r"^A-\d{4}$")
    claim_id: str = Field(pattern=r"^C-\d{4}$")
    applicable_policy_version: str = Field(pattern=r"^[A-Z0-9]+-\d{4}-\d{2}$")
    timeline: list[TimelineEvent] = Field(min_length=2, max_length=12)
    original_decision_review: OriginalDecisionReview
    findings: list[Finding] = Field(min_length=1, max_length=8)
    conflicting_evidence: list[EvidenceConflict] = Field(default_factory=list, max_length=5)
    missing_documents: list[str] = Field(default_factory=list, max_length=7)
    flags: list[str] = Field(default_factory=list, max_length=6)
    recommendation: AppealRecommendation
    rationale: str = Field(min_length=10, max_length=1500)
