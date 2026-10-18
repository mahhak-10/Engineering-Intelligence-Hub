
import json
from pathlib import Path

path = Path("evaluation/results/vector_v0.0.4.json")
data = json.loads(path.read_text(encoding="utf-8"))

miss_ids = {"q007", "q010", "q013", "q014", "q018", "q026"}

questions = data.get("questions", [])

for item in questions:
    if item.get("id") not in miss_ids:
        continue

    print(f"\n{'=' * 80}")
    print(f"{item['id']}: {item.get('question', '')}")
    print(f"Expected sources: {item.get('expected_sources', [])}")

    for result in item.get("retrieved", []):
        print(
            f"\nRank {result.get('rank')} | "
            f"Similarity: {result.get('similarity')} | "
            f"Source: {result.get('source_path')}"
        )
        print(f"Heading: {result.get('heading_path')}")
        print(f"Text: {result.get('text', '')[:350]}")
