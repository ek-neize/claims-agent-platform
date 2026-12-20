"""Offline tests for the Gateway client: response parsing and request signing."""
import json

from agent_platform.gateway_client import GatewayClient, parse_mcp_response, tool_result_to_dict
from agent_platform.tool_schemas import TOOL_SCHEMAS


def test_parse_plain_json():
    assert parse_mcp_response('{"jsonrpc":"2.0","id":1,"result":{"tools":[]}}') == {"tools": []}


def test_parse_server_sent_events():
    body = 'event: message\ndata: {"jsonrpc":"2.0","id":1,"result":{"ok":1}}\n\n'
    assert parse_mcp_response(body) == {"ok": 1}


def test_tool_result_round_trip():
    lambda_out = {"ok": False, "error": "not_found_or_not_authorized"}
    result = {"content": [{"type": "text", "text": json.dumps(lambda_out)}], "isError": False}
    assert tool_result_to_dict(result) == lambda_out


def test_mcp_error_raises():
    try:
        parse_mcp_response('{"jsonrpc":"2.0","id":1,"error":{"code":-32602,"message":"bad"}}')
        raise AssertionError("expected an error")
    except RuntimeError as e:
        assert "bad" in str(e)


def test_requests_are_sigv4_signed(monkeypatch):
    import boto3
    captured = {}

    class FakeResp:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return b'{"jsonrpc":"2.0","id":1,"result":{"content":[{"type":"text","text":"{\\"ok\\": true}"}]}}'

    def fake_urlopen(req, timeout):
        captured["headers"] = {k.lower(): v for k, v in req.header_items()}
        captured["body"] = json.loads(req.data)
        return FakeResp()

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    session = boto3.Session(aws_access_key_id="AKIDEXAMPLE", aws_secret_access_key="secret", region_name="ca-central-1")
    gw = GatewayClient("https://gw.example/mcp", "claims-tools", "ca-central-1", session=session)
    assert gw.call("get_case", caller_user_id="u-ana", claim_id="C-1048") == {"ok": True}
    assert "bedrock-agentcore/aws4_request" in captured["headers"]["authorization"]
    assert captured["body"]["params"]["name"] == "claims-tools___get_case"


def test_schemas_cover_seven_tools_with_caller():
    assert [t["name"] for t in TOOL_SCHEMAS] == ["get_case", "list_case_documents", "get_review_task", "create_review_task",
                                                 "get_appeal", "get_appeal_review_task", "create_appeal_review_task"]
    assert all("caller_user_id" in t["inputSchema"]["required"] for t in TOOL_SCHEMAS)
