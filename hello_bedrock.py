import os
import boto3

MODEL_ID = os.environ.get("BEDROCK_MODEL_ID", "ca.anthropic.claude-sonnet-5-5")

client = boto3.Session(region_name="ca-central-1").client("bedrock-runtime")

resp = client.converse(
    modelId=MODEL_ID,
    messages=[{"role": "user", "content": [{"text": "In one sentence, what is an insurance appeal?"}]}],
    inferenceConfig={"maxTokens": 150, "temperature": 0},
)

print("Model:", MODEL_ID)
print("Answer:", resp["output"]["message"]["content"][0]["text"])
print("Tokens:", resp["usage"])
print("Latency (ms):", resp["metrics"]["latencyMs"])
