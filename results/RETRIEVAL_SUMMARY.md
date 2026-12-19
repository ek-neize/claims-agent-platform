# Retrieval results (Lesson 2)

31 dev questions from 30 hand-written cases; 8 held-out questions run once after the design was frozen.

| Step | Change | Recall@1 | Wrong policy @1 |
|---|---|---|---|
| Baseline | fixed 500-char chunks, pure vector search (FAISS) | 13% | 78% |
| + section chunks | one rule per chunk, stable section ID | 55% | 45% |
| + pre-filter | code resolves plan + service date -> version, filter before ranking | 97% | 0% |
| + question-only query | metadata goes to the filter, meaning goes to the query | **100%** | **0%** |

**Deployed (Bedrock KB, S3 Vectors, Titan V2 1024, no chunking, ca-central-1):** same configuration reaches
100% Recall@1, 0% wrong policy. Retrieve latency p50 269 ms, p95 316 ms (vs ~80 ms local embed + search).

**Held-out:** 8/8 at rank 1 (95% CI about 63-100%; small sample).

**Key finding:** two versions of the same clause with opposite rules scored 0.95 cosine similarity,
so vector search cannot select a policy version. Version selection is deterministic code; retrieval is pre-filtered.

**Failure analysis:** with filtering but plan/date in the query text, DEV-24 ("Who is allowed to decide an appeal?")
ranked §2.1 Eligibility first because it repeats "plan" and "date of service". Removing metadata from the query fixed it.

**Reranking:** deferred. No headroom on the current set; revisit with a paraphrased question set.

**Limitations:** 10 question templates; small held-out set; 15 candidate sections per version after filtering.

**Held-out on the deployed KB:** identical to local FAISS (pre-filter 8/8 at rank 1, 0% wrong policy;
no filter 38% Recall@1, 62% wrong plan). p95 latency over 8 calls reflects a single slow request,
so it is not meaningful at this sample size; latency is measured properly in the Lesson 6 load test.
