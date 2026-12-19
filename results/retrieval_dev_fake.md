# Retrieval benchmark (dev, fake embeddings)

31 questions, top-5.

| Configuration | Recall@1 | Recall@5 | WrongVersion@1 | WrongPlan@1 | p50 search ms | chunks |
|---|---|---|---|---|---|---|
| fixed + no filter | 10% | 39% | 3% | 52% | 0.021 | 106 |
| fixed + pre-filter | 55% | 100% | 0% | 0% | 0.008 | 106 |
| section + no filter | 10% | 42% | 10% | 65% | 0.029 | 165 |
| section + pre-filter | 61% | 100% | 0% | 0% | 0.010 | 165 |
