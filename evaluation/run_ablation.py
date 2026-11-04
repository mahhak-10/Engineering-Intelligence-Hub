"""Build and evaluate corpus variants in isolated ``abl_<hash>`` schemas."""
import argparse
import hashlib
import json
import re
import subprocess
import sys
import time
from pathlib import Path
from datetime import datetime, timezone

from backend.db import get_connection
from backend.retrieval import validate_schema_name
from backend.ingest.token_utils import count_tokens
from scripts import build_chunks, reindex
from evaluation.provenance import require_clean_tree

ROOT = Path(__file__).resolve().parents[1]
PLAN_PATH = ROOT / "evaluation" / "ablation_plan.json"
RUNS_PATH = ROOT / "evaluation" / "summaries" / "ablation_runs.jsonl"
RESULTS_ROOT = ROOT / "evaluation" / "results" / "ablations"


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


def create_variant_schema(schema, chunks_file, embedding_client):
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


def run_one(label, mode, config, keyword_mode, client):
    config_hash = hashlib.sha256(
        json.dumps({"label": label, "mode": mode, "keyword_mode": keyword_mode,
                    "config": config}, sort_keys=True).encode()
    ).hexdigest()[:8]
    schema = validate_schema_name(f"abl_{config_hash}")
    chunks_file = ROOT / "data" / "ablations" / f"{label}_{config_hash}.jsonl"
    chunks_file.parent.mkdir(parents=True, exist_ok=True)
    build_chunks.main(config["chunk_size"], config["overlap"], config["header_prefix"], chunks_file)
    index_seconds, reused, generated, chunks = create_variant_schema(schema, chunks_file, client)
    config.update({"schema": schema, "mode": mode, "hybrid_keyword_mode": keyword_mode if mode == "hybrid" else None,
                   "embedding_cache_reused": reused, "embedding_generated": generated,
                   "index_build_seconds": index_seconds})
    chunk_config = chunks_file.with_suffix(".config.json")
    chunk_config.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    output_dir = RESULTS_ROOT / label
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
    subprocess.run(command, cwd=ROOT, check=True)
    candidates = [path for path in output_dir.glob("*.json") if path.name != "summary.json"]
    report_path = max(candidates, key=lambda path: path.stat().st_mtime)
    report = json.loads(report_path.read_text(encoding="utf-8"))
    store_eval_run(report, config)
    tokens = [count_tokens(row["text"]) for row in chunks]
    row = {
        "label": label, "schema": schema, "config": config,
        "hit_at_1": report["summary"]["answerable"]["hit_at_1"],
        "hit_at_5": report["summary"]["answerable"]["hit_at_5"],
        "mrr": report["summary"]["answerable"]["mrr"],
        "chunk_count": len(chunks), "avg_tokens": round(sum(tokens) / len(tokens), 2),
        "max_tokens": max(tokens), "index_time_seconds": round(index_seconds, 3),
        "result_file": str(report_path),
    }
    return row


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--best-mode", choices=["vector", "hybrid", "keyword_or", "keyword_identifier", "keyword_combined"], default="vector")
    parser.add_argument("--best-keyword-mode", choices=["keyword_or", "keyword_identifier", "keyword_combined"], default="keyword_combined")
    parser.add_argument("--hybrid-keyword-mode", choices=["or", "identifier", "combined"], default="combined")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--cleanup-schema")
    args = parser.parse_args()
    if args.cleanup_schema:
        schema = validate_schema_name(args.cleanup_schema)
        conn = get_connection()
        cur = conn.cursor()
        try:
            cur.execute(f"DROP SCHEMA {schema} CASCADE")
            conn.commit()
        finally:
            cur.close()
            conn.close()
        print(f"Removed isolated schema {schema}")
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
    client = EmbeddingClient()
    rows = []
    try:
        for label, mode, config in specs:
            rows.append(run_one(label, mode, config.copy(), args.hybrid_keyword_mode, client))
    finally:
        client.cache.close()
    RUNS_PATH.parent.mkdir(parents=True, exist_ok=True)
    with RUNS_PATH.open("a", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row) + "\n")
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
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "best_mode": args.best_mode,
        "base_config": {"chunk_size": 500, "overlap": 50, "header_prefix": True,
                        "top_k": 5, "per_source_cap": 2},
        "table": table,
        "all_runs": rows,
        "significance_note": "Small differences under one to two answerable questions (n=33) are not reliable evidence of a meaningful gain.",
    }, indent=2) + "\n", encoding="utf-8")
    print(f"Ablation table JSON: {summary_path}")


if __name__ == "__main__":
    main()
