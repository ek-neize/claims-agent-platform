# Improvements backlog

Measured issues and known gaps, noted while building. Each item says what was observed and the proposed change.

## Open

### Performance
- **Parallel Knowledge Base queries.** Intake runs 3 Retrieve calls one after another (~1.2 s in the cloud,
  ~2.5 s from a laptop). They don't depend on each other: run them in parallel (expected ~0.3-0.4 s).
- **Guardrail overhead: +1.6 s p50 (intake), +1.3 s (appeals).** ApplyGuardrail is called once per document
  and once per draft text field, sequentially (~8-10 calls). Batch the draft fields into one call; check documents in parallel.
- **Runtime session startup.** `invoke_runtime.py` opens a new session per call; a replay took 3.5 s client-side
  but only 269 ms of agent time. Reuse a session ID for related requests.
- **Lambda cold start.** First Gateway call in a trace took 1.35 s vs ~0.1-0.2 s warm. Measure under load (Phase 6)
  before deciding on provisioned concurrency.

### Retrieval quality
- **Noise sections.** k=3 per question returns some irrelevant sections (e.g. counselling sections for a
  physiotherapy claim), costing tokens. Measure k=2 against the evaluation set before changing.
- **Paraphrased question set.** Retrieval questions come from 10 templates; add paraphrases to test real phrasing.
- **Reranking deferred.** No headroom at 100% Recall@1 on the current set; revisit with the paraphrased set.

### Security and identity
- **Verified user identity.** Runtime authenticates the invoker with IAM, and the user ID travels in the payload.
  Use Runtime's JWT inbound authorizer so the user comes from a verified token.
- **Narrow the guardrail permission.** `bedrock:ApplyGuardrail` allows `guardrail/*`; pass the guardrail ID
  to Terraform and name it exactly.
- **Guardrail filters.** VIOLENCE and MISCONDUCT are off to avoid false positives on medical and claims text.
  Measure them on the evaluation set before enabling.
- **Standard guardrail tier.** Better prompt-attack detection, but requires cross-Region inference. Re-evaluate
  if a Canada-bounded guardrail profile becomes available.

### Model and residency
- **Canada model profile.** Switch to `ca.anthropic.claude-sonnet-5-5` when the account is eligible
  (keeps inference in Canada and is cheaper per token), then re-run both evaluations as a release gate.

### Infrastructure and operations
- **Terraform for Gateway and Runtime.** Move from scripts into Terraform once provider support is confirmed (ADR-0002).
- **Remote Terraform state.** Move state to an S3 backend with locking so CI/CD can use it (Phase 6).
- **Tail latency.** p95 values so far come from 3-31 requests; measure p95 in a staged load test with a recorded
  request count and concurrency (Phase 6).

### Evaluation
- **Small held-out sets** (7 intake, 3 appeals, 8 retrieval questions). Add more held-out cases.
- **Run-to-run stability.** Run each evaluation more than once to detect flaky cases.

## Done
- Eval runner records per-case infrastructure errors as ERROR instead of crashing (shared runner, Lesson 4A).
- Runtime entry point returns structured errors instead of a bare 500 (Lesson 3C).
- Decision guardrail matched a deferral ("final decision"); now matches decision statements (intake 22/23 -> 23/23).
- Appeals drafts truncated at the token limit; per-agent limit and stop_reason in trace (tokens -45%, p50 -47%).
- `§` escaped as `\u00a7` in prompts; now kept as-is in both agents.
- Plan catalogue missing from the Runtime package; build now includes only that reference file.
