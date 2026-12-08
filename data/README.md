# Synthetic data (Lesson 1)

All plans, members, claims, appeals, and documents are **fictional**. No real personal or health information.

Regenerate and check:

```bash
python scripts/generate_data.py
python scripts/validate_data.py
```

## What is here

| Path | Contents |
|---|---|
| `plans.json` | 5 plans, 11 versions, effective dates, and the rule values for each version |
| `users.json` | Fictional analysts and reviewers with roles and queues (used for scope tests) |
| `policies/*.md` | One policy document per plan version, 15 numbered sections each |
| `policies/sections.jsonl` | Every section with stable ID and metadata (plan, version, effective dates, section) |
| `claims/*.json` | 30 claim records (what the claims API will return) |
| `appeals/*.json` | 9 appeals: original decision + new evidence |
| `documents/*.md` | Text of all 79 submitted documents |
| `../eval/dev_cases.jsonl` | 30 evaluation cases with expected answers |
| `../eval/heldout_cases.jsonl` | 10 held-out cases. Do not look at these while tuning. |
| `../eval/record_index.json` | Answer-key notes per record. Never passed to the agent. |

## Key rules

- **Date of service selects the policy version.** Filing date never does. Effective dates are inclusive.
- **Stable section IDs** look like `B21-2025-07 §4.2` (display) and `B21-2025-07-s4.2` (chunk ID).
- **Visit history statement** is required for any physiotherapy visit after the fifth in a benefit year.

## Lookalike plans

`B-21` vs `B-21A` vs `B-12` have similar names and identical section numbers on purpose.
Retrieval must filter on `plan_id` and effective dates, not on text similarity.

## Demo case

`C-1048` (claim) → `A-2001` (appeal). Service 2026-03-18, filed 2026-04-09, B-21 changed on 2026-04-01.
Correct clause: `B21-2025-07 §4.2` (12 visits, no referral). Missing: visit history statement.
The original denial in `A-2001` cited the newer `B21-2026-04 §4.2` by mistake.
