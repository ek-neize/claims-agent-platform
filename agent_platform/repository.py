"""Where tool data lives. Two interchangeable backends with the same contract:

    FileRepository / FileTaskStore      local files under data/ and .state/  (development, tests)
    DynamoRepository / DynamoTaskStore  DynamoDB tables in ca-central-1       (Lambda, deployed)

The tools in tools.py only talk to these interfaces, so their behaviour (authorization,
validation, idempotency) is identical in both places.
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from .config import AWS_REGION, DATA_DIR, STATE_DIR


# ---------------------------------------------------------------------------
# Claims and users
# ---------------------------------------------------------------------------

class FileRepository:
    def get_claim(self, claim_id: str) -> dict | None:
        path = DATA_DIR / "claims" / f"{claim_id}.json"
        if not path.exists():
            return None
        claim = json.loads(path.read_text())
        for d in claim["documents"]:
            text = (DATA_DIR / "documents" / f"{d['doc_id']}.md").read_text(encoding="utf-8")
            d["content"] = text.split("---", 2)[2].strip() if text.startswith("---") else text
        return claim

    def get_appeal(self, appeal_id: str) -> dict | None:
        path = DATA_DIR / "appeals" / f"{appeal_id}.json"
        if not path.exists():
            return None
        appeal = json.loads(path.read_text())
        for d in appeal["new_documents"]:
            text = (DATA_DIR / "documents" / f"{d['doc_id']}.md").read_text(encoding="utf-8")
            d["content"] = text.split("---", 2)[2].strip() if text.startswith("---") else text
        return appeal

    def find_appeal_id_for_claim(self, claim_id: str) -> str | None:
        """Most recent appeal on a claim (analysts usually ask by claim ID)."""
        found = [json.loads(p.read_text()) for p in (DATA_DIR / "appeals").glob("*.json")]
        found = [a for a in found if a["claim_id"] == claim_id]
        return max(found, key=lambda a: a["appeal_filed_date"])["appeal_id"] if found else None

    def get_user(self, user_id: str) -> dict | None:
        for u in json.loads((DATA_DIR / "users.json").read_text()):
            if u["user_id"] == user_id:
                return u
        return None


def _plain(value):
    """DynamoDB returns numbers as Decimal; convert back to int/float for JSON."""
    from decimal import Decimal
    if isinstance(value, list):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    return value


def _table_name(kind: str) -> str:
    env = os.environ.get("CLAIMS_ENV", "dev")
    return os.environ.get(f"{kind.upper()}_TABLE", f"claims-agent-{env}-{kind}")


def _dynamodb(resource=None):
    if resource is not None:
        return resource
    import boto3
    return boto3.Session(region_name=AWS_REGION).resource("dynamodb")


class DynamoRepository:
    def __init__(self, resource=None):
        db = _dynamodb(resource)
        self.cases = db.Table(_table_name("cases"))
        self.users = db.Table(_table_name("users"))
        self.appeals = db.Table(_table_name("appeals"))

    def get_claim(self, claim_id: str) -> dict | None:
        item = self.cases.get_item(Key={"claim_id": claim_id}).get("Item")
        return _plain(item) if item else None

    def get_appeal(self, appeal_id: str) -> dict | None:
        item = self.appeals.get_item(Key={"appeal_id": appeal_id}).get("Item")
        return _plain(item) if item else None

    def find_appeal_id_for_claim(self, claim_id: str) -> str | None:
        from boto3.dynamodb.conditions import Key
        items = self.appeals.query(IndexName="claim_id-index",
                                   KeyConditionExpression=Key("claim_id").eq(claim_id)).get("Items", [])
        return max(items, key=lambda a: a["appeal_filed_date"])["appeal_id"] if items else None

    def get_user(self, user_id: str) -> dict | None:
        item = self.users.get_item(Key={"user_id": user_id}).get("Item")
        return _plain(item) if item else None


# ---------------------------------------------------------------------------
# Review tasks (idempotent writes)
# ---------------------------------------------------------------------------

OPEN_LOCK = "open_task_lock"  # record_type of the "this claim has an open task" marker


def open_lock_key(claim_id: str) -> str:
    return f"open#{claim_id}"


class FileTaskStore:
    """put_if_absent(key, task) -> (stored_task, created).
    put_claim_task(key, task) -> (stored_task, created, reason): also at most ONE open task per claim."""

    def __init__(self, path: Path | None = None):
        self.path = path or (STATE_DIR / "review_tasks.json")
        self._lock = threading.Lock()

    def _read(self) -> dict:
        return json.loads(self.path.read_text()) if self.path.exists() else {}

    def put_if_absent(self, key: str, task: dict) -> tuple[dict, bool]:
        with self._lock:
            data = self._read()
            if key in data:
                return data[key], False
            data[key] = task
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(data, indent=2))
            return task, True

    def put_claim_task(self, key: str, task: dict) -> tuple[dict, bool, str]:
        with self._lock:
            data = self._read()
            if key in data:
                return data[key], False, "replay"
            lock = data.get(open_lock_key(task["claim_id"]))
            if lock:
                return data.get(lock["task_key"], lock), False, "open_task_exists"
            data[key] = task
            data[open_lock_key(task["claim_id"])] = _open_lock(key, task)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(data, indent=2))
            return task, True, "created"

    def get(self, key: str) -> dict | None:
        return self._read().get(key)

    def all(self) -> list[dict]:
        return [t for t in self._read().values() if t.get("record_type") != OPEN_LOCK]


class DynamoTaskStore:
    """Same contract, enforced by DynamoDB: a conditional write succeeds only once per key."""

    def __init__(self, resource=None):
        self.table = _dynamodb(resource).Table(_table_name("review-tasks"))

    def put_if_absent(self, key: str, task: dict) -> tuple[dict, bool]:
        from botocore.exceptions import ClientError
        try:
            self.table.put_item(Item={"idempotency_key": key, **task},
                                ConditionExpression="attribute_not_exists(idempotency_key)")
            return task, True
        except ClientError as e:
            if e.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
            return self.get(key), False

    def put_claim_task(self, key: str, task: dict) -> tuple[dict, bool, str]:
        """Write the task AND its claim's open-task lock in one transaction: both or neither.
        Two requests racing for the same claim cannot both succeed, even on different Lambdas."""
        from botocore.exceptions import ClientError
        # table.meta.client is boto3's "resource" client: it converts Python values to DynamoDB types
        # itself, so items are passed as plain dicts (floats as Decimal), not pre-serialised.
        item = _dynamo_safe
        lock_key = open_lock_key(task["claim_id"])
        try:
            self.table.meta.client.transact_write_items(TransactItems=[
                {"Put": {"TableName": self.table.name, "Item": item({"idempotency_key": key, **task}),
                         "ConditionExpression": "attribute_not_exists(idempotency_key)"}},
                {"Put": {"TableName": self.table.name, "Item": item({"idempotency_key": lock_key, **_open_lock(key, task)}),
                         "ConditionExpression": "attribute_not_exists(idempotency_key)"}},
            ])
            return task, True, "created"
        except ClientError as e:
            if e.response["Error"]["Code"] != "TransactionCanceledException":
                raise
            codes = [r.get("Code") for r in e.response.get("CancellationReasons", [])]
            if codes and codes[0] == "ConditionalCheckFailed":
                return self.get(key), False, "replay"
            lock = self.get(lock_key)
            if lock is None:
                raise  # cancelled for another reason (throttling, conflict): let the caller retry
            return self.get(lock["task_key"]) or lock, False, "open_task_exists"

    def get(self, key: str) -> dict | None:
        item = self.table.get_item(Key={"idempotency_key": key}, ConsistentRead=True).get("Item")
        if not item:
            return None
        item = _plain(item)
        item.pop("idempotency_key", None)
        return item

    def all(self) -> list[dict]:
        items, kw = [], {}
        while True:  # scan pages: one call returns at most 1 MB
            page = self.table.scan(**kw)
            items += page.get("Items", [])
            if "LastEvaluatedKey" not in page:
                break
            kw["ExclusiveStartKey"] = page["LastEvaluatedKey"]
        return [_plain(i) for i in items if i.get("record_type") != OPEN_LOCK]


def _open_lock(task_key: str, task: dict) -> dict:
    return {"record_type": OPEN_LOCK, "claim_id": task["claim_id"], "task_id": task["task_id"],
            "task_key": task_key, "created_at": task["created_at"]}


def _dynamo_safe(d: dict) -> dict:
    """The low-level DynamoDB serializer rejects floats; route through JSON with Decimal."""
    from decimal import Decimal
    return json.loads(json.dumps(d), parse_float=Decimal)


def default_backend():
    """CLAIMS_BACKEND=dynamodb in Lambda; files everywhere else."""
    if os.environ.get("CLAIMS_BACKEND", "file") == "dynamodb":
        return DynamoRepository(), DynamoTaskStore()
    return FileRepository(), FileTaskStore()
