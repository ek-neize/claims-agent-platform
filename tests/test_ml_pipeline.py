"""Lesson 5B: the pipeline definition's guarantees, and the step scripts run end to end locally."""
import io
import json
import subprocess
import sys
import tarfile
from pathlib import Path

import pandas as pd
import pytest
import xgboost as xgb

from ml.features import LABEL, feature_names
from ml.generate_history import generate
from ml.pipeline.definition import HYPERPARAMETERS, build_definition

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def definition():
    return build_definition(region="ca-central-1", role_arn="arn:aws:iam::123456789012:role/r",
                            bucket="b", code_uri="s3://b/code/abc/", model_package_group="g")


def test_step_order_and_gate(definition):
    assert [s["Name"] for s in definition["Steps"]] == ["Prepare", "Train", "Evaluate", "GateCheck"]
    gate = definition["Steps"][3]["Arguments"]
    assert gate["Conditions"][0]["LeftValue"]["Std:JsonGet"]["Path"] == "gate.passed"
    assert [s["Type"] for s in gate["IfSteps"]] == ["RegisterModel"]
    assert [s["Type"] for s in gate["ElseSteps"]] == ["Fail"]


def test_registration_needs_a_human(definition):
    register = definition["Steps"][3]["Arguments"]["IfSteps"][0]["Arguments"]
    assert register["ModelApprovalStatus"] == "PendingManualApproval"
    assert "ORDER only" in register["ModelPackageDescription"]


def test_images_are_pinned_never_latest(definition):
    text = json.dumps(definition)
    assert ":latest" not in text and "sagemaker-xgboost:3.0-5" in text


def test_hyperparameters_match_local_training():
    from ml.train_local import XGB_PARAMS
    for k in ("max_depth", "eta", "subsample", "colsample_bytree", "min_child_weight", "seed"):
        assert float(HYPERPARAMETERS[k]) == float(XGB_PARAMS[k]), k
    assert HYPERPARAMETERS["eval_metric"] == XGB_PARAMS["eval_metric"]


def test_step_scripts_end_to_end(tmp_path):
    """prepare.py -> (train like the built-in container) -> evaluate.py, all on local files."""
    (tmp_path / "input").mkdir()
    generate(4000, seed=3).to_csv(tmp_path / "input" / "history.csv", index=False)
    subprocess.run([sys.executable, str(ROOT / "ml/pipeline/prepare.py"), "--base", str(tmp_path)], check=True)

    # the built-in algorithm reads headerless CSV, label first, and saves "xgboost-model" in model.tar.gz
    tr = pd.read_csv(tmp_path / "train/train.csv", header=None)
    va = pd.read_csv(tmp_path / "validation/validation.csv", header=None)
    assert tr.shape[1] == 1 + len(feature_names())
    params = {k: v for k, v in HYPERPARAMETERS.items() if k not in ("num_round", "early_stopping_rounds")}
    booster = xgb.train(params, xgb.DMatrix(tr.iloc[:, 1:].to_numpy(), label=tr[0].to_numpy()), num_boost_round=300,
                        evals=[(xgb.DMatrix(va.iloc[:, 1:].to_numpy(), label=va[0].to_numpy()), "validation")],
                        early_stopping_rounds=50, verbose_eval=False)
    (tmp_path / "model").mkdir()
    booster.save_model(str(tmp_path / "model" / "xgboost-model"))
    with tarfile.open(tmp_path / "model" / "model.tar.gz", "w:gz") as tar:
        tar.add(tmp_path / "model" / "xgboost-model", arcname="xgboost-model")
    (tmp_path / "model" / "xgboost-model").unlink()

    subprocess.run([sys.executable, str(ROOT / "ml/pipeline/evaluate.py"), "--base", str(tmp_path)], check=True)
    report = json.loads((tmp_path / "evaluation/evaluation.json").read_text())
    assert set(report["gate"]) == {"validation_precision_margin", "test_pr_auc_margin", "passed"}
    assert report["gate"]["passed"] in (0, 1)
    assert report["test"]["positives"] > 0 and LABEL not in feature_names()


def test_registry_metadata_meets_sagemaker_rules(definition):
    """CreateModelPackage rejects metadata values outside this pattern (found in run zo2n91361vf9)."""
    import re
    register = definition["Steps"][3]["Arguments"]["IfSteps"][0]["Arguments"]
    for key, value in register["CustomerMetadataProperties"].items():
        assert 1 <= len(value) <= 256 and re.fullmatch(r"[\w\s.:/=+\-@]*", value), (key, value)
