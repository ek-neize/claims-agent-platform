import json
import boto3

client = boto3.Session(region_name="ca-central-1").client("bedrock-runtime")

def embed(text: str) -> list[float]:
    resp = client.invoke_model(
        modelId="amazon.titan-embed-text-v2:0",
        body=json.dumps({"inputText": text, "dimensions": 1024, "normalize": True}),
    )
    return json.loads(resp["body"].read())["embedding"]

a = embed("Physiotherapy is covered up to 12 visits per benefit year. No physician referral is required.")
b = embed("Physiotherapy is covered up to 8 visits per benefit year. A physician referral is required.")
c = embed("MRI is covered when requested by a physician.")

dot = lambda x, y: sum(i * j for i, j in zip(x, y))
print("dimensions:", len(a))
print("old physio vs new physio:", round(dot(a, b), 3))
print("old physio vs MRI:       ", round(dot(a, c), 3))
