# ADR-0005: A serving contract and feature fingerprint for the rework model

**Status:** Accepted · **Date:** 2026-12-21

## Context
The first registered rework model (v1) was trained on `amount`, `channel` and `provider_first_claim`.
Those fields exist in the historical data but the claims platform never records them, and its
agent-direction categories did not match the agent's schema. Its evaluation therefore described a
model that could not exist in production (training/serving skew). Nothing caught this until the
scoring job was built.

## Decision
- `ml/features.py` is the single list of features, used by local training, the SageMaker pipeline
  and the scoring job. A feature is allowed only if the platform can supply it at queue time.
- Tests enforce the contract: agent-direction categories equal the agent's `Direction` type, every
  claim service type maps to a trained category, and no non-servable field is a feature.
- Every registered model carries a **feature-set fingerprint** (hash of the feature list and order).
  Approval and scoring refuse a model whose fingerprint differs from the current code.
- A case that cannot be scored honestly (e.g. no service date) is flagged and goes to the **front**
  of the queue instead of receiving a guessed score.

## Consequences
- v1 was rejected with the reason recorded; v2 (servable features only) has a smaller, honest gain.
- Adding a feature now means: record it in the platform first, then add it to the contract.
- Container and local scoring are compared (parity check) before scores are written.
