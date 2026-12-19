"""Verify saved baseline results and prepare a provider-free answer review."""

import argparse
import hashlib
import json
import re
from statistics import mean
from pathlib import Path

from evaluation.benchmark_corpus import PROJECT_ROOT, QUESTIONS_PATH, load_frozen_corpus
from evaluation.benchmark_reports import validate_report_comparison
from evaluation.benchmark_routing import BenchmarkRoute
from evaluation.run_eval import (
    aggregate_metrics, expected_report_filename, normalize_path, percentile,
    score_question, validate_checkpoint,
)


MODES = ("vector", "keyword", "hybrid")
BASELINE_COMMIT = "2fc9e29d82730a95f5d240c7bdc406428e80e1b2"
HEX_DIGEST = re.compile(r"[0-9a-f]{64}")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def check_evidence(row, chunks):
    chunk = chunks.get(row["chunk_id"])
    fields = ("source_path", "doc_type", "repo", "heading_path", "symbol", "start_line", "end_line")
    if chunk is None or any(row[field] != chunk[field] for field in fields):
        raise ValueError("Retrieved chunk does not match the frozen corpus")
    return chunk


def review(results, root=PROJECT_ROOT):
    summary = read_json(results / "baseline-summary.json")
    verified = read_json(results / "publication-verification.json")
    published = read_json(results / "publication.json")
    route = BenchmarkRoute(verified["schema"], summary["publication_sha256"])
    binding = (results / "approved-plan.sha256").read_text(encoding="ascii").strip()
    if (
        not HEX_DIGEST.fullmatch(binding)
        or binding != summary["approved_plan_sha256"]
        or not re.fullmatch(r"eih-eval-[0-9a-f]{12}", summary["instance_id"])
        or [row["mode"] for row in summary["modes"]] != list(MODES)
        or published != {
            "approved_plan_sha256": binding, "independent_embeddings_verified": True,
            "publication_sha256": route.publication_sha256, "schema": route.schema, "status": "published",
        }
        or verified != {
            **route.provenance(None), "integrity": "independently_verified",
            "document_count": 44, "active_chunk_count": 641, "backup_chunk_count": 641,
            "required_sources": 28,
        }
    ):
        raise ValueError("Baseline publication evidence is inconsistent")
    corpus, _, chunks = load_frozen_corpus(root)
    if corpus.corpus_sha256 != verified["corpus_sha256"]:
        raise ValueError("Local corpus differs from the saved baseline")
    chunk_index = {chunk["chunk_id"]: chunk for chunk in chunks}
    questions = read_json(root / QUESTIONS_PATH)
    evidence = {
        "format_version": 1, "git_commit": BASELINE_COMMIT,
        "approved_plan_sha256": binding, "instance_id": summary["instance_id"],
        "publication": verified, "question_count": len(questions),
        "settings": {"top_k": 10, "source_cap": 2, "hybrid_keyword_mode": "legacy", "rrf_k": 60},
        "modes": [],
    }
    reports = []
    for source in summary["modes"]:
        mode = source["mode"]
        name = expected_report_filename(mode, 2, "isolated_baseline")
        raw = (results / "baseline" / route.schema / name).read_bytes()
        sha256 = hashlib.sha256(raw).hexdigest()
        if sha256 != (results / f"{mode}.completed").read_text(encoding="ascii").strip().lower():
            raise ValueError(f"Saved {mode} report differs from its completion receipt")
        report = json.loads(raw)
        execution = report["metadata"]["execution"]
        valid, _ = validate_checkpoint({**execution, "questions": report["questions"]}, execution, questions)
        if not valid or len(report["questions"]) != len(questions) or any(
            execution.get(key) != value for key, value in {
                "mode": mode, "git_commit": BASELINE_COMMIT, "top_k": 10, "cap": 2,
                "hybrid_keyword_mode": "legacy", "rrf_k": 60, "variant": None,
                "corrections_sha256": None, "answer_evaluation": False,
            }.items()
        ):
            raise ValueError(f"Saved {mode} report differs from its frozen evaluation settings")
        answerable = []
        for question, saved in zip(questions, report["questions"]):
            for row in saved["retrieved"]:
                check_evidence(row, chunk_index)
            scored = score_question(question, saved["retrieved"], saved["latency_ms"])
            if saved != scored:
                raise ValueError(f"Saved {mode} question metrics failed recomputation")
            if scored["answerable"]:
                answerable.append(scored)
        metrics = aggregate_metrics(answerable)
        misses = [row["id"] for row in answerable if row["first_relevant_rank"] is None]
        latencies = [row["latency_ms"] for row in report["questions"]]
        latency = {"p50": percentile(latencies, .50), "p95": percentile(latencies, .95),
                   "mean": round(mean(latencies), 3)}
        if (
            metrics != source["answerable_metrics"] or misses != source["answerable_misses"]
            or latency != source["latency_ms"] or source["question_count"] != len(questions)
        ):
            raise ValueError(f"Saved {mode} summary differs from its detailed report")
        evidence["modes"].append({
            "mode": mode, "report": name, "report_sha256": sha256,
            "answerable_metrics": metrics, "answerable_misses": misses, "latency_ms": latency,
            "per_question": [
                {
                    "id": row["id"], "first_relevant_rank": row["first_relevant_rank"],
                    "source_recall_at_5": row["source_recall_at_5"],
                    "source_recall_at_10": row["source_recall_at_10"],
                    "missing_expected_sources_at_10": sorted(
                        {normalize_path(path) for path in row["expected_sources"]}
                        - {normalize_path(hit["source_path"]) for hit in row["retrieved"]}
                    ),
                }
                for row in answerable
            ],
        })
        reports.append(report)
    validate_report_comparison(reports, experimental_fields=("mode", "embedding_model"))
    return evidence, reports[0]["questions"], chunk_index


def manual_packets(rows, chunks):
    prompts, rubric = [], []
    for row in rows:
        passages = []
        for item in row["retrieved"]:
            chunk = check_evidence(item, chunks)
            passages.append({
                "citation": item["rank"],
                **{field: chunk[field] for field in ("source_path", "start_line", "end_line", "text")},
            })
        prompts.append({
            "id": row["id"], "question": row["question"], "passages": passages,
            "answer": "", "abstain": None,
        })
        rubric.append({
            **{field: row[field] for field in ("id", "answerable", "expected_sources", "reference_answer")},
            "correctness": None, "grounding": None, "citations": None, "abstention": None,
        })
    return prompts, rubric


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("results", type=Path)
    parser.add_argument("--manual-output", type=Path)
    args = parser.parse_args()
    evidence, questions, chunks = review(args.results)
    if args.manual_output is not None:
        destination = args.manual_output.resolve()
        if destination.is_relative_to(PROJECT_ROOT.resolve()):
            parser.error("Manual review files must be outside the checkout")
        prompts, rubric = manual_packets(questions, chunks)
        destination.mkdir()
        vector_hash = evidence["modes"][0]["report_sha256"]
        for name, rows in (("author.json", prompts), ("reviewer.json", rubric)):
            record = {"vector_report_sha256": vector_hash, "questions": rows}
            (destination / name).write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(evidence, indent=2))


if __name__ == "__main__":
    main()
