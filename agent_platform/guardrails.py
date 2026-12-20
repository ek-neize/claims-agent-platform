"""Bedrock Guardrails via ApplyGuardrail, shared by both agents.

Used at two points in each workflow:
    guard_input   documents (untrusted) before they reach the model: mask Canadian identifiers
                  and contact details, detect prompt-attack text.
    guard_output  the validated draft before it is routed: mask any identifier left, block harmful content.

Rules:
  * Fail closed: if the guardrail can't be reached, the workflow escalates. Unmasked text is
    never sent to the model because a check failed.
  * Record only what was found (types, counts, filter names), never the matched values.
  * Guardrails add a layer; authorization, document scope and approvals stay in code.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

from .config import AWS_REGION


@dataclass
class GuardResult:
    text: str                                         # possibly masked text to use from now on
    intervened: bool = False
    pii_types: list[str] = field(default_factory=list)       # e.g. ["CA_SOCIAL_INSURANCE_NUMBER"]
    filters: list[str] = field(default_factory=list)         # e.g. ["PROMPT_ATTACK"]
    blocked: bool = False                              # a filter BLOCKED (not just anonymized)


class GuardrailUnavailable(RuntimeError):
    pass


class NoGuardrail:
    """Local development and tests without AWS: pass text through unchanged."""
    enabled = False
    version = "disabled"

    def check(self, text: str, source: str) -> GuardResult:
        return GuardResult(text=text)


class BedrockGuardrail:
    enabled = True

    def __init__(self, guardrail_id: str, version: str, region: str = AWS_REGION, client=None):
        self.guardrail_id, self.version = guardrail_id, version
        if client is None:
            import boto3
            from botocore.config import Config
            client = boto3.Session(region_name=region).client(
                "bedrock-runtime", config=Config(retries={"max_attempts": 4, "mode": "adaptive"}))
        self.client = client

    def check(self, text: str, source: str) -> GuardResult:
        """source is "INPUT" (content going to the model) or "OUTPUT" (content the model produced)."""
        if not text:
            return GuardResult(text=text)
        try:
            resp = self.client.apply_guardrail(
                guardrailIdentifier=self.guardrail_id, guardrailVersion=self.version,
                source=source, content=[{"text": {"text": text}}])
        except Exception as e:  # noqa: BLE001 - surface as a single, explicit failure type
            raise GuardrailUnavailable(type(e).__name__) from e

        pii, filters, blocked = [], [], False
        for a in resp.get("assessments", []):
            for p in a.get("sensitiveInformationPolicy", {}).get("piiEntities", []):
                pii.append(p["type"])                        # p["match"] holds the value: never stored
                blocked |= p.get("action") == "BLOCKED"
            for f in a.get("contentPolicy", {}).get("filters", []):
                # PROMPT_ATTACK runs detect-only on input (action NONE, detected True), so it is
                # reported without blocking, and masking still applies to the same text.
                if f.get("detected") or f.get("action") == "BLOCKED":
                    filters.append(f["type"])
                    blocked |= f.get("action") == "BLOCKED"
            for t in a.get("topicPolicy", {}).get("topics", []):
                if t.get("action") == "BLOCKED":
                    filters.append(f"TOPIC:{t.get('name')}")
                    blocked = True
        intervened = resp.get("action") == "GUARDRAIL_INTERVENED"
        outputs = resp.get("outputs") or []
        masked = outputs[0]["text"] if intervened and outputs and not blocked else text
        return GuardResult(text=masked, intervened=intervened, pii_types=sorted(set(pii)),
                           filters=sorted(set(filters)), blocked=blocked)


def from_env():
    """GUARDRAIL_ID and GUARDRAIL_VERSION set -> Bedrock Guardrails; otherwise disabled."""
    gid, ver = os.environ.get("GUARDRAIL_ID"), os.environ.get("GUARDRAIL_VERSION")
    return BedrockGuardrail(gid, ver) if gid and ver else NoGuardrail()


# ---------------------------------------------------------------------------
# Helpers used by both graphs
# ---------------------------------------------------------------------------

def screen_documents(guardrail, docs: list[dict]) -> tuple[list[dict], list[str], dict]:
    """Mask identifiers in untrusted documents and detect prompt attacks.

    Returns (docs, flags, summary). summary["blocked"] > 0 means a document was blocked outright;
    the caller must escalate rather than send it to the model.
    """
    out, flags, pii_counts, attacks, blocked = [], [], {}, 0, 0
    for d in docs:
        r = guardrail.check(d["content"], "INPUT")
        if "PROMPT_ATTACK" in r.filters:
            attacks += 1                      # evidence, not a reason to drop the document: flag it
        for t in r.pii_types:
            pii_counts[t] = pii_counts.get(t, 0) + 1
        blocked += r.blocked
        out.append({**d, "content": r.text})
    if attacks:
        flags.append("embedded_instruction")
    return out, flags, {"guardrail": guardrail.version, "masked_pii": pii_counts,
                        "prompt_attacks": attacks, "blocked": blocked}


def screen_draft(guardrail, draft: dict, text_paths: list[tuple]) -> tuple[dict, bool, dict]:
    """Check the draft's free-text fields. text_paths lists where text lives, e.g. ("rationale",) or
    ("findings", "*", "point"). Returns (draft, blocked, summary)."""
    import copy
    draft = copy.deepcopy(draft)
    blocked, pii_counts, filters = False, {}, set()

    def visit(node, path):
        nonlocal blocked
        key, rest = path[0], path[1:]
        if key == "*":
            for item in node:
                visit(item, rest)
            return
        if not rest:
            if isinstance(node.get(key), str):
                r = guardrail.check(node[key], "OUTPUT")
                node[key] = r.text
                blocked |= r.blocked
                filters.update(r.filters)
                for t in r.pii_types:
                    pii_counts[t] = pii_counts.get(t, 0) + 1
            return
        if node.get(key) is not None:
            visit(node[key], rest)

    for path in text_paths:
        visit(draft, list(path))
    return draft, blocked, {"guardrail": guardrail.version, "masked_pii": pii_counts, "filters": sorted(filters)}
