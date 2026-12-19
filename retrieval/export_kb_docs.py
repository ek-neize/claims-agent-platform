"""Write one text file + one metadata file per policy section, for Bedrock Knowledge Bases."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "kb_docs"
OUT.mkdir(exist_ok=True)

def as_number(d):  # 2025-07-01 -> 20250701, so filters can compare dates numerically
    return int(d.replace("-", "")) if d else 99991231

rows = [json.loads(x) for x in (ROOT / "data/policies/sections.jsonl").read_text().splitlines() if x.strip()]
for s in rows:
    name = f"{s['chunk_id']}.txt"
    (OUT / name).write_text(f"§{s['section']} {s['title']}\nSection ID: {s['section_ref']}\n{s['text']}\n")
    (OUT / f"{name}.metadata.json").write_text(json.dumps({"metadataAttributes": {
        "plan_id": s["plan_id"],
        "version_id": s["version_id"],
        "section": s["section"],
        "section_ref": s["section_ref"],
        "effective_from": as_number(s["effective_from"]),
        "effective_to": as_number(s["effective_to"]),
    }}, ensure_ascii=False))
print(f"wrote {len(rows)} sections to {OUT}")
