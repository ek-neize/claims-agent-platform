"""Show the claims review queue as a given user sees it (reads DynamoDB).

  python scripts/show_queue.py --user u-sam     # a claims reviewer: ordered queue
  python scripts/show_queue.py --user u-ana     # an analyst: not authorized, same answer as "not found"
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent_platform.identity import load_caller  # noqa: E402
from agent_platform.repository import DynamoRepository, DynamoTaskStore  # noqa: E402
from agent_platform.review_queue import list_review_queue  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--user", required=True)
    args = ap.parse_args()
    repo = DynamoRepository()
    caller = load_caller(args.user, repo)
    result = list_review_queue(caller, store=DynamoTaskStore(), repo=repo)
    if not result["ok"]:
        print(json.dumps(result))
        return
    print(f"{result['total_visible']} pending tasks visible to {args.user}.  {result['note']}")
    for i, item in enumerate(result["queue"], 1):
        score = f"{item['rework_score']:.3f}" if item["rework_score"] is not None else "  -  "
        print(f"  {i:2d}. {score}  {item['claim_id']}  {item['task_id']}  {item['created_at']}  "
              f"[{item['order_basis']}{', ' + item['rework_model'] if item['rework_model'] else ''}]")


if __name__ == "__main__":
    main()
