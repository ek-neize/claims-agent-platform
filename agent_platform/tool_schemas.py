"""Tool contracts published through AgentCore Gateway (MCP).

These are the same three tools as tools.py, described as JSON schemas. The Gateway validates
calls against them before the Lambda runs; the Lambda validates again (defence in depth).
caller_user_id is set by the workflow code from the verified login, never by the model.
"""

CALLER = {"type": "string", "description": "User ID of the authenticated analyst, set by the workflow, not the model."}
CLAIM = {"type": "string", "description": "Claim ID, format C-1234."}
APPEAL = {"type": "string", "description": "Appeal ID, format A-1234."}
KEY = {"type": "string", "description": "16-128 chars, derived from the request ID."}

TOOL_SCHEMAS = [
    {
        "name": "get_case",
        "description": "Return the claim record if the caller is authorized; otherwise not_found_or_not_authorized.",
        "inputSchema": {
            "type": "object",
            "properties": {"caller_user_id": CALLER, "claim_id": CLAIM},
            "required": ["caller_user_id", "claim_id"],
        },
    },
    {
        "name": "list_case_documents",
        "description": "Return the claim's documents (untrusted text) if the caller is authorized.",
        "inputSchema": {
            "type": "object",
            "properties": {"caller_user_id": CALLER, "claim_id": CLAIM},
            "required": ["caller_user_id", "claim_id"],
        },
    },
    {
        "name": "get_review_task",
        "description": "Read-only: return the caller's existing review task for this idempotency key, if any.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "caller_user_id": CALLER,
                "claim_id": CLAIM,
                "idempotency_key": {"type": "string", "description": "16-128 chars, derived from the request ID."},
            },
            "required": ["caller_user_id", "claim_id", "idempotency_key"],
        },
    },
    {
        "name": "create_review_task",
        "description": "Create one review task for a validated draft. Idempotent on idempotency_key.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "caller_user_id": CALLER,
                "claim_id": CLAIM,
                "idempotency_key": {"type": "string", "description": "16-128 chars, derived from the request ID."},
                "draft": {"type": "object", "description": "ClaimDraft JSON, validated by the tool."},
            },
            "required": ["caller_user_id", "claim_id", "idempotency_key", "draft"],
        },
    },
    {
        "name": "get_appeal",
        "description": "Appeals analysts only: the original decision, the claim record and documents, and the new "
                       "evidence. Look up by appeal_id, or by claim_id for the most recent appeal on that claim.",
        "inputSchema": {"type": "object",
                        "properties": {"caller_user_id": CALLER, "appeal_id": APPEAL, "claim_id": CLAIM},
                        "required": ["caller_user_id"]},
    },
    {
        "name": "get_appeal_review_task",
        "description": "Read-only: the caller's existing appeal review task for this idempotency key, if any.",
        "inputSchema": {"type": "object",
                        "properties": {"caller_user_id": CALLER, "appeal_id": APPEAL, "idempotency_key": KEY},
                        "required": ["caller_user_id", "appeal_id", "idempotency_key"]},
    },
    {
        "name": "create_appeal_review_task",
        "description": "Route a validated appeal draft to an appeals reviewer; the original decider is excluded. Idempotent.",
        "inputSchema": {"type": "object",
                        "properties": {"caller_user_id": CALLER, "appeal_id": APPEAL, "idempotency_key": KEY,
                                       "draft": {"type": "object", "description": "AppealDraft JSON, validated by the tool."}},
                        "required": ["caller_user_id", "appeal_id", "idempotency_key", "draft"]},
    },
]
