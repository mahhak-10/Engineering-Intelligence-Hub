"""Count current keyword query matches for each frozen benchmark question."""
import argparse
import hashlib
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from backend.retrieval import count_keyword_matches
from evaluation.provenance import require_clean_tree

ROOT = Path(__file__).resolve().parents[1]
QUESTIONS = ROOT / "evaluation" / "questions.json"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    require_clean_tree(ROOT)
    questions = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    rows = []
    for index, question in enumerate(questions, start=1):
        count = count_keyword_matches(question["question"], "keyword")
        rows.append({"id": question["id"], "question": question["question"], "match_rows": count})
        print(f"[{index:02d}/{len(questions)}] {question['id']} matched_rows={count}", flush=True)
    report = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "git_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "evaluation_file": "evaluation/questions.json",
        "evaluation_sha256": hashlib.sha256(QUESTIONS.read_bytes()).hexdigest(),
        "query_mode": "keyword (current websearch_to_tsquery(simple))",
        "question_count": len(rows),
        "zero_to_two_matches": sum(row["match_rows"] <= 2 for row in rows),
        "zero_matches": sum(row["match_rows"] == 0 for row in rows),
        "rows": rows,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Questions with 0-2 matched rows: {report['zero_to_two_matches']}/{len(rows)}")
    print(f"Report: {args.output}")


if __name__ == "__main__":
    main()
