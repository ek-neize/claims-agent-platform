# ADR-0007: Two-tier delivery: CI deploys workloads, an admin changes identity

**Status:** Accepted · **Date:** 2026-12-21

## Context
Deploying from CI means a pipeline role that can change AWS. If that role can create IAM roles
freely, anyone who can merge to `main` can create an administrator and own the account.

## Decision
- **Workload tier** (Lambda, tables, buckets, workload roles' permissions) is applied by the deploy
  workflow, from `main` only (OIDC trust pinned to the repository's immutable IDs and `refs/heads/main`).
- **Identity tier** (CI and deploy roles, the permissions boundary, OIDC trust) is denied to the
  pipeline and applied by an admin from `main`.
- The deploy role may create or change a workload role **only if it carries the workload permissions
  boundary**, which allows no IAM administration. A role the pipeline creates can never exceed it.
- A plan guard blocks automatic applies that destroy or replace a resource, or touch the identity tier,
  and every PR shows whether its plan would auto-deploy.

## Consequences
- Production changes are attributable: CloudTrail records them as `deploy-<run id>`.
- Identity changes need a human, deliberately; destructive changes too.
- Rulesets (required checks on `main`) needed a public repository on the free plan; the repository
  was published after a full-history secret scan.
