# ADR-0009: Keep LangGraph for claims intake; Agent SDK port kept as a read-only comparison

**Status:** Accepted · **Date:** 2026-12-21

## Context
The brief asks for a port of one workflow to the Claude Agent SDK. In LangGraph, code fixes the step
order and the model writes one draft. In the Agent SDK, the model chooses each next tool in a loop.

## What was built
`agents/claims_intake_sdk/`, read-only (never creates a task). Guarantees moved into the tools: caller
bound in code, scope checked by `get_claim`, documents masked inside `list_documents`, `search_policy`
refuses to run before code resolves the version and searches only that version; after the loop the same
validator and output guardrail run and code decides the outcome. SDK locked down: no built-in tools,
`dontAsk` permissions, a deny hook that logs denials, no settings files, turn and budget caps.

## Measured (dev set, 23 cases, same scorer, same model: Claude Sonnet 4.6 on Bedrock)
| | LangGraph | Agent SDK |
|---|---|---|
| Score | 23/23 | 23/23 |
| Latency p50 | 6.4 s | 18.7 s |
| Tokens | 58,361 | 248,285 |
| Model turns per case | 1 | ~9 |
| Out-of-order tool use / denied calls | n/a | 0 / 0 |

## Decision
Keep LangGraph for intake: the steps never vary, so a model-driven loop adds ~3x latency and ~4x tokens
for no quality gain. Use the Agent SDK where the next step genuinely depends on what was found
(open-ended investigation across claims), with the same pattern: guarantees in tools, code decides.

## Lessons from the port
- `allowed_tools` pre-approves tools; it does not restrict them. Built-ins must be removed explicitly.
- The first live run escalated every draft: the deny hook blocked the SDK's internal `StructuredOutput`
  tool. The deny log diagnosed it; the allow-list is now pinned by a test.
- The model kept calling tools after a refusal (DEV-19); the tools refused again. Instructions are not
  controls.
