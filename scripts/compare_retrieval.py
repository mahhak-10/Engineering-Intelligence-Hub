
from backend.embedding_client import EmbeddingClient
from backend.retrieval import search_chunks
import json
from pathlib import Path

QUESTIONS_FILE = Path("evaluation/questions.json")
TARGET_IDS = {"q010", "q014", "q018"}


def main():
    questions = json.loads(
        QUESTIONS_FILE.read_text(encoding="utf-8")
    )
    selected = [
        q for q in questions if q["id"] in TARGET_IDS
    ]

    client = EmbeddingClient()

    try:
        for question in selected:
            expected = {
                path.replace("\\", "/").lower()
                for path in question["expected_sources"]
            }

            print(f"\n{'=' * 80}")
            print(f"{question['id']}: {question['question']}")
            print(f"Expected sources: {len(expected)}")

            for mode in ("vector", "hybrid"):
                results = search_chunks(
                    question["question"], 10, client, mode=mode
                )
                retrieved = {
                    str(r["source_path"]).replace("\\", "/").lower()
                    for r in results
                }
                found = expected & retrieved

                print(
                    f"\n{mode.upper()}: "
                    f"{len(found)}/{len(expected)} expected sources found"
                )

                for result in results:
                    source = result["source_path"]
                    marker = (
                        "FOUND"
                        if str(source).replace("\\", "/").lower() in expected
                        else "      "
                    )
                    print(
                        f"{result['rank'] if 'rank' in result else ''}"
                        f"{marker} {source} | "
                        f"similarity={result['similarity']:.3f}"
                    )
    finally:
        client.cache.close()


if __name__ == "__main__":
    main()
