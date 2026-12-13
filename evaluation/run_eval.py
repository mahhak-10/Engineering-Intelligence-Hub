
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

from evaluation.benchmark_routing import (
    BenchmarkRoutingError,
    add_benchmark_arguments,
    bootstrap_benchmark_cli,
    parse_benchmark_route,
    require_benchmark_execution,
    validate_local_benchmark,
)
from evaluation.benchmark_reports import atomic_write, load_frozen_progress
from evaluation.staging import (
    add_staging_argument,
    configure_staging_database,
)

bootstrap_benchmark_cli()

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


def sha256_file(path):
    """Return the SHA-256 fingerprint used in evaluation provenance."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def expected_embedding_model(mode):
    if mode in retrieval.KEYWORD_MODES:
        return "none (PostgreSQL simple full-text search)"
    return EmbeddingClient.MODEL_IDENTIFIER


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


def checkpoint_identity(metadata):
    """Return a stable filename suffix for every evaluation-affecting option."""
    canonical = json.dumps(metadata, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def validate_checkpoint(checkpoint, metadata, questions):
    if not isinstance(checkpoint, dict):
        return False, "root must be a JSON object"
    if any(checkpoint.get(key) != value for key, value in metadata.items()):
        return False, "checkpoint metadata does not match this evaluation"
    rows = checkpoint.get("questions")
    if not isinstance(rows, list) or len(rows) > len(questions):
        return False, "questions must be a list no longer than the current set"
    top_k = metadata.get("top_k")
    if top_k is not None and (
        not isinstance(top_k, int) or isinstance(top_k, bool) or top_k < 1
    ):
        return False, "checkpoint top_k must be a positive integer"
    required = {"id", "question", "type", "answerable", "expected_sources",
                "top1_score", "first_relevant_rank", "reciprocal_rank",
                "latency_ms", "retrieved"}
    for index, row in enumerate(rows):
        if not isinstance(row, dict) or not required.issubset(row):
            return False, f"question record {index} is missing required fields"
        if row.get("id") != questions[index].get("id"):
            return False, f"saved question IDs do not match current prefix at index {index}"
        for key in ("question", "type", "answerable", "expected_sources"):
            if row.get(key) != questions[index].get(key, [] if key == "expected_sources" else None):
                return False, f"question record {index} has mismatched {key}"
        if (not isinstance(row.get("answerable"), bool)
                or not isinstance(row.get("expected_sources"), list)
                or not isinstance(row.get("retrieved"), list)
                or not finite_number(row.get("latency_ms"))
                or not finite_number(row.get("reciprocal_rank"))
                or (row.get("first_relevant_rank") is not None
                    and (not isinstance(row.get("first_relevant_rank"), int)
                         or isinstance(row.get("first_relevant_rank"), bool)
                         or row["first_relevant_rank"] < 1))
                or (row.get("top1_score") is not None
                    and not finite_number(row.get("top1_score")))
                or any(not isinstance(source, str) for source in row.get("expected_sources", []))
                or any(not valid_retrieved_record(item) for item in row.get("retrieved", []))):
            return False, f"question record {index} has invalid field types"
        retrieved = row["retrieved"]
        ranks = [item["rank"] for item in retrieved]
        chunk_ids = [item["chunk_id"] for item in retrieved]
        if top_k is not None and len(retrieved) > top_k:
            return False, f"question record {index} exceeds top_k"
        if ranks != list(range(1, len(retrieved) + 1)):
            return False, f"question record {index} has invalid retrieved ranks"
        if len(chunk_ids) != len(set(chunk_ids)):
            return False, f"question record {index} has duplicate retrieved chunk IDs"
        relevant_rank = row["first_relevant_rank"]
        earliest_relevant_rank = next(
            (item["rank"] for item in retrieved if item["relevant_source"]),
            None,
        )
        if relevant_rank != earliest_relevant_rank:
            return False, f"question record {index} has inconsistent first relevant rank"
        if relevant_rank is None:
            if row["reciprocal_rank"] != 0:
                return False, f"question record {index} has reciprocal rank without a relevant result"
        elif row["reciprocal_rank"] != 1 / relevant_rank:
            return False, f"question record {index} has inconsistent first relevant rank"
    return True, "valid"


def finite_number(value):
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value))


def valid_retrieved_record(record):
    if not isinstance(record, dict):
        return False
    required = {"rank", "chunk_id", "source_path", "similarity", "relevant_source"}
    if not required.issubset(record):
        return False
    if (not isinstance(record["rank"], int) or isinstance(record["rank"], bool)
            or record["rank"] < 1 or not isinstance(record["chunk_id"], str)
            or not isinstance(record["source_path"], str)
            or not finite_number(record["similarity"])
            or not isinstance(record["relevant_source"], bool)):
        return False
    if "hybrid_score" in record and not finite_number(record["hybrid_score"]):
        return False
    for key in ("vector_rank", "text_rank", "start_line", "end_line"):
        value = record.get(key)
        if value is not None and (not isinstance(value, int) or isinstance(value, bool) or value < 1):
            return False
    return True


def write_checkpoint(path, metadata, questions):
    temporary = path.with_suffix(path.suffix + ".tmp")
    try:
        temporary.write_text(json.dumps({**metadata, "questions": questions}, indent=2), encoding="utf-8")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def load_checkpoint(path, metadata, questions, log=print):
    if not path.exists():
        return []
    try:
        checkpoint = json.loads(path.read_text(encoding="utf-8"))
        valid, reason = validate_checkpoint(checkpoint, metadata, questions)
        if valid:
            log(f"Resuming valid checkpoint: {path} ({len(checkpoint['questions'])} questions)")
            return checkpoint["questions"]
        log(f"Ignoring invalid checkpoint {path}: {reason}; starting fresh.")
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        log(f"Ignoring unreadable checkpoint {path}: {type(exc).__name__}: {exc}; starting fresh.")
    return []


def expected_report_filename(mode, cap, run_label="", hybrid_label=None):
    """Return the exact JSON filename written by the evaluator."""
    if mode == "vector":
        version = "vector_v0.0.4"
    elif mode == "hybrid":
        version = f"hybrid_{hybrid_label}" if hybrid_label else "hybrid_v0.0.1"
    elif mode == "keyword":
        version = "keyword_v0.1.0"
    else:
        version = f"{mode}_v0.1.0"
    suffix = f"_{run_label}" if run_label else ""
    return f"{version}_cap{cap}{suffix}.json"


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
        description="Evaluate Engineering Intelligence Hub retrieval.", allow_abbrev=False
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
    add_staging_argument(parser)
    add_benchmark_arguments(parser)

    args = parser.parse_args()
    benchmark_options = {}
    benchmark_metadata = {}
    try:
        benchmark = parse_benchmark_route(args)
        if benchmark is not None:
            if args.chunks_file != ROOT / "data" / "chunks.jsonl" or args.chunk_config is not None:
                raise BenchmarkRoutingError("Frozen benchmark retrieval requires the approved corpus artifacts")
            benchmark_options = {
                "benchmark": benchmark,
                "benchmark_connection_factory": require_benchmark_execution(benchmark),
            }
            benchmark_metadata = {"benchmark": benchmark.provenance(args.mode)}
        else:
            retrieval.validate_schema_name(args.schema)
    except ValueError as exc:
        parser.error(str(exc))
    require_clean_tree(ROOT)
    if benchmark is not None and args.mode in retrieval.KEYWORD_MODES:
        validate_local_benchmark(ROOT)
    if args.staging and benchmark is None:
        configure_staging_database()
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
    output_dir = args.output_dir or RESULTS_DIR
    if benchmark is not None:
        output_dir = output_dir / benchmark.schema

    with QUESTIONS_FILE.open("r", encoding="utf-8") as file:
        questions = json.load(file)

    if len(questions) != 45:
        raise ValueError(
            f"Expected the frozen 45-question set; found {len(questions)}."
        )

    corpus_path = args.chunks_file
    with corpus_path.open("r", encoding="utf-8") as corpus_stream:
        chunk_count = sum(1 for line in corpus_stream if line.strip())
    corpus_sha256 = sha256_file(corpus_path)

    output_dir.mkdir(parents=True, exist_ok=True)

    client = None if benchmark is not None or mode in retrieval.KEYWORD_MODES else EmbeddingClient()
    scored = []

    cap = retrieval.MAX_CHUNKS_PER_SOURCE
    chunk_config = (
        json.loads(args.chunk_config.read_text(encoding="utf-8"))
        if args.chunk_config else None
    )
    llm_base_url = os.getenv("LLM_BASE_URL", "https://api.openai.com/v1")
    llm_provider = urlparse(llm_base_url).hostname or "unknown"
    llm_model = os.getenv("LLM_MODEL", "gpt-4o-mini")
    checkpoint_meta = {
        "mode": mode,
        "cap": cap,
        "git_commit": git_commit(),
        "question_sha256": sha256_file(QUESTIONS_FILE),
        "corpus_sha256": corpus_sha256,
        "run_label": args.run_label,
        "embedding_model": (expected_embedding_model(mode) if benchmark is not None
                            else getattr(client, "model_name", "none")),
        "hybrid_keyword_mode": args.hybrid_keyword_mode,
        "vector_weight": args.vector_weight,
        "keyword_weight": args.keyword_weight,
        "rrf_k": args.rrf_k,
        "schema": args.schema,
        "top_k": K,
        "corrections_sha256": sha256_file(args.corrections) if args.corrections else None,
        "chunk_config": chunk_config,
    }
    corrections = (
        json.loads(args.corrections.read_text(encoding="utf-8")).get("corrections", {})
        if args.corrections else {}
    )
    if benchmark is not None:
        checkpoint_meta.update({
            **benchmark_metadata,
            "report_format_version": 1,
            "schema": benchmark.schema,
            "variant": None,
            "candidate_multiplier": retrieval.CANDIDATE_MULTIPLIER,
            "rrf_k": (retrieval.RRF_K if args.rrf_k is None else args.rrf_k),
            "threshold": None,  # This runner measures retrieval and does not apply abstention.
            "llm_provider": llm_provider,
            "llm_model": llm_model,
            "answer_evaluation": False,
        })
        benchmark_options["benchmark_connection_factory"].preflight()
    if benchmark is not None:
        filename = expected_report_filename(mode, cap, args.run_label, args.hybrid_label)
        final_path = output_dir / filename
        checkpoint_path = output_dir / f".{final_path.stem}.progress.json"
        if final_path.exists():
            try:
                prior = json.loads(final_path.read_text(encoding="utf-8"))
                valid, _ = validate_checkpoint(
                    {**prior["metadata"]["execution"], "questions": prior["questions"]},
                    checkpoint_meta, questions,
                )
                if not valid or len(prior["questions"]) != len(questions):
                    raise ValueError
            except (OSError, ValueError, TypeError, KeyError):
                raise BenchmarkRoutingError("Existing frozen benchmark report has incompatible provenance") from None
        scored = load_frozen_progress(
            checkpoint_path, checkpoint_meta, questions, corrections, validate_checkpoint,
        )

        def save_progress():
            atomic_write(checkpoint_path, json.dumps({**checkpoint_meta, "questions": scored}, indent=2))
    else:
        checkpoint_path = output_dir / (
            f".{mode}_cap{cap}_{checkpoint_identity(checkpoint_meta)}.progress.json"
        )
        scored = load_checkpoint(checkpoint_path, checkpoint_meta, questions,
                                 lambda message: print(message, flush=True))

        def save_progress():
            write_checkpoint(checkpoint_path, checkpoint_meta, scored)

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
                        **benchmark_options,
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
                save_progress()
                raise last_error

            latency_ms = (time.perf_counter() - start) * 1000

            scored.append(
                score_question(question, results, latency_ms)
            )
            # Corrected source labels are evaluated from the same retrieval rows.
            if args.corrections:
                correction = corrections.get(question["id"])
                scored[-1]["corrected"] = score_question(
                    question, results, latency_ms,
                    correction.get("expected_sources") if correction else None,
                )
            save_progress()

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
        if client is not None and client.cache is not None:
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

    model_name = expected_embedding_model(mode)
    if benchmark is not None:
        benchmark_options["benchmark_connection_factory"].preflight()
        benchmark_metadata["execution"] = checkpoint_meta

    report = {
        "metadata": {
            **benchmark_metadata,
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
            "git_commit": git_commit(),
            "evaluation_file": "evaluation/questions.json",
            "question_count": len(questions),
            "question_sha256": checkpoint_meta["question_sha256"],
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
            "corrections_sha256": checkpoint_meta["corrections_sha256"],
            "config": {
                "mode": mode,
                "top_k": K,
                "question_sha256": checkpoint_meta["question_sha256"],
                "corrections_sha256": checkpoint_meta["corrections_sha256"],
                "hybrid_keyword_mode": args.hybrid_keyword_mode if mode == "hybrid" else None,
                "vector_weight": args.vector_weight if mode == "hybrid" else None,
                "keyword_weight": args.keyword_weight if mode == "hybrid" else None,
                "rrf_k": (args.rrf_k or retrieval.RRF_K) if mode == "hybrid" else None,
                "schema": benchmark.schema if benchmark is not None else args.schema,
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
        report_title = "Vector Retrieval Evaluation - v0.0.4"
    elif mode == "hybrid":
        report_title = "Hybrid Retrieval Evaluation - v0.0.1"
    elif mode == "keyword":
        report_title = "Keyword Retrieval Evaluation - simple FTS"
    else:
        report_title = f"{mode} Retrieval Evaluation"
    if mode == "hybrid" and args.hybrid_label:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", args.hybrid_label):
            raise ValueError("hybrid_label may contain only letters, digits, underscore, and hyphen")
        report_title = f"Hybrid Retrieval Evaluation ({args.hybrid_label})"

    json_path = output_dir / expected_report_filename(
        mode, cap, args.run_label, args.hybrid_label
    )
    md_path = json_path.with_suffix(".md")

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

    atomic_write(md_path, "\n".join(lines) + "\n")
    atomic_write(json_path, json.dumps(report, indent=2, ensure_ascii=False))

    print("\nEvaluation complete.")
    print(f"Mode: {mode}")
    print(f"JSON: {json_path}")
    print(f"Markdown: {md_path}")
    print(f"Answerable metrics: {report['summary']['answerable']}")
    print(f"Latency: {report['summary']['latency_ms']}")
    print(f"Answerable misses: {len(misses)}")


if __name__ == "__main__":
    main()
