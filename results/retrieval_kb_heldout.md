# Bedrock Knowledge Base retrieval (heldout)

KB WQ7SPLEP03, S3 Vectors, Titan V2 1024, no chunking, top-5. 8 questions. Latency = full Retrieve call.

| Configuration | Recall@1 | Recall@5 | WrongVersion@1 | WrongPlan@1 | p50 ms | p95 ms |
|---|---|---|---|---|---|---|
| KB + no filter | 38% | 75% | 0% | 62% | 305 | 1128 |
| KB + pre-filter | 100% | 100% | 0% | 0% | 337 | 541 |
| KB + pre-filter, question only | 100% | 100% | 0% | 0% | 272 | 285 |
