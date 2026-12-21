"""Build model features for LIVE review tasks, from what the platform actually records.

Training rows come from the closed-claims history; serving rows come from two places:
  * the claim record (DynamoDB cases table)
  * the intake agent's draft stored on the review task
Both paths end in features.build_matrix(), so the column order is identical by construction.
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pandas as pd

from ml.features import build_matrix

ROOT = Path(__file__).resolve().parents[1]

# claim record service_type -> training claim_type
SERVICE_TO_CLAIM_TYPE = {"physiotherapy": "physio", "mri": "mri", "counselling": "counselling"}


def version_starts(plans_path: Path = ROOT / "data" / "plans.json") -> dict[str, list[date]]:
    plans = json.loads(plans_path.read_text())
    return {p["plan_id"]: [date.fromisoformat(v["effective_from"]) for v in p["versions"]] for p in plans}


def unscorable_reason(claim: dict) -> str | None:
    """A task we cannot score honestly. Guessing a value would hide exactly the cases most
    likely to need rework, so these are flagged and put at the front of the queue instead."""
    for field in ("service_date", "filing_date", "service_type", "plan_id"):
        if not claim.get(field):
            return f"missing_{field}"
    if claim["service_type"] not in SERVICE_TO_CLAIM_TYPE:
        return "unknown_service_type"
    return None


def raw_row(claim: dict, draft: dict, starts: dict[str, list[date]]) -> dict:
    reason = unscorable_reason(claim)
    if reason:
        raise ValueError(f"claim {claim.get('claim_id')} cannot be scored: {reason}")
    service = date.fromisoformat(claim["service_date"])
    filed = date.fromisoformat(claim["filing_date"])
    return {
        "days_service_to_submit": max((filed - service).days, 0),
        "n_documents": len(claim.get("documents", [])),
        "n_missing_required": len(draft.get("missing_documents", [])),
        "near_policy_change": int(any(abs((service - s).days) <= 30 for s in starts.get(claim["plan_id"], []))),
        "agent_flag_count": len(draft.get("flags", [])),
        "claim_type": SERVICE_TO_CLAIM_TYPE[claim["service_type"]],
        "agent_direction": draft["recommendation_direction"],
    }


def feature_matrix(pairs: list[tuple[dict, dict]], starts=None) -> pd.DataFrame:
    """pairs = [(claim, draft), ...] -> model matrix in training column order."""
    starts = starts or version_starts()
    return build_matrix(pd.DataFrame([raw_row(c, d, starts) for c, d in pairs]))
