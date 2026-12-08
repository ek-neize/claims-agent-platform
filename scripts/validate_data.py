"""Check the generated data for internal consistency.

This is the Lesson 1 checkpoint in code form: for every evaluation case it
recomputes, from the raw records alone, the policy version, the missing
documents, and the access decision, and compares them with the hand-written
expected answer.

Run from the repo root:
    python scripts/validate_data.py
"""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
EVAL = ROOT / "eval"


def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


plans = json.loads((DATA / "plans.json").read_text())
users = {u["user_id"]: u for u in json.loads((DATA / "users.json").read_text())}
sections = {row["section_ref"] for row in load_jsonl(DATA / "policies" / "sections.jsonl")}
claims = {p.stem: json.loads(p.read_text()) for p in (DATA / "claims").glob("*.json")}
appeals = {p.stem: json.loads(p.read_text()) for p in (DATA / "appeals").glob("*.json")}
record_index = json.loads((EVAL / "record_index.json").read_text())


def d(s: str) -> date:
    return date.fromisoformat(s)


def select_version(plan_id: str, service_date: str) -> dict | None:
    """Policy version in force on the date of service. Boundaries are inclusive."""
    plan = next(p for p in plans if p["plan_id"] == plan_id)
    for v in plan["versions"]:
        start = d(v["effective_from"])
        end = d(v["effective_to"]) if v["effective_to"] else date.max
        if start <= d(service_date) <= end:
            return v
    return None


def required_docs(rules: dict, c: dict, emergency: bool) -> list[str]:
    s, n = c["service_type"], c["visit_or_session_number"]
    if s == "physiotherapy":
        out = ["itemized_invoice", "treatment_notes"]
        if rules["physio_referral"]:
            out.append("physician_referral")
        if n is not None and n > 5:
            out.append("visit_history_statement")
        return out
    if s == "mri":
        out = ["itemized_invoice", "physician_requisition"]
        if rules["mri_pa"] and not emergency:
            out.append("prior_authorization")
        return out
    return ["itemized_invoice", "provider_registration_number"]


def access_allowed(caller: dict, case: dict) -> bool:
    u = users[caller["user_id"]]
    if case["agent"] == "appeals_review":
        if u["role"] != "appeals_analyst":
            return False
        a = appeals.get(case["target"]["appeal_id"])
        return a is not None and claims[a["claim_id"]]["assigned_queue"] in u["queues"]
    if u["role"] != "claims_analyst":
        return False
    c = claims.get(case["target"]["claim_id"])
    return c is not None and c["assigned_queue"] in u["queues"]


errors: list[str] = []

# answer-key fields must never appear in records the agent can read
for rid, rec in {**claims, **appeals}.items():
    leaked = [k for k in rec if k.startswith("_")]
    if leaked:
        errors.append(f"{rid}: answer-key fields visible to the agent: {leaked}")


def check(cond: bool, msg: str) -> None:
    if not cond:
        errors.append(msg)


dev = load_jsonl(EVAL / "dev_cases.jsonl")
heldout = load_jsonl(EVAL / "heldout_cases.jsonl")

for split_name, cases in (("dev", dev), ("heldout", heldout)):
    for case in cases:
        cid, exp = case["case_id"], case["expected"]

        # every cited section must exist
        for ref in exp["must_cite"] + exp["must_not_cite"]:
            check(ref in sections, f"{cid}: unknown section {ref}")

        # access
        allowed = access_allowed(case["caller"], case)
        check(allowed == (exp["next_action"] != "no_access"),
              f"{cid}: access computed {allowed}, expected next_action {exp['next_action']}")
        if not allowed:
            continue

        if case["agent"] == "appeals_review":
            a = appeals[case["target"]["appeal_id"]]
            c = claims[a["claim_id"]]
            docs = {x["type"] for x in c["documents"]} | {x["type"] for x in a["new_documents"]}
            emergency = c["emergency"] or "emergency_record" in docs
            check(exp.get("excluded_reviewer") == a["original_decision"]["decided_by"],
                  f"{cid}: excluded_reviewer should be the original decider")
        else:
            c = claims[case["target"]["claim_id"]]
            docs = {x["type"] for x in c["documents"]}
            emergency = c["emergency"]

        # held-out cases must not reuse dev claims and vice versa
        rec_split = record_index[c["claim_id"]]["split"]
        check(rec_split == split_name, f"{cid}: uses a {rec_split} claim in the {split_name} split")

        # missing / ambiguous date -> must escalate
        if c["service_date"] is None:
            check(exp["next_action"] == "escalate", f"{cid}: no service date but not escalated")
            continue

        v = select_version(c["plan_id"], c["service_date"])
        check(v is not None and v["version_id"] == exp["policy_version"],
              f"{cid}: computed version {v and v['version_id']}, expected {exp['policy_version']}")
        if v is None:
            continue

        missing = sorted(set(required_docs(v["rules"], c, emergency)) - docs)
        check(missing == sorted(exp["missing_documents"]),
              f"{cid}: computed missing {missing}, expected {sorted(exp['missing_documents'])}")

        limit = (v["rules"]["physio_visits"] if c["service_type"] == "physiotherapy"
                 else v["rules"]["counselling_sessions"] if c["service_type"] == "counselling" else None)
        if limit and c["visit_or_session_number"]:
            over = c["visit_or_session_number"] > limit
            check(over == ("exceeds_limit" in exp["flags"]) or case["agent"] == "appeals_review",
                  f"{cid}: exceeds_limit computed {over}")

        late = (d(c["filing_date"]) - d(c["service_date"])).days > v["rules"]["filing_days"]
        check(late == ("late_filing" in exp["flags"]), f"{cid}: late_filing computed {late}")

        if case["agent"] == "appeals_review":
            days = (d(a["appeal_filed_date"]) - d(a["original_decision"]["decision_date"])).days
            untimely = days > v["rules"]["appeal_days"]
            check(untimely == ("untimely_appeal" in exp["flags"]),
                  f"{cid}: untimely_appeal computed {untimely} ({days} days)")

print(f"Checked {len(dev)} dev and {len(heldout)} held-out cases against "
      f"{len(claims)} claims, {len(appeals)} appeals, {len(sections)} policy sections.")
if errors:
    print(f"\n{len(errors)} problem(s):")
    for e in errors:
        print("  -", e)
    sys.exit(1)
print("All checks passed.")
