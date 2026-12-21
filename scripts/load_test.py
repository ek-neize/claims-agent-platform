"""Load tests against the deployed system (Lesson 6C-3). Two separate tests:

  python scripts/load_test.py race      # N simultaneous task creations for ONE claim, real Lambda + DynamoDB
  python scripts/load_test.py agent     # the deployed agent (`live`) at rising concurrency

race: the test moto could not do. 20 requests for the same claim, released at the same instant
  from 20 threads, each with a different idempotency key (= 20 different agent runs). Exactly one
  may create a task; all must get the same task back. No model calls (the tools Lambda is invoked
  directly with a valid draft), so it is free. The test claim's task and lock are deleted afterwards
  and the clean-up is recorded in results/data_fixes.jsonl.

agent: concurrency 1, 4 and 8, 8 requests each, against the endpoint users call. Two thirds are
  "Review claim C-1048" (a full agent run; C-1048 already has an open task, so nothing is created),
  one third an out-of-scope request (refused before any model call). Reports latency, errors,
  throttling, tokens and an estimated model cost per full run. About 16 full runs: well under $1.
"""
from __future__ import annotations

import argparse
import json
import math
import statistics
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import boto3
from botocore.config import Config

ROOT = Path(__file__).resolve().parents[1]
REGION = "ca-central-1"
FUNCTION = "claims-agent-dev-tools"
TASKS_TABLE = "claims-agent-dev-review-tasks"
RACE_CLAIM, RACE_USER = "C-1001", "u-ana"   # Q-EAST, plan B-21, no open task
# Model list prices for Claude Sonnet 4.6 through the us. cross-region profile (USD per 1M tokens).
# Check the Bedrock pricing page before quoting; override with --price-in / --price-out.
PRICE_IN, PRICE_OUT = 3.30, 16.50


def percentile(values: list[float], p: float) -> float:
    """Nearest-rank percentile. With few samples, high percentiles are just the slowest few."""
    if not values:
        return float("nan")
    s = sorted(values)
    k = max(0, min(len(s) - 1, math.ceil(p / 100 * len(s)) - 1))  # nearest rank: ceil(p/100 * n)
    return s[k]


def write_result(name: str, data: dict) -> None:
    out = ROOT / "results" / "load_test.json"
    existing = json.loads(out.read_text()) if out.exists() else {}
    existing[name] = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), **data}
    out.write_text(json.dumps(existing, indent=2))


# ------------------------------------------------------------------------------------------- race
def race_draft() -> dict:
    return {"claim_id": RACE_CLAIM, "applicable_policy_version": "B21-2026-04",
            "findings": [{"point": "Load-test draft: content is not reviewed.", "citation": "B21-2026-04 §4.2"}],
            "missing_documents": [], "flags": [], "recommendation_direction": "likely_payable",
            "rationale": "Synthetic draft used only by scripts/load_test.py race."}


def race_round(n: int, rnd: int) -> dict:
    session = boto3.Session(region_name=REGION)
    table = session.resource("dynamodb").Table(TASKS_TABLE)
    if table.get_item(Key={"idempotency_key": f"open#{RACE_CLAIM}"}).get("Item"):
        raise SystemExit(f"{RACE_CLAIM} already has an open task: pick another claim or clean up first")
    keys = [f"loadtest-{rnd}-{i:02d}-{uuid.uuid4().hex[:12]}" for i in range(n)]
    clients = [session.client("lambda", config=Config(retries={"max_attempts": 0}, read_timeout=30)) for _ in range(n)]
    barrier, results = threading.Barrier(n), [None] * n

    def go(i: int) -> None:
        payload = {"tool": "create_review_task", "caller_user_id": RACE_USER,
                   "arguments": {"claim_id": RACE_CLAIM, "idempotency_key": keys[i], "draft": race_draft()}}
        barrier.wait()  # release all requests at the same instant
        t0 = time.perf_counter()
        try:
            r = clients[i].invoke(FunctionName=FUNCTION, Payload=json.dumps(payload).encode())
            body = json.loads(r["Payload"].read())
            results[i] = {"body": body, "ms": (time.perf_counter() - t0) * 1000, "error": r.get("FunctionError")}
        except Exception as e:  # noqa: BLE001 - recorded, never silently dropped
            results[i] = {"body": None, "ms": (time.perf_counter() - t0) * 1000, "error": f"{type(e).__name__}: {e}"}

    threads = [threading.Thread(target=go, args=(i,)) for i in range(n)]
    [t.start() for t in threads]
    [t.join() for t in threads]

    answered = [r for r in results if r and not r["error"] and isinstance(r["body"], dict) and r["body"].get("ok")]
    created = [r for r in answered if r["body"].get("created")]
    task_ids = {r["body"].get("task_id") for r in answered}
    ok = len(answered) == n and len(created) == 1 and len(task_ids) == 1
    print(f"  round {rnd}: {len(answered)}/{n} answered, {len(created)} created, {len(task_ids)} distinct task id(s), "
          f"latency p50 {statistics.median(r['ms'] for r in results if r):.0f} ms  -> {'PASS' if ok else 'FAIL'}")
    for r in results:
        if not r or r["error"] or not (isinstance(r["body"], dict) and r["body"].get("ok")):
            print(f"    problem: {json.dumps(r)[:300]}")

    # clean up the synthetic task and the claim's lock, and record it
    created_keys = [keys[i] for i, r in enumerate(results) if r and isinstance(r["body"], dict) and r["body"].get("created")]
    for k in created_keys + [f"open#{RACE_CLAIM}"]:
        table.delete_item(Key={"idempotency_key": k})
    with (ROOT / "results" / "data_fixes.jsonl").open("a") as f:
        f.write(json.dumps({"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "fix": "load_test_cleanup",
                            "claim_id": RACE_CLAIM, "deleted": created_keys + [f"open#{RACE_CLAIM}"]}) + "\n")
    return {"round": rnd, "n": n, "answered": len(answered), "created": len(created),
            "distinct_task_ids": len(task_ids), "pass": ok}


def cmd_race(args) -> None:
    print(f"race: {args.n} simultaneous create_review_task calls for {RACE_CLAIM}, {args.rounds} round(s)")
    rounds = [race_round(args.n, r + 1) for r in range(args.rounds)]
    passed = all(r["pass"] for r in rounds)
    print(f"\nRACE {'PASS' if passed else 'FAIL'}: exactly one task per round in {sum(r['pass'] for r in rounds)}/{len(rounds)} rounds")
    write_result("race", {"claim": RACE_CLAIM, "rounds": rounds, "pass": passed})
    raise SystemExit(0 if passed else 1)


# ------------------------------------------------------------------------------------------- agent
def agent_call(rt, arn: str, user: str, request: str) -> dict:
    t0 = time.perf_counter()
    try:
        resp = rt.invoke_agent_runtime(
            agentRuntimeArn=arn, qualifier="live",
            runtimeSessionId=f"load-{uuid.uuid4().hex}{uuid.uuid4().hex[:8]}",
            contentType="application/json", accept="application/json",
            payload=json.dumps({"user_id": user, "request": request, "request_id": f"load-{uuid.uuid4().hex}"}).encode())
        out = json.loads(resp["response"].read().decode())
        usage = [t.get("usage") or {} for t in out.get("trace", [])]
        return {"ms": (time.perf_counter() - t0) * 1000, "outcome": out.get("outcome"),
                "error": out.get("error_type"), "kind": "full" if user == "u-ana" else "refused",
                "in": sum(u.get("inputTokens", 0) for u in usage), "out": sum(u.get("outputTokens", 0) for u in usage)}
    except Exception as e:  # noqa: BLE001
        code = getattr(e, "response", {}).get("Error", {}).get("Code", type(e).__name__)
        return {"ms": (time.perf_counter() - t0) * 1000, "outcome": "client_error", "error": code,
                "kind": "full" if user == "u-ana" else "refused", "in": 0, "out": 0}


def cmd_agent(args) -> None:
    info = json.loads((ROOT / ".state" / "runtime.json").read_text())
    rt = boto3.Session(region_name=REGION).client(
        "bedrock-agentcore", config=Config(retries={"max_attempts": 0}, read_timeout=120,
                                           max_pool_connections=max(args.levels)))
    expected = {"full": "routed", "refused": "no_access"}
    levels = []
    print(f"agent load test against live ({info['runtime_id']}), {args.per_level} requests per level\n")
    print(f"{'conc':>4} {'ok':>6} {'err':>4} {'p50 full':>9} {'max full':>9} {'p50 refused':>12} {'req/min':>8}  errors")
    for c in args.levels:
        work = [("u-ana", "Review claim C-1048.") if i % 3 != 2 else ("u-raj", "Review claim C-1048.")
                for i in range(args.per_level)]
        t0 = time.perf_counter()
        with ThreadPoolExecutor(max_workers=c) as pool:
            rows = list(pool.map(lambda w: agent_call(rt, info["runtime_arn"], *w), work))
        wall = time.perf_counter() - t0
        ok = [r for r in rows if r["outcome"] == expected[r["kind"]]]
        full = [r["ms"] for r in rows if r["kind"] == "full" and r in ok]
        refused = [r["ms"] for r in rows if r["kind"] == "refused" and r in ok]
        errs = sorted({str(r["error"] or r["outcome"]) for r in rows if r not in ok})
        lv = {"concurrency": c, "n": len(rows), "ok": len(ok), "errors": len(rows) - len(ok), "error_types": errs,
              "p50_full_ms": round(statistics.median(full)) if full else None,
              "max_full_ms": round(max(full)) if full else None,
              "p95_full_ms": round(percentile(full, 95)) if full else None,
              "p50_refused_ms": round(statistics.median(refused)) if refused else None,
              "req_per_min": round(len(rows) / wall * 60, 1),
              "tokens_in": sum(r["in"] for r in rows), "tokens_out": sum(r["out"] for r in rows),
              "full_runs": sum(r["kind"] == "full" for r in rows)}
        levels.append(lv)
        print(f"{c:>4} {len(ok):>3}/{len(rows):<2} {lv['errors']:>4} {lv['p50_full_ms'] or '-':>9} {lv['max_full_ms'] or '-':>9} "
              f"{lv['p50_refused_ms'] or '-':>12} {lv['req_per_min']:>8}  {', '.join(errs) or '-'}")

    tin, tout = sum(lv["tokens_in"] for lv in levels), sum(lv["tokens_out"] for lv in levels)
    runs = max(1, sum(lv["full_runs"] for lv in levels))
    cost = (tin * args.price_in + tout * args.price_out) / 1e6
    print(f"\nmodel tokens: {tin} in / {tout} out over {runs} full runs "
          f"-> about {tin // runs} in + {tout // runs} out per run")
    print(f"estimated model cost: ${cost:.3f} total, ${cost / runs:.4f} per full run "
          f"(at ${args.price_in}/${args.price_out} per 1M; excludes guardrail, KB, Runtime and Lambda charges)")
    print("note: 8 requests per level is a small sample; 'max' is reported instead of claiming a precise p95")
    write_result("agent", {"levels": levels, "tokens_in": tin, "tokens_out": tout, "full_runs": runs,
                           "est_model_cost_usd": round(cost, 4), "price_per_1m": [args.price_in, args.price_out]})


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("race")
    r.add_argument("--n", type=int, default=20)
    r.add_argument("--rounds", type=int, default=3)
    a = sub.add_parser("agent")
    a.add_argument("--levels", type=int, nargs="+", default=[1, 4, 8])
    a.add_argument("--per-level", type=int, default=8)
    a.add_argument("--price-in", type=float, default=PRICE_IN)
    a.add_argument("--price-out", type=float, default=PRICE_OUT)
    args = ap.parse_args()
    {"race": cmd_race, "agent": cmd_agent}[args.cmd](args)


if __name__ == "__main__":
    main()
