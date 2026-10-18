
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
judgments_path = ROOT / "evaluation/reviews/chunk_judgments_v0.2.json"
candidate_dir = ROOT / "evaluation/results/cap_comparison/cap2"

data = json.loads(judgments_path.read_text(encoding="utf-8"))
judged = {
    q["id"]: set(q["relevance"])
    for q in data["judgments"]
}

for mode in ("vector", "hybrid"):
    path = candidate_dir / f"candidates_{mode}.json"
    candidates = json.loads(path.read_text(encoding="utf-8"))
    missing = []

    for question in candidates["questions"]:
        qid = question["id"]
        for item in question["retrieved"]:
            if item["chunk_id"] not in judged.get(qid, set()):
                missing.append({
                    "question_id": qid,
                    "chunk_id": item["chunk_id"],
                    "source_path": item["source_path"],
                    "heading_path": item.get("heading_path"),
                    "excerpt": item.get("excerpt", "")[:300],
                })

    output = candidate_dir / f"unjudged_{mode}.json"
    output.write_text(
        json.dumps(missing, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"{mode}: {len(missing)} unjudged question-chunk pairs")
    print(f"Saved: {output}")
