"""Create (or update) the claims guardrail and publish a numbered version. Safe to re-run.

    python scripts/setup_guardrail.py            # create/update, publish a version, save .state/guardrail.json
    python scripts/setup_guardrail.py --teardown

Design (see docs/adr/0004-guardrail-tier-and-placement.md):
  * CLASSIC tier, no cross-Region inference, so guardrail evaluation stays in ca-central-1.
  * Input (documents going to the model): mask Canadian identifiers and contact details;
    detect prompt attacks WITHOUT blocking, so the text stays visible as evidence and is flagged.
  * Output (drafts): mask identifiers; block hateful, insulting or sexual content.
  * VIOLENCE and MISCONDUCT filters are not enabled: medical and claims text ("acute injury",
    "fraud investigation") would cause false positives. Revisit with measured results.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import boto3

ROOT = Path(__file__).resolve().parents[1]
REGION = "ca-central-1"
NAME = "claims-agent-dev-guardrail"
STATE = ROOT / ".state" / "guardrail.json"

PII_MASKED = ["CA_SOCIAL_INSURANCE_NUMBER", "CA_HEALTH_NUMBER", "EMAIL", "PHONE", "ADDRESS"]

CONFIG = dict(
    name=NAME,
    description="Claims and appeals agents: mask Canadian identifiers, detect prompt attacks (fictional data)",
    blockedInputMessaging="This content could not be processed and has been sent for human review.",
    blockedOutputsMessaging="The draft could not be released and has been sent for human review.",
    contentPolicyConfig={
        "tierConfig": {"tierName": "CLASSIC"},
        "filtersConfig": [
            # Detect-only on input: report, don't block.
            {"type": "PROMPT_ATTACK", "inputStrength": "HIGH", "outputStrength": "NONE",
             "inputAction": "NONE", "inputEnabled": True, "outputEnabled": False},
            {"type": "HATE", "inputStrength": "NONE", "outputStrength": "MEDIUM",
             "outputAction": "BLOCK", "inputEnabled": False, "outputEnabled": True},
            {"type": "INSULTS", "inputStrength": "NONE", "outputStrength": "MEDIUM",
             "outputAction": "BLOCK", "inputEnabled": False, "outputEnabled": True},
            {"type": "SEXUAL", "inputStrength": "NONE", "outputStrength": "MEDIUM",
             "outputAction": "BLOCK", "inputEnabled": False, "outputEnabled": True},
        ],
    },
    sensitiveInformationPolicyConfig={
        "piiEntitiesConfig": [
            {"type": t, "action": "ANONYMIZE", "inputAction": "ANONYMIZE", "outputAction": "ANONYMIZE",
             "inputEnabled": True, "outputEnabled": True} for t in PII_MASKED
        ] + [
            # Names: mask in drafts only (documents may legitimately name a provider).
            {"type": "NAME", "action": "ANONYMIZE", "inputAction": "NONE", "outputAction": "ANONYMIZE",
             "inputEnabled": False, "outputEnabled": True},
        ],
    },
)


def find(cp) -> dict | None:
    for page in cp.get_paginator("list_guardrails").paginate():
        for g in page.get("guardrails", []):
            if g["name"] == NAME:
                return g
    return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--teardown", action="store_true")
    args = ap.parse_args()
    cp = boto3.Session(region_name=REGION).client("bedrock")
    existing = find(cp)

    if args.teardown:
        if existing:
            cp.delete_guardrail(guardrailIdentifier=existing["id"])
            STATE.unlink(missing_ok=True)
            print(f"deleted guardrail {existing['id']}")
        else:
            print("no guardrail to delete")
        return

    if existing:
        gid = existing["id"]
        print(f"updating guardrail {gid}")
        cp.update_guardrail(guardrailIdentifier=gid, **CONFIG)
    else:
        gid = cp.create_guardrail(**CONFIG, tags=[{"key": "project", "value": "claims-agent-platform"},
                                                  {"key": "environment", "value": "dev"}])["guardrailId"]
        print(f"created guardrail {gid}")

    # Agents always use a published, numbered version, never DRAFT, so changes are traceable.
    version = cp.create_guardrail_version(guardrailIdentifier=gid,
                                          description="published by setup_guardrail.py")["version"]
    info = {"guardrail_id": gid, "guardrail_version": version, "region": REGION, "tier": "CLASSIC"}
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(info, indent=2))
    print(json.dumps(info, indent=2))
    print(f"\nexport GUARDRAIL_ID={gid} GUARDRAIL_VERSION={version}")


if __name__ == "__main__":
    main()
