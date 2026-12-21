"""Resume an approved variant run using the implementation in the planned checkout."""

import argparse
import json
import os
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace


@contextmanager
def run_lock(output):
    import msvcrt

    output.mkdir(exist_ok=True)
    with (output / ".lock").open("a+b") as lock:
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def destination_decision(plan, current):
    if current == plan:
        return "publish"
    approved = plan["destinations"]
    observed = current["destinations"]
    if current["ddl_hooks"] == plan["ddl_hooks"] and set(observed) == set(approved) and all(
        state["kind"] == "complete" and state["vector_extension"] == approved[schema]["vector_extension"]
        for schema, state in observed.items()
    ):
        return "verify_only"
    return "refuse"


def evaluate_in_snapshot(v, retrieval, reader, publication, prepared, hooks,
                         spec, questions, rows, query_vectors, client, save):
    """Verify once and run all remaining queries against that same snapshot."""
    from evaluation.benchmark_publication import PublicationVerificationError, database_operation
    from pg8000.exceptions import InterfaceError

    schema = publication.schema
    top_k = spec["retrieval"]["top_k"]

    def read(cursor, vector_schema):
        cursor.execute("SET LOCAL statement_timeout = '6s'")
        cursor.execute("SET LOCAL lock_timeout = '3s'")
        cursor.execute("SET LOCAL idle_in_transaction_session_timeout = '60s'")
        for question in questions[len(rows):]:
            query = question["question"]

            def embed():
                if query not in query_vectors:
                    query_vectors[query] = v.benchmark_query_embedding(client, query)
                return query_vectors[query]

            def search(action):
                with database_operation("variant_question"):
                    try:
                        return action(cursor, vector_schema)
                    except InterfaceError as exc:
                        if isinstance(exc.__cause__, TimeoutError):
                            raise PublicationVerificationError(
                                "variant_question", "unverified", ("socket_timeout",),
                            ) from None
                        raise

            started = time.perf_counter()
            results = retrieval._search_in_relation(
                query, top_k, spec["mode"], None, spec["hybrid_keyword_mode"] or "legacy",
                1.0, 1.0, 60, f"{schema}.chunks", search, embed,
            )
            rows.append(v.score_question(question, results, (time.perf_counter() - started) * 1000))
            save(rows)

    v.verified_read(reader, publication, prepared, hooks, read)


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--baseline-instance", required=True)
    cli.add_argument("--plan", required=True, type=Path)
    cli.add_argument("--approve-plan-sha256", required=True)
    cli.add_argument("--output", required=True, type=Path)
    cli.add_argument("--evaluation-only", action="store_true")
    args = cli.parse_args()

    # This operator tool deliberately loads the committed implementation, not
    # the primary checkout. The approved plan retains its original checkpoint.
    root = Path.cwd().resolve()
    sys.path.insert(0, str(root))
    if os.environ.get("PYTHON_DOTENV_DISABLED") != "1" or any(
        os.environ.get(key) for key in ("DATABASE_URL", "EIH_ISOLATED_DATABASE_URL", "PYTHONPATH")
    ):
        cli.exit(1, "Resume requires explicit isolated role URLs and disabled dotenv.\n")
    from evaluation import frozen_variant_execution as v
    from evaluation.benchmark_publication import PublicationVerificationError
    from evaluation.review_readonly_probes import validate_rows
    from evaluation.staging import StagingConfigurationError, validate_isolated_instance_id
    from backend import retrieval

    stage = "approval and checkout"
    try:
        if v.PROJECT_ROOT.resolve() != root or args.output.resolve().is_relative_to(root):
            raise v.PublicationError("Use the planned checkout and an external results directory")
        plan = v._read_object(args.plan, 256 * 1024)
        v._require_plan_digest(plan, args.approve_plan_sha256)
        baseline = validate_isolated_instance_id(args.baseline_instance)
        reader = v.resolve_isolated_role("eih_reader")
        publisher = (SimpleNamespace(instance_id=reader.instance_id, username="eih_publisher")
                     if args.evaluation_only else v.resolve_isolated_role("eih_publisher"))
        local, route, publications, chunks = v.build_inputs(root, baseline, publisher, reader)
        if plan != {**local, "ddl_hooks": plan.get("ddl_hooks"), "destinations": plan.get("destinations")}:
            raise v.PublicationError("Plan does not match the committed inputs or instance")
        if set(plan["destinations"]) != set(publications) or any(
            state["kind"] != "absent" for state in plan["destinations"].values()
        ):
            raise v.PublicationError("Resume requires the original approved all-absent plan")
        with run_lock(args.output):
            paths = {spec["label"]: args.output / f"{spec['label']}.json" for spec in plan["variants"]}
            receipt = args.output / "publication.json"
            verified = {
                "plan_sha256": args.approve_plan_sha256, "instance_id": reader.instance_id,
                "independently_verified": len(publications),
            }
            stage = "saved publication and report verification"
            if args.evaluation_only and not receipt.is_file():
                raise v.PublicationError("Evaluation-only recovery requires the saved reader verification receipt")
            if receipt.is_file():
                saved = v.read_json(receipt)
                if (
                    any(saved.get(key) != value for key, value in verified.items())
                    or (saved.get("status"), sorted(saved.get("created", []))) not in (
                        ("published", sorted(publications)), ("already_published", []),
                    )
                ):
                    raise v.PublicationError("Saved verification receipt differs from the approved run")
            questions = v.read_json(root / v.QUESTIONS_PATH)
            pending = []
            for spec in plan["variants"]:
                schema = spec["schema"]
                top_k = spec["retrieval"]["top_k"]
                report_path = paths[spec["label"]]
                progress = args.output / f".{spec['label']}.progress.json"
                provenance = {
                    "plan_sha256": args.approve_plan_sha256, "instance_id": reader.instance_id, "variant": spec,
                }
                saved_path = report_path if report_path.exists() else progress
                rows = []
                if saved_path.exists():
                    report = v.read_json(saved_path)
                    rows = report["questions"]
                    if any(report.get(k) != val for k, val in provenance.items()):
                        raise v.PublicationError("Saved variant report has different provenance")
                    if not isinstance(rows, list) or any(
                        not isinstance(row, dict) or row.get("latency_ms", -1) < 0 for row in rows
                    ):
                        raise v.PublicationError("Saved variant rows are malformed")
                    validate_rows(rows, {"top_k": top_k}, questions,
                                  {chunk["chunk_id"]: chunk for chunk in chunks[schema]})
                    if saved_path == report_path:
                        if (len(rows) != len(questions) or report["metrics"] != v.at_depth(rows, top_k)
                                or report["latency_ms"] != v.latency_summary([row["latency_ms"] for row in rows])):
                            raise v.PublicationError("Saved variant report metrics or question count differ")
                        continue
                    if report.get("latency_scope") != "query_only":
                        raise v.PublicationError("Saved variant checkpoint has unknown timing provenance")
                pending.append((spec, report_path, progress, provenance, rows))
            if args.evaluation_only and not pending:
                print(json.dumps({"status": "evaluated", "experiment_count": len(paths), "new_reports": 0}))
                return

            stage = "read-only destination inspection"
            decision = "verify_only" if args.evaluation_only else destination_decision(
                plan, v.inspect_plan(local, publications, publisher, reader),
            )
            if decision == "publish":
                if receipt.exists() or any(path.exists() for path in paths.values()):
                    raise v.PublicationError("Saved results exist but variant destinations are absent")
                stage = "approved publication"
                result, prepared, client = v.apply_plan(
                    plan, args.approve_plan_sha256, local, route, publications, chunks, publisher, reader, root,
                )
            elif decision == "verify_only":
                stage = "independent vector preparation for read-only recovery"
                client = v.benchmark_embedding_client(route, "vector", root=root)
                prepared, by_membership = {}, {}
                needed = ({spec["schema"] for spec, *_ in pending} if args.evaluation_only else publications)
                for schema in needed:
                    publication = publications[schema]
                    fingerprint = v.digest(publication.membership.chunks)
                    if fingerprint not in by_membership:
                        by_membership[fingerprint] = v.prepare_rows(chunks[schema], client, publication.membership)
                    prepared[schema] = by_membership[fingerprint]
                if v.require_clean_tree(root) != local["git_commit"]:
                    raise v.PublicationError("The planned checkout changed during recovery")
                result = {"status": "already_published", "created": []}
            else:
                raise v.PublicationError("Destination drift or mixed state requires a fresh inspection")
            if not receipt.exists():
                stage = "independent reader verification"
                for schema, publication in publications.items():
                    v.verified_read(reader, publication, prepared[schema], plan["ddl_hooks"], lambda *_: None)
                v.atomic_write(receipt, json.dumps({**result, **verified}, indent=2))
            query_vectors = {}
            recovery_available = True
            old_cap = retrieval.MAX_CHUNKS_PER_SOURCE
            try:
                for spec, report_path, progress, provenance, rows in pending:
                    stage = f"variant evaluation ({spec['label']})"
                    schema = spec["schema"]
                    top_k = spec["retrieval"]["top_k"]
                    retrieval.MAX_CHUNKS_PER_SOURCE = spec["retrieval"]["per_source_cap"] or 0
                    metadata = {**provenance, "latency_scope": "query_only"}

                    def save(items):
                        v.atomic_write(progress, json.dumps({**metadata, "questions": items}, indent=2))

                    while True:
                        try:
                            evaluate_in_snapshot(
                                v, retrieval, reader, publications[schema], prepared[schema], plan["ddl_hooks"],
                                spec, questions, rows, query_vectors, client, save,
                            )
                            break
                        except PublicationVerificationError as exc:
                            if (not recovery_available or exc.diagnostic["stage"] != "variant_question"
                                    or "close" in exc.diagnostic.get("cleanup_failures", [])
                                    or (exc.diagnostic.get("sqlstate") not in ("57014", "55P03")
                                        and exc.diagnostic["codes"] != ["socket_timeout"])):
                                raise
                            recovery_available = False
                            print("Query timed out. Opening one new verified snapshot.", file=sys.stderr, flush=True)
                    v.atomic_write(report_path, json.dumps({
                        **metadata, "metrics": v.at_depth(rows, top_k), "questions": rows,
                        "latency_ms": v.latency_summary([row["latency_ms"] for row in rows]),
                    }, indent=2))
            finally:
                retrieval.MAX_CHUNKS_PER_SOURCE = old_cap
            print(json.dumps({"status": "evaluated", "experiment_count": len(paths), "new_reports": len(pending)}))
    except (v.PublicationError, v.BenchmarkRoutingError, StagingConfigurationError) as exc:
        cli.exit(1, f"Variant run failed during {stage}: {exc}\n")
    except Exception as exc:
        cli.exit(1, f"Variant run failed during {stage}: {type(exc).__name__}\n")


if __name__ == "__main__":
    main()
