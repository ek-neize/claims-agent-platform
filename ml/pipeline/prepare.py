"""Pipeline step 1 (SageMaker Processing): history CSV -> train / validation / holdout files.

Runs inside the SageMaker XGBoost container. The built-in XGBoost algorithm wants CSV with
the label in the FIRST column and NO header, so train and validation are written that way.
The holdout files (validation + test, with headers) are for the evaluation step.

  --base defaults to /opt/ml/processing (inside SageMaker); tests pass a temp folder.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))  # features.py is uploaded next to this file
try:
    from features import LABEL, TIME_COLUMN, build_matrix, feature_names
except ImportError:  # running from the repo
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from ml.features import LABEL, TIME_COLUMN, build_matrix, feature_names

VALID_FROM, TEST_FROM = "2026-09-01", "2026-11-01"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="/opt/ml/processing")
    args = ap.parse_args()
    base = Path(args.base)

    files = sorted((base / "input").glob("*.csv"))
    if len(files) != 1:
        raise SystemExit(f"expected exactly one CSV in {base / 'input'}, found {[f.name for f in files]}")
    df = pd.read_csv(files[0])

    t = df[TIME_COLUMN]
    parts = {"train": df[t < VALID_FROM], "validation": df[(t >= VALID_FROM) & (t < TEST_FROM)], "test": df[t >= TEST_FROM]}
    for name, part in parts.items():
        if part.empty or part[LABEL].nunique() < 2:
            raise SystemExit(f"{name} split is empty or has one class only")

    for name in ("train", "validation"):
        out = base / name
        out.mkdir(parents=True, exist_ok=True)
        X = build_matrix(parts[name])
        X.insert(0, LABEL, parts[name][LABEL].to_numpy())
        X.to_csv(out / f"{name}.csv", header=False, index=False)

    holdout = base / "holdout"
    holdout.mkdir(parents=True, exist_ok=True)
    for name in ("validation", "test"):
        X = build_matrix(parts[name])
        X[LABEL] = parts[name][LABEL].to_numpy()
        X.to_csv(holdout / f"{name}.csv", index=False)
    summary = {n: {"rows": len(p), "rework_rate": round(float(p[LABEL].mean()), 4)} for n, p in parts.items()}
    summary["features"] = feature_names()
    (holdout / "split_summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps({k: v for k, v in summary.items() if k != "features"}))


if __name__ == "__main__":
    main()
