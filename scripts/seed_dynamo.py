"""Load the fictional users and claims (with document text) into DynamoDB.

Run after `terraform apply`:
    python scripts/seed_dynamo.py            # uses claims-agent-dev-* tables
    python scripts/seed_dynamo.py --env dev --dry-run

Safe to re-run: items are overwritten with the same content. Review tasks are not touched.
Only the public claim fields are loaded; the answer key in eval/ never goes to AWS.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"


def read_document(doc_id: str) -> str:
    text = (DATA / "documents" / f"{doc_id}.md").read_text(encoding="utf-8")
    return text.split("---", 2)[2].strip() if text.startswith("---") else text


def build_appeals() -> list[dict]:
    appeals = []
    for path in sorted((DATA / "appeals").glob("*.json")):
        appeal = json.loads(path.read_text())
        assert not any(k.startswith("_") for k in appeal), f"answer-key field in {path.name}"
        appeal["new_documents"] = [{**d, "content": read_document(d["doc_id"])} for d in appeal["new_documents"]]
        appeals.append(appeal)
    return appeals


def build_items() -> tuple[list[dict], list[dict]]:
    users = json.loads((DATA / "users.json").read_text())
    cases = []
    for path in sorted((DATA / "claims").glob("*.json")):
        claim = json.loads(path.read_text())
        assert not any(k.startswith("_") for k in claim), f"answer-key field in {path.name}"
        claim["documents"] = [{**d, "content": read_document(d["doc_id"])} for d in claim["documents"]]
        cases.append(claim)
    return users, cases


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--env", default="dev")
    ap.add_argument("--region", default="ca-central-1")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    users, cases = build_items()
    prefix = f"claims-agent-{args.env}"
    print(f"{len(users)} users, {len(cases)} cases -> {prefix}-users, {prefix}-cases ({args.region})")
    if args.dry_run:
        print(json.dumps(cases[0], indent=2)[:600])
        return

    import boto3
    db = boto3.Session(region_name=args.region).resource("dynamodb")
    appeals = build_appeals()
    for table_name, items in ((f"{prefix}-users", users), (f"{prefix}-cases", cases), (f"{prefix}-appeals", appeals)):
        table = db.Table(table_name)
        with table.batch_writer() as batch:
            for item in items:
                batch.put_item(Item=item)
        print(f"  wrote {len(items)} items to {table_name}")


if __name__ == "__main__":
    main()
