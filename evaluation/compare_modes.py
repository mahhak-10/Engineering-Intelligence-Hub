"""Compare frozen 45-question results for vector, hybrid, and keyword."""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from evaluation.benchmark_reports import validate_report_comparison

ROOT = Path(__file__).resolve().parents[1]
MODES = ("vector", "hybrid", "keyword")
CAPS = {"2": "cap2", "0": "cap0"}


def load_report(directory, mode, cap_tag):
    version = {
        "vector": "vector_v0.0.4",
        "hybrid": "hybrid_v0.0.1",
        "keyword": "keyword_v0.1.0",
    }[mode]
    path = directory / f"{version}_{cap_tag}.json"
    report = json.loads(path.read_text(encoding="utf-8"))
    return path, report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--results-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)

    comparisons = {}
    for cap_arg, cap_tag in CAPS.items():
        reports = {}
        paths = {}
        for mode in MODES:
            path, report = load_report(args.results_dir, mode, cap_tag)
            reports[mode] = report
            paths[mode] = str(path)
        validate_report_comparison(
            list(reports.values()),
            experimental_fields=("mode", "embedding_model", "hybrid_keyword_mode"),
        )
        hashes = {r["metadata"]["git_commit"] for r in reports.values()}
        if len(hashes) != 1:
            raise ValueError(f"Result files use different snapshots: {hashes}")
        configs = {r["metadata"].get("config", {}).get("max_chunks_per_source") for r in reports.values()}
        expected_cap = int(cap_arg) if cap_arg != "0" else None
        if configs != {expected_cap}:
            raise ValueError(f"Unexpected source-cap configurations for {cap_tag}: {configs}")

        rows = {mode: {q["id"]: q for q in report["questions"]} for mode, report in reports.items()}
        question_ids = list(rows["vector"])
        if any(set(rows[m]) != set(question_ids) for m in MODES):
            raise ValueError("Result files do not contain the same question IDs")
        answerable = [qid for qid in question_ids if rows["vector"][qid]["answerable"]]
        per_question = []
        for qid in question_ids:
            per_question.append({
                "id": qid,
                "question": rows["vector"][qid]["question"],
                "answerable": rows["vector"][qid]["answerable"],
                "first_relevant_rank": {
                    mode: rows[mode][qid]["first_relevant_rank"] for mode in MODES
                },
                "hit_at_1": {
                    mode: rows[mode][qid]["hit_at_1"] for mode in MODES
                },
            })
        comparison = {
            "commit": next(iter(hashes)),
            "cap": expected_cap,
            "top_k": 10,
            "question_count": len(question_ids),
            "answerable_count": len(answerable),
            "chunk_count": reports["vector"]["metadata"]["chunk_count"],
            "embedding_models": {
                mode: reports[mode]["metadata"]["embedding_model"]
                for mode in MODES
            },
            "configs": {
                mode: reports[mode]["metadata"]["config"]
                for mode in MODES
            },
            "result_files": paths,
            "metrics": {
                mode: {
                    "hit_at_1": reports[mode]["summary"]["answerable"]["hit_at_1"],
                    "hit_at_3": reports[mode]["summary"]["answerable"]["hit_at_3"],
                    "hit_at_5": reports[mode]["summary"]["answerable"]["hit_at_5"],
                    "mrr": reports[mode]["summary"]["answerable"]["mrr"],
                    "mean_latency_ms": reports[mode]["summary"]["latency_ms"]["mean"],
                    "p50_latency_ms": reports[mode]["summary"]["latency_ms"]["p50"],
                    "p95_latency_ms": reports[mode]["summary"]["latency_ms"]["p95"],
                } for mode in MODES
            },
            "per_question": per_question,
            "highlighted_questions": [
                row for row in per_question if row["id"] in {"q006", "q010", "q014"}
            ],
        }
        comparisons[cap_tag] = comparison

    output = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "evaluation_file": "evaluation/questions.json",
        "git_commits": sorted({
            comparison["commit"] for comparison in comparisons.values()
        }),
        "question_count": 45,
        "chunk_count": next(iter(comparisons.values()))["chunk_count"],
        "comparisons": comparisons,
    }
    json_path = args.output_dir / "day11_three_way.json"
    json_path.write_text(json.dumps(output, indent=2) + "\n", encoding="utf-8")

    lines = [
        "# Day 11 — three-way retrieval comparison",
        "",
        "Frozen 45-question path-level evaluation; only answerable questions contribute to Hit and MRR. Latency is recorded separately and is sensitive to database/network variability.",
        "",
    ]
    for cap_tag, comparison in comparisons.items():
        cap_label = str(comparison["cap"]) if comparison["cap"] is not None else "none"
        lines += [
            f"## Source cap: {cap_label}",
            "",
            f"- Snapshot commit: `{comparison['commit']}`",
            f"- Questions: {comparison['question_count']} total; {comparison['answerable_count']} answerable",
            f"- Corpus chunks: {comparison['chunk_count']}",
            "",
            "| Mode | Hit@1 | Hit@3 | Hit@5 | MRR | Mean latency ms | p50 ms | p95 ms |",
            "|---|---:|---:|---:|---:|---:|---:|---:|",
        ]
        for mode in MODES:
            m = comparison["metrics"][mode]
            lines.append(f"| {mode} | {m['hit_at_1']:.4f} | {m['hit_at_3']:.4f} | {m['hit_at_5']:.4f} | {m['mrr']:.4f} | {m['mean_latency_ms']:.1f} | {m['p50_latency_ms']:.1f} | {m['p95_latency_ms']:.1f} |")
        lines += ["", "### q006, q010, q014", "", "| ID | Vector rank | Hybrid rank | Keyword rank |", "|---|---:|---:|---:|"]
        for row in comparison["highlighted_questions"]:
            rank = row["first_relevant_rank"]
            lines.append(f"| {row['id']} | {rank['vector'] or 'miss'} | {rank['hybrid'] or 'miss'} | {rank['keyword'] or 'miss'} |")
        lines.append("")
        if cap_tag == "cap2":
            lines += [
                "### Full per-question first relevant rank (cap 2)",
                "",
                "| ID | Answerable | Vector | Hybrid | Keyword |",
                "|---|---:|---:|---:|---:|",
            ]
            for row in comparison["per_question"]:
                rank = row["first_relevant_rank"]
                lines.append(
                    f"| {row['id']} | {'yes' if row['answerable'] else 'no'} | "
                    f"{rank['vector'] or 'miss'} | {rank['hybrid'] or 'miss'} | "
                    f"{rank['keyword'] or 'miss'} |"
                )
            lines.append("")
    lines += [
        "## Interpretation",
        "",
        "Compare same-question flips in the JSON before selecting a default. Treat score gaps under roughly two answerable questions (2/33) as inconclusive; the source-path labels have known defects, so results indicate retrieval against this benchmark rather than answer quality.",
        "",
        "**Decision:** retain vector as the default, with hybrid and keyword available for comparison. At cap 2, vector leads hybrid by six questions at Hit@1 and four at Hit@5, and leads keyword by eleven at Hit@1 and six at Hit@5. Those gaps exceed the brief’s rough 1–2 question noise band on this path-labeled benchmark; the q014 keyword win remains a useful targeted complement.",
        "",
    ]
    (args.output_dir / "day11_three_way.md").write_text("\n".join(lines), encoding="utf-8")
    print(json_path)
    print(args.output_dir / "day11_three_way.md")


if __name__ == "__main__":
    main()
