# ADR-0001: Explicit LangGraph workflows instead of a free-form agent

**Status:** Accepted · **Date:** 2026-12-19

## Context
Claims and appeals preparation has rules where order and correctness are requirements:
check access before loading any data, fix the policy version before retrieving clauses,
validate citations before anything reaches a reviewer, and never create a duplicate task.

A free-form "tool-calling" agent lets the model choose which tools to call and in what order.
That is flexible, but it makes these rules depend on the model following instructions.

## Decision
Each agent is an explicit LangGraph state graph with fixed steps. Only one step calls the model.
Access checks, version resolution, retrieval filtering, citation validation and task creation are
ordinary code or tool calls made by the workflow, not by the model. The model never calls tools.

## Consequences
- The required order can't be skipped, and every step can be tested on its own (68 offline tests).
- Each step appears in the trace with its own timing, which makes failures easy to locate.
- One bounded retry, then escalation: the workflow can't loop.
- Less flexible: a new kind of request needs a new path in the graph. That is acceptable for a
  regulated workflow and was cheap in practice; the appeals agent reused most of the platform.
- Replay safety is simple: the workflow checks for an existing task before calling the model.

## Alternatives considered
- **Free-form agent with tools:** rejected; the model could skip validation or call tools out of order.
- **Single prompt, no workflow:** rejected; version selection and authorization would rely on the model.
