# ADR-0008: Agent releases through a pinned `live` endpoint

**Status:** Accepted · **Date:** 2026-12-21

## Context
AgentCore's `DEFAULT` endpoint always points at the newest Runtime version, so every deploy went
straight to users. A broken configuration (wrong Knowledge Base ID) would have been a user-facing
outage, invisible to an offline evaluation.

## Decision
Users and scripts call a `live` endpoint pinned to an approved version. New versions land on
`DEFAULT`, which only the release tool calls. `scripts/release.py ship` promotes a candidate only after:
1. **Gate 1:** the golden-set evaluation of the code being released (real model, KB, guardrail).
2. **Gate 2:** smoke tests against the **deployed** candidate: correct version and citation, no new
   task, out-of-scope request refused, a test SIN never returned.
Rollback points `live` at the version before the last promotion, chosen from the release record.

## Consequences
- Drill: a wrong-KB release was rejected by gate 2; `live` never changed.
- Drill: a forced bad release was rolled back and verified in **275 s**. Endpoint switches take
  minutes, not seconds; a warm standby endpoint is the option if that is too slow.
- Intake only; the appeals agent needs a smoke case that does not create appeal tasks.
