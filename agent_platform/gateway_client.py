"""Call the tools through AgentCore Gateway (MCP over HTTPS, signed with AWS SigV4).

    from agent_platform.gateway_client import GatewayClient
    gw = GatewayClient.from_state()
    gw.list_tools()
    gw.call("get_case", caller_user_id="u-ana", claim_id="C-1048")

The Gateway uses IAM authorization, so every request is signed with the caller's AWS
credentials (your SSO session locally; the agent's role on AgentCore Runtime).
"""
from __future__ import annotations

import itertools
import json
import urllib.request
from pathlib import Path

from .config import AWS_REGION, ROOT

_ids = itertools.count(1)


def parse_mcp_response(body: str) -> dict:
    """Accept plain JSON or a server-sent-events body ("data: {...}")."""
    body = body.strip()
    if body.startswith("event:") or body.startswith("data:"):
        datas = [line[5:].strip() for line in body.splitlines() if line.startswith("data:")]
        body = datas[-1]
    msg = json.loads(body)
    if "error" in msg:
        raise RuntimeError(f"MCP error: {msg['error']}")
    return msg["result"]


def tool_result_to_dict(result: dict) -> dict:
    """The Lambda's JSON comes back as MCP text content; turn it back into a dict."""
    texts = [c.get("text", "") for c in result.get("content", []) if c.get("type") == "text"]
    if not texts:
        return {"ok": False, "error": "empty_tool_result"}
    try:
        return json.loads(texts[0])
    except json.JSONDecodeError:
        return {"ok": False, "error": "non_json_tool_result", "detail": texts[0][:200]}


class GatewayClient:
    def __init__(self, url: str, target_name: str, region: str = AWS_REGION, session=None):
        self.url, self.target_name, self.region = url, target_name, region
        if session is None:
            import boto3
            session = boto3.Session(region_name=region)
        self.session = session

    @classmethod
    def from_state(cls, path: Path | None = None) -> "GatewayClient":
        info = json.loads((path or ROOT / ".state" / "gateway.json").read_text())
        return cls(info["gateway_url"], info["target_name"], info["region"])

    @classmethod
    def from_env_or_state(cls) -> "GatewayClient":
        """On AgentCore Runtime, GATEWAY_URL is set as an environment variable; on a laptop, use .state."""
        import os
        url = os.environ.get("GATEWAY_URL")
        if url:
            return cls(url, os.environ.get("GATEWAY_TARGET", "claims-tools"), os.environ.get("AWS_REGION", AWS_REGION))
        return cls.from_state()

    def _rpc(self, method: str, params: dict) -> dict:
        from botocore.auth import SigV4Auth
        from botocore.awsrequest import AWSRequest
        payload = json.dumps({"jsonrpc": "2.0", "id": next(_ids), "method": method, "params": params})
        req = AWSRequest(method="POST", url=self.url, data=payload,
                         headers={"Content-Type": "application/json",
                                  "Accept": "application/json, text/event-stream"})
        SigV4Auth(self.session.get_credentials().get_frozen_credentials(), "bedrock-agentcore",
                  self.region).add_auth(req)
        http = urllib.request.Request(self.url, data=payload.encode(), headers=dict(req.headers), method="POST")
        with urllib.request.urlopen(http, timeout=30) as resp:
            return parse_mcp_response(resp.read().decode())

    def list_tools(self) -> list[str]:
        return [t["name"] for t in self._rpc("tools/list", {}).get("tools", [])]

    def call(self, tool: str, **arguments) -> dict:
        result = self._rpc("tools/call", {"name": f"{self.target_name}___{tool}", "arguments": arguments})
        return tool_result_to_dict(result)
