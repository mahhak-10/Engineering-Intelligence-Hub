
import json
from pathlib import Path
from collections import defaultdict

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "evaluation/results/cap_comparison/cap2"

candidates = {}
for mode in ("vector", "hybrid"):
    data = json.loads(
        (BASE / f"candidates_{mode}.json").read_text(encoding="utf-8")
    )
    candidates[mode] = {
        q["id"]: q["retrieved"] for q in data["questions"]
    }

judgment_data = json.loads(
    (ROOT / "evaluation/reviews/chunk_judgments_v0.2.json")
    .read_text(encoding="utf-8")
)
judged = {
    q["id"]: set(q["relevance"])
    for q in judgment_data["judgments"]
}

pairs = defaultdict(lambda: {
    "question_id": None,
    "question": None,
    "chunk_id": None,
    "source_path": None,
    "heading_path": None,
    "excerpt": "",
    "vector_rank": None,
    "hybrid_rank": None,
})

for mode in ("vector", "hybrid"):
    for qid, results in candidates[mode].items():
        question = next(
            q["question"] for q in json.loads(
                (ROOT / "evaluation/questions.json").read_text(encoding="utf-8")
            ) if q["id"] == qid
        )

        for rank, item in enumerate(results, 1):
            chunk_id = item["chunk_id"]
            if chunk_id in judged.get(qid, set()):
                continue

            key = (qid, chunk_id)
            row = pairs[key]
            row["question_id"] = qid
            row["question"] = question
            row["chunk_id"] = chunk_id
            row["source_path"] = item.get("source_path")
            row["heading_path"] = item.get("heading_path")
            row["excerpt"] = item.get("excerpt", "")[:500]
            row[f"{mode}_rank"] = rank

queue = list(pairs.values())
queue.sort(key=lambda x: (
    min(
        r for r in (x["vector_rank"], x["hybrid_rank"]) if r is not None
    ),
    x["question_id"],
))

output = BASE / "review_queue.json"
output.write_text(
    json.dumps(queue, indent=2, ensure_ascii=False) + "\n",
    encoding="utf-8",
)

print(f"Unique unjudged question-chunk pairs: {len(queue)}")
print(f"Appearing in both modes: {sum(1 for x in queue if x['vector_rank'] and x['hybrid_rank'])}")
print(f"Saved review queue: {output}")
