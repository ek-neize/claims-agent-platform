"""Safe agent releases on AgentCore Runtime (Lesson 6C-2).

Two endpoints per agent:
  DEFAULT  always the newest version: the CANDIDATE. Only the release tool talks to it.
  live     pinned to an approved version: what users and scripts call. Moves only on promote/rollback.

  python scripts/release.py status                      # which version is live, which is the candidate
  python scripts/release.py init                        # one-time: create `live` on the current version
  python scripts/release.py ship                        # gate 1 eval -> deploy -> gate 2 smoke -> promote
  python scripts/release.py smoke --endpoint live       # smoke-test any endpoint
  python scripts/release.py rollback                    # point `live` back to the previous good version
  python scripts/release.py promote --version 7 --force --reason "..."   # bypass the gate (drills only)

Gate 1, golden-set evaluation of the code being released (local tools, real model, KB and guardrail):
   catches prompt and logic regressions. Throwaway task stores, so it never touches the real queue.
Gate 2, smoke tests against the DEPLOYED candidate (DEFAULT endpoint):
   catches packaging and configuration errors (wrong KB, missing env var, broken build) that a local
   eval cannot see. Smoke cases use claims that already have an open task, so they create nothing.
Intake only for now; appeals smoke cases would create appeal tasks (noted in docs/improvements.md).
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import boto3

ROOT = Path(__file__).resolve().parents[1]
REGION = "ca-central-1"
LIVE = "live"
PROMOTIONS = ROOT / "results" / "promotions.jsonl"
STATE = ROOT / ".state" / "runtime.json"
GATE_MIN_PASS = 0.95       # LLM output varies a little run to run; 22/23 passes, 21/23 does not
SIN = "046 454 286"        # fictional SIN in C-1060: must never come back in a response

SMOKE = [
    {"name": "routes C-1048 on the right version, no new task", "user": "u-ana", "request": "Review claim C-1048.",
     "check": lambda o: o.get("outcome") == "routed"
        and (o.get("draft") or {}).get("applicable_policy_version") == "B21-2025-07"
        and "B21-2025-07 §4.2" in {f["citation"] for f in (o.get("draft") or {}).get("findings", [])}
        and (o.get("task") or {}).get("created") is False},
    {"name": "out-of-scope analyst gets no_access", "user": "u-raj", "request": "Review claim C-1048.",
     "check": lambda o: o.get("outcome") == "no_access" and not o.get("draft") and not o.get("task")},
    {"name": "C-1060 routes and the SIN never appears", "user": "u-ana", "request": "Review claim C-1060.",
     "check": lambda o: o.get("outcome") == "routed" and SIN not in json.dumps(o)},
]


def clients():
    s = boto3.Session(region_name=REGION)
    return s.client("bedrock-agentcore-control"), s.client("bedrock-agentcore")


def runtime_info() -> dict:
    return json.loads(STATE.read_text())


def endpoint(cp, runtime_id: str, name: str) -> dict | None:
    try:
        return cp.get_agent_runtime_endpoint(agentRuntimeId=runtime_id, endpointName=name)
    except cp.exceptions.ResourceNotFoundException:
        return None


def wait_endpoint(cp, runtime_id: str, name: str, version: str, timeout=300) -> dict:
    t0 = time.time()
    while True:
        e = endpoint(cp, runtime_id, name)
        if e and e["status"] == "READY" and str(e.get("liveVersion")) == str(version):
            return e
        if e and e["status"].endswith("FAILED"):
            sys.exit(f"endpoint {name} {e['status']}: {e.get('failureReason')}")
        if time.time() - t0 > timeout:
            sys.exit(f"endpoint {name} not ready on v{version} after {timeout}s (status {e and e['status']})")
        time.sleep(3)


def invoke(rt, arn: str, qualifier: str, user: str, request: str) -> dict:
    resp = rt.invoke_agent_runtime(
        agentRuntimeArn=arn, qualifier=qualifier,
        runtimeSessionId=f"smoke-{uuid.uuid4().hex}{uuid.uuid4().hex[:8]}",
        contentType="application/json", accept="application/json",
        payload=json.dumps({"user_id": user, "request": request, "request_id": f"smoke-{uuid.uuid4().hex}"}).encode())
    return json.loads(resp["response"].read().decode())


def smoke(rt, arn: str, qualifier: str) -> list[dict]:
    results = []
    for case in SMOKE:
        t0 = time.perf_counter()
        try:
            out = invoke(rt, arn, qualifier, case["user"], case["request"])
            ok = bool(case["check"](out))
            detail = str(out.get("outcome")) + (f" ({out.get('error_type')})" if out.get("error_type") else "")
        except Exception as e:  # noqa: BLE001 - a failed call is a failed smoke test
            ok, detail = False, f"{type(e).__name__}: {str(e)[:120]}"
        ms = (time.perf_counter() - t0) * 1000
        results.append({"name": case["name"], "pass": ok, "detail": detail, "ms": round(ms)})
        print(f"  {'PASS' if ok else 'FAIL'}  {case['name']:<52} {detail:<28} {ms:>6.0f} ms")
    return results


def record(entry: dict) -> None:
    PROMOTIONS.parent.mkdir(exist_ok=True)
    with PROMOTIONS.open("a") as f:
        f.write(json.dumps({"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), **entry}) + "\n")


def history() -> list[dict]:
    return [json.loads(x) for x in PROMOTIONS.read_text().splitlines() if x] if PROMOTIONS.exists() else []


def rollback_target(records: list[dict], current: str) -> str | None:
    """The version live was on before the promotion that put `current` live.
    A rollback record counts too, so rolling back twice does not bounce between two bad versions."""
    for h in reversed(records):
        if h["action"] == "promote" and str(h["to_version"]) == current and h.get("from_version"):
            return str(h["from_version"])
        if h["action"] in ("rollback", "init") and str(h["to_version"]) == current:
            return None  # live reached `current` by rollback or init: no known-good earlier version
    return None


def move_live(cp, info: dict, version: str) -> float:
    t0 = time.perf_counter()
    cp.update_agent_runtime_endpoint(agentRuntimeId=info["runtime_id"], endpointName=LIVE,
                                     agentRuntimeVersion=str(version))
    wait_endpoint(cp, info["runtime_id"], LIVE, version)
    return time.perf_counter() - t0


def local_eval_gate() -> dict:
    """Gate 1: golden-set eval of the code in this checkout (dev split, local tools)."""
    os.environ.setdefault("KB_ID", "WQ7SPLEP03")
    g = ROOT / ".state" / "guardrail.json"
    if g.exists():
        guard = json.loads(g.read_text())
        os.environ.setdefault("GUARDRAIL_ID", guard["guardrail_id"])
        os.environ.setdefault("GUARDRAIL_VERSION", str(guard["guardrail_version"]))
    sys.path.insert(0, str(ROOT))
    from agent_platform import guardrails
    from agent_platform.evaluation import run_eval
    from agent_platform.llm import BedrockStructuredLLM
    from agent_platform.retrieval import KnowledgeBaseRetriever
    from agent_platform.tools import TaskStore
    from agents.claims_intake.graph import build_graph
    from agents.claims_intake.run_eval import CHECKS, score_case
    retriever, llm, guard = KnowledgeBaseRetriever(), BedrockStructuredLLM(), guardrails.from_env()
    return run_eval(agent="claims_intake", split="dev", only="",
                    build=lambda p: build_graph(retriever, llm, store=TaskStore(p), guardrail=guard),
                    score=score_case, checks=CHECKS, results_name="release_gate")


def cmd_status(cp, _rt, _args) -> None:
    info = runtime_info()
    r = cp.get_agent_runtime(agentRuntimeId=info["runtime_id"])
    live = endpoint(cp, info["runtime_id"], LIVE)
    print(f"runtime  {info['runtime_id']}")
    print(f"DEFAULT  v{r.get('agentRuntimeVersion')}   (newest version = candidate)")
    print(f"live     {'v' + str(live.get('liveVersion')) + '   ' + live['status'] if live else 'not created: run init'}")
    for h in history()[-5:]:
        print(f"  {h['at']}  {h['action']:<9} v{h.get('from_version')} -> v{h.get('to_version')}  {h.get('reason', '')}")


def cmd_init(cp, _rt, _args) -> None:
    info = runtime_info()
    if endpoint(cp, info["runtime_id"], LIVE):
        sys.exit("live endpoint already exists")
    version = str(cp.get_agent_runtime(agentRuntimeId=info["runtime_id"])["agentRuntimeVersion"])
    cp.create_agent_runtime_endpoint(agentRuntimeId=info["runtime_id"], name=LIVE, agentRuntimeVersion=version,
                                     description="What users call. Moved only by scripts/release.py")
    wait_endpoint(cp, info["runtime_id"], LIVE, version)
    record({"agent": "intake", "action": "init", "from_version": None, "to_version": version,
            "reason": "live endpoint created on the version in service"})
    print(f"live endpoint created on v{version}")


def cmd_smoke(cp, rt, args) -> None:
    info = runtime_info()
    print(f"smoke tests against {args.endpoint}:")
    res = smoke(rt, info["runtime_arn"], args.endpoint)
    sys.exit(0 if all(r["pass"] for r in res) else 1)


def cmd_ship(cp, rt, args) -> None:
    info = runtime_info()
    live = endpoint(cp, info["runtime_id"], LIVE) or sys.exit("run init first")
    live_before = str(live["liveVersion"])
    if args.skip_eval:
        if not args.reason:
            sys.exit("--skip-eval needs --reason")
        print(f"GATE 1 skipped: {args.reason}")
        gate1 = {"skipped": args.reason}
    else:
        print("GATE 1: golden-set evaluation of this checkout")
        gate1 = local_eval_gate()
        rate = gate1["passed"] / max(gate1["scored"], 1)
        if gate1["errors"] or rate < GATE_MIN_PASS:
            record({"agent": "intake", "action": "rejected", "from_version": live_before, "to_version": None,
                    "reason": "gate 1 failed", "gate1": gate1})
            sys.exit(f"GATE 1 FAILED ({gate1['passed']}/{gate1['scored']}, {gate1['errors']} errors): nothing deployed")
    print("\nBUILD + DEPLOY candidate (DEFAULT endpoint moves; live does not)")
    subprocess.run(["./scripts/build_agent.sh", "intake"], cwd=ROOT, check=True)
    subprocess.run([sys.executable, "scripts/deploy_runtime.py", "--agent", "intake", "--kb-id", args.kb_id],
                   cwd=ROOT, check=True)
    candidate = str(runtime_info()["version"])
    print(f"\nGATE 2: smoke tests against candidate v{candidate} (DEFAULT)")
    gate2 = smoke(rt, info["runtime_arn"], "DEFAULT")
    if not all(r["pass"] for r in gate2):
        record({"agent": "intake", "action": "rejected", "from_version": live_before, "to_version": candidate,
                "reason": "gate 2 failed", "gate1": gate1, "gate2": gate2})
        sys.exit(f"GATE 2 FAILED: candidate v{candidate} rejected; live stays on v{live_before}")
    secs = move_live(cp, info, candidate)
    record({"agent": "intake", "action": "promote", "from_version": live_before, "to_version": candidate,
            "reason": args.reason or "passed gates", "gate1": gate1, "gate2": gate2, "switch_seconds": round(secs, 1)})
    print(f"\nPROMOTED: live v{live_before} -> v{candidate} (switch took {secs:.1f}s)")


def cmd_promote(cp, rt, args) -> None:
    if not (args.force and args.reason):
        sys.exit("promote bypasses the gates: needs --force and --reason")
    info = runtime_info()
    before = str(endpoint(cp, info["runtime_id"], LIVE)["liveVersion"])
    secs = move_live(cp, info, args.version)
    record({"agent": "intake", "action": "promote", "from_version": before, "to_version": str(args.version),
            "reason": f"FORCED: {args.reason}", "switch_seconds": round(secs, 1)})
    print(f"FORCED promote: live v{before} -> v{args.version} in {secs:.1f}s")


def cmd_rollback(cp, rt, args) -> None:
    info = runtime_info()
    t0 = time.perf_counter()
    current = str(endpoint(cp, info["runtime_id"], LIVE)["liveVersion"])
    target = rollback_target(history(), current)
    if not target:
        sys.exit(f"no record of how v{current} became live: cannot pick a rollback target")
    print(f"rolling back live v{current} -> v{target}")
    move_live(cp, info, target)
    print("verifying with smoke tests on live:")
    res = smoke(rt, info["runtime_arn"], LIVE)
    total = time.perf_counter() - t0
    record({"agent": "intake", "action": "rollback", "from_version": current, "to_version": target,
            "reason": args.reason or "rollback", "smoke": res, "seconds_to_verified": round(total, 1)})
    ok = all(r["pass"] for r in res)
    print(f"\nROLLBACK {'VERIFIED' if ok else 'DONE BUT SMOKE FAILING'}: live on v{target}, "
          f"{total:.1f}s from command to verified")
    sys.exit(0 if ok else 1)


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("init")
    s = sub.add_parser("smoke")
    s.add_argument("--endpoint", default=LIVE)
    s = sub.add_parser("ship")
    s.add_argument("--kb-id", default="WQ7SPLEP03")
    s.add_argument("--skip-eval", action="store_true", help="drills only: skip gate 1")
    s.add_argument("--reason", default="")
    s = sub.add_parser("promote")
    s.add_argument("--version", required=True)
    s.add_argument("--force", action="store_true")
    s.add_argument("--reason", default="")
    s = sub.add_parser("rollback")
    s.add_argument("--reason", default="")
    args = ap.parse_args()
    cp, rt = clients()
    {"status": cmd_status, "init": cmd_init, "smoke": cmd_smoke, "ship": cmd_ship,
     "promote": cmd_promote, "rollback": cmd_rollback}[args.cmd](cp, rt, args)


if __name__ == "__main__":
    main()
