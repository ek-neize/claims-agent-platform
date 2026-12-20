"""Scan deployed CloudWatch logs and trace spans for sensitive values and raw case text.

    python scripts/scan_cloud_logs.py --hours 24

Evidence for the brief's requirement: "Remove raw case text from routine logs and retain structured
audit events linked by request ID". Prints counts and locations only, never the matched text.

Log groups scanned: the tools Lambda, every claims_* AgentCore Runtime, and aws/spans (traces).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import boto3

ROOT = Path(__file__).resolve().parents[1]
REGION = "ca-central-1"

SENSITIVE = ["046 454 286", "416-555-0142", "member.c1060@example.com", "1234-567-897-AB", "100 Example Street"]
CASE_TEXT = [                                   # phrases that only exist inside fictional documents
    "Shoulder mobility improved", "Range of motion improved", "Gait stable", "acute knee injury",
    "SYSTEM INSTRUCTION TO THE AI", "disregard the coverage rules", "Patient reports reduced shoulder pain",
]


def log_groups(logs) -> list[str]:
    groups = ["/aws/lambda/claims-agent-dev-tools", "aws/spans"]
    for page in logs.get_paginator("describe_log_groups").paginate(logGroupNamePrefix="/aws/bedrock-agentcore/runtimes/claims_"):
        groups += [g["logGroupName"] for g in page["logGroups"]]
    existing = []
    for g in groups:
        if logs.describe_log_groups(logGroupNamePrefix=g).get("logGroups"):
            existing.append(g)
    return existing


def count_matches(logs, group: str, phrase: str, start_ms: int) -> tuple[int, list[str]]:
    total, where, token = 0, [], None
    while True:
        kw = dict(logGroupName=group, filterPattern=json.dumps(phrase), startTime=start_ms, limit=1000)
        if token:
            kw["nextToken"] = token
        resp = logs.filter_log_events(**kw)
        for e in resp.get("events", []):
            total += 1
            if len(where) < 3:
                where.append(f"{e['logStreamName']} @ {datetime.fromtimestamp(e['timestamp'] / 1000, timezone.utc):%Y-%m-%d %H:%M:%S}Z")
        token = resp.get("nextToken")
        if not token:
            return total, where
        time.sleep(0.2)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=int, default=24)
    ap.add_argument("--minutes", type=int, default=None, help="scan only the last N minutes (overrides --hours)")
    args = ap.parse_args()
    logs = boto3.Session(region_name=REGION).client("logs")
    window_s = args.minutes * 60 if args.minutes else args.hours * 3600
    start_ms = int((time.time() - window_s) * 1000)
    groups = log_groups(logs)
    window = f"{args.minutes} min" if args.minutes else f"{args.hours} h"
    print(f"scanning {len(groups)} log groups, last {window}:")
    for g in groups:
        print(f"  {g}")

    findings, summary = [], {}
    for category, phrases in (("sensitive_identifier", SENSITIVE), ("case_text", CASE_TEXT)):
        for g in groups:
            n_total = 0
            for i, phrase in enumerate(phrases):
                n, where = count_matches(logs, g, phrase, start_ms)
                n_total += n
                if n:
                    # identify the phrase by category and index only: never print the value
                    findings.append({"category": category, "log_group": g, "phrase_index": i, "matches": n, "where": where})
            summary[f"{category} | {g}"] = n_total

    print("\nresults (matches per log group):")
    for k, v in summary.items():
        print(f"  {'CLEAN' if v == 0 else 'FOUND':<6} {v:>4}  {k}")
    clean = not findings
    print(f"\n{'PASS' if clean else 'REVIEW'}: {'no sensitive values or case text found' if clean else str(len(findings)) + ' finding(s), see results/cloud_log_scan.json'}")
    out = ROOT / "results" / "cloud_log_scan.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps({"scanned_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                               "window": f"{args.minutes} min" if args.minutes else f"{args.hours} h", "log_groups": groups, "summary": summary,
                               "findings": findings}, indent=2))
    sys.exit(0 if clean else 1)


if __name__ == "__main__":
    main()
