"""Single source of truth for what the rework model may see.

The rule: a feature is allowed only if it is known when the intake agent creates the
review task. Anything learned during or after review is leakage. The same lists are
used by local training, the SageMaker pipeline (Lesson 5B) and the scoring job (5C),
so they cannot drift apart.
"""
from __future__ import annotations

import pandas as pd

LABEL = "rework_30d"
TIME_COLUMN = "submitted_at"

NUMERIC = [
    "amount",
    "days_service_to_submit",
    "n_documents",
    "n_missing_required",
    "near_policy_change",
    "provider_first_claim",
    "agent_flag_count",
]
CATEGORICAL = {
    "claim_type": ["physio", "mri", "counselling", "dental", "drug"],
    "channel": ["portal", "email_scan", "fax"],
    "agent_direction": ["likely_payable", "needs_more_information", "likely_not_payable", "escalate"],
}

# Known only after review. Never features.
FORBIDDEN = {"reviewer_minutes", "final_outcome", "reopened", "rework_reason", LABEL}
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
