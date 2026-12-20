"""Deploy (create or update) the claims intake agent on AgentCore Runtime. Safe to re-run.

    ./scripts/build_agent.sh
    python scripts/deploy_runtime.py            # upload a new release and create/update the runtime
    python scripts/deploy_runtime.py --teardown # delete the runtime

Each deploy uploads the package under a new, timestamped S3 key, so every release is traceable
and you can redeploy an older key to roll back.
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

ROOT = Path(__file__).resolve().parents[1]
REGION = "ca-central-1"
PACKAGE = ROOT / "build" / "agent_runtime.zip"
STATE = ROOT / ".state" / "runtime.json"


def tf(name: str) -> str:
    return subprocess.run(["terraform", "output", "-raw", name], cwd=ROOT / "infra" / "terraform",
                          capture_output=True, text=True, check=True).stdout.strip()


def find_runtime(cp, name: str) -> dict | None:
    token = None
    while True:
        resp = cp.list_agent_runtimes(**({"nextToken": token} if token else {}))
        for r in resp.get("agentRuntimes", []):
            if r["agentRuntimeName"] == name:
                return r
        token = resp.get("nextToken")
        if not token:
            return None


def wait_ready(cp, runtime_id: str, timeout: int = 600) -> dict:
    start = time.time()
    while True:
        r = cp.get_agent_runtime(agentRuntimeId=runtime_id)
        if r["status"] == "READY":
            return r
        if r["status"].endswith("FAILED"):
            sys.exit(f"runtime {r['status']}: {r.get('failureReason')}")
        if time.time() - start > timeout:
            sys.exit(f"timed out (last status {r['status']})")
        print(f"  waiting: {r['status']}")
        time.sleep(10)


def deploy(cp, s3, args) -> None:
    if not PACKAGE.exists():
        sys.exit("build the package first: ./scripts/build_agent.sh")
    bucket, role_arn, name = tf("agent_code_bucket"), tf("agent_role_arn"), tf("agent_runtime_name")
    gateway = json.loads((ROOT / ".state" / "gateway.json").read_text())
    guardrail_state = ROOT / ".state" / "guardrail.json"
    guard = json.loads(guardrail_state.read_text()) if guardrail_state.exists() else {}

    digest = hashlib.sha256(PACKAGE.read_bytes()).hexdigest()[:12]
    key = f"claims_intake/{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}-{digest}.zip"
    print(f"uploading {PACKAGE.name} ({PACKAGE.stat().st_size // 1_000_000} MB) to s3://{bucket}/{key}")
    s3.upload_file(str(PACKAGE), bucket, key)

    config = dict(
        agentRuntimeArtifact={"codeConfiguration": {
            "code": {"s3": {"bucket": bucket, "prefix": key}},
            "runtime": "PYTHON_3_12",
            "entryPoint": ["opentelemetry-instrument", "main.py"],
        }},
        roleArn=role_arn,
        networkConfiguration={"networkMode": "PUBLIC"},
        environmentVariables={
            "KB_ID": args.kb_id,
            "BEDROCK_MODEL_ID": args.model_id,
            "GATEWAY_URL": gateway["gateway_url"],
            "GATEWAY_TARGET": gateway["target_name"],
            "RELEASE_KEY": key,           # lets every log line be tied to a release
            **({"GUARDRAIL_ID": guard["guardrail_id"], "GUARDRAIL_VERSION": guard["guardrail_version"]} if guard else {}),
        },
        description=f"Claims intake agent; release {key}",
    )
    existing = find_runtime(cp, name)
    if existing:
        print(f"updating runtime {existing['agentRuntimeId']}")
        cp.update_agent_runtime(agentRuntimeId=existing["agentRuntimeId"], **config)
        runtime_id = existing["agentRuntimeId"]
    else:
        print(f"creating runtime {name}")
        runtime_id = cp.create_agent_runtime(agentRuntimeName=name,
                                             tags={"project": "claims-agent-platform", "environment": "dev"},
                                             **config)["agentRuntimeId"]
    r = wait_ready(cp, runtime_id)
    info = {"runtime_arn": r["agentRuntimeArn"], "runtime_id": runtime_id,
            "version": r.get("agentRuntimeVersion"), "release_key": key, "region": REGION,
            "guardrail": f"{guard['guardrail_id']}:v{guard['guardrail_version']}" if guard else "disabled"}
    STATE.write_text(json.dumps(info, indent=2))
    print(json.dumps(info, indent=2))

    releases = ROOT / "results" / "releases.jsonl"     # deployment record (Lesson 6 builds on this)
    releases.parent.mkdir(exist_ok=True)
    with releases.open("a") as f:
        f.write(json.dumps({"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), **info,
                            "model_id": args.model_id, "kb_id": args.kb_id}) + "\n")


def teardown(cp) -> None:
    r = find_runtime(cp, tf("agent_runtime_name"))
    if not r:
        print("no runtime to delete")
        return
    cp.delete_agent_runtime(agentRuntimeId=r["agentRuntimeId"])
    STATE.unlink(missing_ok=True)
    print(f"deleted runtime {r['agentRuntimeId']}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--teardown", action="store_true")
    ap.add_argument("--kb-id", default="WQ7SPLEP03")
    ap.add_argument("--model-id", default="us.anthropic.claude-sonnet-4-6")
    args = ap.parse_args()
    session = boto3.Session(region_name=REGION)
    cp = session.client("bedrock-agentcore-control")
    teardown(cp) if args.teardown else deploy(cp, session.client("s3"), args)


if __name__ == "__main__":
    main()
