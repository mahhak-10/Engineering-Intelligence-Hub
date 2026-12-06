"""Evaluate chunk-level relevance for a manually audited question slice."""

import argparse
import json
import math
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path

from evaluation.staging import (
    add_staging_argument,
    configure_staging_database,
)

from backend.embedding_client import EmbeddingClient
from backend.retrieval import search_chunks


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_JUDGMENTS_FILE = ROOT / "evaluation" / "reviews" / "chunk_judgments_v0.1.json"
QUESTIONS_FILE = ROOT / "evaluation" / "questions.json"
DEFAULT_OUTPUT_DIR = ROOT / "evaluation" / "results" / "chunk_audit_v0.1"
K_VALUES = (1, 5, 10)


def dcg(grades):
    return sum((2**grade - 1) / math.log2(rank + 1) for rank, grade in enumerate(grades, 1))


def score_question(judgment, results):
    labels = judgment["relevance"]
    unjudged = {result["chunk_id"] for result in results} - set(labels)
    if unjudged:
        raise ValueError(
            f"Unjudged retrieved chunks for {judgment['id']}: {sorted(unjudged)}"
        )
    if any(grade not in (0, 1, 2) for grade in labels.values()):
        raise ValueError(f"Invalid relevance grade for {judgment['id']}")
    grades = [labels.get(result["chunk_id"], 0) for result in results]
    relevant_ids = {chunk_id for chunk_id, grade in labels.items() if grade > 0}
    ideal = sorted(labels.values(), reverse=True)[: len(results)]
    first_relevant = next((rank for rank, grade in enumerate(grades, 1) if grade > 0), None)

    top_results = []
    for rank, (result, grade) in enumerate(zip(results, grades), 1):
        row = {
            "rank": rank,
            "chunk_id": result.get("chunk_id"),
            "relevance_grade": grade,
            "source_path": result.get("source_path"),
            "heading_path": result.get("heading_path"),
            "symbol": result.get("symbol"),
            "similarity": float(result["similarity"]),
            "excerpt": result.get("text", "")[:500],
        }
        for key in ("hybrid_score", "vector_rank", "text_rank"):
            if key in result:
                row[key] = result[key]
        top_results.append(row)

    output = {
        "id": judgment["id"],
        "question": judgment["question"],
        "notes": judgment["notes"],
        "relevant_chunk_count": len(relevant_ids),
        "first_relevant_rank": first_relevant,
        "reciprocal_rank": (1 / first_relevant) if first_relevant else 0.0,
        "dcg_at_10": dcg(grades[:10]),
        "ideal_dcg_at_10": dcg(ideal),
        "ndcg_at_10": dcg(grades[:10]) / dcg(ideal) if dcg(ideal) else 0.0,
        "direct_hit_at_10": int(any(grade == 2 for grade in grades[:10])),
        "relevant_chunk_recall_at_10": len(relevant_ids.intersection(r["chunk_id"] for r in results[:10])) / len(relevant_ids) if relevant_ids else 0.0,
        "retrieved": top_results,
    }
    for k in K_VALUES:
        output[f"hit_at_{k}"] = int(any(grade > 0 for grade in grades[:k]))
        output[f"direct_hit_at_{k}"] = int(any(grade == 2 for grade in grades[:k]))
    return output


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("vector", "hybrid"), required=True)
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--judgments-file", type=Path, default=DEFAULT_JUDGMENTS_FILE)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--collect-all-answerable", action="store_true")
    parser.add_argument("--candidate-file", type=Path)
    add_staging_argument(parser)
    args = parser.parse_args()
    if args.staging:
        configure_staging_database()

    judgments_doc = None
    if not args.collect_all_answerable:
        judgments_doc = json.loads(args.judgments_file.read_text(encoding="utf-8"))
        judgments = judgments_doc["judgments"]
    frozen_questions = {q["id"]: q for q in json.loads(QUESTIONS_FILE.read_text(encoding="utf-8"))}
    if args.collect_all_answerable:
        judgments = [
            {
                "id": question["id"],
                "question": question["question"],
                "answerable": question["answerable"],
                "notes": "Candidate collection only; relevance remains unjudged.",
                "relevance": {},
            }
            for question in frozen_questions.values()
            if question["answerable"]
        ]
    chunk_rows = [json.loads(line) for line in (ROOT / "data" / "chunks.jsonl").open(encoding="utf-8")]
    known_ids = {chunk["chunk_id"] for chunk in chunk_rows}

    for judgment in judgments:
        if judgment["id"] not in frozen_questions:
            raise ValueError(f"Unknown question id: {judgment['id']}")
        if frozen_questions[judgment["id"]]["question"] != judgment["question"]:
            raise ValueError(f"Question text differs from frozen benchmark: {judgment['id']}")
        absent = set(judgment["relevance"]) - known_ids
        if not args.collect_all_answerable and absent:
            raise ValueError(f"Judged chunk IDs missing from current corpus for {judgment['id']}: {sorted(absent)}")

    collected = None
    if args.candidate_file:
        collected = json.loads(args.candidate_file.read_text(encoding="utf-8"))
        if collected.get("mode") != args.mode:
            raise ValueError(
                f"Candidate mode {collected.get('mode')} does not match requested mode {args.mode}"
            )
        collected_by_id = {row["id"]: row for row in collected["questions"]}
        absent_questions = {row["id"] for row in judgments} - set(collected_by_id)
        if absent_questions:
            raise ValueError(f"Candidate file is missing questions: {sorted(absent_questions)}")
        client = None
    else:
        client = EmbeddingClient()
    rows = []
    latencies = []
    for judgment in judgments:
        if collected is not None:
            candidate_row = collected_by_id[judgment["id"]]
            results = [
                {**item, "text": item.get("excerpt", "")}
                for item in candidate_row["retrieved"]
            ]
            latencies.append(candidate_row.get("latency_ms", 0.0))
        else:
            start = time.perf_counter()
            results = search_chunks(judgment["question"], args.limit, client, mode=args.mode)
            latencies.append((time.perf_counter() - start) * 1000)
        if args.collect_all_answerable:
            rows.append({
                "id": judgment["id"],
                "question": judgment["question"],
                "answerable": judgment["answerable"],
                "latency_ms": round(latencies[-1], 3),
                "retrieved": [
                    {
                        "rank": rank,
                        "chunk_id": result.get("chunk_id"),
                        "source_path": result.get("source_path"),
                        "heading_path": result.get("heading_path"),
                        "symbol": result.get("symbol"),
                        "similarity": float(result["similarity"]),
                        "excerpt": result.get("text", "")[:700],
                    }
                    for rank, result in enumerate(results, 1)
                ],
            })
            print(f"{judgment['id']}: collected {len(results)} candidates", flush=True)
        else:
            rows.append(score_question(judgment, results))
            print(f"{judgment['id']}: first relevant={rows[-1]['first_relevant_rank']}, nDCG@10={rows[-1]['ndcg_at_10']:.3f}", flush=True)

    if args.collect_all_answerable:
        metrics = {"question_count": len(rows), "mean_latency_ms": round(statistics.mean(latencies), 3)}
    else:
        scored = [row for row in rows if frozen_questions[row["id"]]["answerable"]]
        metrics = {
            "answerable_question_count": len(scored),
            "mean_latency_ms": round(statistics.mean(latencies), 3),
        }
        for k in K_VALUES:
            metrics[f"hit_at_{k}"] = round(statistics.mean(row[f"hit_at_{k}"] for row in scored), 4)
            metrics[f"direct_hit_at_{k}"] = round(statistics.mean(row[f"direct_hit_at_{k}"] for row in scored), 4)
        metrics["mrr"] = round(statistics.mean(row["reciprocal_rank"] for row in scored), 4)
        metrics["ndcg_at_10"] = round(statistics.mean(row["ndcg_at_10"] for row in scored), 4)
        metrics["relevant_chunk_recall_at_10"] = round(statistics.mean(row["relevant_chunk_recall_at_10"] for row in scored), 4)

    output = {
        "evaluation": "candidate_collection" if args.collect_all_answerable else judgments_doc["version"],
        "created_at": datetime.now(timezone.utc).isoformat(),
        "mode": args.mode,
        "limit": args.limit,
        "judgments_file": None if args.collect_all_answerable else str(args.judgments_file.resolve().relative_to(ROOT)).replace("\\", "/"),
        "frozen_questions_file": str(QUESTIONS_FILE.relative_to(ROOT)).replace("\\", "/"),
        "questions": rows,
        "metrics": metrics,
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    path = args.output_dir / (f"candidates_{args.mode}.json" if args.collect_all_answerable else f"{args.mode}.json")
    path.write_text(json.dumps(output, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"path": str(path), "metrics": metrics}, indent=2))


if __name__ == "__main__":
    main()
