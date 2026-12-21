"""Invoke the deployed claims intake agent on AgentCore Runtime.

    python scripts/invoke_runtime.py --user u-ana --request-id rt-demo-1 \
        --request "Review claim C-1048 under plan B-21 using the service date."
    python scripts/invoke_runtime.py ... --replay     # send the same request twice
    python scripts/invoke_runtime.py --agent appeals --user u-mei \
        --request "Compare the original decision for C-1048 with the new documentation."
"""
from __future__ import annotations

import argparse
import json
import time
import uuid
from pathlib import Path

import boto3

ROOT = Path(__file__).resolve().parents[1]


def invoke(client, arn: str, payload: dict, qualifier: str = "DEFAULT") -> tuple[dict, float]:
    t0 = time.perf_counter()
    resp = client.invoke_agent_runtime(
        agentRuntimeArn=arn,
        qualifier=qualifier,
        runtimeSessionId=f"session-{uuid.uuid4().hex}{uuid.uuid4().hex[:8]}",  # must be 33+ characters
        contentType="application/json",
        accept="application/json",
        payload=json.dumps(payload).encode(),
    )
    body = resp["response"].read().decode()
    return json.loads(body), (time.perf_counter() - t0) * 1000


def show(label: str, out: dict, ms: float) -> None:
    print(f"\n=== {label}: {out.get('outcome')} in {ms:.0f} ms (client-side)")
    if out.get("escalation_reason"):
        print(f"escalation: {out['escalation_reason']}")
    if out.get("task"):
        print(f"task: {json.dumps(out['task'])}")
    d = out.get("draft") or {}
    if d:
        print(f"version: {d.get('applicable_policy_version')}  "
              f"direction: {d.get('recommendation_direction') or d.get('recommendation')}")
        if d.get("original_decision_review"):
            r = d["original_decision_review"]
            print(f"original decision cited: {r.get('cited_section')}  applies: {r.get('cited_version_applies')}")
        print(f"citations: {sorted({f['citation'] for f in d.get('findings', [])})}")
        print(f"missing: {d.get('missing_documents')}  flags: {d.get('flags')}")
    for t in out.get("trace", []):
        print(f"  {t['step']:<15} {t['ms']:>8.1f} ms")
    if "error" in out:
        print(json.dumps(out, indent=2)[:1500])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--agent", choices=["intake", "appeals"], default="intake")
    ap.add_argument("--user", required=True)
    ap.add_argument("--request", required=True)
    ap.add_argument("--request-id", default=None)
    ap.add_argument("--endpoint", default=None, help="live (what users call; default for intake) or DEFAULT (newest candidate)")
    ap.add_argument("--replay", action="store_true", help="send the same request a second time")
    args = ap.parse_args()

    state = ROOT / ".state" / ("runtime.json" if args.agent == "intake" else f"runtime_{args.agent}.json")
    info = json.loads(state.read_text())
    client = boto3.Session(region_name=info["region"]).client("bedrock-agentcore")
    payload = {"user_id": args.user, "request": args.request, "request_id": args.request_id or uuid.uuid4().hex}
    print(f"runtime: {info['runtime_arn']}\nrelease: {info['release_key']}")
    qualifier = args.endpoint or ("live" if args.agent == "intake" else "DEFAULT")
    print(f"endpoint: {qualifier}")
    out, ms = invoke(client, info["runtime_arn"], payload, qualifier)
    show("first call", out, ms)
    if args.replay:
        out2, ms2 = invoke(client, info["runtime_arn"], payload, qualifier)
        show("replay", out2, ms2)
        same = (out.get("task") or {}).get("task_id") == (out2.get("task") or {}).get("task_id")
        print(f"\nsame task on replay: {same}")


if __name__ == "__main__":
    main()
