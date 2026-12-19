# Retrieval benchmark (heldout, Titan v2 embeddings)

8 questions, top-5.

| Configuration | Recall@1 | Recall@5 | WrongVersion@1 | WrongPlan@1 | p50 search ms | chunks |
|---|---|---|---|---|---|---|
| fixed + no filter | 0% | 38% | 25% | 75% | 0.024 | 106 |
| fixed + pre-filter | 62% | 100% | 0% | 0% | 0.010 | 106 |
| fixed + pre-filter, question only | 100% | 100% | 0% | 0% | 0.009 | 106 |
| section + no filter | 38% | 75% | 0% | 62% | 0.025 | 165 |
| section + pre-filter | 100% | 100% | 0% | 0% | 0.010 | 165 |
| section + pre-filter, question only | 100% | 100% | 0% | 0% | 0.009 | 165 |

**Note:** 8 held-out questions, run once after the design was frozen. 8/8 correct at rank 1.
95% confidence interval for Recall@1 (exact binomial): about 63%–100%. Too small to claim more.
