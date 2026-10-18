
import json
from pathlib import Path

from backend.embedding_client import EmbeddingClient
from backend.retrieval import search_chunks

ROOT = Path(__file__).resolve().parents[1]
QUESTIONS_FILE = ROOT / "evaluation" / "questions.json"
MISS_IDS = {"q007", "q010", "q013", "q014", "q018", "q026"}

client = EmbeddingClient()

with open(QUESTIONS_FILE, encoding="utf-8") as f:
    questions = json.load(f)

for q in questions:
    if q["id"] not in MISS_IDS:
        continue

    print(f"\n{'=' * 70}")
    print(f"{q['id']}: {q['question']}")
    print("Expected:", ", ".join(q["expected_sources"]))

    results = search_chunks(
        query=q["question"],
        match_count=10,
        embedding_client=client,
        mode="hybrid",
    )

    for item in results:
        print(
            f"{item['rank']:2}. "
            f"{item.get('source_path')} | "
            f"{item.get('heading_path')}"
        )
