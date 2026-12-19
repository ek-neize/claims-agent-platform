"""Policy retrieval, using the design measured in Lesson 2:
section chunks + pre-filter on plan_id and version_id + question-only query text.
"""
from __future__ import annotations

import json
from dataclasses import dataclass

from .config import AWS_REGION, DATA_DIR, KB_ID


@dataclass(frozen=True)
class RetrievedSection:
    section_ref: str
    plan_id: str
    version_id: str
    text: str
    score: float


class KnowledgeBaseRetriever:
    """Bedrock Knowledge Base (S3 Vectors) with a mandatory metadata filter."""

    def __init__(self, kb_id: str = KB_ID, region: str = AWS_REGION, client=None):
        if not kb_id:
            raise ValueError("Set KB_ID (e.g. export KB_ID=WQ7SPLEP03)")
        self.kb_id = kb_id
        if client is None:
            import boto3
            from botocore.config import Config
            client = boto3.Session(region_name=region).client(
                "bedrock-agent-runtime", config=Config(retries={"max_attempts": 5, "mode": "adaptive"}))
        self.client = client

    def search(self, question: str, plan_id: str, version_id: str, k: int = 5) -> list[RetrievedSection]:
        # The filter is not optional: there is no code path that searches across versions.
        flt = {"andAll": [{"equals": {"key": "plan_id", "value": plan_id}},
                          {"equals": {"key": "version_id", "value": version_id}}]}
        resp = self.client.retrieve(
            knowledgeBaseId=self.kb_id,
            retrievalQuery={"text": question},
            retrievalConfiguration={"vectorSearchConfiguration": {"numberOfResults": k, "filter": flt}})
        out = []
        for r in resp["retrievalResults"]:
            m = r.get("metadata", {})
            out.append(RetrievedSection(m.get("section_ref", ""), m.get("plan_id", ""), m.get("version_id", ""),
                                        r.get("content", {}).get("text", ""), float(r.get("score", 0.0))))
        return out


class LocalSectionRetriever:
    """Offline stand-in for tests: returns sections of the filtered version, ranked by word overlap."""

    def __init__(self):
        self.rows = [json.loads(x) for x in (DATA_DIR / "policies" / "sections.jsonl").read_text().splitlines() if x]

    def search(self, question: str, plan_id: str, version_id: str, k: int = 5) -> list[RetrievedSection]:
        words = set(question.lower().split())
        pool = [r for r in self.rows if r["plan_id"] == plan_id and r["version_id"] == version_id]
        pool.sort(key=lambda r: -len(words & set((r["title"] + " " + r["text"]).lower().split())))
        return [RetrievedSection(r["section_ref"], r["plan_id"], r["version_id"], r["text"], 0.0) for r in pool[:k]]
