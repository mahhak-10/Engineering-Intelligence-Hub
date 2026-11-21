"""Compute judge-human agreement after humans complete the exported review CSV."""
import argparse
import csv
import json
from pathlib import Path


def as_bool(value):
    normalized = str(value).strip().lower()
    if normalized in {"1", "true", "yes", "pass"}: return True
    if normalized in {"0", "false", "no", "fail"}: return False
    raise ValueError(f"Unrecognized human label: {value!r}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("csv", type=Path)
    args = parser.parse_args()
    with args.csv.open(newline="", encoding="utf-8-sig") as handle:
        rows = list(csv.DictReader(handle))
    if not rows: raise SystemExit("No review rows found")
    fields = [
        ("judge_correctness", "human_correctness"),
        ("judge_groundedness", "human_groundedness"),
        ("judge_citation_correctness", "human_citation_quality"),
        ("judge_abstention_appropriate", "human_abstention_quality"),
    ]
    report = {"row_count": len(rows), "agreement": {}}
    for judge_col, human_col in fields:
        if any(not row.get(human_col, "").strip() for row in rows):
            raise SystemExit(f"Human column {human_col} is incomplete")
        paired = [(as_bool(row[judge_col]), as_bool(row[human_col])) for row in rows]
        report["agreement"][human_col] = {"matches": sum(a == b for a, b in paired), "count": len(paired), "exact_agreement": sum(a == b for a, b in paired) / len(paired)}
    print(json.dumps(report, indent=2))


if __name__ == "__main__": main()
