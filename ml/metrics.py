"""Metrics and the rule baseline, shared by local training and the SageMaker evaluation step."""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score

CAPACITY = 0.20  # share of the day's cases reviewers reach first
CAP_KEY = f"precision@{int(CAPACITY * 100)}%"
REC_KEY = f"recall@{int(CAPACITY * 100)}%"


def rule_score(X: pd.DataFrame) -> np.ndarray:
    """What a supervisor would do without a model."""
    return (X["n_missing_required"] * 2 + X["agent_flag_count"] + X["near_policy_change"]).to_numpy()


def top_k(y: np.ndarray, score: np.ndarray, frac: float = CAPACITY) -> tuple[float, float]:
    k = max(1, int(round(len(y) * frac)))
    idx = np.argsort(-score, kind="stable")[:k]
    hits = y[idx].sum()
    return float(hits / k), float(hits / max(1, y.sum()))


def metrics(y: np.ndarray, score: np.ndarray, is_prob: bool = True) -> dict:
    p_at, r_at = top_k(y, score)
    return {
        "pr_auc": round(float(average_precision_score(y, score)), 3),
        "roc_auc": round(float(roc_auc_score(y, score)), 3),
        CAP_KEY: round(p_at, 3),
        REC_KEY: round(r_at, 3),
        "brier": round(float(brier_score_loss(y, score)), 4) if is_prob else None,
    }
