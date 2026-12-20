"""Train and compare rework-score models locally (Lesson 5A).

Time-based split, because the model will always score claims from the future:
  train  : submitted before 2026-09-01
  valid  : September and October 2026 (model choice, early stopping)
  test   : November 2026 (looked at once, for the final number)

Metrics match how the score is used: reviewers work the queue from the top, and
they can handle about CAPACITY of the day's cases first. So besides PR-AUC we report
precision and recall in the top CAPACITY, and the Brier score (are the probabilities honest?).

  python ml/train_local.py                  # the real comparison
  python ml/train_local.py --leak-demo      # what leakage looks like (do not ship this)
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import xgboost as xgb
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ml.features import LABEL, TIME_COLUMN, build_matrix  # noqa: E402

CAPACITY = 0.20
VALID_FROM, TEST_FROM = "2026-09-01", "2026-11-01"
XGB_PARAMS = dict(objective="binary:logistic", eval_metric="aucpr", max_depth=3, eta=0.05,
                  subsample=0.8, colsample_bytree=0.8, min_child_weight=5, seed=7)


def split(df: pd.DataFrame):
    t = df[TIME_COLUMN]
    return df[t < VALID_FROM], df[(t >= VALID_FROM) & (t < TEST_FROM)], df[t >= TEST_FROM]


def top_k(y: np.ndarray, score: np.ndarray, frac: float = CAPACITY) -> tuple[float, float]:
    k = max(1, int(round(len(y) * frac)))
    idx = np.argsort(-score, kind="stable")[:k]
    hits = y[idx].sum()
    return hits / k, hits / max(1, y.sum())


def metrics(y, score, is_prob=True) -> dict:
    p_at, r_at = top_k(y, score)
    return {
        "pr_auc": round(float(average_precision_score(y, score)), 3),
        "roc_auc": round(float(roc_auc_score(y, score)), 3),
        f"precision@{int(CAPACITY*100)}%": round(float(p_at), 3),
        f"recall@{int(CAPACITY*100)}%": round(float(r_at), 3),
        "brier": round(float(brier_score_loss(y, score)), 4) if is_prob else None,
    }


def train_xgb(Xtr, ytr, Xva, yva):
    dtr = xgb.DMatrix(Xtr, label=ytr, feature_names=list(Xtr.columns))
    dva = xgb.DMatrix(Xva, label=yva, feature_names=list(Xva.columns))
    booster = xgb.train(XGB_PARAMS, dtr, num_boost_round=1000, evals=[(dva, "valid")],
                        early_stopping_rounds=50, verbose_eval=False)
    return booster


def xgb_predict(booster, X):
    d = xgb.DMatrix(X, feature_names=list(X.columns))
    return booster.predict(d, iteration_range=(0, booster.best_iteration + 1))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(ROOT / "data" / "ml" / "claims_history.csv"))
    ap.add_argument("--leak-demo", action="store_true", help="add reviewer_minutes as a feature to show leakage")
    args = ap.parse_args()

    df = pd.read_csv(args.data)
    tr, va, te = split(df)
    print(f"rows  train={len(tr)}  valid={len(va)}  test={len(te)}")
    print(f"rework rate  train={tr[LABEL].mean():.1%}  valid={va[LABEL].mean():.1%}  test={te[LABEL].mean():.1%}")

    Xtr, Xva, Xte = build_matrix(tr), build_matrix(va), build_matrix(te)
    ytr, yva, yte = tr[LABEL].to_numpy(), va[LABEL].to_numpy(), te[LABEL].to_numpy()

    if args.leak_demo:
        # deliberately bypass the guard to show what a leaked feature does to the numbers
        for X, part in ((Xtr, tr), (Xva, va), (Xte, te)):
            X["reviewer_minutes"] = part["reviewer_minutes"].to_numpy()
        booster = train_xgb(Xtr, ytr, Xva, yva)
        print("\nLEAK DEMO (reviewer_minutes included) - valid:", metrics(yva, xgb_predict(booster, Xva)))
        print("Too good to be true: reviewer_minutes is only known AFTER the review the score is meant to order.")
        return

    results, scores_va = {}, {}
    # 1. rule baseline: what a supervisor would do without a model
    rule = lambda X: X["n_missing_required"] * 2 + X["agent_flag_count"] + X["near_policy_change"]  # noqa: E731
    scores_va["rule"] = rule(Xva).to_numpy()
    # 2. logistic regression: simple, explainable
    logreg = make_pipeline(StandardScaler(), LogisticRegression(max_iter=1000))
    logreg.fit(Xtr, ytr)
    scores_va["logistic"] = logreg.predict_proba(Xva)[:, 1]
    # 3. gradient-boosted trees: what SageMaker will train in 5B
    booster = train_xgb(Xtr, ytr, Xva, yva)
    scores_va["xgboost"] = xgb_predict(booster, Xva)

    print(f"\nVALIDATION (Sep-Oct 2026), queue capacity = top {int(CAPACITY*100)}%")
    for name, s in scores_va.items():
        results[name] = {"valid": metrics(yva, s, is_prob=(name != "rule"))}
        print(f"  {name:9s} {results[name]['valid']}")

    best = max(("logistic", "xgboost"), key=lambda n: results[n]["valid"]["pr_auc"])
    print(f"\nchosen on validation PR-AUC: {best}  (xgboost trees used: {booster.best_iteration + 1})")

    # test set: looked at once, for the chosen model and the baseline only
    s_te = xgb_predict(booster, Xte) if best == "xgboost" else logreg.predict_proba(Xte)[:, 1]
    results[best]["test"] = metrics(yte, s_te)
    results["rule"]["test"] = metrics(yte, rule(Xte).to_numpy(), is_prob=False)
    print(f"\nTEST (Nov 2026)")
    print(f"  rule      {results['rule']['test']}")
    print(f"  {best:9s} {results[best]['test']}")

    # the test month is small, so ask: how sure are we the model beats the rule?
    rng = np.random.default_rng(0)
    s_rule = rule(Xte).to_numpy()
    diffs = []
    for _ in range(1000):
        i = rng.integers(0, len(yte), len(yte))
        if yte[i].sum() == 0:
            continue
        diffs.append(average_precision_score(yte[i], s_te[i]) - average_precision_score(yte[i], s_rule[i]))
    lo, hi = np.percentile(diffs, [2.5, 97.5])
    results["test_pr_auc_gain_vs_rule_95ci"] = [round(float(lo), 3), round(float(hi), 3)]
    print(f"  PR-AUC gain over rule: {np.mean(diffs):+.3f}  (95% bootstrap interval {lo:+.3f} to {hi:+.3f}, "
          f"{int(yte.sum())} reworked cases in test)")

    gain = booster.get_score(importance_type="gain")
    top = sorted(gain.items(), key=lambda kv: -kv[1])[:6]
    print("\nxgboost top features by gain:", ", ".join(f"{k} ({v:.1f})" for k, v in top))

    out = ROOT / "results" / "ml"
    out.mkdir(parents=True, exist_ok=True)
    booster.save_model(out / "rework_xgb_local.json")
    (out / "local_metrics.json").write_text(json.dumps({
        "split": {"valid_from": VALID_FROM, "test_from": TEST_FROM},
        "capacity": CAPACITY, "chosen": best, "xgb_params": XGB_PARAMS,
        "xgb_best_iteration": booster.best_iteration, "results": results,
    }, indent=2))
    print(f"\nsaved results/ml/local_metrics.json and results/ml/rework_xgb_local.json")


if __name__ == "__main__":
    main()
