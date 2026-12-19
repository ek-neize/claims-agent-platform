# Bedrock Knowledge Base retrieval (dev)

KB WQ7SPLEP03, S3 Vectors, Titan V2 1024, no chunking, top-5. 31 questions. Latency = full Retrieve call.

| Configuration | Recall@1 | Recall@5 | WrongVersion@1 | WrongPlan@1 | p50 ms | p95 ms |
|---|---|---|---|---|---|---|
| KB + no filter | 52% | 97% | 29% | 19% | 288 | 317 |
| KB + pre-filter | 97% | 100% | 0% | 0% | 267 | 296 |
| KB + pre-filter, question only | 100% | 100% | 0% | 0% | 269 | 316 |
