"""Generate a synthetic history of CLOSED claims for the rework-score model.

Each row is one claim that has finished human review. The label `rework_30d` is 1 when
the case needed manual rework within 30 days of the review task being created (the
reviewer had to request documents, correct the draft, or the case was reopened).

Columns fall into two groups:
  * known at queue time (when the intake agent creates the review task) -> may be features
  * known only AFTER review (reviewer_minutes, final_outcome, reopened, rework_reason)
    -> must never be features. They are kept on purpose so the leakage guard has
       something real to catch.

The data is fictional and generated from a known formula, so we can check that the
model learns sensible relationships. There is no member age, sex or postal code:
the queue score must not depend on who the member is.
"""
from __future__ import annotations

import argparse
import json
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]

CLAIM_TYPES = ["physio", "mri", "counselling", "dental", "drug"]
CHANNELS = ["portal", "email_scan", "fax"]
# must equal agent_platform.schemas.Direction: the values the intake agent can actually produce
DIRECTIONS = ["likely_payable", "pend_for_documents", "likely_not_payable"]
START = date(2025, 12, 1)
END = date(2026, 11, 30)


def version_starts() -> dict[str, list[date]]:
    plans = json.loads((ROOT / "data" / "plans.json").read_text())
    return {p["plan_id"]: [date.fromisoformat(v["effective_from"]) for v in p["versions"]] for p in plans}


def generate(n: int, seed: int) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    starts = version_starts()
    plan_ids = list(starts)
    span = (END - START).days

    rows = []
    for i in range(n):
        submitted = START + timedelta(days=int(rng.integers(0, span + 1)))
        # email scans become more common over time: a small, realistic drift
        drift = (submitted - START).days / span
        channel = rng.choice(CHANNELS, p=[0.62 - 0.15 * drift, 0.25 + 0.15 * drift, 0.13])
        claim_type = rng.choice(CLAIM_TYPES, p=[0.35, 0.12, 0.18, 0.2, 0.15])
        plan_id = rng.choice(plan_ids)
        days_to_submit = int(min(rng.exponential(25), 200))
        service = submitted - timedelta(days=days_to_submit)
        # service date within 30 days of a policy-version change: the classic trap of this project
        near_change = any(abs((service - s).days) <= 30 for s in starts[plan_id])
        amount = float(np.round(rng.lognormal({"mri": 6.6, "dental": 5.8}.get(claim_type, 4.9), 0.5), 2))
        n_docs = int(rng.integers(1, 7))
        n_missing = int(rng.poisson(0.35 + (0.5 if channel == "fax" else 0)))
        provider_first = bool(rng.random() < 0.12)
        flags = int(rng.poisson(0.25))
        direction = rng.choice(
            DIRECTIONS,
            p=[0.65, 0.23, 0.12] if n_missing == 0 else [0.2, 0.7, 0.1],
        )

        # the "true" process: log-odds of rework (the model never sees this formula)
        z = (
            -2.6
            + 0.85 * n_missing
            + 0.9 * near_change
            + 0.55 * (channel == "email_scan") + 0.8 * (channel == "fax")
            + 0.6 * provider_first
            + 0.45 * flags
            + 0.5 * (claim_type == "mri")
            + 0.4 * (amount > 1500)
            + 0.3 * (days_to_submit > 150)
            + 0.5 * (direction == "likely_not_payable")
            - 0.15 * min(n_docs, 4)
            + 0.6 * (near_change and claim_type == "physio")  # interaction a linear model misses
        )
        rework = int(rng.random() < 1 / (1 + np.exp(-z)))

        # AFTER-review columns: strongly tied to the label, unavailable at queue time
        reviewer_minutes = float(np.round(rng.gamma(3, 6) + (25 if rework else 0) + rng.normal(0, 4), 1))
        rows.append({
            "claim_id": f"H-{100000 + i}",
            "submitted_at": submitted.isoformat(),
            "plan_id": plan_id,
            "claim_type": claim_type,
            "channel": channel,
            "amount": amount,
            "days_service_to_submit": days_to_submit,
            "n_documents": n_docs,
            "n_missing_required": n_missing,
            "near_policy_change": int(near_change),
            "provider_first_claim": int(provider_first),
            "agent_flag_count": flags,
            "agent_direction": direction,
            # ---- known only after review ----
            "reviewer_minutes": max(reviewer_minutes, 1.0),
            "final_outcome": rng.choice(["paid", "denied", "partial"]) if not rework else rng.choice(["paid", "denied", "partial", "reopened"]),
            "reopened": int(rework and rng.random() < 0.4),
            "rework_reason": (rng.choice(["missing_docs", "wrong_version", "draft_corrected", "provider_query"]) if rework else ""),
            # ---- label ----
            "rework_30d": rework,
        })
    return pd.DataFrame(rows).sort_values("submitted_at").reset_index(drop=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=8000)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", default=str(ROOT / "data" / "ml" / "claims_history.csv"))
    args = ap.parse_args()
    df = generate(args.n, args.seed)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(out, index=False)
    by_month = df.groupby(df.submitted_at.str[:7]).rework_30d.agg(["count", "mean"])
    print(f"wrote {len(df)} closed claims -> {out.relative_to(ROOT)}")
    print(f"overall rework rate: {df.rework_30d.mean():.1%}")
    print("rework rate by month:")
    for m, r in by_month.iterrows():
        print(f"  {m}  n={int(r['count']):4d}  rework={r['mean']:.1%}")


if __name__ == "__main__":
    main()
