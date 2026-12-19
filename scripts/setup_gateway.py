"""Create (or find) the AgentCore Gateway and its Lambda target. Safe to re-run.

    python scripts/setup_gateway.py              # create or reuse, then print the details
    python scripts/setup_gateway.py --teardown   # delete the target and the gateway

Prerequisite: `terraform apply` has created the tools Lambda and the gateway role.
Writes the gateway ID and URL to .state/gateway.json for the client and the agent.

Why a script and not Terraform: at the time of writing I could not confirm Terraform support for
AgentCore Gateway resources, so stable resources (tables, Lambda, IAM) are in Terraform and the
Gateway is created by this idempotent boto3 script. Revisit when provider support is confirmed.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import boto3

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from agent_platform.tool_schemas import TOOL_SCHEMAS  # noqa: E402

REGION = "ca-central-1"
GATEWAY_NAME = "claims-agent-dev-gateway"
TARGET_NAME = "claims-tools"
STATE = ROOT / ".state" / "gateway.json"


def terraform_output(name: str) -> str:
    import subprocess
    out = subprocess.run(["terraform", "output", "-raw", name], cwd=ROOT / "infra" / "terraform",
                         capture_output=True, text=True, check=True)
    return out.stdout.strip()


def wait_ready(get_fn, label: str, timeout: int = 180) -> dict:
    start = time.time()
    while True:
        item = get_fn()
        status = item.get("status")
        if status == "READY":
            return item
        if status in ("FAILED", "UPDATE_UNSUCCESSFUL"):
            sys.exit(f"{label} is {status}: {item.get('statusReasons')}")
        if time.time() - start > timeout:
            sys.exit(f"timed out waiting for {label} (last status {status})")
        print(f"  waiting for {label}: {status}")
        time.sleep(5)


def find_gateway(cp) -> dict | None:
    for page in cp.get_paginator("list_gateways").paginate():
        for g in page.get("items", []):
            if g["name"] == GATEWAY_NAME:
                return g
    return None


def find_target(cp, gateway_id: str) -> dict | None:
    for page in cp.get_paginator("list_gateway_targets").paginate(gatewayIdentifier=gateway_id):
        for t in page.get("items", []):
            if t["name"] == TARGET_NAME:
                return t
    return None


def setup(cp) -> None:
    role_arn = terraform_output("gateway_role_arn")
    lambda_arn = terraform_output("tools_lambda_arn")

    gw = find_gateway(cp)
    if gw:
        print(f"gateway exists: {gw['gatewayId']}")
        gateway_id = gw["gatewayId"]
    else:
        print("creating gateway (authorizer: AWS_IAM) ...")
        gateway_id = cp.create_gateway(
            name=GATEWAY_NAME, roleArn=role_arn, protocolType="MCP", authorizerType="AWS_IAM",
            description="Claims tools for the intake and appeals agents (fictional data)",
            tags={"project": "claims-agent-platform", "environment": "dev"},
        )["gatewayId"]
    gw = wait_ready(lambda: cp.get_gateway(gatewayIdentifier=gateway_id), "gateway")

    target = find_target(cp, gateway_id)
    config = {"mcp": {"lambda": {"lambdaArn": lambda_arn, "toolSchema": {"inlinePayload": TOOL_SCHEMAS}}}}
    if target:
        target_id = target["targetId"]
        print(f"target exists: {target_id}; updating tool schemas ({len(TOOL_SCHEMAS)} tools)")
        cp.update_gateway_target(
            gatewayIdentifier=gateway_id, targetId=target_id, name=TARGET_NAME,
            description="get_case, list_case_documents, get_review_task, create_review_task",
            targetConfiguration=config,
            credentialProviderConfigurations=[{"credentialProviderType": "GATEWAY_IAM_ROLE"}],
        )
    else:
        print(f"creating Lambda target with {len(TOOL_SCHEMAS)} tool schemas ...")
        target_id = cp.create_gateway_target(
            gatewayIdentifier=gateway_id, name=TARGET_NAME,
            description="get_case, list_case_documents, get_review_task, create_review_task",
            targetConfiguration=config,
            credentialProviderConfigurations=[{"credentialProviderType": "GATEWAY_IAM_ROLE"}],
        )["targetId"]
    wait_ready(lambda: cp.get_gateway_target(gatewayIdentifier=gateway_id, targetId=target_id), "target")

    info = {"gateway_id": gateway_id, "gateway_url": gw["gatewayUrl"], "target_name": TARGET_NAME,
            "region": REGION, "authorizer": gw.get("authorizerType")}
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(info, indent=2))
    print(json.dumps(info, indent=2))
    print(f"saved {STATE.relative_to(ROOT)}")


def teardown(cp) -> None:
    gw = find_gateway(cp)
    if not gw:
        print("no gateway to delete")
        return
    target = find_target(cp, gw["gatewayId"])
    if target:
        cp.delete_gateway_target(gatewayIdentifier=gw["gatewayId"], targetId=target["targetId"])
        print("deleted target; waiting before deleting the gateway ...")
        for _ in range(36):
            if not find_target(cp, gw["gatewayId"]):
                break
            time.sleep(5)
    cp.delete_gateway(gatewayIdentifier=gw["gatewayId"])
    STATE.unlink(missing_ok=True)
    print("deleted gateway")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--teardown", action="store_true")
    args = ap.parse_args()
    cp = boto3.Session(region_name=REGION).client("bedrock-agentcore-control")
    teardown(cp) if args.teardown else setup(cp)


if __name__ == "__main__":
    main()
