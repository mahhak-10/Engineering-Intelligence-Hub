"""Build a provenance-aware markdown/JSON summary from one Phase 1 run directory."""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path


from evaluation.benchmark_reports import atomic_write, validate_report_comparison


BASELINE = {
    "commit": "69b5daaa143aa289d96aba83ffe5fa845547fc15",
    "hit_at_1": 0.6061, "hit_at_3": 0.7879, "hit_at_5": 0.7879,
    "hit_at_10": 0.8788, "mrr": 0.6950, "source_recall_at_5": 0.7146,
    "mean_latency_ms": 1380.0,
}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--ablation-summary", type=Path)
    args = parser.parse_args()
    run_dir = args.run_dir.resolve()
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8-sig"))
    entries = manifest["runs"]
    reports = []
    for entry in entries:
        path = Path(entry["path"])
        report = json.loads(path.read_text(encoding="utf-8"))
        if report.get("metadata", {}).get("git_commit") != manifest["git_commit"]:
            raise ValueError(f"Commit mismatch in result {path}")
        reports.append((entry["label"], path, report))
    if not reports:
        raise ValueError("No retrieval result files were listed in the manifest")

    benchmark = manifest.get("benchmark")
    report_documents = [report for _, _, report in reports]
    validate_report_comparison(
        report_documents,
        experimental_fields=("mode", "hybrid_keyword_mode", "embedding_model", "keyword_weight", "rrf_k"),
    )
    for report in report_documents:
        route = report["metadata"].get("benchmark")
        if (benchmark is None) != (route is None) or (
            benchmark is not None and any(route.get(key) != benchmark.get(key) for key in (
                "schema", "publication_sha256", "corpus_sha256", "embedding_recipe_sha256",
            ))
        ):
            raise ValueError("Run manifest and report benchmark provenance differ")

    matrix = []
    for label, path, report in reports:
        metrics = report["summary"]["answerable"]
        latency = report["summary"]["latency_ms"]
        row = {
            "label": label, "mode": report["metadata"]["retrieval_mode"],
            "config": report["metadata"]["config"],
            "git_commit": report["metadata"]["git_commit"],
            "chunk_count": report["metadata"]["chunk_count"],
            "embedding_model": report["metadata"]["embedding_model"],
            "created_at_utc": report["metadata"]["created_at_utc"],
            "hit_at_1": metrics["hit_at_1"], "hit_at_3": metrics["hit_at_3"],
            "hit_at_5": metrics["hit_at_5"], "hit_at_10": metrics["hit_at_10"],
            "mrr": metrics["mrr"], "source_recall_at_5": metrics.get("source_recall_at_5"),
            "mean_latency_ms": latency.get("mean"), "corrected": report.get("corrected_summary"),
            "result_file": str(path),
        }
        matrix.append(row)

    candidates = [row for row in matrix if row["label"] in {
        "vector", "keyword_legacy", "keyword_or", "keyword_identifier",
        "keyword_combined", "hybrid_legacy", "hybrid_or", "hybrid_identifier", "hybrid_combined",
    }]
    winner = max(candidates, key=lambda row: (row["hit_at_1"], row["mrr"], row["hit_at_5"], -(row["mean_latency_ms"] or float("inf"))))
    keyword_candidates = [row for row in candidates if row["label"].startswith("keyword_")]
    best_keyword = max(keyword_candidates, key=lambda row: (row["hit_at_1"], row["mrr"], row["hit_at_5"], -(row["mean_latency_ms"] or float("inf"))))
    winner_mode = winner["mode"]
    winner_leg = winner["config"].get("hybrid_keyword_mode") if winner_mode == "hybrid" else "or"
    selection = {
        "mode": winner_mode, "hybrid_keyword_mode": winner_leg or "legacy",
        "best_keyword_mode": best_keyword["mode"], "selected_label": winner["label"],
        "selection_rule": "Highest Hit@1, then MRR, then Hit@5, then lower measured mean latency; this selects the ablation starting point only and does not change production defaults.",
    }

    baseline_comparison = []
    vector = next((row for row in matrix if row["label"] == "vector"), None)
    if vector and benchmark is None:
        for key in ("hit_at_1", "hit_at_3", "hit_at_5", "hit_at_10", "mrr", "source_recall_at_5", "mean_latency_ms"):
            baseline_comparison.append({"metric": key, "recorded_baseline": BASELINE.get(key), "fresh_vector": vector.get(key),
                                        "delta": None if BASELINE.get(key) is None or vector.get(key) is None else round(vector[key] - BASELINE[key], 4)})

    ablation = None
    if args.ablation_summary:
        if benchmark is not None:
            raise ValueError("Frozen benchmark summaries require publication-bound ablation reports")
        ablation = json.loads(args.ablation_summary.read_text(encoding="utf-8"))
        if ablation.get("git_commit") != manifest["git_commit"]:
            raise ValueError("Ablation summary commit does not match this Phase 1 run")

    summary = {
        "metadata": {"git_commit": manifest["git_commit"], "created_at_utc": datetime.now(timezone.utc).isoformat(),
                     "dataset_size": 45, "answerable_count": 33, "unanswerable_count": 12,
                     "chunk_count": matrix[0]["chunk_count"], "embedding_model": matrix[0]["embedding_model"],
                     "top_k": 10, "max_chunks_per_source": 2},
        "baseline": BASELINE if benchmark is None else None, "baseline_comparison": baseline_comparison,
        "ablation_selection": selection, "matrix": matrix, "ablation": ablation,
        "small_sample_note": "Changes of roughly one to two questions out of 33 answerable questions are not strong evidence of a meaningful gain.",
        "production_default_changed": False,
    }
    json_path = run_dir / "summary.json"
    if benchmark is not None:
        summary["metadata"]["benchmark"] = benchmark
    atomic_write(json_path, json.dumps(summary, indent=2) + "\n")
    lines = [
        "# Phase 1 retrieval evaluation", "",
        f"- Commit: `{summary['metadata']['git_commit']}`",
        f"- Created UTC: `{summary['metadata']['created_at_utc']}`",
        f"- Dataset: {summary['metadata']['dataset_size']} questions ({summary['metadata']['answerable_count']} answerable, {summary['metadata']['unanswerable_count']} unanswerable)",
        f"- Chunks: {summary['metadata']['chunk_count']}",
        f"- Embeddings: `{summary['metadata']['embedding_model']}`",
        "- Retrieval config: top-k 10, source cap 2",
        "- Frozen questions were not modified; corrections are reported separately.", "",
        "## Retrieval matrix", "",
        "| Run | Hit@1 | Hit@3 | Hit@5 | Hit@10 | MRR | Source recall@5 | Mean latency ms | Corrected Hit@1 | Corrected Hit@5 | Corrected MRR |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in matrix:
        corrected = row["corrected"] or {}
        lines.append("| {label} | {hit_at_1} | {hit_at_3} | {hit_at_5} | {hit_at_10} | {mrr} | {source_recall_at_5} | {mean_latency_ms} | {c1} | {c5} | {cmrr} |".format(
            **row, c1=corrected.get("hit_at_1", "—"), c5=corrected.get("hit_at_5", "—"), cmrr=corrected.get("mrr", "—")))
    if benchmark is None:
        lines += ["", "## Recorded vector baseline comparison", "",
                  f"Baseline artifact commit: `{BASELINE['commit']}`.", "",
                  "| Metric | Recorded baseline | Fresh vector | Delta |", "|---|---:|---:|---:|"]
        for row in baseline_comparison:
            lines.append(f"| {row['metric']} | {row['recorded_baseline']} | {row['fresh_vector']} | {row['delta']} |")
    else:
        lines += ["", f"Frozen publication: `{benchmark['publication_sha256']}`.", ""]
    lines += ["", "## Mode choice for ablations", "",
              f"Selected `{selection['selected_label']}` (`{selection['mode']}`, keyword leg `{selection['hybrid_keyword_mode']}`) by the recorded ranking rule.",
              "This is an experiment selection only. The production default remains vector.", "",
              summary["small_sample_note"], ""]
    if ablation:
        lines += ["## Ablation summary", "", "| Variant | Hit@1 | Hit@5 | MRR | Chunks | Avg/max tokens | Index seconds |", "|---|---:|---:|---:|---:|---:|---:|"]
        for row in ablation.get("table", []):
            lines.append(f"| {row.get('name', row.get('label'))} | {row.get('hit_at_1')} | {row.get('hit_at_5')} | {row.get('mrr')} | {row.get('chunk_count')} | {row.get('avg_tokens')}/{row.get('max_tokens')} | {row.get('index_time_seconds')} |")
    diagnosis_dir = run_dir if benchmark is None else run_dir / benchmark["schema"]
    lines += ["", "## Files", "", f"- Keyword diagnosis: `{diagnosis_dir / 'keyword_match_counts.json'}`", f"- Vector vs hybrid OR paired flips: `{run_dir / 'vector_vs_hybrid_or.json'}`", f"- Provenance summary: `{json_path}`", ""]
    atomic_write(args.output, "\n".join(lines))
    print(f"Wrote {args.output}")
    print(f"Wrote {json_path}")
    print(json.dumps({"ablation_selection": selection, "run_count": len(matrix)}, indent=2))


if __name__ == "__main__":
    main()
