# Retrieval benchmark (dev, Titan v2 embeddings)

31 questions, top-5.

| Configuration | Recall@1 | Recall@5 | WrongVersion@1 | WrongPlan@1 | p50 search ms | chunks |
|---|---|---|---|---|---|---|
| fixed + no filter | 13% | 35% | 10% | 68% | 0.022 | 106 |
| fixed + pre-filter | 48% | 100% | 0% | 0% | 0.010 | 106 |
| fixed + pre-filter, question only | 97% | 100% | 0% | 0% | 0.010 | 106 |
| section + no filter | 55% | 97% | 26% | 19% | 0.028 | 165 |
| section + pre-filter | 97% | 100% | 0% | 0% | 0.010 | 165 |
| section + pre-filter, question only | 100% | 100% | 0% | 0% | 0.010 | 165 |
