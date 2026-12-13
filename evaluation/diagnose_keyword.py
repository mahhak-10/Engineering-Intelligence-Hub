"""Count current keyword query matches for each frozen benchmark question."""
import argparse
import hashlib
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from evaluation.benchmark_routing import (
    BenchmarkRoutingError,
    add_benchmark_arguments,
    bootstrap_benchmark_cli,
    parse_benchmark_route,
    require_benchmark_execution,
    validate_local_benchmark,
)

from evaluation.benchmark_reports import atomic_write

bootstrap_benchmark_cli()

from backend.retrieval import count_keyword_matches
from evaluation.provenance import require_clean_tree

ROOT = Path(__file__).resolve().parents[1]
QUESTIONS = ROOT / "evaluation" / "questions.json"


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--output", type=Path, required=True)
    add_benchmark_arguments(parser)
    args = parser.parse_args()
    benchmark_options = {}
    benchmark_metadata = {}
    try:
        benchmark = parse_benchmark_route(args)
        if benchmark is not None:
            benchmark_options = {
                "benchmark": benchmark,
                "benchmark_connection_factory": require_benchmark_execution(benchmark),
            }
            benchmark_metadata = {"benchmark": benchmark.provenance("keyword")}
    except BenchmarkRoutingError as exc:
        parser.error(str(exc))
    require_clean_tree(ROOT)
    if benchmark is not None:
        validate_local_benchmark(ROOT)
        benchmark_options["benchmark_connection_factory"].preflight()
    questions = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    rows = []
    for index, question in enumerate(questions, start=1):
        count = count_keyword_matches(question["question"], "keyword", **benchmark_options)
        rows.append({"id": question["id"], "question": question["question"], "match_rows": count})
        print(f"[{index:02d}/{len(questions)}] {question['id']} matched_rows={count}", flush=True)
    report = {
        **benchmark_metadata,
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
    output = args.output
    if benchmark is not None:
        benchmark_options["benchmark_connection_factory"].preflight()
        output = output.parent / benchmark.schema / output.name
    output.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(output, json.dumps(report, indent=2) + "\n")
    print(f"Questions with 0-2 matched rows: {report['zero_to_two_matches']}/{len(rows)}")
    print(f"Report: {output}")


if __name__ == "__main__":
    main()
