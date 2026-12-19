"""Lesson 2: local retrieval benchmark with FAISS.

Compares four retrieval configurations on the same questions:

    chunking   fixed  = 500-character windows with 100 overlap (naive baseline)
               section = one chunk per numbered policy section
    filter     none    = rank every chunk by similarity
               pre     = code resolves plan + service date -> policy version,
                         and only chunks from that version are ranked

Metrics (per configuration):
    Recall@1          share of questions whose top result contains the correct section
    Recall@5          share of questions with the correct section in the top 5
    WrongVersion@1    top result is the right plan and section number, but the wrong version
    WrongPlan@1       top result comes from a different plan
    p50 search ms     median FAISS search time (embedding time reported separately)

Usage (from the repo root):
    python retrieval/benchmark_local.py                 # Titan embeddings via Bedrock
    python retrieval/benchmark_local.py --fake          # offline test, no AWS calls
    python retrieval/benchmark_local.py --split heldout # final exam, run rarely

Embeddings are cached in .cache/embeddings.jsonl, so re-runs cost nothing.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import statistics
import time
from datetime import date
from pathlib import Path

import faiss
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
DATA, EVAL = ROOT / "data", ROOT / "eval"
CACHE = ROOT / ".cache" / "embeddings.jsonl"
RESULTS = ROOT / "results"

DIM = 1024
TOP_K = 5

# What a person would ask for each section number. Plan and date are added per case.
SECTION_QUESTIONS = {
    "3.2": "What is the deadline to file a claim after the date of service?",
    "4.1": "Is prior authorization required for an MRI?",
    "4.2": "How many physiotherapy visits are covered per year, and is a physician referral needed?",
    "4.3": "How many counselling sessions are covered, and which provider types are eligible?",
    "6.1": "How long does a member have to file an appeal after a decision?",
    "6.2": "Who is allowed to decide an appeal?",
    "6.3": "How should new or conflicting evidence be handled in an appeal?",
    "7.1": "Which documents are required for a physiotherapy claim?",
    "7.2": "Which documents are required for an MRI claim?",
    "7.3": "Which documents are required for a counselling claim?",
}


# ---------------------------------------------------------------------------
# Data loading
# ---------------------------------------------------------------------------

def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


PLANS = json.loads((DATA / "plans.json").read_text())
SECTIONS = load_jsonl(DATA / "policies" / "sections.jsonl")
CLAIMS = {p.stem: json.loads(p.read_text()) for p in (DATA / "claims").glob("*.json")}
APPEALS = {p.stem: json.loads(p.read_text()) for p in (DATA / "appeals").glob("*.json")}


def resolve_version(plan_id: str, service_date: str) -> str | None:
    """Deterministic version selection. This is the rule the model is never asked to apply."""
    plan = next(p for p in PLANS if p["plan_id"] == plan_id)
    d = date.fromisoformat(service_date)
    for v in plan["versions"]:
        end = date.fromisoformat(v["effective_to"]) if v["effective_to"] else date.max
        if date.fromisoformat(v["effective_from"]) <= d <= end:
            return v["version_id"]
    return None


def build_questions(split: str) -> list[dict]:
    """One retrieval question per (eval case, expected section)."""
    cases = load_jsonl(EVAL / f"{split}_cases.jsonl")
    questions = []
    for case in cases:
        exp = case["expected"]
        if not exp["must_cite"]:
            continue  # escalate / no_access cases have nothing to retrieve
        target = case["target"]
        claim = CLAIMS[APPEALS[target["appeal_id"]]["claim_id"]] if "appeal_id" in target else CLAIMS[target["claim_id"]]
        for ref in exp["must_cite"]:
            section = ref.split("§")[1]
            questions.append({
                "case_id": case["case_id"],
                "expected": ref,
                "plan_id": claim["plan_id"],
                "service_date": claim["service_date"],
                "version_id": resolve_version(claim["plan_id"], claim["service_date"]),
                "section": section,
                "question": SECTION_QUESTIONS[section],
                "text": f"Plan {claim['plan_id']}, date of service {claim['service_date']}: "
                        f"{SECTION_QUESTIONS[section]}",
            })
    return questions


# ---------------------------------------------------------------------------
# Chunking
# ---------------------------------------------------------------------------

def section_chunks() -> list[dict]:
    return [{
        "chunk_id": s["chunk_id"],
        "plan_id": s["plan_id"],
        "version_id": s["version_id"],
        "sections": {s["section_ref"]},
        "text": f"§{s['section']} {s['title']}\nSection ID: {s['section_ref']}\n{s['text']}",
    } for s in SECTIONS]


def fixed_chunks(size: int = 500, overlap: int = 100) -> list[dict]:
    """Naive character windows over each policy file.

    A window 'contains' a section if it covers at least half of that section's body,
    so a window that only clips the edge of a section does not count as a hit.
    """
    chunks = []
    for path in sorted((DATA / "policies").glob("*.md")):
        text = path.read_text(encoding="utf-8")
        meta = dict(re.findall(r"^(plan_id|version_id): (.+)$", text, flags=re.M))
        spans = []
        for s in SECTIONS:
            if s["version_id"] == meta["version_id"]:
                start = text.find(s["text"])
                spans.append((s["section_ref"], start, start + len(s["text"])))
        for i, start in enumerate(range(0, len(text), size - overlap)):
            end = min(start + size, len(text))
            covered = {ref for ref, a, b in spans
                       if max(0, min(end, b) - max(start, a)) >= 0.5 * (b - a)}
            chunks.append({
                "chunk_id": f"{meta['version_id']}-w{i:03d}",
                "plan_id": meta["plan_id"],
                "version_id": meta["version_id"],
                "sections": covered,
                "text": text[start:end],
            })
            if end == len(text):
                break
    return chunks


# ---------------------------------------------------------------------------
# Embeddings (cached)
# ---------------------------------------------------------------------------

class Embedder:
    def __init__(self, fake: bool):
        self.fake = fake
        self.cache: dict[str, list[float]] = {}
        self.calls = 0
        self.latencies_ms: list[float] = []
        if not fake and CACHE.exists():
            for line in CACHE.read_text().splitlines():
                row = json.loads(line)
                self.cache[row["key"]] = row["vec"]
        if not fake:
            import boto3
            from botocore.config import Config
            self.client = boto3.Session(region_name="ca-central-1").client(
                "bedrock-runtime", config=Config(retries={"max_attempts": 8, "mode": "adaptive"}))

    def _fake(self, text: str) -> list[float]:
        """Hashed bag-of-words. Only for testing the pipeline offline."""
        v = np.zeros(DIM, dtype="float32")
        for tok in re.findall(r"[a-z0-9]+", text.lower()):
            v[int(hashlib.md5(tok.encode()).hexdigest(), 16) % DIM] += 1.0
        n = np.linalg.norm(v)
        return (v / n if n else v).tolist()

    def embed(self, text: str) -> np.ndarray:
        if self.fake:
            return np.array(self._fake(text), dtype="float32")
        key = hashlib.sha256(text.encode()).hexdigest()
        if key not in self.cache:
            t0 = time.perf_counter()
            resp = self.client.invoke_model(
                modelId="amazon.titan-embed-text-v2:0",
                body=json.dumps({"inputText": text, "dimensions": DIM, "normalize": True}))
            self.latencies_ms.append((time.perf_counter() - t0) * 1000)
            self.calls += 1
            vec = json.loads(resp["body"].read())["embedding"]
            self.cache[key] = vec
            CACHE.parent.mkdir(exist_ok=True)
            with CACHE.open("a") as f:
                f.write(json.dumps({"key": key, "vec": vec}) + "\n")
        return np.array(self.cache[key], dtype="float32")


# ---------------------------------------------------------------------------
# Benchmark
# ---------------------------------------------------------------------------

def run_config(name: str, chunks: list[dict], vectors: np.ndarray, questions: list[dict],
               qvecs: np.ndarray, prefilter: bool) -> tuple[dict, list[dict]]:
    index = faiss.IndexFlatIP(DIM)          # inner product = cosine on normalized vectors
    index.add(vectors)
    by_version: dict[str, np.ndarray] = {}
    for i, c in enumerate(chunks):
        by_version.setdefault(c["version_id"], []).append(i)
    by_version = {k: np.array(v, dtype="int64") for k, v in by_version.items()}

    hits = hits1 = wrong_version = wrong_plan = 0
    search_ms, rows = [], []
    for q, qv in zip(questions, qvecs):
        params = None
        if prefilter:
            params = faiss.SearchParameters(sel=faiss.IDSelectorBatch(by_version[q["version_id"]]))
        t0 = time.perf_counter()
        _, ids = index.search(qv.reshape(1, -1), TOP_K, params=params)
        search_ms.append((time.perf_counter() - t0) * 1000)

        top = [chunks[i] for i in ids[0] if i >= 0]
        hit = any(q["expected"] in c["sections"] for c in top)
        hits += hit
        first = top[0]
        top1_hit = q["expected"] in first["sections"]
        hits1 += top1_hit
        same_section_refs = {r for r in first["sections"] if r.endswith("§" + q["section"])}
        wv = first["plan_id"] == q["plan_id"] and first["version_id"] != q["version_id"] and bool(same_section_refs)
        wp = first["plan_id"] != q["plan_id"]
        wrong_version += wv
        wrong_plan += wp
        if not top1_hit or not hit or wv or wp:
            rows.append({
                "config": name, "case_id": q["case_id"], "expected": q["expected"],
                "top1": first["chunk_id"], "top1_sections": ";".join(sorted(first["sections"])),
                "hit@1": top1_hit, "hit@5": hit, "wrong_version@1": wv, "wrong_plan@1": wp, "question": q["text"],
            })

    n = len(questions)
    return {
        "config": name,
        "questions": n,
        "chunks": len(chunks),
        "Recall@1": hits1 / n,
        "Recall@5": hits / n,
        "WrongVersion@1": wrong_version / n,
        "WrongPlan@1": wrong_plan / n,
        "p50 search ms": statistics.median(search_ms),
    }, rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fake", action="store_true", help="offline hashed embeddings, no AWS")
    ap.add_argument("--split", default="dev", choices=["dev", "heldout"])
    args = ap.parse_args()

    questions = build_questions(args.split)
    emb = Embedder(fake=args.fake)
    print(f"{len(questions)} retrieval questions from the {args.split} split")

    configs = {"fixed": fixed_chunks(), "section": section_chunks()}
    vectors = {}
    for name, chunks in configs.items():
        print(f"embedding {len(chunks)} {name} chunks ...")
        vectors[name] = np.vstack([emb.embed(c["text"]) for c in chunks])
    qvecs = np.vstack([emb.embed(q["text"]) for q in questions])
    qvecs_plain = np.vstack([emb.embed(q["question"]) for q in questions])

    results, misses = [], []
    variants = [("no filter", False, qvecs), ("pre-filter", True, qvecs),
                ("pre-filter, question only", True, qvecs_plain)]
    for chunking in ("fixed", "section"):
        for label, prefilter, qv in variants:
            name = f"{chunking} + {label}"
            r, m = run_config(name, configs[chunking], vectors[chunking], questions, qv, prefilter)
            results.append(r)
            misses += m

    header = "| Configuration | Recall@1 | Recall@5 | WrongVersion@1 | WrongPlan@1 | p50 search ms | chunks |"
    lines = [header, "|---|---|---|---|---|---|---|"]
    for r in results:
        lines.append(f"| {r['config']} | {r['Recall@1']:.0%} | {r['Recall@5']:.0%} | {r['WrongVersion@1']:.0%} | "
                     f"{r['WrongPlan@1']:.0%} | {r['p50 search ms']:.3f} | {r['chunks']} |")
    table = "\n".join(lines)
    print("\n" + table)

    if emb.latencies_ms:
        print(f"\nTitan embedding calls this run: {emb.calls}, "
              f"p50 {statistics.median(emb.latencies_ms):.0f} ms per call")
    else:
        print("\nAll embeddings came from cache (or --fake): no Bedrock calls this run.")

    RESULTS.mkdir(exist_ok=True)
    tag = f"{args.split}{'_fake' if args.fake else ''}"
    (RESULTS / f"retrieval_{tag}.md").write_text(
        f"# Retrieval benchmark ({args.split}, {'fake' if args.fake else 'Titan v2'} embeddings)\n\n"
        f"{len(questions)} questions, top-{TOP_K}.\n\n{table}\n", encoding="utf-8")
    with (RESULTS / f"retrieval_misses_{tag}.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(misses[0].keys()) if misses else ["config"])
        w.writeheader()
        w.writerows(misses)
    print(f"Saved results/retrieval_{tag}.md and results/retrieval_misses_{tag}.csv")


if __name__ == "__main__":
    main()
