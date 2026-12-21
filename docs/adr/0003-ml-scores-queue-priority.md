# ADR-0003: The ML model scores queue priority only

**Status:** Accepted (implemented in Phase 5; v2 in pilot, see ADR-0005) · **Date:** 2026-12-19

## Context
Phase 5 adds a model that predicts whether a case will need manual rework, for example a second
review because documentation is incomplete. A prediction like this could be tempting to use inside
recommendations ("likely rework, so pend it").

## Decision
The score is used **only to order the analyst's work queue**. It never changes an agent's
recommendation, a citation, a review-task outcome or a reviewer's decision. The claims API returns the
score with its model version and scoring timestamp, and the workflow must work when no score exists.

## Reasons
- **Separation of concerns:** recommendations rest on cited policy text and evidence. A statistical
  score is not evidence about a specific claim and must not be presented as if it were.
- **Fairness and accountability:** queue order changes *when* a case is seen, not *what* is decided.
  Differences across cohorts are measured (false-positive rate and recall by plan type and document
  language), with sample sizes and uncertainty, and only affect waiting order.
- **Resilience:** if the model is unavailable, cases fall back to first-in, first-out order.

## Consequences
- The model can be retrained or rolled back without re-validating agent recommendations.
- Its value is measured operationally (rework found earlier at fixed reviewer capacity), not as accuracy alone.
