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

## Done: prompt text in tracing logs (2026-12-19)

**Found by:** `scripts/scan_cloud_logs.py` (cloud log scan after deploying both agents).

| | Before | After |
|---|---|---|
| Sensitive identifiers in any log group | 0 (masked by the guardrail before the model call) | 0 |
| Case text in the intake Runtime logs | 2 matches in `otel-rt-logs`, logger `opentelemetry.instrumentation.botocore.bedrock-runtime` | 0 |
| Runtime setting | not set (prompt content captured) | `OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT=false` |
| Runtime log retention | never expires | 14 days |

**Cause:** the tracing library's Bedrock instrumentation recorded the prompts sent to the model as log events.
Our own audit events only ever held IDs and outcomes; this came from the platform's instrumentation.

**Fix:** content capture turned off explicitly in `scripts/deploy_runtime.py` for every Runtime
(intake release v4, appeals release v2), plus a 14-day retention policy on the Runtime log groups.

**Proof:** a fresh C-1060 request on the fixed release, then `scan_cloud_logs.py --minutes 10`: 8/8 CLEAN.

**What went wrong in verifying it, and what I changed:**
- Two quick ad-hoc checks "passed" without proving anything: one searched the wrong phrase, and one did not
  paginate (`filter_log_events` can return an empty page with a next-page token).
- A scan that ran before the redeploy was misread as a post-fix result.
- Rule now: verify a fix with the tool that found the problem, on new traffic, over a window that excludes old events.
- The scanner now accepts `--minutes` and prints the window it actually used.
- Rework model: test month has only 104 reworked cases; XGBoost's PR-AUC gain over the rule has a 95% interval
  crossing zero (local: -0.017 to +0.070). Use a longer evaluation window before relying on the score.
- Pipeline gate compares against the rule only; add a comparison against the currently approved model (champion/challenger).
- Pipeline evaluation does not compute the bootstrap interval; add it to evaluation.json.
## From Lesson 5C (live queue)
- Duplicate open review tasks: 9 tasks for C-1048, 5 for C-1060 (one per agent run). Idempotency only covers
  replays of the same request. Fix: create_review_task refuses a second open task per claim (conditional write).
- Agent flag flakiness propagates into the rework score: C-1060 scores 0.098 with the embedded_instruction flag,
  0.079 without. Fix the placeholder false positive (intake-v3) before relying on agent_flag_count.
- Parity check passed at 0.0, but best-iteration and all-trees scoring were identical, so it did not discriminate.
- Rework model v2 approved as PILOT only: margin over the rule is within noise. Add logistic as a second pipeline
  candidate and gate on the bootstrap interval of the gain, not the point estimate.
- Capture intake channel and billed amount on claim records (strong signals in history, not servable today).

## Lesson 6B (done)
- One open review task per claim: transactional per-claim lock; 12 historical duplicates superseded
  (results/data_fixes.jsonl); verified live: a fresh C-1048 run returned the existing task.
- Lambda build reproducible across machines (laptop and CI both 92c63b9e735f7fa5): lock file,
  stripped installer metadata, Python-written stored zip (system zip/zlib differed between machines).
- Phantom IAM diff removed: gateway policy no longer reads the Lambda ARN from the changing resource.

## Open
- main is NOT enforced: rulesets need a public repo or GitHub Pro. Plan: scan full history for secrets,
  make public in Lesson 7, then require tests + aws-sign-in + terraform-plan.
- Concurrency of the per-claim lock is untested against real DynamoDB (moto is not thread-safe): 6C load test.
- The lock is never released: there is no "review completed" flow yet. Closing a task must delete open#<claim>.

## Lesson 6C-2 (done): gated agent releases
- Users call the pinned `live` endpoint; DEFAULT holds the candidate. scripts/release.py: gate 1 = golden-set eval
  (23/23), gate 2 = smoke on the deployed candidate, then promote. Record: results/promotions.jsonl.
- Drill 1: wrong KB ID -> candidate v5 rejected by gate 2 (AccessDeniedException); live never changed.
- Drill 2: bad v5 forced live -> smoke failed -> rollback to v6 verified in 275 s (endpoint switch ~245 s + smoke ~30 s).
  Rollback is cheap to trigger but not instant.

## Open
- Recovery time ~4.6 min. If too slow: keep a warm standby endpoint on the previous version and switch callers.
- Appeals agent has no `live` endpoint or smoke gate yet (smoke cases would create appeal tasks; needs a one-open-task
  rule for appeals or a dedicated smoke appeal).
- Releases run from the laptop. Moving them to CI needs the ARM64 agent build in CI and Bedrock invoke rights for the
  deploy role's release job.

## Lesson 6C-3 (done): load tests against the deployed system
- Race: 3 rounds x 20 simultaneous creates for one claim (real Lambda + DynamoDB): 60/60 answered, exactly 1 task
  per round. Cold-start round p50 1.5 s, warm ~0.2 s. Synthetic tasks deleted (results/data_fixes.jsonl).
- Agent (live endpoint), 8 requests per level: concurrency 1/4/8 -> p50 ~8.9 s flat, 8 -> 52 req/min, 0 errors,
  0 throttles. ~2,475 in + 651 out tokens per full run, ~$0.019 model cost (third-party price estimate).

## Open
- Breaking point not found: next test is to step concurrency up until throttling, then read the Bedrock quota
  that limits it.
- Cost estimate excludes guardrail, KB, Runtime and Lambda; confirm against the AWS bill / Cost Explorer.

## Lesson 7A (done): published safely
- Full-history scan before going public (scripts/prepublish_check.sh): gitleaks clean, no state/env/key files ever
  committed, no AWS key patterns. Account ID left in history (not a secret); commit email: noreply going forward,
  GitHub blocks pushes exposing the private address.
- Workflow logs show resource names/actions only (public repo = public logs). Fixed a bug in the first version
  that would have reported a failed apply as green.
- Repo public; ruleset "main: PR + green CI" active (tests, aws-sign-in, terraform-plan). Verified: a direct push
  by the owner is rejected (GH013). One empty test commit (f58e7e4) predates the ruleset and proved the gap.
- Fork PR workflows require approval for all external contributors.

## After 7B
- Deploy run failed on the first no-change merge: the Summary step ended with `[ -f guard.txt ] && ...`, which
  returns 1 when the file is absent. Fixed with an explicit `if` (PR #11); the next no-change deploy passed.
- Actions on Node 20 (setup-python@v5, setup-terraform@v3) flagged as deprecated: Dependabot now proposes upgrades.
