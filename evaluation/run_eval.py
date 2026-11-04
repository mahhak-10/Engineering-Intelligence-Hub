
import argparse
import hashlib
import json
import math
import os
import statistics
import subprocess
import time
import re
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from backend.embedding_client import EmbeddingClient
from backend.retrieval import search_chunks
import backend.retrieval as retrieval
from evaluation.provenance import require_clean_tree


ROOT = Path(__file__).resolve().parents[1]
QUESTIONS_FILE = ROOT / "evaluation" / "questions.json"
RESULTS_DIR = ROOT / "evaluation" / "results"

K = 10
METRIC_KS = (1, 3, 5, 10)


def git_commit():
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=ROOT,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except Exception:
        return "unknown"


def normalize_path(path):
    return str(path or "").replace("\\", "/").strip().lower()


def source_type(path):
    parts = normalize_path(path).split("/")

    if "issues" in parts:
        return "issue"
    if "incidents" in parts or "incident" in parts:
        return "incident"
    if "code" in parts:
        return "code"
    if "docs" in parts or "documentation" in parts:
        return "doc"

    return "unknown"


def source_repo(path):
    parts = normalize_path(path).split("/")

    for part in parts:
        if part.endswith("_corpus"):
            return part.removesuffix("_corpus")

    if "issues" in parts:
        index = parts.index("issues")
        if index + 1 < len(parts):
            return parts[index + 1]

    return "unknown"


def percentile(values, p):
    if not values:
        return None

    values = sorted(values)
    position = (len(values) - 1) * p
    lower = math.floor(position)
    upper = math.ceil(position)

    if lower == upper:
        return round(values[lower], 4)

    result = values[lower] * (upper - position)
    result += values[upper] * (position - lower)

    return round(result, 4)


def score_question(question, results, latency_ms, expected_sources_override=None):
    expected_sources = (
        expected_sources_override
        if expected_sources_override is not None
        else question.get("expected_sources", [])
    )
    expected = {
        normalize_path(path)
        for path in expected_sources
    }

    retrieved_paths = [
        normalize_path(result.get("source_path"))
        for result in results
    ]

    first_relevant_rank = next(
        (
            rank
            for rank, path in enumerate(retrieved_paths, start=1)
            if path in expected
        ),
        None,
    )

    hits = {
        f"hit_at_{k}": int(
            any(path in expected for path in retrieved_paths[:k])
        )
        for k in METRIC_KS
    }

    retrieved_at_5 = set(retrieved_paths[:5])
    retrieved_at_10 = set(retrieved_paths[:10])

    source_recall_at_5 = (
        len(expected & retrieved_at_5) / len(expected)
        if expected
        else None
    )

    source_recall_at_10 = (
        len(expected & retrieved_at_10) / len(expected)
        if expected
        else None
    )

    top_results = []

    for rank, result in enumerate(results, start=1):
        item = {
            "rank": rank,
            "chunk_id": result.get("chunk_id"),
            "source_path": result.get("source_path"),
            "doc_type": result.get("doc_type"),
            "repo": result.get("repo"),
            "heading_path": result.get("heading_path"),
            "symbol": result.get("symbol"),
            "start_line": result.get("start_line"),
            "end_line": result.get("end_line"),
            "similarity": float(result["similarity"]),
            "relevant_source": (
                normalize_path(result.get("source_path")) in expected
            ),
        }

        # Hybrid retrieval also exposes its fusion and ranking scores.
        if "hybrid_score" in result:
            item["hybrid_score"] = float(result["hybrid_score"])
            item["vector_rank"] = result.get("vector_rank")
            item["text_rank"] = result.get("text_rank")

        top_results.append(item)

    top1_score = (
        float(results[0]["similarity"])
        if results
        else None
    )

    return {
        "id": question["id"],
        "question": question["question"],
        "type": question["type"],
        "answerable": question["answerable"],
        "expected_sources": expected_sources,
        "reference_answer": question.get("reference_answer"),
        "top1_score": top1_score,
        "first_relevant_rank": first_relevant_rank,
        "reciprocal_rank": (
            1.0 / first_relevant_rank
            if first_relevant_rank is not None
            else 0.0
        ),
        **hits,
        "source_recall_at_5": source_recall_at_5,
        "source_recall_at_10": source_recall_at_10,
        "latency_ms": round(latency_ms, 3),
        "retrieved": top_results,
    }


def aggregate_metrics(items):
    if not items:
        return {"count": 0}

    output = {"count": len(items)}

    for k in METRIC_KS:
        key = f"hit_at_{k}"
        output[key] = round(
            sum(item[key] for item in items) / len(items),
            4,
        )

    output["mrr"] = round(
        sum(item["reciprocal_rank"] for item in items) / len(items),
        4,
    )

    for k in (5, 10):
        key = f"source_recall_at_{k}"
        recalls = [
            item[key]
            for item in items
            if item[key] is not None
        ]

        output[key] = (
            round(sum(recalls) / len(recalls), 4)
            if recalls
            else None
        )

    # Evaluate complete source coverage for questions requiring
    # more than one distinct expected source.
    multi_source_items = [
        item
        for item in items
        if len({
            normalize_path(path)
            for path in item["expected_sources"]
        }) > 1
    ]

    output["multi_source_question_count"] = len(multi_source_items)

    for k in (5, 10):
        successes = []

        for item in multi_source_items:
            expected = {
                normalize_path(path)
                for path in item["expected_sources"]
            }

            retrieved = {
                normalize_path(result.get("source_path"))
                for result in item["retrieved"][:k]
            }

            successes.append(expected.issubset(retrieved))

        output[f"all_expected_sources_at_{k}"] = (
            round(
                sum(successes) / len(successes),
                4,
            )
            if successes
            else None
        )

    return output


def breakdown(items, key_function):
    groups = defaultdict(list)

    for item in items:
        for key in key_function(item):
            groups[key].append(item)

    return {
        key: aggregate_metrics(group)
        for key, group in sorted(groups.items())
    }


def main():
    parser = argparse.ArgumentParser(
        description="Evaluate Engineering Intelligence Hub retrieval."
    )

    parser.add_argument(
        "--mode",
        choices=["vector", "hybrid", *sorted(retrieval.KEYWORD_MODES)],
        default="vector",
        help="Retrieval mode to evaluate.",
    )
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--max-chunks-per-source", type=int)
    parser.add_argument("--hybrid-keyword-mode", choices=sorted(retrieval.HYBRID_KEYWORD_MODES), default="legacy")
    parser.add_argument("--vector-weight", type=float, default=1.0)
    parser.add_argument("--keyword-weight", type=float, default=1.0)
    parser.add_argument("--rrf-k", type=int, choices=(20, 60), default=None)
    parser.add_argument("--schema")
    parser.add_argument("--top-k", type=int, default=10)
    parser.add_argument("--chunks-file", type=Path, default=ROOT / "data" / "chunks.jsonl")
    parser.add_argument("--corrections", type=Path)
    parser.add_argument("--run-label", default="")
    parser.add_argument("--hybrid-label")
    parser.add_argument("--chunk-config", type=Path)

    args = parser.parse_args()
    require_clean_tree(ROOT)
    mode = args.mode
    if args.top_k < 1:
        raise ValueError("top_k must be positive")
    if args.run_label and not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", args.run_label):
        raise ValueError("run_label may contain only letters, digits, underscore, and hyphen")
    K = args.top_k
    if args.max_chunks_per_source is not None:
        if args.max_chunks_per_source < 0:
            raise ValueError("max_chunks_per_source cannot be negative")
        retrieval.MAX_CHUNKS_PER_SOURCE = args.max_chunks_per_source
    if args.output_dir is not None:
        RESULTS_DIR = args.output_dir

    with QUESTIONS_FILE.open("r", encoding="utf-8") as file:
        questions = json.load(file)

    if len(questions) != 45:
        raise ValueError(
            f"Expected the frozen 45-question set; found {len(questions)}."
        )

    corpus_path = args.chunks_file
    with corpus_path.open("r", encoding="utf-8") as corpus_stream:
        chunk_count = sum(1 for line in corpus_stream if line.strip())
    corpus_sha256 = hashlib.sha256(corpus_path.read_bytes()).hexdigest()

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)

    client = None if mode in retrieval.KEYWORD_MODES else EmbeddingClient()
    scored = []

    cap = retrieval.MAX_CHUNKS_PER_SOURCE
    checkpoint_path = RESULTS_DIR / f".{mode}_cap{cap}.progress.json"
    chunk_config = (
        json.loads(args.chunk_config.read_text(encoding="utf-8"))
        if args.chunk_config else None
    )
    checkpoint_meta = {
        "mode": mode,
        "cap": cap,
        "git_commit": git_commit(),
        "question_sha256": hashlib.sha256(QUESTIONS_FILE.read_bytes()).hexdigest(),
        "corpus_sha256": corpus_sha256,
        "top_k": K,
        "run_label": args.run_label,
        "embedding_model": getattr(client, "model_name", "none"),
        "hybrid_keyword_mode": args.hybrid_keyword_mode,
        "vector_weight": args.vector_weight,
        "keyword_weight": args.keyword_weight,
        "rrf_k": args.rrf_k,
        "schema": args.schema,
        "top_k": K,
        "corrections_sha256": hashlib.sha256(args.corrections.read_bytes()).hexdigest() if args.corrections else None,
        "chunk_config": chunk_config,
    }
    if checkpoint_path.exists():
        checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8"))
        if all(checkpoint.get(key) == value for key, value in checkpoint_meta.items()):
            scored = checkpoint.get("questions", [])
            if [row["id"] for row in scored] != [
                row["id"] for row in questions[:len(scored)]
            ]:
                scored = []

    try:
        for index, question in enumerate(
            questions[len(scored):], start=len(scored) + 1
        ):
            start = time.perf_counter()
            last_error = None
            for attempt in range(2):
                try:
                    results = search_chunks(
                        question["question"],
                        K,
                        client,
                        mode=mode,
                        hybrid_keyword_mode=args.hybrid_keyword_mode,
                        vector_weight=args.vector_weight,
                        keyword_weight=args.keyword_weight,
                        rrf_k=args.rrf_k,
                        schema_name=args.schema,
                    )
                    last_error = None
                    break
                except Exception as exc:
                    last_error = exc
                    if attempt == 0:
                        print(
                            f"Retrying {question['id']} after retrieval error: {exc}",
                            flush=True,
                        )
            if last_error is not None:
                checkpoint_path.write_text(
                    json.dumps(
                        {**checkpoint_meta, "questions": scored},
                        indent=2,
                    ),
                    encoding="utf-8",
                )
                raise last_error

            latency_ms = (time.perf_counter() - start) * 1000

            scored.append(
                score_question(question, results, latency_ms)
            )
            # Corrected source labels are evaluated from the same retrieval rows.
            if args.corrections:
                correction_doc = json.loads(args.corrections.read_text(encoding="utf-8"))
                correction = correction_doc.get("corrections", {}).get(question["id"])
                scored[-1]["corrected"] = score_question(
                    question, results, latency_ms,
                    correction.get("expected_sources") if correction else None,
                )
            checkpoint_path.write_text(
                json.dumps(
                    {**checkpoint_meta, "questions": scored},
                    indent=2,
                ),
                encoding="utf-8",
            )

            rank = scored[-1]["first_relevant_rank"]
            status = (
                f"rank {rank}"
                if rank is not None
                else "MISS"
            )

            print(
                f"[{index:02d}/{len(questions)}] "
                f"{question['id']} | {status} | "
                f"{latency_ms:.1f} ms"
            )

    finally:
        if client is not None:
            client.cache.close()

    answerable = [
        item for item in scored
        if item["answerable"]
    ]

    unanswerable = [
        item for item in scored
        if not item["answerable"]
    ]

    def repos(item):
        values = {
            source_repo(path)
            for path in item["expected_sources"]
        }
        return values or {"unknown"}

    def source_types(item):
        values = {
            source_type(path)
            for path in item["expected_sources"]
        }
        return values or {"unknown"}

    unanswerable_scores = [
        item["top1_score"]
        for item in unanswerable
        if item["top1_score"] is not None
    ]

    answerable_scores = [
        item["top1_score"]
        for item in answerable
        if item["top1_score"] is not None
    ]

    model_name = (
        getattr(client, "model_name", "BAAI/bge-small-en-v1.5")
        if client is not None
        else "none (PostgreSQL simple full-text search)"
    )
    llm_base_url = os.getenv("LLM_BASE_URL", "https://api.openai.com/v1")
    llm_provider = urlparse(llm_base_url).hostname or "unknown"
    llm_model = os.getenv("LLM_MODEL", "gpt-4o-mini")

    report = {
        "metadata": {
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
            "git_commit": git_commit(),
            "evaluation_file": "evaluation/questions.json",
            "question_count": len(questions),
            "chunk_count": chunk_count,
            "answerable_count": len(answerable),
            "unanswerable_count": len(unanswerable),
            "k": K,
            "embedding_model": model_name,
            "llm_provider": llm_provider,
            "llm_model": llm_model,
            "query_prefix": "off",
            "retrieval_mode": mode,
            "max_chunks_per_source": cap or None,
            "corpus_sha256": corpus_sha256,
            "config": {
                "mode": mode,
                "top_k": K,
                "hybrid_keyword_mode": args.hybrid_keyword_mode if mode == "hybrid" else None,
                "vector_weight": args.vector_weight if mode == "hybrid" else None,
                "keyword_weight": args.keyword_weight if mode == "hybrid" else None,
                "rrf_k": (args.rrf_k or retrieval.RRF_K) if mode == "hybrid" else None,
                "schema": args.schema,
                "run_label": args.run_label or None,
                "chunk_config": chunk_config,
                "llm_provider": llm_provider,
                "llm_model": llm_model,
                "max_chunks_per_source": cap or None,
                "candidate_multiplier": retrieval.CANDIDATE_MULTIPLIER,
            },
            "retrieval": {
                "vector": "PostgreSQL pgvector cosine similarity",
                "hybrid": "Vector + PostgreSQL full-text search using weighted RRF",
                "keyword": "PostgreSQL websearch_to_tsquery(simple) + ts_rank",
                "keyword_or": "PostgreSQL to_tsquery(simple) OR terms + ts_rank_cd",
                "keyword_identifier": "Identifier-focused to_tsquery(simple) + ts_rank_cd",
                "keyword_combined": "Weighted OR and identifier to_tsquery(simple) + ts_rank_cd",
            }.get(mode, mode),
            "corrections_file": str(args.corrections) if args.corrections else None,
            "chunk_settings": (
                "Existing indexed chunks; see data/chunks.jsonl "
                "and manifest for chunking provenance."
            ),
        },
        "summary": {
            "answerable": aggregate_metrics(answerable),
            "unanswerable": {
                "count": len(unanswerable),
                "top1_score_mean": (
                    round(statistics.mean(unanswerable_scores), 4)
                    if unanswerable_scores
                    else None
                ),
                "top1_score_median": (
                    round(statistics.median(unanswerable_scores), 4)
                    if unanswerable_scores
                    else None
                ),
                "top1_score_p50": percentile(unanswerable_scores, 0.50),
                "top1_score_p95": percentile(unanswerable_scores, 0.95),
            },
            "top1_score_comparison": {
                "answerable_mean": (
                    round(statistics.mean(answerable_scores), 4)
                    if answerable_scores
                    else None
                ),
                "unanswerable_mean": (
                    round(statistics.mean(unanswerable_scores), 4)
                    if unanswerable_scores
                    else None
                ),
            },
            "latency_ms": {
                "p50": percentile(
                    [item["latency_ms"] for item in scored],
                    0.50,
                ),
                "p95": percentile(
                    [item["latency_ms"] for item in scored],
                    0.95,
                ),
                "mean": round(
                    statistics.mean(
                        item["latency_ms"] for item in scored
                    ),
                    3,
                ),
            },
        },
        "breakdowns": {
            "by_type": breakdown(
                answerable,
                lambda item: {item["type"]},
            ),
            "by_repo": breakdown(answerable, repos),
            "by_expected_source_type": breakdown(
                answerable,
                source_types,
            ),
        },
        "questions": scored,
    }

    if args.corrections:
        corrected_items = [
            item.get("corrected", item)
            for item in scored
            if item["answerable"]
        ]
        report["corrected_summary"] = aggregate_metrics(corrected_items)
        report["metadata"]["corrections_sha256"] = checkpoint_meta["corrections_sha256"]

    # Surface answerable misses for manual review without guessing causes.
    misses = [
        item for item in answerable
        if item["first_relevant_rank"] is None
    ]

    misses.sort(
        key=lambda item: (
            item["top1_score"] is not None,
            item["top1_score"]
            if item["top1_score"] is not None
            else -1,
        )
    )

    report["manual_review"] = {
        "instruction": (
            "Review these misses manually. Do not infer failure causes "
            "from retrieval metrics alone."
        ),
        "worst_misses": [
            {
                "id": item["id"],
                "question": item["question"],
                "expected_sources": item["expected_sources"],
                "top1_score": item["top1_score"],
                "retrieved": item["retrieved"],
                "review_notes": "",
            }
            for item in misses[:10]
        ],
    }

    # Store each source cap separately and leave prior reports untouched.
    if mode == "vector":
        filename_version = "vector_v0.0.4"
        report_title = "Vector Retrieval Evaluation - v0.0.4"
    elif mode == "hybrid":
        filename_version = "hybrid_v0.0.1"
        report_title = "Hybrid Retrieval Evaluation - v0.0.1"
    elif mode == "keyword":
        filename_version = "keyword_v0.1.0"
        report_title = "Keyword Retrieval Evaluation - simple FTS"
    else:
        filename_version = f"{mode}_v0.1.0"
        report_title = f"{mode} Retrieval Evaluation"
    if mode == "hybrid" and args.hybrid_label:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", args.hybrid_label):
            raise ValueError("hybrid_label may contain only letters, digits, underscore, and hyphen")
        filename_version = f"hybrid_{args.hybrid_label}"
        report_title = f"Hybrid Retrieval Evaluation ({args.hybrid_label})"

    label_suffix = f"_{args.run_label}" if args.run_label else ""
    json_path = RESULTS_DIR / f"{filename_version}_cap{cap}{label_suffix}.json"
    md_path = RESULTS_DIR / f"{filename_version}_cap{cap}{label_suffix}.md"

    json_path.write_text(
        json.dumps(report, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    lines = [
        f"# {report_title}",
        "",
        f"- Retrieval mode: `{mode}`",
        f"- Questions: {len(questions)}",
        f"- Answerable: {len(answerable)}",
        f"- Unanswerable: {len(unanswerable)}",
        f"- Git commit: `{report['metadata']['git_commit']}`",
        f"- Embedding model: `{model_name}`",
        f"- Retrieval k: {K}",
        f"- Max chunks per source: {cap or 'none'}",
        "- Query prefix: off",
        "",
        "## Answerable metrics",
        "",
        "| Metric | Value |",
        "|---|---:|",
    ]

    for key, value in report["summary"]["answerable"].items():
        if key != "count":
            lines.append(f"| {key} | {value} |")

    lines += [
        "",
        "## Latency (milliseconds)",
        "",
        "| Metric | Value |",
        "|---|---:|",
        f"| p50 | {report['summary']['latency_ms']['p50']} |",
        f"| p95 | {report['summary']['latency_ms']['p95']} |",
        f"| Mean | {report['summary']['latency_ms']['mean']} |",
        "",
        "## Unanswerable top-1 similarity",
        "",
        f"- Mean: {report['summary']['unanswerable']['top1_score_mean']}",
        f"- Median: {report['summary']['unanswerable']['top1_score_median']}",
        f"- p95: {report['summary']['unanswerable']['top1_score_p95']}",
        "",
        "These similarity scores are not calibrated probabilities and do not "
        "by themselves demonstrate refusal behavior.",
        "",
    ]

    for section, heading, first_column in [
        ("by_type", "Breakdown by question type", "Type"),
        ("by_repo", "Breakdown by expected repository", "Repository"),
        (
            "by_expected_source_type",
            "Breakdown by expected source type",
            "Source type",
        ),
    ]:
        lines += [
            f"## {heading}",
            "",
            f"| {first_column} | Count | Hit@1 | Hit@3 | Hit@5 | "
            "Hit@10 | MRR | Source recall@5 | Source recall@10 | "
            "All sources@5 | All sources@10 |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]

        for name, metrics in report["breakdowns"][section].items():
            lines.append(
                f"| {name} | {metrics['count']} | "
                f"{metrics.get('hit_at_1')} | "
                f"{metrics.get('hit_at_3')} | "
                f"{metrics.get('hit_at_5')} | "
                f"{metrics.get('hit_at_10')} | "
                f"{metrics.get('mrr')} | "
                f"{metrics.get('source_recall_at_5')} | "
                f"{metrics.get('source_recall_at_10')} | "
                f"{metrics.get('all_expected_sources_at_5')} | "
                f"{metrics.get('all_expected_sources_at_10')} |"
            )

        lines.append("")

    lines += [
        "## Ten worst misses for manual review",
        "",
        "Review notes are intentionally blank until each miss is inspected.",
        "",
    ]

    for item in report["manual_review"]["worst_misses"]:
        lines += [
            f"### {item['id']}",
            f"- Question: {item['question']}",
            f"- Expected sources: {', '.join(item['expected_sources'])}",
            f"- Top-1 similarity: {item['top1_score']}",
            "- Review notes: _Pending manual review_",
            "",
        ]

    md_path.write_text(
        "\n".join(lines) + "\n",
        encoding="utf-8",
    )

    print("\nEvaluation complete.")
    print(f"Mode: {mode}")
    print(f"JSON: {json_path}")
    print(f"Markdown: {md_path}")
    print(f"Answerable metrics: {report['summary']['answerable']}")
    print(f"Latency: {report['summary']['latency_ms']}")
    print(f"Answerable misses: {len(misses)}")


if __name__ == "__main__":
    main()
