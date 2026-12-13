"""Compare arbitrary retrieval JSON runs, reporting paired flips and IDs."""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from evaluation.benchmark_reports import validate_report_comparison

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--result", action="append", required=True, help="label=path; repeat per run")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--identifier-questions", type=Path, default=ROOT / "evaluation" / "keyword_questions.md")
    parser.add_argument("--allow-difference", action="append", default=[])
    args = parser.parse_args()
    reports = {}
    for spec in args.result:
        label, separator, filename = spec.partition("=")
        if not separator or not label:
            parser.error("each --result must be label=path")
        if label in reports:
            parser.error("result labels must be unique")
        report = json.loads(Path(filename).read_text(encoding="utf-8"))
        reports[label] = report
    validate_report_comparison(list(reports.values()), experimental_fields=args.allow_difference)
    question_rows = {
        label: {row["id"]: row for row in report["questions"]}
        for label, report in reports.items()
    }
    ids = list(next(iter(question_rows.values())))
    if any(set(rows) != set(ids) for rows in question_rows.values()):
        raise ValueError("Runs do not contain the same frozen question IDs")
    commits = {
        report.get("metadata", {}).get("git_commit") for report in reports.values()
    }
    identifier_ids = set()
    for line in args.identifier_questions.read_text(encoding="utf-8").splitlines():
        if line.startswith("|"):
            parts = [part.strip() for part in line.strip("|").split("|")]
            if parts and parts[0].startswith("q") and parts[0][1:].isdigit():
                identifier_ids.add(parts[0])
    per_question = []
    for question_id in ids:
        first = next(rows[question_id] for rows in question_rows.values())
        ranks = {
            label: rows[question_id].get("first_relevant_rank")
            for label, rows in question_rows.items()
        }
        flips = {
            label: rows[question_id].get("hit_at_1")
            for label, rows in question_rows.items()
        }
        first_label = next(iter(question_rows))
        per_question.append({
            "id": question_id,
            "question": first["question"],
            "answerable": first["answerable"],
            "first_relevant_rank": ranks,
            "hit_at_1": flips,
            "hit_at_1_flip_from_first": {
                label: hit for label, hit in flips.items()
                if label != first_label and hit != flips[first_label]
            },
            "rank_changes_from_first": {
                label: rank for label, rank in ranks.items()
                if label != first_label and rank != ranks[first_label]
            },
            "exact_identifier_or_error_string": question_id in identifier_ids,
        })
    output = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "git_commits": sorted(str(value) for value in commits),
        "same_commit": len(commits) == 1,
        "question_count": len(ids),
        "answerable_count": sum(row["answerable"] for row in per_question),
        "runs": {
            label: {
                "mode": report.get("metadata", {}).get("retrieval_mode"),
                "config": report.get("metadata", {}).get("config"),
                "embedding_model": report.get("metadata", {}).get("embedding_model"),
                "metrics": report.get("summary", {}).get("answerable"),
                "corrected_metrics": report.get("corrected_summary"),
                "result_file": str(spec.split("=", 1)[1]),
            }
            for (label, report), spec in zip(reports.items(), args.result)
        },
        "exact_identifier_or_error_string_questions": [
            row for row in per_question
            if row["answerable"] and row["exact_identifier_or_error_string"]
        ],
        "per_question": per_question,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(output, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {args.output}; same_commit={output['same_commit']}; questions={len(ids)}")


if __name__ == "__main__":
    main()
