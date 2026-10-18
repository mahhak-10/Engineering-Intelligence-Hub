"""Isolated q014 fixed-candidate transport evidence rerank experiment."""
import hashlib
import json
import re
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.db import get_connection
from backend.embedding_client import EmbeddingClient
from backend.retrieval import HYBRID_SEARCH_SQL, RRF_K, build_keyword_query, diversify_sources

QID = "q014"
OUT = ROOT / "evaluation/results/day9_q014"
JUDGMENTS = ROOT / "evaluation/reviews/chunk_judgments_v0.2_cap2_validated.json"
DIRECT = re.compile(r"\b(AxiosError\.from|onAdapterRejection|RequestException|ConnectionError|HTTPAdapter\.send)\b")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def score(rows, labels):
    known = [(rank, labels[r["chunk_id"]]) for rank, r in enumerate(rows, 1) if r["chunk_id"] in labels]
    first_relevant = next((rank for rank, grade in known if grade > 0), None)
    first_direct = next((rank for rank, grade in known if grade == 2), None)
    return {
        "top10_judged_count": sum(r["chunk_id"] in labels for r in rows[:10]),
        "first_judged_relevant_rank": first_relevant,
        "first_judged_direct_rank": first_direct,
        "judged_positive_reciprocal_rank": 1 / first_relevant if first_relevant else 0,
        "judged_direct_reciprocal_rank": 1 / first_direct if first_direct else 0,
    }


def main():
    judgment_doc = json.loads(JUDGMENTS.read_text(encoding="utf-8"))
    judgment = next(x for x in judgment_doc["judgments"] if x["id"] == QID)
    labels = judgment["relevance"]
    query = judgment["question"]
    client = EmbeddingClient()
    embedding = json.dumps(client.embed([query])[0])
    keywords = build_keyword_query(query)
    count = 100  # fixed, shared SQL candidate pool; baseline/experiment differ only by rerank order
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(HYBRID_SEARCH_SQL, (embedding, embedding, count, keywords, keywords, keywords, count, RRF_K, embedding, count))
        columns = [d[0] for d in cur.description]
        raw = [dict(zip(columns, row)) for row in cur.fetchall()]
    finally:
        conn.close()
    for r in raw:
        r["similarity"] = float(r["similarity"])
        r["hybrid_score"] = float(r["hybrid_score"])
    baseline = diversify_sources([dict(r) for r in raw], 10)
    # One targeted ranking change: prioritize candidates that explicitly describe
    # exception construction/mapping/propagation, keeping hybrid order as tie-break.
    reranked = sorted(raw, key=lambda r: (bool(DIRECT.search(r.get("text") or "")), r["hybrid_score"]), reverse=True)
    experiment = diversify_sources([dict(r) for r in reranked], 10)
    OUT.mkdir(parents=True, exist_ok=True)
    artifact = {
        "experiment": "day9-q014-explicit-transport-exception-evidence-rerank",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "git_commit": __import__("subprocess").check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "question_id": QID,
        "question": query,
        "retrieval_mode": "hybrid",
        "candidate_pool_size": len(raw),
        "source_cap": 2,
        "judgments_file": str(JUDGMENTS.relative_to(ROOT)),
        "judgments_sha256": sha(JUDGMENTS),
        "corpus_sha256": sha(ROOT / "data/chunks.jsonl"),
        "rerank_rule": "Stable priority tier for explicit AxiosError.from, onAdapterRejection, RequestException, ConnectionError, or HTTPAdapter.send evidence; hybrid score breaks ties.",
        "caveat": "Single-question, targeted diagnostic. Unjudged chunks are not treated as non-relevant; qrels were created from earlier pooled top-10 results, so judged coverage is reported.",
        "baseline": {"metrics": score(baseline, labels), "top10": [{"rank": i, "chunk_id": r["chunk_id"], "grade": labels.get(r["chunk_id"]), "source_path": r["source_path"], "symbol": r["symbol"], "hybrid_score": r["hybrid_score"], "excerpt": r["text"][:450]} for i, r in enumerate(baseline, 1)]},
        "experiment_result": {"metrics": score(experiment, labels), "top10": [{"rank": i, "chunk_id": r["chunk_id"], "grade": labels.get(r["chunk_id"]), "source_path": r["source_path"], "symbol": r["symbol"], "hybrid_score": r["hybrid_score"], "excerpt": r["text"][:450]} for i, r in enumerate(experiment, 1)]},
        "pool_judged_count": sum(r["chunk_id"] in labels for r in raw),
        "pool_count": len(raw),
    }
    path = OUT / "q014_transport_rerank.json"
    path.write_text(json.dumps(artifact, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(path)
    print(json.dumps({"baseline": artifact["baseline"]["metrics"], "experiment": artifact["experiment_result"]["metrics"], "pool_judged": artifact["pool_judged_count"], "pool": len(raw)}, indent=2))


if __name__ == "__main__":
    main()
