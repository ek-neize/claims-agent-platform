# AI-Assisted Claims & Appeals Agent Platform on AWS

[![ci](https://github.com/ek-neize/claims-agent-platform/actions/workflows/ci.yml/badge.svg)](https://github.com/ek-neize/claims-agent-platform/actions/workflows/ci.yml)
[![deploy](https://github.com/ek-neize/claims-agent-platform/actions/workflows/deploy.yml/badge.svg)](https://github.com/ek-neize/claims-agent-platform/actions/workflows/deploy.yml)

Two AI agents on one shared AWS platform, from retrieval benchmark to gated production releases:

- **Claims intake agent**: finds the policy version in force on the date of service, cites the clauses it relies on, lists missing documents, drafts a recommendation and creates one review task.
- **Appeals review agent**: compares an original decision with new evidence, checks whether the original decision cited the right policy version, and routes to an **independent** reviewer (the original decider is excluded by the tool, not the prompt).

**Decision boundary:** the agents draft and route. **Only a human decides.** Nothing in the system can approve or deny a claim.

> All plans, members, claims, appeals and documents are fictional. Identifiers such as SINs are test values.

---

## Results at a glance

| Area | Result | Evidence |
|---|---|---|
| Claims intake agent | **23/23** dev (guardrail on), **7/7** held-out | `results/intake_eval_*.jsonl` |
| Appeals agent | **7/7** dev (guardrail on), **3/3** held-out | `results/appeals_eval_*.jsonl` |
| Retrieval (Bedrock KB + S3 Vectors) | Recall@1 **13% → 100%**, wrong policy version **78% → 0%** | `results/RETRIEVAL_SUMMARY.md` |
| Security tests (real guardrail) | **6/6**; 5/5 identifiers masked before the model; an injection the regex missed was caught | `results/security_tests.json` |
| Logs | a real leak found (tracing captured prompt text) and fixed; cloud log scan **clean** | `docs/improvements.md` |
| Rework-score model (SageMaker) | v1 **rejected** for training/serving skew; v2 approved as a **pilot** with its thin margin recorded | `results/ml/` |
| One open task per claim | 9 duplicate tasks found in the live queue → transactional lock; **60/60** concurrent requests, exactly one task per round | `results/load_test.json` |
| Releases | eval gate + smoke gate; a bad config release rejected; rollback drill **275 s** to verified | `results/promotions.jsonl` |
| Load (deployed agent) | concurrency 1 → 8: p50 **~8.9 s flat**, **52 req/min**, 0 errors, 0 throttles | `results/load_test.json` |
| Cost | **≈ $0.019** model cost per claim (2,475 in + 651 out tokens, measured) | `results/load_test.json` |
| Claude Agent SDK port (read-only) | **23/23**, same golden set; ~3× latency, ~4× tokens vs LangGraph | ADR-0009 |

Held-out sets are small and were run once, after each design was frozen: they show no failures, not proof (the 95% interval for 7/7 is roughly 59–100%).

---

## Architecture

```mermaid
flowchart LR
    U[Analyst / reviewer] -->|invoke, IAM| LIVE

    subgraph CA["ca-central-1"]
        LIVE["Runtime endpoint 'live'<br/>(pinned version)"] --> RT["AgentCore Runtime<br/>LangGraph workflow"]
        RT -->|in + out| GR["Bedrock Guardrails<br/>PII masking, prompt attack"]
        RT -->|Retrieve, pre-filtered| KB[("Knowledge Base<br/>S3 Vectors · Titan V2")]
        RT -->|tool calls, SigV4| GW["AgentCore Gateway<br/>MCP · IAM"]
        GW --> L["Lambda tools<br/>authorization at the tool"]
        L --> DB[("DynamoDB<br/>cases · users · tasks · appeals")]
        SM["SageMaker Pipeline<br/>train · evaluate · gate · register"] --> BT["Batch Transform"]
        BT -->|rework score, queue order only| DB
        RT -.-> CW["CloudWatch<br/>traces · audit logs"]
    end

    LLM["Claude Sonnet 4.6<br/>(US inference profile)"]
    RT -->|Converse, structured output| LLM
    DB --> H[Human reviewer]

    GH["GitHub Actions"] -->|OIDC, main only| TF["Terraform<br/>(S3 remote state)"]
    TF -.-> CA
```

### The intake workflow: explicit steps, one model call

```
load_case ─► guard_input ─► resolve_policy ─► retrieve ─► draft ─► validate ─► guard_output ─► create_task
    │                            │                          ▲         │
 no_access                   escalate ◄─────────────────────┴─ retry ─┘ (once)
```

| Step | Done by | Guarantee |
|---|---|---|
| `load_case` | code + Gateway tool | scope checked by the tool; "not found" and "not allowed" look identical; a replay returns the existing task **without a model call** |
| `guard_input` | Bedrock Guardrails | identifiers masked **before** the model sees them; prompt attacks flagged; fails closed |
| `resolve_policy` | code | version from the **date of service**; missing date → **escalate, never guess** |
| `retrieve` | Knowledge Base | always filtered to the resolved plan and version |
| `draft` | **Claude** | the only model step; output forced into a schema |
| `validate` | code | every citation retrieved **and** from the right version; no decision statements |
| `guard_output` | Bedrock Guardrails | PII and harmful content blocked on the way out |
| `create_task` | Gateway tool | one task per request (conditional write) **and** one open task per claim (transaction) |

The appeals agent reuses the same platform (`agent_platform/`): tools, retrieval, schemas, guardrail, tracing, evaluation and deployment.

![CloudWatch trace of one request: Runtime → LangGraph → Gateway → Knowledge Base → Claude → review task](docs/images/trace-intake-c1048.png)

---

## What went wrong, and what it taught me

The most useful part of the project. Every row was found by a test, a scan or a drill, not by inspection.

| Finding | How it was found | Fix |
|---|---|---|
| Two versions of a clause with opposite rules scored **0.95** cosine similarity | retrieval benchmark | version resolved in code, retrieval pre-filtered (13% → 100%) |
| Guardrail blocked a correct deferral ("a reviewer should make the final decision") | evaluation | match decision *statements*, not keywords (22/23 → 23/23) |
| Appeals drafts silently truncated at the token limit | evaluation + `stop_reason` | per-agent limit: tokens −45%, p50 18.5 s → 9.9 s |
| Tracing library logged prompt text to CloudWatch | cloud log scan | content capture off on every Runtime; 14-day retention |
| Rework model v1 trained on fields production never records | building the scorer | serving contract + feature fingerprint; v1 rejected |
| Nine review tasks for one claim | the live queue | transactional per-claim lock; 12 duplicates superseded, not deleted |
| A "passing" concurrency test had silently lost a crashed thread | reading the warnings | real-DynamoDB race test that records every request |
| Every plan showed a fake Lambda change (non-reproducible zip) | CI vs laptop hashes | locked deps, fixed metadata, uncompressed Python-built zip |
| GitHub's OIDC subject changed format for new repos | CI sign-in failure | trust pinned to immutable owner/repo IDs |
| Rollback assumed to take seconds; it took **275 s** | rollback drill | measured and documented; warm standby is the next option |

Full log with before/after numbers: [`docs/improvements.md`](docs/improvements.md).

---

## Delivery and operations

| Control | How |
|---|---|
| No stored cloud keys | GitHub OIDC; CI role read-only with explicit denies on claim data, models and logs |
| Protected `main` | ruleset: PR + `tests`, `aws-sign-in`, `terraform-plan`; no bypass (a direct owner push was rejected) |
| Plans on every PR | reproducible Lambda build (laptop and CI hashes identical); logs show resource names only |
| Deploy from CI | `main`-only deploy role; **permissions boundary** stops the pipeline minting powerful roles; plan guard blocks destroy/replace and identity changes |
| Agent releases | users call `live`; candidates land on `DEFAULT`; promote only after golden-set eval + smoke tests on the deployed candidate |
| Traceability | CloudTrail shows production changes by `deploy-<run id>`; releases and promotions logged in `results/` |

## Responsible AI and security

| Control | Enforced in |
|---|---|
| Humans decide | schema has no approve/deny option; validator blocks decision statements |
| Authorization and scope | the tools, from the user directory; never the prompt, never model output |
| Correct policy version | resolved in code; retrieval hard-filtered; citations validated |
| PII | masked by the guardrail before the model; never in logs (verified by scan) |
| Prompt injection | documents marked untrusted; guardrail detection plus code checks |
| Appeal independence | the tool excludes the original decider |
| ML score | queue **order** only (ADR-0003); unscorable cases go first; falls back to arrival order |

## Data residency (ca-central-1)

Everything runs in ca-central-1 except the model: Claude Sonnet 4.6 runs through a **US** inference profile, because the Canada profile only covers newer models this account isn't eligible for yet. IAM Identity Center sign-in metadata is in us-east-1. Details: [`docs/region-matrix.md`](docs/region-matrix.md).

---

## Running it

```bash
python -m venv .venv && source .venv/bin/activate     # Python 3.12
pip install -r requirements.txt
pytest -q                                             # 114 offline tests, no AWS needed

# with AWS credentials (ca-central-1), a Knowledge Base and the deployed stack:
python scripts/invoke_runtime.py --user u-ana --request "Review claim C-1048."
python scripts/show_queue.py --user u-sam
python scripts/release.py status
```

Demo walkthrough: [`docs/demo.md`](docs/demo.md).

## Repository layout

```
agent_platform/     shared platform: tools, retrieval, guardrails, schemas, evaluation, review queue
agents/             claims_intake/ and appeals_review/: graphs, prompts, evals, Runtime entry points
ml/                 rework model: features, serving contract, SageMaker pipeline, approval, batch scoring
infra/terraform/    DynamoDB, Lambda, IAM, S3, SageMaker registry, GitHub OIDC roles (S3 remote state)
scripts/            build, deploy, release/rollback, load tests, log scan, pre-publish scan
.github/workflows/  ci (tests, sign-in check, plan) and deploy (main only)
eval/  data/        golden sets and fictional data
results/  docs/     evidence, ADRs, improvements log, demo script
```

## Architecture decisions

| ADR | Decision |
|---|---|
| [0001](docs/adr/0001-explicit-langgraph-workflows.md) | Explicit LangGraph workflows instead of a free-form agent |
| [0002](docs/adr/0002-gateway-and-runtime-by-script.md) | Gateway and Runtime by script; everything else in Terraform |
| [0003](docs/adr/0003-ml-scores-queue-priority.md) | The ML model scores queue priority only |
| [0004](docs/adr/0004-guardrail-tier-and-placement.md) | Guardrail tier and placement |
| [0005](docs/adr/0005-ml-serving-contract.md) | A serving contract and feature fingerprint for the rework model |
| [0006](docs/adr/0006-one-open-task-per-claim.md) | One open review task per claim, enforced by a transaction |
| [0007](docs/adr/0007-two-tier-delivery.md) | Two-tier delivery: CI deploys workloads, an admin changes identity |
| [0008](docs/adr/0008-gated-agent-releases.md) | Agent releases through a pinned `live` endpoint |
| [0009](docs/adr/0009-langgraph-vs-agent-sdk.md) | Keep LangGraph for intake; Agent SDK port as a measured comparison |

## Status

| Phase | |
|---|---|
| 0–2. Account, data, evaluation set, retrieval benchmark | ✅ |
| 3. Claims intake agent on AgentCore (Runtime, Gateway, KB) | ✅ |
| 4. Appeals agent, Bedrock Guardrails, security tests, log scan | ✅ |
| 5. SageMaker rework-score lifecycle (pipeline, registry, batch scoring) | ✅ pilot |
| 6. CI/CD, OIDC, remote state, gated releases, rollback drill, load test | ✅ |
| 7. Portfolio: safe publication, docs, Claude Agent SDK port (23/23, ADR-0009) | ✅ |

## Known limitations

- Small held-out sets; retrieval questions come from templates, and real phrasing varies more.
- Rework model v2's gain over a simple rule is within noise; it is a pilot, used for queue order only.
- Rollback takes ~4.6 minutes; breaking-point load (where throttling starts) not yet found.
- The appeals agent has no `live` endpoint or smoke gate yet; agent releases run from a laptop, not CI.
- The review-task lock has no release path yet: there is no "review completed" flow.
- The Runtime trusts the caller's user ID from an IAM-authenticated request; production would use a JWT authorizer.

More, with plans: [`docs/improvements.md`](docs/improvements.md).
