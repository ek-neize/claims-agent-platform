
# Region matrix (checked 2026-12-08)

| Component | Choice | Processed where | Evidence |
|---|---|---|---|
| Identity Center | workforce login | us-east-1 (login metadata only, no claims data) | IAM Identity Center console |
| AgentCore Runtime | agent hosting | ca-central-1 ✅ | `list-agent-runtimes --region ca-central-1` succeeded |
| Claude (drafting) | us.anthropic.claude-sonnet-4-6 | US Regions ⚠️ | ca. profile exists only for 5.5 models; account not yet eligible (agreementAvailability = NOT_AVAILABLE) |
| Claude (checks) | us.anthropic.claude-haiku-4-5-20251001-v1:0 | US Regions ⚠️ | same |
| Embeddings | amazon.titan-embed-text-v2:0 | ca-central-1 ✅ | ON_DEMAND in list-foundation-models |
| S3 + S3 Vectors | policy docs, vectors | ca-central-1 ✅ | AWS S3 Vectors region list |
| AgentCore Gateway | tool access | to check in Lesson 3 | |
| Guardrails | input/output checks | to check in Lesson 4 | |
| SageMaker | ML pipeline | to check in Lesson 5 | |

**Planned upgrade:** switch to ca.anthropic.claude-sonnet-5-5 when account eligibility allows,
then re-run the evaluation set before promoting the change.

| AgentCore Gateway | claims-agent-dev-gateway (AWS_IAM, Lambda target) | ca-central-1 ✅ | gateway URL + check_gateway.py |