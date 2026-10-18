import json
from pathlib import Path

root = Path(__file__).resolve().parents[2]
base = root / "evaluation" / "results" / "cap_comparison" / "cap2"

with open(root / "evaluation/reviews/chunk_judgments_v0.2.json", encoding="utf-8") as f:
    judgments = json.load(f)

with open(base / "review_queue.json", encoding="utf-8") as f:
    queue = json.load(f)

question_ids = set(judgments["question_selection"])
filtered = [item for item in queue if item["question_id"] in question_ids]

filtered.sort(key=lambda x: (
    0 if x.get("vector_rank") and x.get("hybrid_rank") else 1,
    min(x.get("vector_rank") or 999, x.get("hybrid_rank") or 999),
    x["question_id"],
))

output = base / "review_queue_v0.2_cap2.json"
with open(output, "w", encoding="utf-8") as f:
    json.dump(filtered, f, indent=2, ensure_ascii=False)

print(f"Questions in comparison: {len(question_ids)}")
print(f"Unjudged pairs to review: {len(filtered)}")
print(f"Saved: {output}")