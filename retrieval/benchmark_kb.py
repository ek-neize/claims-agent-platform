"""Run the same retrieval questions against the Bedrock Knowledge Base."""
from __future__ import annotations
import argparse, csv, os, statistics, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from benchmark_local import RESULTS, TOP_K, build_questions  # same questions as local

def make_client():
    import boto3
    from botocore.config import Config
    return boto3.Session(region_name="ca-central-1").client(
        "bedrock-agent-runtime", config=Config(retries={"max_attempts": 8, "mode": "adaptive"}))

def retrieve(client, kb_id, text, flt):
    cfg = {"numberOfResults": TOP_K}
    if flt:
        cfg["filter"] = flt
    t0 = time.perf_counter()
    resp = client.retrieve(knowledgeBaseId=kb_id, retrievalQuery={"text": text},
                           retrievalConfiguration={"vectorSearchConfiguration": cfg})
    return [r.get("metadata", {}) for r in resp["retrievalResults"]], (time.perf_counter() - t0) * 1000

def score(q, top):
    refs = [m.get("section_ref") for m in top]
    first = top[0] if top else {}
    same_section = str(first.get("section_ref", "")).endswith("§" + q["section"])
    return {
        "hit@1": bool(refs) and refs[0] == q["expected"],
        "hit@5": q["expected"] in refs,
        "wrong_version@1": first.get("plan_id") == q["plan_id"] and first.get("version_id") != q["version_id"] and same_section,
        "wrong_plan@1": bool(first) and first.get("plan_id") != q["plan_id"],
        "top1": first.get("section_ref", "(none)"),
    }

def p95(xs):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(0.95 * (len(xs) - 1))))]

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--kb-id", default=os.environ.get("KB_ID"))
    ap.add_argument("--split", default="dev", choices=["dev", "heldout"])
    args = ap.parse_args()
    if not args.kb_id:
        sys.exit("Pass --kb-id or set KB_ID")
    client = make_client()
    questions = build_questions(args.split)
    print(f"{len(questions)} retrieval questions from the {args.split} split, KB {args.kb_id}")
    variants = [("KB + no filter", False, "text"), ("KB + pre-filter", True, "text"),
                ("KB + pre-filter, question only", True, "question")]
    results, misses = [], []
    for name, use_filter, field in variants:
        counts = {"hit@1": 0, "hit@5": 0, "wrong_version@1": 0, "wrong_plan@1": 0}
        lat = []
        for q in questions:
            flt = ({"andAll": [{"equals": {"key": "plan_id", "value": q["plan_id"]}},
                               {"equals": {"key": "version_id", "value": q["version_id"]}}]} if use_filter else None)
            top, ms = retrieve(client, args.kb_id, q[field], flt)
            lat.append(ms)
            s = score(q, top)
            for k in counts:
                counts[k] += s[k]
            if not s["hit@1"] or not s["hit@5"] or s["wrong_version@1"] or s["wrong_plan@1"]:
                misses.append({"config": name, "case_id": q["case_id"], "expected": q["expected"], **s, "query": q[field]})
        n = len(questions)
        results.append({"config": name, **{k: v / n for k, v in counts.items()}, "p50": statistics.median(lat), "p95": p95(lat)})
        print(f"  done: {name}")
    lines = ["| Configuration | Recall@1 | Recall@5 | WrongVersion@1 | WrongPlan@1 | p50 ms | p95 ms |", "|---|---|---|---|---|---|---|"]
    for r in results:
        lines.append(f"| {r['config']} | {r['hit@1']:.0%} | {r['hit@5']:.0%} | {r['wrong_version@1']:.0%} | {r['wrong_plan@1']:.0%} | {r['p50']:.0f} | {r['p95']:.0f} |")
    table = "\n".join(lines)
    print("\n" + table)
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / f"retrieval_kb_{args.split}.md").write_text(
        f"# Bedrock Knowledge Base retrieval ({args.split})\n\nKB {args.kb_id}, S3 Vectors, Titan V2 1024, no chunking, "
        f"top-{TOP_K}. {len(questions)} questions. Latency = full Retrieve call.\n\n{table}\n", encoding="utf-8")
    with (RESULTS / f"retrieval_kb_misses_{args.split}.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["config", "case_id", "expected", "hit@1", "hit@5", "wrong_version@1", "wrong_plan@1", "top1", "query"])
        w.writeheader()
        w.writerows(misses)
    print(f"Saved results/retrieval_kb_{args.split}.md and results/retrieval_kb_misses_{args.split}.csv")

if __name__ == "__main__":
    main()
