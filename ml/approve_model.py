"""Human approval (or rejection) of a registered rework-score model, with the evidence on screen.

  python ml/approve_model.py --version 2                       # show the evidence only
  python ml/approve_model.py --version 2 --decision approve \\
      --by "Ekow Ashun" --reason "Beats the rule on both gate metrics; order-only use; ..."

Every decision is written to the Model Registry (ApprovalDescription) and to
results/ml/approvals.jsonl, so "who approved this model, and why" always has an answer.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import boto3

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ml.features import feature_set_id  # noqa: E402

REGION, GROUP = "ca-central-1", "claims-rework-score"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", type=int, required=True)
    ap.add_argument("--decision", choices=["approve", "reject"])
    ap.add_argument("--by")
    ap.add_argument("--reason")
    args = ap.parse_args()

    session = boto3.Session(region_name=REGION)
    sm, s3 = session.client("sagemaker"), session.client("s3")
    arn = f"arn:aws:sagemaker:{REGION}:{session.client('sts').get_caller_identity()['Account']}:model-package/{GROUP}/{args.version}"
    pkg = sm.describe_model_package(ModelPackageName=arn)
    meta = pkg.get("CustomerMetadataProperties", {})
    print(f"model {GROUP} v{args.version}: {pkg['ModelApprovalStatus']}  (created {pkg['CreationTime']:%Y-%m-%d %H:%M})")
    feature_ok = meta.get("feature_set") == feature_set_id()
    print(f"  feature set: {meta.get('feature_set', 'NOT RECORDED')}  "
          f"{'matches the current serving code' if feature_ok else 'DOES NOT MATCH the current serving code ' + feature_set_id()}")

    uri = pkg["ModelMetrics"]["ModelQuality"]["Statistics"]["S3Uri"]
    bucket, key = uri.removeprefix("s3://").split("/", 1)
    ev = json.loads(s3.get_object(Bucket=bucket, Key=key)["Body"].read())
    print(f"  gate: {ev['gate']}")
    for split in ("validation", "test"):
        m, r = ev[split]["model"], ev[split]["rule"]
        print(f"  {split:10s} precision@20%  model {m['precision@20%']:.3f}  rule {r['precision@20%']:.3f}   "
              f"PR-AUC  model {m['pr_auc']:.3f}  rule {r['pr_auc']:.3f}   ({ev[split]['positives']} reworked of {ev[split]['rows']})")

    if not args.decision:
        print("\nno decision given: evidence shown only")
        return
    if not args.by or not args.reason or len(args.reason) < 20:
        raise SystemExit("a decision needs --by and a --reason of at least 20 characters")
    if args.decision == "approve" and not feature_ok:
        raise SystemExit("refusing to approve: this model's feature set does not match what the platform can score")

    status = "Approved" if args.decision == "approve" else "Rejected"
    sm.update_model_package(ModelPackageArn=arn, ModelApprovalStatus=status,
                            ApprovalDescription=f"{args.by}: {args.reason}"[:1024])
    record = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "model": f"{GROUP}/{args.version}",
              "decision": status, "by": args.by, "reason": args.reason, "gate": ev["gate"],
              "feature_set": meta.get("feature_set")}
    out = ROOT / "results/ml"
    out.mkdir(parents=True, exist_ok=True)
    with (out / "approvals.jsonl").open("a") as f:
        f.write(json.dumps(record) + "\n")
    print(f"\n{GROUP} v{args.version} -> {status}, recorded in results/ml/approvals.jsonl")


if __name__ == "__main__":
    main()
