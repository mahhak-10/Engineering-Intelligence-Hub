"""Build and evaluate corpus variants in isolated ``abl_<hash>`` schemas."""
import argparse
from contextlib import contextmanager, redirect_stdout
import hashlib
import io
import json
import math
import os
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import uuid
from pathlib import Path
from datetime import datetime, timezone

from evaluation.staging import (
    add_staging_argument,
    configure_staging_database,
)

from evaluation.benchmark_routing import (
    BenchmarkRoutingError,
    add_benchmark_arguments,
    bootstrap_benchmark_cli,
    parse_benchmark_route,
    validate_local_benchmark,
)

bootstrap_benchmark_cli()

from backend.db import get_connection
from scripts import reindex
from evaluation.benchmark_corpus import CorpusValidationError, _validate_chunk_fields, canonical_text
from evaluation.benchmark_publication import Membership, digest
from evaluation.benchmark_reports import validate_report_comparison
from evaluation.provenance import require_clean_tree
from evaluation.run_eval import expected_report_filename, git_commit as git_code_version

ROOT = Path(__file__).resolve().parents[1]
PLAN_PATH = ROOT / "evaluation" / "ablation_plan.json"
RUNS_PATH = ROOT / "evaluation" / "summaries" / "ablation_runs.jsonl"
RESULTS_ROOT = ROOT / "evaluation" / "results" / "ablations"
QUESTIONS_PATH = ROOT / "evaluation" / "questions.json"
CHUNK_TOKENIZER_CACHE_KEY = "9b5ad71b2ce5302211f9c61530b329a4922fc6a4"
CHUNK_TOKENIZER_SHA256 = "223921b76ee99bde995b7ff738513eef100fb51d18c93597a113bcffe865b2a7"


def validate_ablation_schema(schema):
    if not re.fullmatch(r"abl_[a-f0-9]{8}", str(schema)):
        raise ValueError("Schema must be an exact ablation schema name: abl_<8 lowercase hex chars>.")
    return schema


def schema_exists(schema, connection_factory=get_connection):
    conn = connection_factory()
    cur = conn.cursor()
    try:
        cur.execute("SELECT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = %s)", (schema,))
        return bool(cur.fetchone()[0])
    finally:
        cur.close()
        conn.close()


def content_identity(chunks):
    lines = [f"{chunk['chunk_id']}\0{chunk['content_hash']}" for chunk in sorted(chunks, key=lambda item: item['chunk_id'])]
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def ablation_schema_name(variant_identity, corpus_sha256):
    digest = hashlib.sha256(f"{variant_identity}:{corpus_sha256}".encode("utf-8")).hexdigest()[:8]
    return validate_ablation_schema(f"abl_{digest}")


def schema_matches_variant(schema, chunks, config_sha256, corpus_sha256,
                           connection_factory=get_connection):
    validate_ablation_schema(schema)
    expected_count = len(chunks)
    expected_content = content_identity(chunks)
    conn = connection_factory()
    cur = conn.cursor()
    try:
        cur.execute("SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema=%s AND table_name='ablation_metadata')", (schema,))
        if not cur.fetchone()[0]:
            return False, "schema has no stored ablation metadata"
        cur.execute(f"SELECT count(*) FROM {schema}.chunks")
        actual_count = int(cur.fetchone()[0])
        cur.execute(f"SELECT chunk_id, content_hash FROM {schema}.chunks ORDER BY chunk_id")
        actual_content = hashlib.sha256("\n".join(
            f"{chunk_id}\0{content_hash}" for chunk_id, content_hash in cur.fetchall()
        ).encode("utf-8")).hexdigest()
        cur.execute(f"SELECT config_sha256, corpus_sha256, chunk_count, content_sha256 FROM {schema}.ablation_metadata")
        metadata = cur.fetchone()
        expected = (config_sha256, corpus_sha256, expected_count, expected_content)
        if actual_count != expected_count:
            return False, f"chunk count differs (expected {expected_count}, found {actual_count})"
        if actual_content != expected_content:
            return False, "stored chunk identifiers/content hashes differ from expected variant"
        if metadata != expected:
            return False, "stored schema configuration/corpus identity does not match"
        return True, "matching"
    finally:
        cur.close()
        conn.close()


def expected_report_name(mode, cap, label):
    return expected_report_filename(mode, cap, label, label if mode == "hybrid" else None)


def validate_report(report, *, mode, config, schema, label, commit, questions,
                    expected_corpus_sha256=None, expected_corrections_sha256=None,
                    expected_embedding_model=None):
    if not isinstance(report, dict) or not isinstance(report.get("metadata"), dict):
        raise ValueError("Evaluation report is missing metadata")
    metadata = report["metadata"]
    evaluation_config = metadata.get("config")
    report_questions = report.get("questions")
    if (not isinstance(report_questions, list) or metadata.get("question_count") != len(questions)
            or len(report_questions) != len(questions)):
        raise ValueError("Evaluation report is incomplete: expected all 45 questions")
    summary_doc = report.get("summary")
    answerable_summary = summary_doc.get("answerable", {}) if isinstance(summary_doc, dict) else {}
    if (metadata.get("answerable_count") != 33 or metadata.get("unanswerable_count") != 12
            or not isinstance(answerable_summary, dict) or answerable_summary.get("count") != 33):
        raise ValueError("Evaluation report answerable/unanswerable counts do not match the frozen 33/12 set")
    if (any(not isinstance(item, dict) for item in report_questions)
            or [item.get("id") for item in report_questions] != [item.get("id") for item in questions]):
        raise ValueError("Evaluation report question IDs/order do not match the frozen question set")
    for index, (item, frozen) in enumerate(zip(report_questions, questions)):
        if (not isinstance(item.get("answerable"), bool)
                or item.get("answerable") is not frozen.get("answerable")):
            raise ValueError(f"Evaluation report answerability mismatch at question index {index}")
        if item.get("expected_sources") != frozen.get("expected_sources", []):
            raise ValueError(f"Evaluation report expected_sources mismatch at question index {index}")
    expected = {
        "git_commit": commit,
        "retrieval_mode": mode,
    }
    mismatches = [key for key, value in expected.items() if metadata.get(key) != value]
    expected_provenance = {
        "corpus_sha256": expected_corpus_sha256,
        "corrections_sha256": expected_corrections_sha256,
        "embedding_model": expected_embedding_model,
    }
    mismatches.extend(
        f"metadata.{key}" for key, value in expected_provenance.items()
        if value is not None and metadata.get(key) != value
    )
    config_expected = {
        "mode": mode, "schema": schema, "run_label": label,
        "top_k": config.get("top_k"),
        "max_chunks_per_source": config.get("per_source_cap"),
    }
    if mode == "hybrid":
        config_expected["hybrid_keyword_mode"] = config.get("hybrid_keyword_mode")
    if not isinstance(evaluation_config, dict):
        mismatches.append("config")
    else:
        mismatches.extend(f"config.{key}" for key, value in config_expected.items()
                          if evaluation_config.get(key) != value)
        saved_variant = evaluation_config.get("chunk_config") or {}
        for key in ("config_sha256", "embedding_model", "corrections_sha256",
                    "git_commit", "question_sha256", "corpus_sha256"):
            if config.get(key) is not None and saved_variant.get(key) != config.get(key):
                mismatches.append(f"config.chunk_config.{key}")
    for key in ("corrections_sha256", "corpus_sha256", "embedding_model"):
        if config.get(key) is not None and metadata.get(key) != config.get(key):
            mismatches.append(f"metadata.{key}")
    if mismatches:
        raise ValueError("Evaluation report provenance/config mismatch: " + ", ".join(mismatches))
    summary = answerable_summary
    metric_keys = ("hit_at_1", "hit_at_5", "mrr")
    if not all(key in summary for key in metric_keys):
        raise ValueError("Evaluation report is missing expected answerable metrics")
    if any(not isinstance(summary[key], (int, float)) or isinstance(summary[key], bool)
           or not math.isfinite(summary[key])
           or summary[key] < 0 or summary[key] > 1 for key in metric_keys):
        raise ValueError("Evaluation report contains invalid answerable metrics")
    if (not isinstance(metadata.get("chunk_count"), int) or metadata["chunk_count"] < 1
            or not metadata.get("embedding_model") or not metadata.get("created_at_utc")):
        raise ValueError("Evaluation report is missing corpus/model provenance")
    return report


def validate_then_store(report, config, *, mode, schema, label, commit, questions):
    validated = validate_report(report, mode=mode, config=config, schema=schema,
                                label=label, commit=commit, questions=questions)
    store_eval_run(validated, config)
    return validated


def find_reusable_report(schema, mode, config, label, commit, question_sha, corpus_sha,
                         embedding_model, corrections_sha256):
    cap = config["per_source_cap"] or 0
    filename = expected_report_name(mode, cap, label)
    for path in sorted(RESULTS_ROOT.glob(f"*/{label}/{filename}")):
        if path.name.endswith(".progress.json"):
            continue
        try:
            report = json.loads(path.read_text(encoding="utf-8"))
            report = validate_report(report, mode=mode, config=config, schema=schema,
                                     label=label, commit=commit,
                                     questions=json.loads(QUESTIONS_PATH.read_text(encoding="utf-8")))
            metadata = report["metadata"]
            saved_config = metadata["config"].get("chunk_config") or {}
            if (metadata.get("corpus_sha256") == corpus_sha
                    and metadata.get("embedding_model") == embedding_model
                    and metadata.get("corrections_sha256") == corrections_sha256
                    and saved_config.get("question_sha256") == question_sha
                    and saved_config.get("corpus_sha256") == corpus_sha
                    and saved_config.get("config_sha256") == config["config_sha256"]):
                return path, report
        except (OSError, UnicodeError, json.JSONDecodeError, KeyError, ValueError, TypeError, AttributeError):
            continue
    return None, None


def make_specs(best_mode, keyword_mode):
    base = {"chunk_size": 500, "overlap": 50, "header_prefix": True, "top_k": 5, "per_source_cap": 2}
    specs = []
    for value in (300, 500, 800):
        cfg = {**base, "chunk_size": value}
        specs.append((f"chunk_size_{value}", best_mode, cfg))
    for value in (0, 50, 100):
        cfg = {**base, "overlap": value}
        specs.append((f"overlap_{value}", best_mode, cfg))
    for value in (True, False):
        cfg = {**base, "header_prefix": value}
        specs.append((f"header_{'on' if value else 'off'}", best_mode, cfg))
    for value in (3, 5, 8):
        cfg = {**base, "top_k": value}
        specs.append((f"topk_{value}", best_mode, cfg))
    for value in (None, 1, 2):
        cfg = {**base, "per_source_cap": value}
        specs.append((f"sourcecap_{value or 'none'}", best_mode, cfg))
    specs.extend([
        ("vector_500_no_header", "vector", {**base, "header_prefix": False}),
        ("keyword_only", keyword_mode, base.copy()),
        ("hybrid", "hybrid", {**base, "header_prefix": False}),
        ("hybrid_header", "hybrid", {**base, "header_prefix": True}),
    ])
    return specs


def baseline_retrieval_probes():
    """Retrieval-only controls on the published corpus, separate from rechunked variants."""
    return [
        {"label": label, "mode": mode, "top_k": top_k, "source_cap": cap}
        for label, mode, top_k, cap in (
            ("baseline_topk_3", "vector", 3, 2),
            ("baseline_topk_5", "vector", 5, 2),
            ("baseline_topk_8", "vector", 8, 2),
            ("baseline_sourcecap_none", "vector", 5, 0),
            ("baseline_sourcecap_1", "vector", 5, 1),
            ("baseline_keyword_topk_5", "keyword", 5, 2),
            ("baseline_hybrid_topk_5", "hybrid", 5, 2),
        )
    ]


def plan_frozen_variants(route, best_mode, keyword_mode, hybrid_leg):
    """Bind each planned experiment to the verified local baseline and its recipes."""
    validate_local_benchmark(ROOT)
    code_version = git_code_version()
    variants = []
    for label, mode, config in make_specs(best_mode, keyword_mode):
        chunking = {key: config[key] for key in ("chunk_size", "overlap", "header_prefix")}
        identity = {
            "format_version": 1,
            "baseline": route.provenance(None),
            "label": label,
            "mode": mode,
            "hybrid_keyword_mode": hybrid_leg if mode == "hybrid" else None,
            "retrieval": {key: config[key] for key in ("top_k", "per_source_cap")},
            "chunking_recipe": {**chunking, "builder_git_commit": code_version},
            "embedding_recipe_sha256": route.provenance(None)["embedding_recipe_sha256"],
        }
        variant_digest = digest(identity)
        variants.append({
            **identity, "variant_sha256": variant_digest,
            "schema": validate_ablation_schema(f"abl_{variant_digest[:8]}"),
        })
    if len({item["schema"] for item in variants}) != len(variants):
        raise BenchmarkRoutingError("Frozen ablation namespaces collide")
    return variants


def variant_content_evidence(documents, chunks, chunk_size):
    """Validate exact document coverage and bind the variant's content and row metadata."""
    source_types = {row["path"]: (row["repo"], row["type"]) for row in documents}
    seen_ids = set()
    covered = set()
    for chunk in chunks:
        _validate_chunk_fields(chunk)
        source = chunk["source_path"]
        if source_types.get(source) != (chunk["repo"], chunk["doc_type"]):
            raise BenchmarkRoutingError("Variant chunk is outside the reviewed source inventory")
        start = chunk["start_line"]
        if type(start) is not int or chunk["token_count"] > chunk_size:
            raise BenchmarkRoutingError("Variant chunk lacks valid line or token provenance")
        expected = hashlib.sha256(f"{source}|{start}|{chunk['text']}".encode()).hexdigest()
        if chunk["chunk_id"] != expected or chunk["content_hash"] != expected or expected in seen_ids:
            raise BenchmarkRoutingError("Variant chunk identity is invalid or duplicated")
        seen_ids.add(expected)
        covered.add(source)
    if not seen_ids or covered != set(source_types):
        raise BenchmarkRoutingError("Variant does not cover the full frozen source inventory")
    membership = Membership.from_corpus(documents, chunks)
    return {
        "document_count": len(documents), "chunk_count": len(chunks),
        "membership_sha256": digest({"documents": membership.documents, "chunks": membership.chunks}),
    }


@contextmanager
def verified_chunk_tokenizer_cache(scratch):
    cache = ROOT / "data" / "tokenizers"
    prior = os.environ.get("TIKTOKEN_CACHE_DIR")
    if prior not in (None, str(cache)) or os.environ.get("DATA_GYM_CACHE_DIR"):
        raise BenchmarkRoutingError("Variant review refuses chunk tokenizer cache overrides")
    try:
        # Windows Git can materialize the tracked text as CRLF. Tiktoken expects
        # the pinned LF bytes, so give it a private cache and keep the checkout intact.
        data = canonical_text((cache / CHUNK_TOKENIZER_CACHE_KEY).read_bytes())
    except (OSError, CorpusValidationError):
        raise BenchmarkRoutingError("Reviewed local chunk tokenizer cache is missing or invalid") from None
    if hashlib.sha256(data).hexdigest() != CHUNK_TOKENIZER_SHA256:
        raise BenchmarkRoutingError("Reviewed local chunk tokenizer cache SHA-256 differs")
    local_cache = scratch / "tokenizer-cache"
    local_cache.mkdir()
    (local_cache / CHUNK_TOKENIZER_CACHE_KEY).write_bytes(data)
    os.environ["TIKTOKEN_CACHE_DIR"] = str(local_cache)
    try:
        yield
    finally:
        if prior is None:
            os.environ.pop("TIKTOKEN_CACHE_DIR", None)
        else:
            os.environ["TIKTOKEN_CACHE_DIR"] = prior


def build_frozen_variant_contents(plans):
    """Derive reproducible rows and review evidence without opening a database."""
    paths = ("knowledge_base", "scripts/build_chunks.py", "backend/ingest", "data/tokenizers")

    def builder_checkpoint():
        status = subprocess.check_output(["git", "status", "--porcelain", "--", *paths], cwd=ROOT)
        if status.strip():
            raise BenchmarkRoutingError("Variant source or builder files differ from HEAD")
        return git_code_version()

    checkpoint = builder_checkpoint()
    if any(plan["chunking_recipe"]["builder_git_commit"] != checkpoint for plan in plans):
        raise BenchmarkRoutingError("Variant builder checkpoint differs from the review plan")
    by_recipe = {}
    rows_by_schema = {}
    reviewed = []
    with TemporaryDirectory(prefix="eih-variant-review-") as scratch, verified_chunk_tokenizer_cache(Path(scratch)):
        from scripts import build_chunks

        documents = json.loads(build_chunks.MANIFEST_PATH.read_text(encoding="utf-8"))["documents"]
        artifact = Path(scratch) / "chunks.jsonl"
        for plan in plans:
            chunking = plan["chunking_recipe"]
            recipe = (chunking["chunk_size"], chunking["overlap"], chunking["header_prefix"])
            if recipe not in by_recipe:
                with redirect_stdout(io.StringIO()):
                    build_chunks.main(*recipe, output_path=artifact)
                chunks = reindex.load_chunks(artifact)
                by_recipe[recipe] = variant_content_evidence(documents, chunks, recipe[0]), chunks
            membership_evidence, chunks = by_recipe[recipe]
            evidence = {**membership_evidence, "chunk_tokenizer_sha256": CHUNK_TOKENIZER_SHA256}
            reviewed.append({**plan, "content": evidence, "content_review_sha256": digest([plan, evidence])})
            rows_by_schema[plan["schema"]] = chunks
    if builder_checkpoint() != checkpoint:
        raise BenchmarkRoutingError("Variant builder or sources changed during review")
    return reviewed, documents, rows_by_schema


def review_frozen_variant_contents(plans):
    """Produce content evidence without returning document text or chunks."""
    return build_frozen_variant_contents(plans)[0]


def create_variant_schema(schema, chunks_file, embedding_client, config_sha256, corpus_sha256):
    validate_ablation_schema(schema)
    if schema_exists(schema):
        raise RuntimeError(
            f"Ablation schema {schema} already exists. It was left untouched. "
            "Use a new variant configuration/label for a new run, or inspect the existing result before taking explicit cleanup action."
        )
    chunks = reindex.load_chunks(chunks_file)
    reindex.validate_chunks(chunks)
    rows, reused, generated = reindex.prepare_embeddings(chunks, embedding_client)
    conn = get_connection()
    cur = conn.cursor()
    started = time.perf_counter()
    try:
        cur.execute(f"CREATE SCHEMA {schema}")
        cur.execute(f"CREATE TABLE {schema}.chunks (LIKE public.chunks INCLUDING ALL)")
        cur.executemany(
            f"""INSERT INTO {schema}.chunks (
                 chunk_id, content_hash, source_path, doc_type, repo, heading_path,
                 symbol, start_line, end_line, text, embedding
               ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::vector)""",
            rows,
        )
        cur.execute(f"""CREATE TABLE {schema}.ablation_metadata (
            config_sha256 text NOT NULL, corpus_sha256 text NOT NULL,
            chunk_count integer NOT NULL, content_sha256 text NOT NULL
        )""")
        cur.execute(f"""INSERT INTO {schema}.ablation_metadata
            (config_sha256, corpus_sha256, chunk_count, content_sha256)
            VALUES (%s,%s,%s,%s)""",
            (config_sha256, corpus_sha256, len(chunks), content_identity(chunks)))
        conn.commit()
        index_build_seconds = time.perf_counter() - started
        return index_build_seconds, reused, generated, chunks
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


def store_eval_run(report, config):
    """Append a validated run to shared public.eval_runs; existing rows are preserved."""
    metadata = report["metadata"]
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            """INSERT INTO public.eval_runs
               (git_commit, mode, config, metrics, per_question)
               VALUES (%s, %s, %s::jsonb, %s::jsonb, %s::jsonb)""",
            (
                metadata["git_commit"],
                metadata["retrieval_mode"],
                json.dumps(config),
                json.dumps(report.get("summary", {})),
                json.dumps(report.get("questions", [])),
            ),
        )
        conn.commit()
    finally:
        cur.close()
        conn.close()


def refuse_legacy_cleanup(schema):
    validate_ablation_schema(schema)
    # Existing run records do not contain a full variant identity and independent
    # baseline, recipe and membership evidence suitable for deletion authorization.
    raise ValueError("Automatic cleanup refused: legacy variants have no trusted deletion provenance")


def write_invocation_state(path, state):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def append_completed_run(row, runs_path=RUNS_PATH):
    runs_path.parent.mkdir(parents=True, exist_ok=True)
    with runs_path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(row) + "\n")
        stream.flush()


def run_one(label, mode, config, keyword_mode, client, commit, created_schemas, run_id):
    from backend.ingest.token_utils import count_tokens
    from scripts import build_chunks

    question_digest = hashlib.sha256(QUESTIONS_PATH.read_bytes()).hexdigest()
    variant_hash = hashlib.sha256(
        json.dumps({"label": label, "mode": mode, "keyword_mode": keyword_mode,
                    "config": config, "embedding_model": client.model_name,
                    "git_commit": commit, "question_sha256": question_digest},
                   sort_keys=True).encode()
    ).hexdigest()[:8]
    chunks_file = ROOT / "data" / "ablations" / f"{label}_{variant_hash}.jsonl"
    chunks_file.parent.mkdir(parents=True, exist_ok=True)
    build_chunks.main(config["chunk_size"], config["overlap"], config["header_prefix"], chunks_file)
    corpus_sha = hashlib.sha256(chunks_file.read_bytes()).hexdigest()
    schema = ablation_schema_name(variant_hash, corpus_sha)
    schema_hash = schema.removeprefix("abl_")
    question_sha = question_digest
    corrections_path = ROOT / "evaluation" / "corrections_v0.1.json"
    corrections_sha = hashlib.sha256(corrections_path.read_bytes()).hexdigest()
    config_fingerprint = hashlib.sha256(json.dumps(
        {"variant_hash": variant_hash, "schema_hash": schema_hash, "question_sha256": question_sha,
         "corpus_sha256": corpus_sha, "corrections_sha256": corrections_sha,
         "embedding_model": client.model_name, "git_commit": commit},
        sort_keys=True).encode()).hexdigest()
    if schema_exists(schema):
        config.update({"schema": schema, "mode": mode,
                       "hybrid_keyword_mode": keyword_mode if mode == "hybrid" else None,
                       "config_sha256": config_fingerprint, "embedding_model": client.model_name,
                       "corrections_sha256": corrections_sha})
        matches, identity_reason = schema_matches_variant(schema, reindex.load_chunks(chunks_file),
                                                         config_fingerprint, corpus_sha)
        if not matches:
            raise RuntimeError(f"Existing schema {schema} cannot be reused: {identity_reason}. It was left untouched.")
        report_path, report = find_reusable_report(schema, mode, config, label, commit,
                                                   question_sha, corpus_sha, client.model_name,
                                                   corrections_sha)
        if report is None:
            raise RuntimeError(
                f"Ablation schema {schema} already exists but no completed report matched its exact configuration and provenance. "
                "It was left untouched; inspect it and either recover the matching result or explicitly clean up this exact schema."
            )
        chunks = reindex.load_chunks(chunks_file)
        tokens = [count_tokens(row["text"]) for row in chunks]
        saved_variant = report["metadata"]["config"].get("chunk_config") or {}
        return {
            "label": label, "schema": schema, "config": {**config, "reused_existing_result": True},
            "hit_at_1": report["summary"]["answerable"]["hit_at_1"],
            "hit_at_5": report["summary"]["answerable"]["hit_at_5"],
            "mrr": report["summary"]["answerable"]["mrr"],
            "chunk_count": len(chunks), "avg_tokens": round(sum(tokens) / len(tokens), 2),
            "max_tokens": max(tokens), "index_time_seconds": saved_variant.get("index_build_seconds"),
            "result_file": str(report_path), "question_sha256": question_sha,
            "corpus_sha256": corpus_sha, "config_sha256": config_fingerprint,
            "git_commit": commit, "embedding_model": report["metadata"].get("embedding_model"),
            "created_at_utc": report["metadata"].get("created_at_utc"),
            "run_id": report["metadata"].get("config", {}).get("chunk_config", {}).get("run_id"),
            "reused_existing_result": True,
        }
    index_seconds, reused, generated, chunks = create_variant_schema(
        schema, chunks_file, client, config_fingerprint, corpus_sha
    )
    created_schemas.append(schema)
    config.update({"schema": schema, "mode": mode, "hybrid_keyword_mode": keyword_mode if mode == "hybrid" else None,
                   "embedding_cache_reused": reused, "embedding_generated": generated,
                   "index_build_seconds": index_seconds, "git_commit": commit,
                   "question_sha256": question_sha, "corpus_sha256": corpus_sha,
                   "config_sha256": config_fingerprint, "run_id": run_id,
                   "created_at_utc": datetime.now(timezone.utc).isoformat(),
                   "embedding_model": client.model_name, "corrections_sha256": corrections_sha})
    chunk_config = chunks_file.with_suffix(".config.json")
    chunk_config.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    output_dir = RESULTS_ROOT / run_id / label
    command = [
        sys.executable, "-m", "evaluation.run_eval",
        "--mode", mode,
        "--schema", schema,
        "--chunks-file", str(chunks_file),
        "--top-k", str(config["top_k"]),
        "--max-chunks-per-source", str(config["per_source_cap"] or 0),
        "--output-dir", str(output_dir),
        "--run-label", label,
        "--corrections", str(ROOT / "evaluation" / "corrections_v0.1.json"),
        "--chunk-config", str(chunk_config),
    ]
    if mode == "hybrid":
        command.extend(["--hybrid-keyword-mode", keyword_mode, "--hybrid-label", label])
    subprocess.run(command, cwd=ROOT, check=True, timeout=1800)
    cap = config["per_source_cap"] or 0
    report_path = output_dir / expected_report_name(mode, cap, label)
    if not report_path.is_file() or report_path.name.endswith(".progress.json"):
        raise RuntimeError(f"Expected completed evaluation report was not produced: {report_path}")
    report = validate_then_store(json.loads(report_path.read_text(encoding="utf-8")), config,
                                 mode=mode, schema=schema, label=label, commit=commit,
                                 questions=json.loads(QUESTIONS_PATH.read_text(encoding="utf-8")))
    tokens = [count_tokens(row["text"]) for row in chunks]
    row = {
        "label": label, "schema": schema, "config": config,
        "hit_at_1": report["summary"]["answerable"]["hit_at_1"],
        "hit_at_5": report["summary"]["answerable"]["hit_at_5"],
        "mrr": report["summary"]["answerable"]["mrr"],
        "chunk_count": len(chunks), "avg_tokens": round(sum(tokens) / len(tokens), 2),
        "max_tokens": max(tokens), "index_time_seconds": round(index_seconds, 3),
        "result_file": str(report_path), "question_sha256": question_sha,
        "corpus_sha256": corpus_sha, "config_sha256": config_fingerprint,
        "git_commit": commit, "embedding_model": client.model_name,
        "created_at_utc": config["created_at_utc"], "run_id": run_id,
    }
    return row


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--best-mode", choices=["vector", "hybrid", "keyword", "keyword_or", "keyword_identifier", "keyword_combined"], default="vector")
    parser.add_argument("--best-keyword-mode", choices=["keyword", "keyword_or", "keyword_identifier", "keyword_combined"], default="keyword_combined")
    parser.add_argument("--hybrid-keyword-mode", choices=["legacy", "or", "identifier", "combined"], default="combined")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--review-content", action="store_true", help="Verify local variant chunks without database access.")
    parser.add_argument("--baseline-probes", action="store_true", help="Print read-only controls on the published corpus.")
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--cleanup-schema")
    parser.add_argument("--confirm-cleanup", action="store_true")
    parser.add_argument("--validate-report", type=Path)
    parser.add_argument("--validate-mode", choices=["vector", "hybrid", "keyword", "keyword_or", "keyword_identifier", "keyword_combined"])
    parser.add_argument("--validate-label")
    parser.add_argument("--validate-commit")
    parser.add_argument("--validate-source-cap", type=int)
    parser.add_argument("--validate-corpus-sha256")
    parser.add_argument("--validate-corrections-sha256")
    parser.add_argument("--validate-embedding-model")
    add_staging_argument(parser)
    add_benchmark_arguments(parser)
    args = parser.parse_args()
    try:
        route = parse_benchmark_route(args)
        if args.baseline_probes:
            if (route is None or not route.isolated or not args.dry_run or args.review_content
                    or args.run or args.cleanup_schema or args.confirm_cleanup or args.validate_report):
                raise BenchmarkRoutingError("Baseline probes require only the isolated frozen route and --dry-run")
            validate_local_benchmark(ROOT)
            print(json.dumps(baseline_retrieval_probes(), indent=2))
            return
        if args.review_content and (route is None or not route.isolated or not args.dry_run):
            raise BenchmarkRoutingError("Content review requires the isolated frozen benchmark and --dry-run")
        if route is not None:
            if args.run or args.cleanup_schema or args.confirm_cleanup:
                raise BenchmarkRoutingError(
                    "Frozen ablation writes, reuse and cleanup require an approved isolated variant role and integration"
                )
            if not args.validate_report:
                plans = plan_frozen_variants(
                    route, args.best_mode, args.best_keyword_mode, args.hybrid_keyword_mode,
                )
                if args.review_content:
                    plans = review_frozen_variant_contents(plans)
                print(json.dumps(plans, indent=2))
                return
    except BenchmarkRoutingError as exc:
        parser.error(str(exc))
    if args.cleanup_schema:
        if not args.confirm_cleanup:
            parser.error("--cleanup-schema requires --confirm-cleanup")
        try:
            refuse_legacy_cleanup(args.cleanup_schema)
        except ValueError as exc:
            parser.error(str(exc))
    if args.confirm_cleanup:
        parser.error("--confirm-cleanup requires --cleanup-schema abl_<8 lowercase hex characters>")
    if args.staging and args.run:
        configure_staging_database()
    if args.validate_report:
        if not all((args.validate_mode, args.validate_label, args.validate_commit)) or args.validate_source_cap is None:
            parser.error("--validate-report requires --validate-mode, --validate-label, --validate-commit, and --validate-source-cap")
        config = {"top_k": 10, "per_source_cap": args.validate_source_cap}
        if args.validate_mode == "hybrid":
            config["hybrid_keyword_mode"] = args.hybrid_keyword_mode
        report = json.loads(args.validate_report.read_text(encoding="utf-8"))
        if route is not None:
            validate_report_comparison([report])
            if report["metadata"].get("benchmark") != route.provenance(args.validate_mode):
                parser.error("Report does not belong to the selected frozen publication")
        validate_report(report, mode=args.validate_mode, config=config, schema=route.schema if route else None,
                        label=args.validate_label, commit=args.validate_commit,
                        questions=json.loads(QUESTIONS_PATH.read_text(encoding="utf-8")),
                        expected_corpus_sha256=args.validate_corpus_sha256,
                        expected_corrections_sha256=args.validate_corrections_sha256,
                        expected_embedding_model=args.validate_embedding_model)
        print(f"Validated report: {args.validate_report}")
        return
    if args.run:
        require_clean_tree(ROOT)

    specs = make_specs(args.best_mode, args.best_keyword_mode)
    print(f"Planned variants: {len(specs)}")
    for label, mode, config in specs:
        print(f"{label}: mode={mode} config={json.dumps(config, sort_keys=True)}")
    if not args.run:
        if not args.dry_run:
            print("Dry run only. Pass --run to create isolated schemas and execute evaluations.")
        return

    from backend.embedding_client import EmbeddingClient
    run_commit = require_clean_tree(ROOT)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + uuid.uuid4().hex[:8]
    invocation_path = RESULTS_ROOT / run_id / "invocation.json"
    state = {"run_id": run_id, "git_commit": run_commit, "created_at_utc": datetime.now(timezone.utc).isoformat(),
             "completed": [], "created_schemas": [], "status": "running", "failure": None}
    write_invocation_state(invocation_path, state)
    print(f"Invocation record: {invocation_path}", flush=True)
    client = None
    embedding_model = None
    rows = []
    try:
        client = EmbeddingClient()
        embedding_model = client.model_name
        for label, mode, config in specs:
            row = run_one(label, mode, config.copy(), args.hybrid_keyword_mode,
                          client, run_commit, state["created_schemas"], run_id)
            rows.append(row)
            append_completed_run(row)
            state["completed"].append({"label": label, "schema": row["schema"], "result_file": row["result_file"]})
            write_invocation_state(invocation_path, state)
    except Exception as exc:
        state["status"] = "failed"
        state["failure"] = {"type": type(exc).__name__, "message": str(exc)}
        write_invocation_state(invocation_path, state)
        raise
    finally:
        if client is not None:
            client.cache.close()
    state["status"] = "complete"
    write_invocation_state(invocation_path, state)
    print("label | Hit@1 | Hit@5 | MRR | chunks | avg/max tokens | index seconds")
    for row in rows:
        print(f"{row['label']} | {row['hit_at_1']} | {row['hit_at_5']} | {row['mrr']} | "
              f"{row['chunk_count']} | {row['avg_tokens']}/{row['max_tokens']} | {row['index_time_seconds']}")
    chunk_runs = [row for row in rows if row["label"].startswith(("chunk_size_", "overlap_"))]
    named = {row["label"]: row for row in rows}
    if chunk_runs:
        best = max(chunk_runs, key=lambda row: row["mrr"])
        print(f"best_chunk_size_overlap | {best['hit_at_1']} | {best['hit_at_5']} | {best['mrr']} | "
              f"{best['chunk_count']} | {best['avg_tokens']}/{best['max_tokens']} | {best['index_time_seconds']} | selected={best['label']}")
    else:
        best = None
    table = [
        {"name": title, **named[label]}
        for title, label in (
            ("Vector only 500 no header", "vector_500_no_header"),
            ("Keyword only", "keyword_only"),
            ("Hybrid", "hybrid"),
            ("Hybrid + header", "hybrid_header"),
        ) if label in named
    ]
    if best:
        table.append({"name": "Best chunk size/overlap", **best})
    baseline = named.get("hybrid") or named.get("chunk_size_500")
    for row in table:
        if baseline and row["label"] != baseline["label"]:
            row["small_sample_note"] = (
                "Difference under two of 33 answerable questions; treat as not significant."
                if max(abs(row["hit_at_1"] - baseline["hit_at_1"]),
                       abs(row["hit_at_5"] - baseline["hit_at_5"])) * 33 < 2
                else None
            )
    summary_path = ROOT / "evaluation" / "summaries" / "ablation_table.json"
    summary_path.write_text(json.dumps({
        "git_commit": run_commit,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "embedding_model": embedding_model,
        "top_k_by_run": {row["label"]: row["config"]["top_k"] for row in rows},
        "chunk_count_by_run": {row["label"]: row["chunk_count"] for row in rows},
        "best_mode": args.best_mode,
        "base_config": {"chunk_size": 500, "overlap": 50, "header_prefix": True,
                        "top_k": 5, "per_source_cap": 2},
        "table": table,
        "all_runs": rows,
        "significance_note": "Small differences under one to two answerable questions (n=33) are not reliable evidence of a meaningful gain.",
    }, indent=2) + "\n", encoding="utf-8")
    print(f"Ablation table JSON: {summary_path}")
    print(f"Invocation record: {invocation_path}")


if __name__ == "__main__":
    main()
