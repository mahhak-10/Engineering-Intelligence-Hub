"""Plan, publish, and evaluate frozen variants on a separate isolated instance."""

import argparse
import json
import os
import time
from pathlib import Path

from evaluation import run_ablation
from evaluation.benchmark_corpus import PROJECT_ROOT, QUESTIONS_PATH, benchmark_identity
from evaluation.benchmark_publication import (
    Membership, Publication, PublicationError, acquire_publication_lock, canonical_json, digest,
    inspect_ddl_hooks, inspect_destination, prepare_rows, publish_absent, require_safe_ddl_hooks,
    require_strict_role_capabilities, verify_expected_embeddings,
)
from evaluation.benchmark_reports import atomic_write
from evaluation.benchmark_routing import (
    APPROVED_CORPUS, APPROVED_RECIPE, BenchmarkRoute, BenchmarkRoutingError, benchmark_embedding_client,
    benchmark_query_embedding,
)
from evaluation.provenance import require_clean_tree
from evaluation.provision_staging_corpus import _read_object, _require_plan_digest, _transaction
from evaluation.review_isolated_baseline import read_json
from evaluation.review_readonly_probes import at_depth, latency_summary
from evaluation.run_eval import score_question
from evaluation.staging import resolve_isolated_role


class VariantPublication(Publication):
    def __post_init__(self):
        if (
            type(self.publication_sha256) is not str or len(self.publication_sha256) != 64
            or self.schema != "abl_" + self.publication_sha256[:8]
        ):
            raise PublicationError("Variant publication identity does not match its schema")
        run_ablation.validate_ablation_schema(self.schema)
        if any(ch not in "0123456789abcdef" for ch in self.publication_sha256):
            raise PublicationError("Variant publication identity is invalid")


def require_variant_instance(cursor):
    # PostgreSQL catalog visibility includes schemas on which this role has no privileges.
    cursor.execute(
        "SELECT count(*) FROM pg_catalog.pg_namespace WHERE left(nspname, 6) = 'bench_'"
    )
    row = cursor.fetchone()
    if not isinstance(row, (list, tuple)) or len(row) != 1 or type(row[0]) is not int or row[0] != 0:
        raise PublicationError("Variant operations require a separate database without a baseline schema")


def build_inputs(root, baseline_instance, publisher, reader):
    if (
        publisher.instance_id == baseline_instance or publisher.instance_id != reader.instance_id
        or publisher.username != "eih_publisher" or reader.username != "eih_reader"
    ):
        raise PublicationError("Variant publisher and reader must identify the same separate instance")
    checkpoint = require_clean_tree(root)
    route = BenchmarkRoute(*benchmark_identity(APPROVED_CORPUS, APPROVED_RECIPE), isolated=True)
    baseline = read_json(root / "evaluation/summaries/isolated_baseline_2fc9e29.json")
    if (
        baseline["instance_id"] != baseline_instance
        or any(baseline["publication"].get(key) != value for key, value in route.provenance(None).items())
        or baseline["modes"][0]["mode"] != "vector"
    ):
        raise PublicationError("Variant inputs differ from the verified vector baseline")
    specs = run_ablation.plan_frozen_variants(route, "vector", "keyword", "legacy")
    reviewed, documents, chunks = run_ablation.build_frozen_variant_contents(specs)
    publications = {}
    for item in reviewed:
        schema = item["schema"]
        publications[schema] = VariantPublication(
            schema, item["variant_sha256"], APPROVED_CORPUS, APPROVED_RECIPE, 28,
            Membership.from_corpus(documents, chunks[schema]),
        )
    local = {
        "version": 1, "kind": "separate_isolated_variant_plan",
        "git_commit": checkpoint, "baseline_instance_id": baseline_instance,
        "variant_instance_id": publisher.instance_id, "baseline": route.provenance(None),
        "baseline_report_sha256": baseline["modes"][0]["report_sha256"],
        "baseline_git_commit": baseline["git_commit"],
        "variants": reviewed,
    }
    return local, route, publications, chunks


def destination_evidence(cursor, publications, *, lock=False):
    require_variant_instance(cursor)
    require_strict_role_capabilities(cursor)
    hooks = inspect_ddl_hooks(cursor)
    if hooks["relevant_enabled"] or hooks["recognized"]:
        raise PublicationError("The variant database must have no enabled relevant DDL hooks")
    evidence = {}
    for schema, publication in sorted(publications.items()):
        if lock:
            acquire_publication_lock(cursor, publication)
        state = inspect_destination(cursor, publication, lock_existing=lock, allow_reader=True)
        if state["kind"] not in ("absent", "complete") or state["vector_extension"] != ["extensions", "0.8.2"]:
            raise PublicationError(f"Variant destination is incompatible: {schema}")
        evidence[schema] = {key: state[key] for key in ("kind", "fingerprint", "vector_extension")}
    return {"ddl_hooks": hooks, "destinations": evidence}


def inspect_plan(local, publications, publisher, reader):
    _transaction(reader, writable=False, action=require_variant_instance, required_role="eih_reader")
    evidence = _transaction(
        publisher, writable=False, action=lambda cursor: destination_evidence(cursor, publications),
        required_role="eih_publisher",
    )
    return {**local, **evidence}


def apply_plan(plan, approved, local, route, publications, chunks, publisher, reader, root):
    _require_plan_digest(plan, approved)
    active = inspect_plan(local, publications, publisher, reader)
    if canonical_json(active) != canonical_json(plan):
        raise PublicationError("Variant plan differs from the current checkout, instance or destinations")
    client = benchmark_embedding_client(route, "vector", root=root)
    prepared = {}
    by_content = {}
    for schema, publication in publications.items():
        key = digest(publication.membership.chunks)
        if key not in by_content:
            by_content[key] = prepare_rows(chunks[schema], client, publication.membership)
        prepared[schema] = by_content[key]
    if require_clean_tree(root) != local["git_commit"]:
        raise PublicationError("Variant checkout changed after vector preparation")

    def publish(cursor):
        cursor.execute("SET LOCAL lock_timeout = '5s'")
        current = destination_evidence(cursor, publications, lock=True)
        if canonical_json({**local, **current}) != canonical_json(plan):
            raise PublicationError("Variant destinations changed after approval")
        created = []
        for schema, publication in sorted(publications.items()):
            state = current["destinations"][schema]
            vector_schema = state["vector_extension"][0]
            if state["kind"] == "absent":
                publish_absent(cursor, publication, prepared[schema], vector_schema,
                               ddl_hooks=current["ddl_hooks"], allow_reader=True)
                created.append(schema)
            verify_expected_embeddings(cursor, publication, prepared[schema], vector_schema)
        require_safe_ddl_hooks(cursor, current["ddl_hooks"])
        require_variant_instance(cursor)
        return {"status": "published" if created else "already_published", "created": created}

    result = _transaction(publisher, writable=True, action=publish, required_role="eih_publisher")
    return result, prepared, client


def verified_read(reader, publication, prepared, hooks, action):
    def read(cursor):
        require_variant_instance(cursor)
        require_safe_ddl_hooks(cursor, hooks)
        state = inspect_destination(cursor, publication, allow_reader=True)
        if state["kind"] != "complete" or state["vector_extension"] != ["extensions", "0.8.2"]:
            raise PublicationError("Variant failed independent reader verification")
        vector_schema = state["vector_extension"][0]
        verify_expected_embeddings(cursor, publication, prepared, vector_schema)
        return action(cursor, vector_schema)

    return _transaction(reader, writable=False, action=read, required_role="eih_reader")


def evaluate_variants(root, output, plan, publications, prepared, reader, client):
    from backend import retrieval

    questions = read_json(root / QUESTIONS_PATH)
    query_vectors = {}
    old_cap = retrieval.MAX_CHUNKS_PER_SOURCE
    try:
        for spec in plan["variants"]:
            schema = spec["schema"]
            publication = publications[schema]
            top_k = spec["retrieval"]["top_k"]
            retrieval.MAX_CHUNKS_PER_SOURCE = spec["retrieval"]["per_source_cap"] or 0
            mode = spec["mode"]
            hybrid = spec["hybrid_keyword_mode"] or "legacy"
            rows = []
            for question in questions:
                query = question["question"]

                def embed():
                    if query not in query_vectors:
                        query_vectors[query] = benchmark_query_embedding(client, query)
                    return query_vectors[query]

                def verified(action):
                    return verified_read(reader, publication, prepared[schema], plan["ddl_hooks"], action)

                started = time.perf_counter()
                results = retrieval._search_in_relation(
                    query, top_k, mode, None, hybrid, 1.0, 1.0, 60, f"{schema}.chunks", verified, embed,
                )
                rows.append(score_question(question, results, (time.perf_counter() - started) * 1000))
            report = {
                "plan_sha256": digest(plan), "instance_id": reader.instance_id, "variant": spec,
                "metrics": at_depth(rows, top_k),
                "latency_ms": latency_summary([row["latency_ms"] for row in rows]),
                "questions": rows,
            }
            atomic_write(output / f"{spec['label']}.json", json.dumps(report, indent=2))
    finally:
        retrieval.MAX_CHUNKS_PER_SOURCE = old_cap


def main():
    from evaluation.staging import StagingConfigurationError, validate_isolated_instance_id

    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--isolated-evaluation", required=True, action="store_true")
    cli.add_argument("--baseline-instance", required=True)
    cli.add_argument("--plan", required=True, type=Path)
    cli.add_argument("--approve-plan-sha256")
    cli.add_argument("--output", type=Path)
    args = cli.parse_args()
    stage = "target configuration"
    try:
        root = PROJECT_ROOT
        if os.environ.get("DATABASE_URL") or os.environ.get("EIH_ISOLATED_DATABASE_URL"):
            raise PublicationError("Variant execution requires explicit isolated role URLs")
        baseline = validate_isolated_instance_id(args.baseline_instance)
        publisher = resolve_isolated_role("eih_publisher")
        reader = resolve_isolated_role("eih_reader")
        stage = "local variant inputs"
        local, route, publications, chunks = build_inputs(root, baseline, publisher, reader)
        if args.plan.resolve().is_relative_to(root) or bool(args.output) != bool(args.approve_plan_sha256):
            raise PublicationError("Use an external plan and supply a fresh output directory for apply")
        if not args.approve_plan_sha256:
            stage = "read-only destination inspection"
            plan = inspect_plan(local, publications, publisher, reader)
            stage = "plan output"
            with args.plan.open("x", encoding="utf-8") as stream:
                json.dump(plan, stream, indent=2)
            print(json.dumps({"plan_sha256": digest(plan), "instance_id": publisher.instance_id,
                              "destinations": plan["destinations"]}, indent=2))
            return
        if args.output.resolve().is_relative_to(root):
            raise PublicationError("Variant reports must be outside the checkout")
        plan = _read_object(args.plan, 256 * 1024)
        _require_plan_digest(plan, args.approve_plan_sha256)
        args.output.mkdir()
        stage = "approved variant publication"
        result, prepared, client = apply_plan(
            plan, args.approve_plan_sha256, local, route, publications, chunks, publisher, reader, root,
        )
        atomic_write(args.output / "publication.json", json.dumps(result, indent=2))
        stage = "variant retrieval"
        evaluate_variants(root, args.output, plan, publications, prepared, reader, client)
        print(json.dumps({"status": "evaluated", "experiment_count": len(publications)}))
    except (PublicationError, BenchmarkRoutingError, StagingConfigurationError) as exc:
        cli.exit(1, f"Variant execution failed during {stage}: {exc}\n")
    except Exception as exc:
        cli.exit(1, f"Variant execution failed during {stage}: {type(exc).__name__}\n")


if __name__ == "__main__":
    main()
