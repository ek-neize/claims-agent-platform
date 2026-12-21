# Demo script (about 5 minutes)

A walkthrough for a screen recording or a live interview. Each step has the command, what to point
at, and one sentence to say. Run it in a terminal with large text; have the GitHub repo open in a tab.

Before recording: `aws sso login --profile claims-dev`, then `cd ~/claims-agent-platform`.

---

## 1. The problem in one sentence (20 s, no command)
> "Two policy versions with opposite rules looked 95% identical to vector search, so an agent that
> picks the wrong one gives a confident, wrong answer. This platform makes that impossible by design."

## 2. One claim, end to end (60 s)
```bash
python scripts/invoke_runtime.py --user u-ana --request "Review claim C-1048."
```
Point at: `endpoint: live`, policy version `B21-2025-07` (from the date of service), the citations,
`missing: ['visit_history_statement']`, and the step timings: one model call (`draft`), guardrail
in and out.
> "Code chooses the policy version; the model only drafts. And because this claim already has an
> open task, the tool hands back the existing one instead of creating a duplicate."

## 3. A refused request (20 s)
```bash
python scripts/invoke_runtime.py --user u-raj --request "Review claim C-1048."
```
Point at: `no_access` in about 2 seconds, no draft, no model call.
> "Authorization is in the tools, not the prompt. 'Not yours' and 'doesn't exist' look identical."

## 4. The review queue (30 s)
```bash
python scripts/show_queue.py --user u-sam
python scripts/show_queue.py --user u-ana
```
Point at: ordered by rework score with the model version on each row; the analyst gets nothing.
> "The ML score only orders work. It never touches a recommendation, and missing data goes to the front."

## 5. A safe release (60 s)
```bash
python scripts/release.py status
```
Point at: `live` pinned, `DEFAULT` = candidate, and the history: the rejected bad-config release,
the forced bad release and the rollback.
> "Users never see a candidate until it passes the golden-set eval and smoke tests on the deployed
> version. I drilled rollback: 275 seconds from command to verified healthy."

## 6. The pipeline (60 s, browser)
Open a merged pull request → **Checks**: `tests`, `aws-sign-in`, `terraform-plan`, and the plan
summary saying whether it would auto-deploy. Then **Actions → deploy**: the run that applied it.
> "No stored AWS keys, main is protected with no bypass, and CloudTrail attributes every production
> change to a GitHub run."

## 7. What went wrong (30 s, browser)
Open `README.md` → **What went wrong, and what it taught me**.
> "Every row was found by a test, a scan or a drill. That table is the part I'm proudest of."

---

**If something fails live:** say what you see and what you'd check, then move on. A calm
"that's a cold start, the second call is faster" is a better demo than a perfect one.
