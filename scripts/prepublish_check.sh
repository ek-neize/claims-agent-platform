#!/usr/bin/env bash
# Before making the repository public (Lesson 7A): scan the WHOLE Git history, not just today's files.
# A public repo exposes every past commit; deleting a secret later does not un-publish it.
#
#   ./scripts/prepublish_check.sh
#
# Exit 0 = nothing blocking found. Read the INFO lines anyway: they are judgement calls, not secrets.
set -uo pipefail
cd "$(dirname "$0")/.."
fail=0
section() { printf '\n== %s\n' "$1"; }

section "1. gitleaks: known secret formats in every commit of every branch"
if ! command -v gitleaks >/dev/null; then
  echo "gitleaks not installed: see the lesson for the one-line install"; fail=1
else
  if gitleaks git . --redact --no-banner --report-path results/gitleaks_report.json 2>/dev/null \
     || gitleaks detect --source . --redact --no-banner --report-path results/gitleaks_report.json; then
    echo "OK: no secrets found"
  else
    echo "BLOCK: findings in results/gitleaks_report.json (values redacted)"; fail=1
  fi
fi

section "2. files that must never have been committed (any commit, any branch)"
bad=$(git log --all --diff-filter=A --name-only --format= | sort -u \
  | grep -E '(^|/)(\.env|usecase\.json|.*\.tfstate.*|\.state/.*|.*\.pem|.*\.key|credentials|\.aws/.*|tfplan|plan\.json)$' || true)
if [ -n "$bad" ]; then echo "BLOCK: these were committed at some point:"; echo "$bad"; fail=1
else echo "OK: no state files, env files, keys or usecase.json in history"; fi

section "3. AWS access keys anywhere in history (AKIA/ASIA prefixes)"
if git grep -nE '(AKIA|ASIA)[A-Z0-9]{16}' $(git rev-list --all) -- . >/dev/null 2>&1; then
  echo "BLOCK: something that looks like an AWS access key ID is in history"; fail=1
else echo "OK: none"; fi

section "4. judgement calls (not secrets, but you decide)"
echo "INFO: commits containing the AWS account ID: $(git log --all -S565393061818 --oneline | wc -l)"
echo "      (AWS does not treat account IDs as secret; IAM, not secrecy, protects the account)"
echo "INFO: IAM Identity Center sign-in URL in history: $(git log --all -S'awsapps.com/start' --oneline | wc -l) commit(s)"
echo "INFO: author emails that would become public:"
git log --all --format='      %ae' | sort -u
echo "INFO: the claim data is fictional (synthetic generator); SIN/health numbers are test values"

section "result"
if [ "$fail" = 0 ]; then echo "NOTHING BLOCKING. Review the INFO lines, then decide."; else echo "BLOCKED: fix the items above first."; fi
exit $fail
