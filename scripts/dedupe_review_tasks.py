"""One-off data fix (Lesson 6B): close duplicate open review tasks created before the
one-open-task-per-claim rule existed, and add the missing lock records.

  python scripts/dedupe_review_tasks.py            # dry run: show what would change
  python scripts/dedupe_review_tasks.py --apply    # make the changes

For each claim with several pending_review tasks, the OLDEST stays open (the reviewer's queue
keeps its arrival order) and the others become status "superseded", pointing at the kept task.
Nothing is deleted: superseded tasks stay as an audit trail. Safe to run twice.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent_platform.repository import OPEN_LOCK, _open_lock, _table_name, open_lock_key  # noqa: E402

REGION = "ca-central-1"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()
    table = boto3.Session(region_name=REGION).resource("dynamodb").Table(_table_name("review-tasks"))

    items, kw = [], {}
    while True:
        page = table.scan(**kw)
        items += page.get("Items", [])
        if "LastEvaluatedKey" not in page:
            break
        kw["ExclusiveStartKey"] = page["LastEvaluatedKey"]
    locks = {i["claim_id"]: i for i in items if i.get("record_type") == OPEN_LOCK}
    open_by_claim = defaultdict(list)
    for i in items:
        # claim review tasks only: appeals tasks have their own status and are not affected
        if i.get("record_type") != OPEN_LOCK and i.get("status") == "pending_review":
            open_by_claim[i["claim_id"]].append(i)

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    plan = []
    for claim_id, tasks in sorted(open_by_claim.items()):
        tasks.sort(key=lambda t: t["created_at"])
        keep, extra = tasks[0], tasks[1:]
        lock = locks.get(claim_id)
        if lock and lock["task_id"] != keep["task_id"]:
            keep = next((t for t in tasks if t["task_id"] == lock["task_id"]), keep)  # respect an existing lock
            extra = [t for t in tasks if t["task_id"] != keep["task_id"]]
        plan.append({"claim_id": claim_id, "keep": keep["task_id"], "supersede": [t["task_id"] for t in extra],
                     "add_lock": lock is None})
        print(f"{claim_id}: keep {keep['task_id']} ({keep['created_at']}), supersede {len(extra)}, "
              f"{'add lock' if lock is None else 'lock present'}")
        if not args.apply:
            continue
        for t in extra:
            try:
                table.update_item(
                    Key={"idempotency_key": t["idempotency_key"]},
                    UpdateExpression="SET #st = :sup, superseded_by = :keep, superseded_at = :now",
                    ConditionExpression="#st = :pending",
                    ExpressionAttributeNames={"#st": "status"},
                    ExpressionAttributeValues={":sup": "superseded", ":keep": keep["task_id"], ":now": now,
                                               ":pending": "pending_review"})
            except ClientError as e:
                if e.response["Error"]["Code"] != "ConditionalCheckFailedException":
                    raise  # changed since the scan: leave it alone
        if lock is None:
            try:
                table.put_item(Item={"idempotency_key": open_lock_key(claim_id), **_open_lock(keep["idempotency_key"], keep)},
                               ConditionExpression="attribute_not_exists(idempotency_key)")
            except ClientError as e:
                if e.response["Error"]["Code"] != "ConditionalCheckFailedException":
                    raise

    total = sum(len(p["supersede"]) for p in plan)
    print(f"\n{'APPLIED' if args.apply else 'DRY RUN'}: {len(plan)} claims with open tasks, {total} duplicate(s) "
          f"{'superseded' if args.apply else 'would be superseded'}")
    if args.apply:
        out = Path(__file__).resolve().parents[1] / "results" / "data_fixes.jsonl"
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("a") as f:
            f.write(json.dumps({"at": now, "fix": "dedupe_review_tasks", "plan": plan}) + "\n")


if __name__ == "__main__":
    main()
