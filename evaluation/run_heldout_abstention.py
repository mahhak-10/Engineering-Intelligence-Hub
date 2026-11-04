"""Single-pass validation of frozen Day 9 similarity thresholds."""
import argparse
import hashlib
import json
import os
import statistics
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from backend.embedding_client import EmbeddingClient
from backend.main import ABSTENTION_THRESHOLDS
from backend.retrieval import search_chunks

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "evaluation/heldout_abstention_v0.1.json"
CHUNKS = ROOT / "data/chunks.jsonl"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--modes", nargs="+", choices=("vector", "hybrid"), default=("vector", "hybrid"))
    parser.add_argument("--top-k", type=int, default=10)
    args = parser.parse_args()
    question_doc = json.loads(DATA.read_text(encoding="utf-8"))
    questions = question_doc["questions"]
    if len(questions) != 30 or sum(q["answerable"] for q in questions) != 20:
        raise ValueError("Held-out set must remain 30 questions with 20 answerable")
    chunk_count = sum(bool(line.strip()) for line in CHUNKS.open(encoding="utf-8"))
    client = EmbeddingClient()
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
                rows.append({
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
                })
                print(f"{mode} {question['id']} score={score} threshold_pass={passed}", flush=True)

            positives = [r for r in rows if r["answerable"]]
            negatives = [r for r in rows if not r["answerable"]]
            accepted_positive = sum(r["threshold_pass"] for r in positives)
            false_answers = sum(r["threshold_pass"] for r in negatives)
            summary = {
                "answerable_count": len(positives),
                "unanswerable_count": len(negatives),
                "answerable_passed_threshold": accepted_positive,
                "answerable_abstained": len(positives) - accepted_positive,
                "unanswerable_false_answers": false_answers,
                "unanswerable_correctly_abstained": len(negatives) - false_answers,
                "answerable_coverage": accepted_positive / len(positives),
                "unanswerable_false_answer_rate": false_answers / len(negatives),
                "mean_latency_ms": round(statistics.mean(latencies), 3),
                "p50_latency_ms": round(statistics.median(latencies), 3),
            }
            try:
                commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
            except Exception:
                commit = "unknown"
            report = {
                "created_at_utc": datetime.now(timezone.utc).isoformat(),
                "git_commit": commit,
                "evaluation_file": str(DATA.relative_to(ROOT)),
                "evaluation_sha256": hashlib.sha256(DATA.read_bytes()).hexdigest(),
                "frozen_questions_file": "evaluation/questions.json",
                "threshold_policy": "Frozen Day 9 top1 similarity threshold; no recalibration on this set",
                "mode": mode,
                "top_k": args.top_k,
                "threshold": threshold,
                "embedding_model": client.model_name,
                "llm_provider": llm_provider,
                "llm_model": llm_model,
                "chunk_count": chunk_count,
                "config": {"mode": mode, "top_k": args.top_k, "max_chunks_per_source": 2, "threshold": threshold, "llm_provider": llm_provider, "llm_model": llm_model},
                "summary": summary,
                "signals": {
                    "threshold": summary,
                    "model_insufficient_evidence": None,
                    "combined": None,
                    "model_signal_note": "Not run: no LLM API key is configured. Chat unit tests cover the model signal and threshold-or-model combination.",
                },
                "questions": rows,
                "uncertainty_note": "Held-out sample contains only 10 unanswerable examples; rates have high sampling uncertainty. Threshold acceptance means the model may answer, not that a correct answer was generated.",
            }
            output = args.output_dir / f"heldout_abstention_{mode}.json"
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
            print("SUMMARY", mode, json.dumps(summary), "OUTPUT", output)
    finally:
        client.cache.close()


if __name__ == "__main__":
    main()
