# ADR-0004: Guardrail tier and placement

**Status:** Accepted · **Date:** 2026-12-19

## Context
The brief asks for Bedrock Guardrails "where supported" on relevant inputs and outputs, while
authorization, document scope and approval stay in application code. Two choices mattered:

1. **Tier.** The Standard tier detects prompt attacks more reliably and supports many languages, but
   it requires cross-Region inference for guardrail evaluation. The Classic tier supports English,
   French and Spanish and doesn't use cross-Region inference. Both are available in ca-central-1.
2. **Placement.** The model (Claude) runs through a US inference profile, so anything in its prompt leaves Canada.

## Decision
- **Classic tier**, without cross-Region inference, so claim documents are evaluated in ca-central-1.
- Guardrails are applied with **ApplyGuardrail at two explicit workflow steps**:
  - `guard_input`, on untrusted documents **before** the model: mask `CA_SOCIAL_INSURANCE_NUMBER`,
    `CA_HEALTH_NUMBER`, email, phone and address; run `PROMPT_ATTACK` in **detect-only** mode (flag as
    `embedded_instruction`, keep the text as evidence).
  - `guard_output`, on the validated draft **before** routing: mask identifiers and names; block hate,
    insults and sexual content.
- **Fail closed:** if the guardrail is unavailable, the workflow escalates; unmasked text is never sent.
- Traces record **types and counts** of findings, never matched values.
- `VIOLENCE` and `MISCONDUCT` filters are off, because medical and claims language would trigger
  false positives. Revisit with measured results.
- Agents use a **published guardrail version**, recorded with each release.

## Consequences
- Sensitive identifiers are masked in Canada before any text reaches the US-hosted model.
- Prompt-attack detection is weaker than the Standard tier, so the code-level injection detector stays
  as a second layer; a test shows each catching cases the other misses.
- One extra API call per document and per draft field: small latency and cost, measured in the security tests.
- Moving to the Standard tier later means changing one setting and re-running the security tests.
