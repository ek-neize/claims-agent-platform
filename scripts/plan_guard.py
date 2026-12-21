"""Decide whether CI may apply a Terraform plan on its own (Lesson 6C).

  terraform show -json tfplan > plan.json
  python scripts/plan_guard.py plan.json      # exit 0 = safe to auto-apply, 1 = a human must apply

Blocks two kinds of change from automatic deployment:
  * anything that deletes or replaces a resource (a replaced table is an empty table)
  * the identity tier (CI/deploy roles, the workload boundary, OIDC trust), which the deploy
    role is not allowed to change anyway; blocking here gives a clear message instead of AccessDenied
"""
from __future__ import annotations

import json
import sys

IDENTITY_TIER = (
    "aws_iam_role.github_ci", "aws_iam_role_policy.github_ci", "aws_iam_role_policy_attachment.github_ci_readonly",
    "aws_iam_role.github_deploy", "aws_iam_role_policy.github_deploy",
    "aws_iam_role_policy_attachment.github_deploy_poweruser", "aws_iam_policy.workload_boundary",
)


def review(plan: dict) -> tuple[list[str], list[str]]:
    """Return (changes, blockers) as human-readable lines."""
    changes, blockers = [], []
    for rc in plan.get("resource_changes", []):
        actions = rc["change"]["actions"]
        if actions in (["no-op"], ["read"]):
            continue
        line = f"{'/'.join(actions):15s} {rc['address']}"
        changes.append(line)
        if "delete" in actions:
            blockers.append(f"destroys or replaces: {rc['address']}")
        if rc["address"] in IDENTITY_TIER:
            blockers.append(f"identity tier (admin applies): {rc['address']}")
    return changes, blockers


def main() -> None:
    changes, blockers = review(json.load(open(sys.argv[1])))
    print("changes:" if changes else "no changes")
    for c in changes:
        print("  " + c)
    if blockers:
        for b in blockers:
            print(f"::error::{b}")
        print("BLOCKED: this plan needs a human. Review it and apply from main on an admin machine.")
        sys.exit(1)
    print("OK to apply automatically")


if __name__ == "__main__":
    main()
