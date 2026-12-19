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
