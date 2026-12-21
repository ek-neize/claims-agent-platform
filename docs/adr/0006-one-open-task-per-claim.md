# ADR-0006: One open review task per claim, enforced by a transaction

**Status:** Accepted · **Date:** 2026-12-21

## Context
Idempotency keys stopped a *replayed* request from creating a second task, but each new agent run
is a new request. The live queue showed nine open tasks for one claim, one per run: in production,
several reviewers could work the same claim.

## Decision
`create_review_task` writes the task **and** a per-claim lock record (`open#<claim_id>`) in one
DynamoDB `TransactWriteItems` call, each with `attribute_not_exists`. Both succeed or neither does.
A request for a claim that already has an open task gets that task back with `existing_open_task:
true`; replays behave exactly as before. Existing duplicates were superseded (not deleted) by a
dry-run-first migration, recorded in `results/data_fixes.jsonl`.

## Alternatives considered
- Query for an open task, then write: a race between two requests creates two tasks.
- A GSI on `claim_id` with a filter: indexes are eventually consistent, so the same race exists.

## Consequences
- Verified against real DynamoDB: 3 rounds of 20 simultaneous requests, exactly one task each.
  (The fake DynamoDB used in unit tests is not thread-safe, so concurrency is tested only for real.)
- The lock has no release path yet: a "review completed" flow must delete it.
- A later run's draft is not stored on the existing task; the reviewer works the first draft.
