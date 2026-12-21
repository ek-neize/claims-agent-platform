"""Pipeline step 3 (SageMaker Processing): score the trained model and decide the gate.

Writes evaluation.json, which the pipeline's Condition step reads with JsonGet:
  gate.passed = 1 only if the model beats the rule baseline on BOTH
    * validation precision@20% (the selection metric decided in Lesson 5A), and
    * test PR-AUC (the one look at November).
The same file is attached to the registered model as its quality report.
"""
from __future__ import annotations

import argparse
import json
import sys
import tarfile
from pathlib import Path

import numpy as np
import pandas as pd
import xgboost as xgb

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    from features import LABEL, feature_names
    from metrics import CAP_KEY, metrics, rule_score
except ImportError:  # running from the repo
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from ml.features import LABEL, feature_names
    from ml.metrics import CAP_KEY, metrics, rule_score


def load_booster(model_dir: Path) -> xgb.Booster:
    archive = model_dir / "model.tar.gz"
    if archive.exists():
        with tarfile.open(archive) as tar:
            try:
                tar.extractall(model_dir, filter="data")  # safe extraction where Python supports it
            except TypeError:
                tar.extractall(model_dir)  # older Python; the archive is our own training output
    booster = xgb.Booster()
    booster.load_model(str(model_dir / "xgboost-model"))
    return booster


def predict(booster: xgb.Booster, X: pd.DataFrame) -> np.ndarray:
    # the built-in container trains on headerless CSV, so the model knows columns by position only;
    # build_matrix() fixes that order, and we reuse any names the model happens to carry
    d = xgb.DMatrix(X.to_numpy(), feature_names=booster.feature_names)
    best = booster.attr("best_iteration")
    if best is not None:
        return booster.predict(d, iteration_range=(0, int(best) + 1))
    return booster.predict(d)


def evaluate(booster: xgb.Booster, holdout: Path) -> dict:
    report = {"selection_metric": CAP_KEY, "best_iteration": booster.attr("best_iteration")}
    for split in ("validation", "test"):
        df = pd.read_csv(holdout / f"{split}.csv")
        y = df[LABEL].to_numpy()
        X = df[feature_names()]
        report[split] = {
            "model": metrics(y, predict(booster, X)),
            "rule": metrics(y, rule_score(X), is_prob=False),
            "rows": int(len(y)),
            "positives": int(y.sum()),
        }
    v, t = report["validation"], report["test"]
    margins = {
        "validation_precision_margin": round(v["model"][CAP_KEY] - v["rule"][CAP_KEY], 3),
        "test_pr_auc_margin": round(t["model"]["pr_auc"] - t["rule"]["pr_auc"], 3),
    }
    report["gate"] = {**margins, "passed": int(all(m > 0 for m in margins.values()))}
    # standard section so the Model Registry shows familiar numbers
    report["binary_classification_metrics"] = {
        "auc": {"value": t["model"]["roc_auc"], "standard_deviation": "NaN"},
        "pr_auc": {"value": t["model"]["pr_auc"], "standard_deviation": "NaN"},
    }
    return report


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="/opt/ml/processing")
    args = ap.parse_args()
    base = Path(args.base)
    report = evaluate(load_booster(base / "model"), base / "holdout")
    out = base / "evaluation"
    out.mkdir(parents=True, exist_ok=True)
    (out / "evaluation.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report["gate"]))


if __name__ == "__main__":
    main()
