"""Call the three tools through the deployed AgentCore Gateway and check the results.

    python scripts/check_gateway.py
"""
import json
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent_platform.gateway_client import GatewayClient  # noqa: E402

DRAFT = {"claim_id": "C-1048", "applicable_policy_version": "B21-2025-07",
         "findings": [{"point": "Visit 9 is within the 12-visit annual limit.", "citation": "B21-2025-07 §4.2"}],
         "missing_documents": ["visit_history_statement"], "flags": [],
         "recommendation_direction": "pend_for_documents",
         "rationale": "Service predates the amendment; a visit history statement is required."}

gw = GatewayClient.from_state()
results = []

def check(label, cond, detail):
    results.append(cond)
    print(f"{'PASS' if cond else 'FAIL'}  {label}\n      {json.dumps(detail)[:180]}")

tools = gw.list_tools()
check("tools/list shows the seven tools", len(tools) == 7, tools)

r = gw.call("get_case", caller_user_id="u-ana", claim_id="C-1048")
check("Ana can read C-1048", r.get("ok") and r["case"]["service_date"] == "2026-03-18", r)

r = gw.call("get_case", caller_user_id="u-raj", claim_id="C-1048")
check("Raj gets not_found_or_not_authorized", r == {"ok": False, "error": "not_found_or_not_authorized"}, r)

key = f"gw-replay-{uuid.uuid4().hex[:12]}"
a = gw.call("create_review_task", caller_user_id="u-ana", claim_id="C-1048", idempotency_key=key, draft=DRAFT)
b = gw.call("create_review_task", caller_user_id="u-ana", claim_id="C-1048", idempotency_key=key, draft=DRAFT)
found = gw.call("get_review_task", caller_user_id="u-ana", claim_id="C-1048", idempotency_key=key)
check("get_review_task finds it", found.get("found") is True and found.get("task_id") == a.get("task_id"), found)
check("replayed create returns the same task once", a.get("created") is True and b.get("created") is False
      and a.get("task_id") == b.get("task_id"), {"first": a, "second": b})

r = gw.call("get_appeal", caller_user_id="u-mei", claim_id="C-1048")
check("Mei (appeals analyst) gets appeal A-2001 by claim ID", r.get("ok") and r["appeal"]["appeal_id"] == "A-2001", r)
r = gw.call("get_appeal", caller_user_id="u-ana", claim_id="C-1048")
check("Ana (claims analyst) is refused the appeal", r == {"ok": False, "error": "not_found_or_not_authorized"}, r)
r = gw.call("get_appeal", caller_user_id="u-sam", appeal_id="A-2001")
check("Sam (original decider) is refused the appeal", r == {"ok": False, "error": "not_found_or_not_authorized"}, r)

print(f"\n{sum(results)}/{len(results)} checks passed")
