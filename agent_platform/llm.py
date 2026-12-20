"""Structured output from Claude on Bedrock, shared by both agents.

We force the model to call one tool whose input schema IS our pydantic model, so the
reply is JSON in a known shape instead of free text we would have to parse.
"""
from __future__ import annotations

import copy
import time

from .config import AWS_REGION, MODEL_ID


def inline_refs(schema: dict) -> dict:
    """Replace $ref/$defs from pydantic's JSON schema with the definitions themselves."""
    schema = copy.deepcopy(schema)
    defs = schema.pop("$defs", {})

    def walk(node):
        if isinstance(node, dict):
            if "$ref" in node:
                return walk(copy.deepcopy(defs[node["$ref"].split("/")[-1]]))
            return {k: walk(v) for k, v in node.items()}
        if isinstance(node, list):
            return [walk(x) for x in node]
        return node

    return walk(schema)


class BedrockStructuredLLM:
    def __init__(self, model_id: str = MODEL_ID, region: str = AWS_REGION, client=None):
        self.model_id = model_id
        if client is None:
            import boto3
            from botocore.config import Config
            client = boto3.Session(region_name=region).client(
                "bedrock-runtime", config=Config(retries={"max_attempts": 4, "mode": "adaptive"},
                                                 read_timeout=60))
        self.client = client

    def call(self, system: str, user: str, tool_name: str, schema: dict, max_tokens: int = 1500) -> dict:
        """Return {"input": <tool input dict>, "usage": {...}, "latency_ms": int, "stop_reason": str}.

        stop_reason "max_tokens" means the answer was cut off: raise max_tokens for that agent.
        """
        t0 = time.perf_counter()
        resp = self.client.converse(
            modelId=self.model_id,
            system=[{"text": system}],
            messages=[{"role": "user", "content": [{"text": user}]}],
            toolConfig={
                "tools": [{"toolSpec": {"name": tool_name,
                                        "description": "Submit the structured draft for human review.",
                                        "inputSchema": {"json": inline_refs(schema)}}}],
                "toolChoice": {"tool": {"name": tool_name}},
            },
            inferenceConfig={"maxTokens": max_tokens, "temperature": 0},
        )
        for block in resp["output"]["message"]["content"]:
            if "toolUse" in block:
                return {"input": block["toolUse"]["input"], "usage": resp.get("usage", {}),
                        "latency_ms": int((time.perf_counter() - t0) * 1000),
                        "stop_reason": resp.get("stopReason")}
        raise RuntimeError("model did not return the structured tool call")
