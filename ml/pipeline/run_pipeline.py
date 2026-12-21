"""Create or update the rework-score pipeline in SageMaker, start a run, and (optionally) wait for it.

  python ml/pipeline/run_pipeline.py --dry-run     # print the definition, touch nothing
  python ml/pipeline/run_pipeline.py --wait        # upload code + data, upsert, run, report

Reads the bucket, role and model package group from `terraform output`.
Code is uploaded to s3://<bucket>/code/<content hash>/, so every run records exactly which
code it used, and an unchanged code base re-uses the same prefix.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import boto3

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from ml.pipeline.definition import build_definition  # noqa: E402

REGION = "ca-central-1"
PIPELINE_NAME = "claims-rework-score"
CODE_FILES = [ROOT / "ml/pipeline/prepare.py", ROOT / "ml/pipeline/evaluate.py",
              ROOT / "ml/features.py", ROOT / "ml/metrics.py"]
DATA_FILE = ROOT / "data/ml/claims_history.csv"


def tf_outputs() -> dict:
    raw = subprocess.run(["terraform", "output", "-json"], cwd=ROOT / "infra/terraform",
                         check=True, capture_output=True, text=True).stdout
    out = {k: v["value"] for k, v in json.loads(raw).items()}
    missing = {"ml_bucket", "sagemaker_ml_role_arn", "model_package_group"} - set(out)
    if missing:
        raise SystemExit(f"terraform outputs missing {sorted(missing)}: run terraform apply first")
    return out


def sha256(paths) -> str:
    h = hashlib.sha256()
    for p in paths:
        h.update(p.name.encode()); h.update(p.read_bytes())
    return h.hexdigest()[:12]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--wait", action="store_true")
    args = ap.parse_args()

    code_hash = sha256(CODE_FILES)
    if args.dry_run:
        d = build_definition(region=REGION, role_arn="arn:aws:iam::<account>:role/<role>", bucket="<bucket>",
                             code_uri=f"s3://<bucket>/code/{code_hash}/", model_package_group="claims-rework-score")
        print(json.dumps(d, indent=2))
        return

    if not DATA_FILE.exists():
        raise SystemExit("data/ml/claims_history.csv missing: run python ml/generate_history.py")
    tf = tf_outputs()
    bucket, role, group = tf["ml_bucket"], tf["sagemaker_ml_role_arn"], tf["model_package_group"]
    session = boto3.Session(region_name=REGION)
    s3, sm = session.client("s3"), session.client("sagemaker")

    code_prefix = f"code/{code_hash}/"
    for p in CODE_FILES:
        s3.upload_file(str(p), bucket, code_prefix + p.name)
    data_hash = sha256([DATA_FILE])
    data_key = f"data/{data_hash}/claims_history.csv"
    s3.upload_file(str(DATA_FILE), bucket, data_key)
    print(f"code  s3://{bucket}/{code_prefix}  ({len(CODE_FILES)} files)")
    print(f"data  s3://{bucket}/{data_key}")

    definition = json.dumps(build_definition(region=REGION, role_arn=role, bucket=bucket,
                                             code_uri=f"s3://{bucket}/{code_prefix}", model_package_group=group))
    try:
        sm.describe_pipeline(PipelineName=PIPELINE_NAME)
        sm.update_pipeline(PipelineName=PIPELINE_NAME, PipelineDefinition=definition, RoleArn=role)
        print(f"updated pipeline {PIPELINE_NAME}")
    except sm.exceptions.ResourceNotFound:
        sm.create_pipeline(PipelineName=PIPELINE_NAME, PipelineDefinition=definition, RoleArn=role,
                           PipelineDescription="Rework score for review-queue order (ADR-0003)")
        print(f"created pipeline {PIPELINE_NAME}")

    run = sm.start_pipeline_execution(
        PipelineName=PIPELINE_NAME,
        PipelineExecutionDisplayName=f"run-{datetime.now(timezone.utc):%Y%m%dT%H%M%S}",
        PipelineParameters=[{"Name": "InputData", "Value": f"s3://{bucket}/{data_key}"}])
    arn = run["PipelineExecutionArn"]
    exec_id = arn.rsplit("/", 1)[-1]
    print(f"started {exec_id}")
    if not args.wait:
        return

    seen = {}
    while True:
        status = sm.describe_pipeline_execution(PipelineExecutionArn=arn)["PipelineExecutionStatus"]
        steps = sm.list_pipeline_execution_steps(PipelineExecutionArn=arn, SortOrder="Ascending")["PipelineExecutionSteps"]
        for s in steps:
            if seen.get(s["StepName"]) != s["StepStatus"]:
                seen[s["StepName"]] = s["StepStatus"]
                reason = f"  ({s['FailureReason'][:200]})" if s.get("FailureReason") else ""
                print(f"  {datetime.now():%H:%M:%S}  {s['StepName']:18s} {s['StepStatus']}{reason}")
        if status in ("Succeeded", "Failed", "Stopped"):
            break
        time.sleep(30)
    print(f"pipeline {status}")

    git = lambda *a: subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True).stdout.strip()  # noqa: E731
    record = {"execution_id": exec_id, "status": status, "code_hash": code_hash, "data_hash": data_hash,
              "git_commit": git("rev-parse", "--short", "HEAD"), "uncommitted_changes": bool(git("status", "--porcelain")),
              "steps": seen, "finished_at": datetime.now(timezone.utc).isoformat()}
    try:
        body = s3.get_object(Bucket=bucket, Key=f"runs/{exec_id}/Evaluate/evaluation/evaluation.json")["Body"].read()
        ev = json.loads(body)
        record["evaluation"] = ev
        print("gate:", json.dumps(ev["gate"]))
        for split in ("validation", "test"):
            print(f"  {split:10s} model {ev[split]['model']}")
            print(f"  {'':10s} rule  {ev[split]['rule']}")
    except s3.exceptions.NoSuchKey:
        print("no evaluation.json (the run stopped before the Evaluate step)")
    pkgs = sm.list_model_packages(ModelPackageGroupName=group, SortBy="CreationTime", SortOrder="Descending", MaxResults=1)
    if pkgs["ModelPackageSummaryList"]:
        p = pkgs["ModelPackageSummaryList"][0]
        record["latest_model_package"] = {"arn": p["ModelPackageArn"], "status": p["ModelApprovalStatus"]}
        print(f"latest model package: {p['ModelPackageArn'].rsplit('/', 2)[-2:]}  {p['ModelApprovalStatus']}")
    out = ROOT / "results/ml"
    out.mkdir(parents=True, exist_ok=True)
    with (out / "pipeline_runs.jsonl").open("a") as f:
        f.write(json.dumps(record, default=str) + "\n")


if __name__ == "__main__":
    main()
