"""Compare saved read-only probes with the verified vector baseline."""

import argparse
import hashlib
import json
from pathlib import Path
from statistics import mean

from evaluation.benchmark_corpus import PROJECT_ROOT, QUESTIONS_PATH
from evaluation.review_isolated_baseline import check_evidence, read_json, review
from evaluation.run_ablation import baseline_retrieval_probes
from evaluation.run_eval import (
    aggregate_metrics, expected_embedding_model, expected_report_filename, normalize_path,
    percentile, score_question, validate_checkpoint,
)


def at_depth(rows, depth):
    answerable = [row for row in rows if row["answerable"]]
    recalls, ranks, complete = [], [], []
    for row in answerable:
        expected = {normalize_path(path) for path in row["expected_sources"]}
        paths = [normalize_path(hit["source_path"]) for hit in row["retrieved"][:depth]]
        rank = next((index for index, path in enumerate(paths, 1) if path in expected), None)
        ranks.append(rank)
        recalls.append(len(expected.intersection(paths)) / len(expected))
        if len(expected) > 1:
            complete.append(expected.issubset(paths))
    return {
        "k": depth,
        "hit_rate": round(mean(rank is not None for rank in ranks), 4),
        "mrr": round(mean(1 / rank if rank else 0 for rank in ranks), 4),
        "source_recall": round(mean(recalls), 4),
        "all_expected_sources_count": sum(complete),
        "misses": [row["id"] for row, rank in zip(answerable, ranks) if rank is None],
    }


def validate_rows(rows, execution, questions, chunks):
    valid, _ = validate_checkpoint({**execution, "questions": rows}, execution, questions)
    if not valid:
        raise ValueError("Probe question sequence or provenance is invalid")
    for question, row in zip(questions, rows):
        for hit in row["retrieved"]:
            check_evidence(hit, chunks)
        if score_question(question, row["retrieved"], row["latency_ms"]) != row:
            raise ValueError("Probe metrics failed per-question recomputation")


def latency_summary(values):
    return {"p50": percentile(values, .50), "p95": percentile(values, .95),
            "mean": round(mean(values), 3)}


def compare(baseline, probes, root=PROJECT_ROOT):
    evidence, baseline_rows, chunks = review(baseline, root)
    vector = evidence["modes"][0]
    schema = evidence["publication"]["schema"]
    baseline_execution = read_json(baseline / "baseline" / schema / vector["report"])["metadata"]["execution"]
    questions = read_json(root / QUESTIONS_PATH)
    prefix = f"probes-{evidence['instance_id']}-{evidence['git_commit']}"
    if probes.name != prefix:
        raise ValueError("Probe directory does not match the verified baseline instance and checkpoint")
    out = {
        "baseline_report_sha256": vector["report_sha256"],
        "publication_sha256": evidence["publication"]["publication_sha256"],
        "baseline": {"native": at_depth(baseline_rows, 10), "at_3": at_depth(baseline_rows, 3),
                     "latency_ms": vector["latency_ms"]},
        "probes": [],
    }
    for probe in baseline_retrieval_probes():
        top_k, mode = probe["top_k"], probe["mode"]
        name = expected_report_filename(mode, probe["source_cap"], probe["label"])
        execution = {
            **baseline_execution, "mode": mode, "top_k": top_k, "cap": probe["source_cap"],
            "run_label": probe["label"], "embedding_model": expected_embedding_model(mode),
            "benchmark": {**baseline_execution["benchmark"], "retrieval_mode": mode},
        }
        report_path = probes / schema / name
        progress_path = report_path.with_name(f".{report_path.stem}.progress.json")
        result = {"configuration": probe, "status": "report_missing"}
        if progress_path.is_file():
            progress = read_json(progress_path)
            if {k: v for k, v in progress.items() if k != "questions"} != execution:
                raise ValueError(f"Progress identity differs: {probe['label']}")
            validate_rows(progress["questions"], execution, questions, chunks)
            result["validated_progress_count"] = len(progress["questions"])
        if report_path.is_file():
            raw = report_path.read_bytes()
            report = json.loads(raw)
            metadata = report["metadata"]
            rows = report["questions"]
            if (
                metadata["execution"] != execution or metadata["benchmark"] != execution["benchmark"]
                or metadata["retrieval_mode"] != mode
                or metadata["max_chunks_per_source"] != (probe["source_cap"] or None)
                or any(metadata[key] != execution[key] for key in ("git_commit", "question_sha256", "corpus_sha256"))
                or metadata["chunk_count"] != evidence["publication"]["active_chunk_count"]
                or metadata["question_count"] != len(questions) or metadata["k"] != top_k
                or len(rows) != len(questions)
                or (progress_path.is_file() and progress["questions"] != rows)
            ):
                raise ValueError(f"Probe report provenance differs: {probe['label']}")
            validate_rows(rows, execution, questions, chunks)
            metrics = aggregate_metrics([row for row in rows if row["answerable"]])
            latency = latency_summary([row["latency_ms"] for row in rows])
            if metrics != report["summary"]["answerable"] or latency != report["summary"]["latency_ms"]:
                raise ValueError(f"Probe summary mismatch: {probe['label']}")
            result.update(
                status="verified", sha256=hashlib.sha256(raw).hexdigest(),
                native=at_depth(rows, top_k), baseline_at_same_depth=at_depth(baseline_rows, top_k),
                at_3=at_depth(rows, 3), latency_ms=latency,
                q040_latency_ms=next(row["latency_ms"] for row in rows if row["id"] == "q040"),
            )
            if probe["label"] == "baseline_sourcecap_none":
                result["latency_ms_excluding_q040"] = latency_summary(
                    [row["latency_ms"] for row in rows if row["id"] != "q040"]
                )
        out["probes"].append(result)
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("probes", type=Path)
    args = parser.parse_args()
    print(json.dumps(compare(args.baseline, args.probes), indent=2))


if __name__ == "__main__":
    main()
