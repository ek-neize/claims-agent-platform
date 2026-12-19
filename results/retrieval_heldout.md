# Retrieval benchmark (heldout, Titan v2 embeddings)

8 questions, top-5.

| Configuration | Recall@1 | Recall@5 | WrongVersion@1 | WrongPlan@1 | p50 search ms | chunks |
|---|---|---|---|---|---|---|
| fixed + no filter | 0% | 38% | 25% | 75% | 0.025 | 106 |
| fixed + pre-filter | 62% | 100% | 0% | 0% | 0.013 | 106 |
| fixed + pre-filter, question only | 100% | 100% | 0% | 0% | 0.012 | 106 |
| section + no filter | 38% | 75% | 0% | 62% | 0.031 | 165 |
| section + pre-filter | 100% | 100% | 0% | 0% | 0.012 | 165 |
| section + pre-filter, question only | 100% | 100% | 0% | 0% | 0.011 | 165 |
