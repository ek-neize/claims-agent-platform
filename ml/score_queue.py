"""Score the open claims review queue with the APPROVED rework model (Lesson 5C).

  python ml/score_queue.py --dry-run     # build features from DynamoDB, show them, write nothing
  python ml/score_queue.py               # batch transform -> parity check -> write scores

Safety checks, in order (any failure stops before anything is written):
  1. use only the newest model version with status Approved
  2. its recorded feature set must match this code's feature set
  3. SageMaker Batch Transform scores the tasks (no always-on endpoint)
  4. parity: the same model scored locally must give the same numbers as the container
  5. write rework_score + model version onto pending review tasks only (conditional update)
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import boto3
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from agent_platform.repository import DynamoRepository, DynamoTaskStore, _table_name  # noqa: E402
from ml.features import feature_set_id  # noqa: E402
from ml.pipeline.evaluate import load_booster, predict  # noqa: E402
from ml.serving import feature_matrix, unscorable_reason  # noqa: E402

REGION, GROUP = "ca-central-1", "claims-rework-score"
PARITY_TOLERANCE = 1e-4


def approved_model(sm) -> dict:
    pkgs = sm.list_model_packages(ModelPackageGroupName=GROUP, ModelApprovalStatus="Approved",
                                  SortBy="CreationTime", SortOrder="Descending", MaxResults=1)["ModelPackageSummaryList"]
    if not pkgs:
        raise SystemExit("no Approved model version: approve one with ml/approve_model.py first")
    pkg = sm.describe_model_package(ModelPackageName=pkgs[0]["ModelPackageArn"])
    recorded = pkg.get("CustomerMetadataProperties", {}).get("feature_set")
    if recorded != feature_set_id():
        raise SystemExit(f"approved model v{pkg['ModelPackageVersion']} was trained on feature set {recorded}, "
                         f"this code builds {feature_set_id()}: refusing to score")
    return pkg


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    session = boto3.Session(region_name=REGION)
    sm, s3 = session.client("sagemaker"), session.client("s3")

    store, repo = DynamoTaskStore(), DynamoRepository()
    tasks = sorted((t for t in store.all() if t.get("status") == "pending_review"), key=lambda t: t["created_at"])
    if not tasks:
        raise SystemExit("no pending review tasks to score")
    claims = {t["task_id"]: repo.get_claim(t["claim_id"]) for t in tasks}
    unscorable = {t["task_id"]: unscorable_reason(claims[t["task_id"]]) for t in tasks}
    unscorable = {k: v for k, v in unscorable.items() if v}
    all_tasks, tasks = tasks, [t for t in tasks if t["task_id"] not in unscorable]
    X = feature_matrix([(claims[t["task_id"]], t["draft"]) for t in tasks])
    print(f"{len(all_tasks)} pending review tasks: {len(tasks)} scorable, {len(unscorable)} flagged as unscorable "
          f"{sorted(set(unscorable.values()))}; {X.shape[1]} features (feature set {feature_set_id()})")
    if args.dry_run:
        show = X.copy()
        show.insert(0, "claim_id", [t["claim_id"] for t in tasks])
        print(show.to_string(index=False, max_colwidth=12))
        return

    pkg = approved_model(sm)
    version = pkg["ModelPackageVersion"]
    model_data = pkg["InferenceSpecification"]["Containers"][0]["ModelDataUrl"]
    tf = json.loads(subprocess.run(["terraform", "output", "-json"], cwd=ROOT / "infra/terraform",
                                   check=True, capture_output=True, text=True).stdout)
    bucket, role = tf["ml_bucket"]["value"], tf["sagemaker_ml_role_arn"]["value"]
    run_id = f"rework-v{version}-{datetime.now(timezone.utc):%Y%m%dT%H%M%S}"
    print(f"using approved model v{version}; run {run_id}")

    # 3. Batch Transform: features only, no header, one row per task, same order as `tasks`
    prefix = f"scoring/{run_id}"
    s3.put_object(Bucket=bucket, Key=f"{prefix}/input/features.csv",
                  Body=X.to_csv(header=False, index=False).encode())
    sm.create_model(ModelName=run_id, ExecutionRoleArn=role,
                    PrimaryContainer={"ModelPackageName": pkg["ModelPackageArn"]})
    try:
        sm.create_transform_job(
            TransformJobName=run_id, ModelName=run_id,
            TransformInput={"DataSource": {"S3DataSource": {"S3DataType": "S3Prefix",
                                                            "S3Uri": f"s3://{bucket}/{prefix}/input/"}},
                            "ContentType": "text/csv", "SplitType": "Line"},
            TransformOutput={"S3OutputPath": f"s3://{bucket}/{prefix}/output/", "AssembleWith": "Line"},
            TransformResources={"InstanceType": "ml.m5.large", "InstanceCount": 1})
        print("batch transform started (usually 4-7 minutes, mostly instance start-up)...")
        sm.get_waiter("transform_job_completed_or_stopped").wait(
            TransformJobName=run_id, WaiterConfig={"Delay": 30, "MaxAttempts": 60})
    finally:
        job = sm.describe_transform_job(TransformJobName=run_id)
        sm.delete_model(ModelName=run_id)  # the model object is only a pointer; the registry keeps the version
    if job["TransformJobStatus"] != "Completed":
        raise SystemExit(f"transform {job['TransformJobStatus']}: {job.get('FailureReason')}")
    body = s3.get_object(Bucket=bucket, Key=f"{prefix}/output/features.csv.out")["Body"].read().decode()
    cloud = np.array([float(line.split(",")[0]) for line in body.strip().splitlines()])
    if len(cloud) != len(tasks):
        raise SystemExit(f"got {len(cloud)} scores for {len(tasks)} tasks: refusing to write")

    # 4. parity: the evaluated model, scored locally, must match the container
    m_bucket, m_key = model_data.removeprefix("s3://").split("/", 1)
    with tempfile.TemporaryDirectory() as tmp:
        s3.download_file(m_bucket, m_key, f"{tmp}/model.tar.gz")
        booster = load_booster(Path(tmp))
        local_eval = predict(booster, X)  # how the Evaluate step scored (best iteration)
        local_all = booster.predict(__import__("xgboost").DMatrix(X.to_numpy(), feature_names=booster.feature_names))
    diff_eval, diff_all = float(np.max(np.abs(cloud - local_eval))), float(np.max(np.abs(cloud - local_all)))
    print(f"parity: max |cloud - evaluated method| = {diff_eval:.2e}; max |cloud - all trees| = {diff_all:.2e}")
    if diff_eval > PARITY_TOLERANCE:
        raise SystemExit("PARITY FAILED: the container does not score the way the Evaluate step did, "
                         "so the approved metrics would not describe these scores. Nothing written.")

    # 5. write: pending tasks only, never touch the draft
    table = boto3.Session(region_name=REGION).resource("dynamodb").Table(_table_name("review-tasks"))
    scored_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    written = []
    for task, score in zip(tasks, cloud):
        table.update_item(
            Key={"idempotency_key": task["idempotency_key"]},
            UpdateExpression="SET rework_score = :s, rework_model = :m, rework_scored_at = :t",
            ConditionExpression="attribute_exists(idempotency_key) AND #st = :pending",
            ExpressionAttributeNames={"#st": "status"},
            ExpressionAttributeValues={":s": Decimal(f"{score:.4f}"), ":m": f"{GROUP}/{version}",
                                       ":t": scored_at, ":pending": "pending_review"})
        written.append({"task_id": task["task_id"], "claim_id": task["claim_id"], "score": round(float(score), 4)})
    for task in all_tasks:
        if task["task_id"] in unscorable:
            table.update_item(
                Key={"idempotency_key": task["idempotency_key"]},
                UpdateExpression="SET rework_unscorable = :r, rework_model = :m, rework_scored_at = :t REMOVE rework_score",
                ConditionExpression="attribute_exists(idempotency_key) AND #st = :pending",
                ExpressionAttributeNames={"#st": "status"},
                ExpressionAttributeValues={":r": unscorable[task["task_id"]], ":m": f"{GROUP}/{version}",
                                           ":t": scored_at, ":pending": "pending_review"})
    print(f"wrote scores to {len(written)} tasks; flagged {len(unscorable)} as unscorable")
    for w in sorted(written, key=lambda w: -w["score"]):
        print(f"  {w['score']:.3f}  {w['claim_id']}  {w['task_id']}")
    out = ROOT / "results/ml"
    out.mkdir(parents=True, exist_ok=True)
    with (out / "scoring_runs.jsonl").open("a") as f:
        f.write(json.dumps({"run": run_id, "model": f"{GROUP}/{version}", "feature_set": feature_set_id(),
                            "parity_max_diff": diff_eval, "scored_at": scored_at, "tasks": written,
                            "unscorable": unscorable}) + "\n")


if __name__ == "__main__":
    main()
