"""Run the held-out threshold, model, and combined abstention signals once."""
import argparse
import hashlib
import json
import os
import statistics
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from evaluation.staging import (
    add_staging_argument,
    configure_staging_database,
    require_provider_budget_controls,
    validate_llm_provider_config,
)

from backend.embedding_client import EmbeddingClient
from backend.main import ABSTENTION_THRESHOLDS
from backend.chat import OpenAICompatibleClient, generate_answer, guarded_answer, prepare_context
from backend.retrieval import search_chunks
from evaluation.provenance import require_clean_tree

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "evaluation/heldout_abstention_v0.2.json"
CHUNKS = ROOT / "data/chunks.jsonl"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--modes", nargs="+", choices=("vector", "hybrid"), default=("vector", "hybrid"))
    parser.add_argument("--top-k", type=int, default=10)
    parser.add_argument("--questions-file", type=Path, default=DATA)
    parser.add_argument("--include-model", action="store_true")
    add_staging_argument(parser)
    args = parser.parse_args()
    require_clean_tree(ROOT)
    data_path = args.questions_file
    question_doc = json.loads(data_path.read_text(encoding="utf-8"))
    questions = question_doc["questions"]
    if args.staging:
        configure_staging_database()
        if args.include_model:
            validate_llm_provider_config(os.environ)
            require_provider_budget_controls(4 * len(questions))
    answerable_count = sum(q["answerable"] for q in questions)
    unanswerable_count = len(questions) - answerable_count
    if unanswerable_count < 12:
        raise ValueError("Held-out set must contain at least 12 reviewed unanswerable questions")
    chunk_count = sum(bool(line.strip()) for line in CHUNKS.open(encoding="utf-8"))
    client = EmbeddingClient()
    llm_client = OpenAICompatibleClient() if args.include_model else None
    llm_provider = urlparse(os.getenv("LLM_BASE_URL", "https://api.openai.com/v1")).hostname or "unknown"
    llm_model = os.getenv("LLM_MODEL", "gpt-4o-mini")
    try:
        for mode in args.modes:
            threshold = ABSTENTION_THRESHOLDS[mode]
            rows = []
            latencies = []
            for question in questions:
                start = datetime.now(timezone.utc)
                hits = search_chunks(question["question"], args.top_k, client, mode=mode)
                elapsed = (datetime.now(timezone.utc) - start).total_seconds() * 1000
                latencies.append(elapsed)
                score = float(hits[0]["similarity"]) if hits else None
                passed = score is not None and score >= threshold
                row = {
                    "id": question["id"],
                    "answerable": question["answerable"],
                    "reference_sources": question["expected_sources"],
                    "top1_score": score,
                    "threshold_pass": passed,
                    "top_results": [{
                        "rank": rank,
                        "chunk_id": hit["chunk_id"],
                        "source_path": hit["source_path"],
                        "score": float(hit["similarity"]),
                    } for rank, hit in enumerate(hits, 1)],
                    "model_insufficient_evidence": None,
                    "combined_accept": None,
                }
                if llm_client is not None:
                    context_rows, _ = prepare_context(hits)
                    model_answer = generate_answer(llm_client, question["question"], context_rows)
                    model_answer = guarded_answer(model_answer, len(context_rows))
                    row["model_insufficient_evidence"] = model_answer.insufficient_evidence
                    row["model_citations"] = model_answer.citations
                    row["combined_accept"] = passed and not model_answer.insufficient_evidence
                rows.append(row)
                print(
                    f"{mode} {question['id']} score={score} threshold_pass={passed} "
                    f"model_abstain={row['model_insufficient_evidence']}",
                    flush=True,
                )

            positives = [r for r in rows if r["answerable"]]
            negatives = [r for r in rows if not r["answerable"]]
            def decision_metrics(field, accepted):
                positive_accepts = sum(accepted(row) for row in positives)
                negative_accepts = sum(accepted(row) for row in negatives)
                return {
                    "signal": field,
                    "answerable_count": len(positives),
                    "unanswerable_count": len(negatives),
                    "answerable_answers": positive_accepts,
                    "answerable_over_refusals": len(positives) - positive_accepts,
                    "unanswerable_false_answers": negative_accepts,
                    "unanswerable_correct_abstentions": len(negatives) - negative_accepts,
                    "answerable_coverage": positive_accepts / len(positives),
                    "unanswerable_false_answer_rate": negative_accepts / len(negatives),
                }
            signals = {
                "threshold": decision_metrics("threshold", lambda row: row["threshold_pass"]),
                "model_flag": (
                    decision_metrics("model_flag", lambda row: not row["model_insufficient_evidence"])
                    if llm_client is not None else None
                ),
                "combined": (
                    decision_metrics("threshold_and_model", lambda row: row["combined_accept"])
                    if llm_client is not None else None
                ),
            }
            summary = {
                **signals["threshold"],
                "mean_retrieval_latency_ms": round(statistics.mean(latencies), 3),
                "p50_retrieval_latency_ms": round(statistics.median(latencies), 3),
            }
            commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
            report = {
                "created_at_utc": datetime.now(timezone.utc).isoformat(),
                "git_commit": commit,
                "evaluation_file": str(data_path.relative_to(ROOT)),
                "evaluation_sha256": hashlib.sha256(data_path.read_bytes()).hexdigest(),
                "frozen_questions_file": "evaluation/questions.json",
                "threshold_policy": "Frozen Day 9 top1 similarity threshold; no recalibration on this set",
                "mode": mode,
                "top_k": args.top_k,
                "threshold": threshold,
                "embedding_model": client.model_name,
                "llm_provider": llm_provider,
                "llm_model": llm_model,
                "chunk_count": chunk_count,
                "config": {"mode": mode, "top_k": args.top_k, "max_chunks_per_source": 2, "threshold": threshold, "llm_provider": llm_provider, "llm_model": llm_model, "model_signal_enabled": args.include_model},
                "summary": summary,
                "signals": signals,
                "questions": rows,
                "uncertainty_note": f"Held-out sample has {len(negatives)} unanswerable questions; rates remain sample-sensitive. An accepted threshold/model decision is not proof of a correct generated answer.",
            }
            output = args.output_dir / f"heldout_abstention_{question_doc['version']}_{mode}.json"
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
            print("SUMMARY", mode, json.dumps(summary), "OUTPUT", output)
    finally:
        client.cache.close()


if __name__ == "__main__":
    main()
