# ADR-0002: Gateway and Runtime created by scripts; everything else in Terraform

**Status:** Accepted (revisit) · **Date:** 2026-12-19

## Context
Repeatable deployments call for infrastructure as code. DynamoDB, Lambda, IAM roles and S3 are well
supported by the Terraform AWS provider. During the build I could not confirm Terraform support for
AgentCore Gateway and Runtime resources.

## Decision
- Terraform manages the tables, the tools Lambda, all IAM roles (including the Gateway and Runtime
  execution roles), and the deployment bucket.
- Idempotent boto3 scripts create or update the Gateway and the Runtime (`scripts/setup_gateway.py`,
  `scripts/deploy_runtime.py`), reading role and resource ARNs from Terraform outputs.
- Every Runtime release is uploaded under a timestamped S3 key and appended to
  `results/releases.jsonl`, so a release can be identified and redeployed (rollback).

## Consequences
- Permissions are still reviewed in a Terraform plan and versioned in Git.
- Two tools instead of one; the scripts must stay safe to re-run (they find and update existing resources).
- Revisit when provider support is confirmed, then move Gateway and Runtime into Terraform.
