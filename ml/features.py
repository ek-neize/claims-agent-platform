"""Single source of truth for what the rework model may see.

The rule: a feature is allowed only if it is known when the intake agent creates the
review task. Anything learned during or after review is leakage. The same lists are
used by local training, the SageMaker pipeline (Lesson 5B) and the scoring job (5C),
so they cannot drift apart.
"""
from __future__ import annotations

import hashlib

import pandas as pd

LABEL = "rework_30d"
TIME_COLUMN = "submitted_at"

# Serving contract: every feature must be computable from what the platform records at
# queue time (the claim record + the intake agent's draft). amount, channel and
# provider_first_claim exist in the history but are NOT captured by the claims platform,
# so the model may not use them (found in Lesson 5C; see docs/improvements.md).
NUMERIC = [
    "days_service_to_submit",
    "n_documents",
    "n_missing_required",
    "near_policy_change",
    "agent_flag_count",
]
CATEGORICAL = {
    "claim_type": ["physio", "mri", "counselling", "dental", "drug"],
    "agent_direction": ["likely_payable", "pend_for_documents", "likely_not_payable"],
}

# Known only after review. Never features.
FORBIDDEN = {"reviewer_minutes", "final_outcome", "reopened", "rework_reason", LABEL}
# In the history, but not available when scoring (no source in the claims platform).
NOT_SERVABLE = {"amount", "channel", "provider_first_claim"}
# Identity of the member or the record. Not features, by design (ADR-0003).
NOT_FEATURES = {"claim_id", "member_id", "plan_id", TIME_COLUMN}


def feature_names() -> list[str]:
    names = list(NUMERIC)
    for col, values in CATEGORICAL.items():
        names += [f"{col}={v}" for v in values]
    return names


def build_matrix(df: pd.DataFrame) -> pd.DataFrame:
    """Turn raw rows into the model's numeric matrix, with a fixed column order.

    Fixed one-hot columns (not pd.get_dummies on whatever values appear) mean the
    training and scoring matrices always line up, even if a month has no fax claims.
    """
    out = pd.DataFrame(index=df.index)
    for col in NUMERIC:
        out[col] = pd.to_numeric(df[col]).astype(float)
    for col, values in CATEGORICAL.items():
        unknown = set(df[col].unique()) - set(values)
        if unknown:
            raise ValueError(f"unexpected {col} values {sorted(unknown)}: update features.CATEGORICAL deliberately")
        for v in values:
            out[f"{col}={v}"] = (df[col] == v).astype(float)
    leaked = FORBIDDEN & set(out.columns)
    assert not leaked, f"leakage: {leaked}"
    return out[feature_names()]


def feature_set_id() -> str:
    """Fingerprint of the exact feature list and order. Stored on each registered model;
    scoring refuses a model whose fingerprint differs from the code doing the scoring."""
    return hashlib.sha256(",".join(feature_names()).encode()).hexdigest()[:12]
