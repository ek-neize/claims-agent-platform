# AI-Assisted Claims & Appeals Agent Platform on AWS

Two AI agents on one shared AWS platform, built with fictional data:

- **Claims intake agent**: prepares a claim for a claims reviewer. It finds the policy version that applies on the date of service, cites the clauses it relies on, lists missing documents, drafts a recommendation and creates one review task.
- **Appeals review agent**: compares an original decision with new evidence. It builds a timeline, checks whether the original decision cited the right policy version, surfaces conflicting evidence and routes a recommendation to an **independent** appeals reviewer.

**Decision boundary:** the agents draft and route. **Only a human reviewer decides.** The system never approves or denies anything.

> All plans, members, claims, appeals and documents in this repository are fictional. No real personal or health information is used.

---

## Results

| | Dev set | Held-out set | Notes |
|---|---|---|---|
| **Claims intake agent** (prompt `intake-v2`) | **23/23** | **7/7** | correct policy version 19/19, required citations 19/19, wrong-version citations 0 |
| **Appeals review agent** (prompt `appeals-v2`) | **7/7** | **3/3** | original decider excluded 6/6, conflicting evidence surfaced, prompt injection flagged |
| **Retrieval**, deployed Bedrock Knowledge Base | **100% Recall@1** (31 questions) | **8/8** | 0% wrong-policy-version results |

Held-out sets are small (7 and 3 agent cases, 8 retrieval questions) and were run once, after each design was frozen. They show no failures, not proof: for example, the 95% confidence interval for 8/8 is about 63–100%.

### Retrieval: how 13% became 100%

Two versions of the same physiotherapy clause, with opposite rules (12 visits with no referral vs 8 visits with a referral), scored **0.95 cosine similarity**. Physiotherapy vs MRI scored 0.18. **Vector search can't tell policy versions apart**, so the version is chosen in code and retrieval is filtered before ranking.

| Step | Change | Recall@1 | Wrong policy at rank 1 |
|---|---|---|---|
| Baseline | fixed 500-character chunks, pure vector search (FAISS) | 13% | 78% |
| + section chunks | one rule per chunk, each with a stable section ID | 55% | 45% |
| + pre-filter | code resolves plan + date of service → version, then filters | 97% | 0% |
| + question-only query | metadata goes to the filter, meaning goes to the query | **100%** | **0%** |

The same design deployed on **Bedrock Knowledge Bases + S3 Vectors** matched the local results exactly, on both dev and held-out. Retrieve latency was p50 269 ms and p95 316 ms. Details are in [`results/RETRIEVAL_SUMMARY.md`](results/RETRIEVAL_SUMMARY.md).

### Bugs found through evaluation

| Finding | Fix | Effect |
|---|---|---|
| A decision-language guardrail blocked *"a reviewer should make the final decision"*, so a correct deferral was rejected | match decision **statements**, not keywords; retry feedback quotes the exact phrase | intake 22/23 → **23/23** |
| Appeals drafts were cut off at the output-token limit, failed the schema check and were silently retried | separate token limit per agent; the model's `stop_reason` and schema errors are now in the trace | appeals tokens **−45%**, p50 latency **18.5 s → 9.9 s**, 6/7 → **7/7** |
| The first Runtime deploy returned HTTP 500: the plan catalogue wasn't packaged | package only that reference file; the entry point returns structured errors instead of a bare 500 | deployed agent works |
| The tracing library logged prompt text (cloud log scan: 2 matches; 0 identifiers, thanks to guardrail masking) | content capture turned off explicitly on every Runtime; 14-day log retention | scan clean |
---

## Architecture

```mermaid
flowchart LR
    A[Analyst] -->|invoke, IAM| RT

    subgraph Canada["ca-central-1"]
        RT["AgentCore Runtime<br/>LangGraph workflow"]
        KB[("Bedrock Knowledge Base<br/>S3 Vectors · Titan V2")]
        GW["AgentCore Gateway<br/>MCP · AWS_IAM auth"]
        L["Lambda tools<br/>authorization at the tool"]
        DB[("DynamoDB<br/>cases · users · review tasks")]
        CW["CloudWatch<br/>traces · audit logs"]
    end

    LLM["Claude Sonnet 4.6<br/>Bedrock, US inference profile"]

    RT -->|Retrieve, pre-filtered by plan + version| KB
    RT -->|Converse, structured output| LLM
    RT -->|tool calls, SigV4| GW
    GW --> L --> DB
    DB -->|one review task per request| H[Human reviewer]
    RT -.-> CW
    L -.-> CW
```

### The claims intake workflow: six explicit steps, one model call

```
load_case ──► resolve_policy ──► retrieve ──► draft ──► validate ──► create_task
   │               │                            ▲          │
   ▼               ▼                            └─ retry ──┘ (once)
no_access       escalate ◄──────────────────────────────────┘
```

| Step | Done by | What it guarantees |
|---|---|---|
| `load_case` | code + Gateway tool | the caller only sees claims in their queue; "not found" and "not allowed" look identical; a replayed request returns the existing task **without calling the model** |
| `resolve_policy` | code | the version comes from the **date of service**; a missing or ambiguous date **escalates instead of guessing** |
| `retrieve` | Knowledge Base | search is **always** filtered to the resolved plan and version |
| `draft` | **Claude** | the only model step; the output is forced into a schema |
| `validate` | code | every citation must have been retrieved **and** come from the right version; no decision statements |
| `create_task` | Gateway tool | idempotent: a DynamoDB conditional write creates **exactly one** task per request |

The appeals agent uses the same structure. Code builds the timeline, checks the appeal deadline and detects a citation to the wrong version. The model does the comparison. The tool routes the result to an `appeals_reviewer` and sets `excluded_reviewers` to the original decider.

### One trace through the deployed system

![CloudWatch trace: Runtime → LangGraph → Gateway tool calls → Knowledge Base → Claude → review task](docs/images/trace-intake-c1048.png)

The whole request took 7.5 s. Claude was 4.4 s of that (58%) and retrieval was about 0.9 s. The first Gateway call included a Lambda cold start. A replayed request returned the same task in **269 ms** of agent time, with no model call.

---

## Platform reuse

Both agents import the same building blocks from [`agent_platform/`](agent_platform):

| Shared component | File |
|---|---|
| Tools with authorization, argument validation and idempotency | `tools.py`, `repository.py` |
| Local and Gateway toolsets (same contract) | `toolsets.py`, `gateway_client.py` |
| Date-of-service version resolver | `policy.py` |
| Pre-filtered Knowledge Base retriever | `retrieval.py` |
| Structured output from Claude on Bedrock | `llm.py` |
| Output schemas and citation validator | `schemas.py`, `validation.py` |
| Evaluation runner (infrastructure errors reported separately from failures) | `evaluation.py` |
| Lambda tool entry point with structured audit logging | `lambda_handler.py` |

The appeals agent added an appeal tool family, an `AppealDraft` schema, a comparison prompt and independent-reviewer routing. A fix to the shared LLM client was re-verified against both agents' evaluation sets.

---

## Responsible AI and security controls

| Control | Where it's enforced |
|---|---|
| Humans make every decision | schema has no "approved/denied" option; validator blocks decision statements |
| Authorization and scope | in the tools, from the user directory; never in the prompt and never from model output |
| No ID probing | identical response for missing and unauthorized records |
| Correct policy version | resolved in code; retrieval hard-filtered; citations validated |
| Prompt injection in documents | documents labelled untrusted; embedded instructions detected in code and flagged |
| Appeal independence | the tool excludes the original decider |
| Idempotency | request-derived keys; DynamoDB conditional write; replay check before the model call |
| Least privilege | the agent role may call one model profile, one Knowledge Base and one Gateway; the Lambda role may read two tables and write one |
| Logs without case content | audit events record IDs, outcomes and timings only |

**Known demo shortcut:** the Runtime authenticates the invoker with IAM, and the user ID travels in the request. In production, Runtime's JWT authorizer would provide a verified user. Role and queues are always looked up by the tools.

---

## Data residency (ca-central-1)

| Component | Where data is processed |
|---|---|
| Policies, vectors, retrieval (S3, S3 Vectors, Bedrock KB) | ca-central-1 ✅ |
| Embeddings (Titan Text Embeddings V2, on demand) | ca-central-1 ✅ |
| Agent runtime, Gateway, Lambda, DynamoDB | ca-central-1 ✅ |
| Claude (drafting) | **US Regions**: a Canada inference profile exists only for newer models this account isn't yet eligible for |
| IAM Identity Center | us-east-1 (workforce login metadata only) |

Each row was verified against the AWS APIs, not assumed. See [`docs/region-matrix.md`](docs/region-matrix.md). The model is a configuration value, so moving to a Canada profile means changing one setting and re-running the evaluation.

---

## Cost (measured)

| Item | Approximate cost |
|---|---|
| Claims intake draft | about 2,500 tokens, **≈ $0.015 per case** |
| Appeals draft | about 4,700 tokens, **≈ $0.03 per case** |
| Full intake evaluation (23 cases) | ≈ $0.33 |
| Infrastructure at demo scale | pennies: DynamoDB on demand, Lambda, S3 Vectors; no idle-cost services |

---

## Repository layout

```
agent_platform/      shared platform used by both agents
agents/
  claims_intake/     graph, prompts, CLI, evaluation, Runtime entry point
  appeals_review/    graph, prompts, CLI, evaluation
retrieval/           FAISS and Knowledge Base benchmarks
data/                fictional plans, policy versions, claims, appeals, documents
eval/                dev and held-out cases (the answer key is never sent to the agent)
infra/terraform/     DynamoDB, Lambda, IAM roles, S3 (all ca-central-1)
scripts/             data generation and validation, build, Gateway setup, Runtime deploy/invoke
tests/               68 offline tests (fake model, mocked DynamoDB)
results/             evaluation outputs, retrieval benchmarks, release log, trace evidence
docs/                stakeholder brief, region matrix, ADRs, images
```

## Running it

```bash
python -m venv .venv && source .venv/bin/activate      # Python 3.12
pip install -r requirements.txt
pytest -q                                              # 68 offline tests, no AWS needed

# With AWS credentials (ca-central-1) and a Knowledge Base:
export KB_ID=<your KB id>  BEDROCK_MODEL_ID=us.anthropic.claude-sonnet-4-6
python -m agents.claims_intake.run --user u-ana \
  --request "Review claim C-1048 under plan B-21 using the service date."
python -m agents.appeals_review.run --user u-mei \
  --request "Compare the original decision for C-1048 with the new documentation."
python -m agents.claims_intake.run_eval
python -m agents.appeals_review.run_eval
```

Deployment: `terraform apply` in `infra/terraform`, then `scripts/setup_gateway.py`, `scripts/build_agent.sh` and `scripts/deploy_runtime.py`. Every release is uploaded under a timestamped S3 key and logged in `results/releases.jsonl`.

---

## Architecture decisions

- [ADR-0001: Explicit LangGraph workflows instead of a free-form agent](docs/adr/0001-explicit-langgraph-workflows.md)
- [ADR-0002: Gateway and Runtime created by scripts, the rest in Terraform](docs/adr/0002-gateway-and-runtime-by-script.md)
- [ADR-0003: The ML model scores queue priority only](docs/adr/0003-ml-scores-queue-priority.md) *(proposed; built in Phase 5)*

## Status and roadmap

| Phase | Status |
|---|---|
| 0. Secure account, region verification | ✅ |
| 1. Stakeholder brief, fictional data, validated evaluation set | ✅ |
| 2. Retrieval benchmark (FAISS → Bedrock KB + S3 Vectors) | ✅ |
| 3. Claims intake agent on AgentCore Runtime with Gateway tools | ✅ |
| 4. Appeals agent on the shared platform, Bedrock Guardrails, security tests, both agents deployed | ✅ |
| 5. SageMaker pipeline for manual-rework queue prioritization | planned |
| 6. CI/CD with evaluation gates, dashboards, load test, rollback | planned |
| 7. Port one read-only workflow to the Claude Agent SDK | planned |

## Known limitations

Full list of measured issues and planned changes: [`docs/improvements.md`](docs/improvements.md).

- Small held-out sets; the retrieval questions come from 10 templates, and real analyst phrasing varies more.
- After filtering, each version has only 15 candidate sections, which makes retrieval easier than on a large policy library.
- Reranking was deferred because the current question set leaves no headroom.
- Claude runs through a US inference profile (see Data residency).
