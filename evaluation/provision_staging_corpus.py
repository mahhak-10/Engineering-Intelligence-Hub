"""Preview, plan, and explicitly apply the frozen staging corpus."""

import argparse
import json
import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import unquote, urlsplit

from evaluation.benchmark_corpus import (
    PROJECT_ROOT,
    REQUIRED_SOURCE_COUNT,
    CorpusValidationError,
    FrozenCorpus,
    _read_json,
    benchmark_identity,
    embedding_recipe_sha256,
    load_frozen_corpus,
    validate_frozen_corpus,
)
from evaluation.benchmark_publication import (
    DDL_HOOK_POLICY,
    RELATIONS,
    Membership,
    Publication,
    PublicationDatabaseError,
    PublicationError,
    PublicationVerificationError,
    acquire_publication_lock,
    canonical_json,
    database_operation,
    database_sqlstate,
    digest,
    inspect_ddl_hooks,
    inspect_destination,
    prepare_rows,
    publish_absent,
    require_safe_ddl_hooks,
    require_strict_role_capabilities,
    verify_expected_embeddings,
)
from evaluation.provenance import require_clean_tree
from evaluation.staging import (
    AUTHORIZED_PROJECT_NAME,
    AUTHORIZED_PROJECT_REF,
    StagingConfigurationError,
    StagingPreflightError,
    configure_staging_database,
    resolve_isolated_role,
    validate_isolated_instance_id,
    validate_staging_identity_marker,
    verify_isolated_connection_identity,
    verify_staging_connection_identity,
)


APPROVAL_FILE = "evaluation/approved_benchmark_recipe.json"
APPROVED_CORPUS = "0d6df007f6965a0ef528194d74b73a3ae739882769992d6d78418d04f6c97a18"
APPROVED_RECIPE = "1c6bda050d5b0a9bfb862b35dac78b831300ed2fd322e1b673d2695552300d34"
_HASH = re.compile(r"[0-9a-f]{64}")
_MAX_PLAN_BYTES = 2 * 1024 * 1024


@dataclass(frozen=True)
class LocalPublication:
    checkpoint: str
    approval: dict
    publication: Publication
    chunks: list


def _read_object(path, limit):
    try:
        with path.open("rb") as stream:
            data = stream.read(limit + 1)
        if len(data) > limit:
            raise PublicationError("Provisioning input exceeds its size limit")
        value = _read_json(data)
        if not isinstance(value, dict):
            raise PublicationError("Provisioning input must be a JSON object")
        return value
    except (OSError, CorpusValidationError):
        raise PublicationError("Unable to read a valid provisioning JSON file") from None


def load_approval(root, corpus_sha256):
    approval = _read_object(root / APPROVAL_FILE, 32 * 1024)
    if (
        set(approval) != {"corpus_sha256", "recipe_sha256", "recipe"}
        or approval["corpus_sha256"] != APPROVED_CORPUS
        or approval["corpus_sha256"] != corpus_sha256
        or approval["recipe_sha256"] != APPROVED_RECIPE
        or embedding_recipe_sha256(approval["recipe"]) != APPROVED_RECIPE
    ):
        raise PublicationError("Frozen corpus or embedding recipe does not match the reviewed approval")
    return approval


def build_preview(root: Path = PROJECT_ROOT) -> dict:
    try:
        corpus = validate_frozen_corpus(root)
        checkout_status = "committed"
    except CorpusValidationError as exc:
        if str(exc) != "Frozen artifact differs from HEAD" or Path(root).resolve() != PROJECT_ROOT:
            raise
        # Offline preview may verify the approved draft before its checkpoint.
        # Live inspection and apply still require load_frozen_corpus and a clean tree.
        from scripts.review_frozen_corpus import review_candidate

        candidate = review_candidate(root)
        corpus = FrozenCorpus(
            candidate["document_count"], candidate["chunk_count"],
            candidate["chunk_source_count"], candidate["question_count"],
            REQUIRED_SOURCE_COUNT, candidate["required_sources_covered"], candidate["corpus_sha256"],
            candidate["artifacts"],
        )
        checkout_status = "approved_uncommitted_draft"
    publication = None
    if (root / APPROVAL_FILE).exists():
        approval = load_approval(root, corpus.corpus_sha256)
        schema, full_digest = benchmark_identity(corpus.corpus_sha256, approval["recipe_sha256"])
        publication = {"schema": schema, "publication_sha256": full_digest}
    return {
        "mode": "offline_preview",
        "checkout_status": checkout_status,
        **asdict(corpus),
        "embedding_recipe_status": "approved" if publication is not None else "not_approved",
        "embedding_recipe_sha256": APPROVED_RECIPE if publication is not None else None,
        "publication_identity": publication,
        "database_access": "not_requested",
    }


def _load_local(root):
    checkpoint = _checkpoint(root)
    corpus, documents, chunks = load_frozen_corpus(root)
    approval = load_approval(root, corpus.corpus_sha256)
    schema, publication_sha256 = benchmark_identity(corpus.corpus_sha256, approval["recipe_sha256"])
    publication = Publication(
        schema, publication_sha256, corpus.corpus_sha256, approval["recipe_sha256"],
        corpus.required_source_count, Membership.from_corpus(documents, chunks),
    )
    if _checkpoint(root) != checkpoint:
        raise PublicationError("The checkout changed during corpus validation")
    return LocalPublication(checkpoint, approval, publication, chunks)


def _checkpoint(root):
    try:
        return require_clean_tree(root)
    except (OSError, RuntimeError):
        raise PublicationError("Provisioning requires a clean committed checkout") from None
    except Exception as exc:
        raise PublicationError(f"Unable to verify the checkout: {type(exc).__name__}") from None


def _configured_pooler():
    os.environ["PYTHON_DOTENV_DISABLED"] = "1"
    target = configure_staging_database()
    if target.endpoint_kind != "session_pooler":
        raise PublicationError("Benchmark provisioning requires the marker-verified staging session pooler")
    validate_staging_identity_marker()
    return target


def _configured_target(isolated=False, *, role="eih_publisher"):
    return resolve_isolated_role(role) if isolated else _configured_pooler()


def _target_binding(target):
    binding = {
        "project": ("isolated-evaluation" if target.endpoint_kind == "isolated_postgresql"
                    else AUTHORIZED_PROJECT_NAME),
        "project_ref": AUTHORIZED_PROJECT_REF,
        "host": target.host,
        "port": target.port,
        "endpoint_kind": target.endpoint_kind,
        "database": target.database,
        "username": target.username,
    }
    if target.endpoint_kind == "isolated_postgresql":
        binding["instance_id"] = validate_isolated_instance_id(target.instance_id)
    return binding


def _plan(local, target, state, ddl_hooks):
    publication = local.publication
    membership = publication.membership
    recipe = local.approval["recipe"]
    return {
        "version": 4,
        "git_commit": local.checkpoint,
        "corpus_sha256": publication.corpus_sha256,
        "recipe_sha256": publication.recipe_sha256,
        "model_sha256": recipe["model_sha256"],
        "tokenizer_sha256": recipe["tokenizer_sha256"],
        "publication_sha256": publication.publication_sha256,
        "schema": publication.schema,
        "target": _target_binding(target),
        "required_sources": publication.required_sources,
        "documents": membership.documents,
        "chunks": [
            {"chunk_id": row[0], "content_sha256": row[1], "source_path": row[2],
             "record_sha256": digest(row)}
            for row in membership.chunks
        ],
        "destination": state,
        "ddl_hooks": ddl_hooks,
        "independent_embeddings_verified": False,
        "insert_documents": [row[0] for row in membership.documents] if state["kind"] == "absent" else [],
        "insert_chunks": [row[0] for row in membership.chunks] if state["kind"] == "absent" else [],
    }


def _check_destination_plan(state, publication):
    if not isinstance(state, dict) or set(state) != {
        "kind", "vector_extension", "relations", "fingerprint", "matching_documents",
        "matching_chunks", "conflicting_documents", "conflicting_chunks", "conflicts",
    }:
        raise PublicationError("Invalid destination state in reviewed plan")
    vector = state["vector_extension"]
    if (
        state["kind"] not in ("absent", "complete")
        or state["conflicts"] != []
        or state["conflicting_documents"] != []
        or state["conflicting_chunks"] != []
        or not isinstance(state["fingerprint"], str)
        or not _HASH.fullmatch(state["fingerprint"])
        or not isinstance(vector, list) or len(vector) != 2
        or not all(isinstance(value, str) and 0 < len(value) < 64 for value in vector)
    ):
        raise PublicationError("The reviewed plan describes an invalid or conflicting destination")
    absent = state["kind"] == "absent"
    if (
        state["relations"] != ([] if absent else list(RELATIONS))
        or state["matching_documents"] != ([] if absent else [row[0] for row in publication.membership.documents])
        or state["matching_chunks"] != ([] if absent else [row[0] for row in publication.membership.chunks])
    ):
        raise PublicationError("Destination membership in the reviewed plan is inconsistent")


def _require_plan_digest(plan, approved_digest):
    if not isinstance(plan, dict):
        raise PublicationError("Reviewed plan must be a JSON object")
    if not isinstance(approved_digest, str) or not _HASH.fullmatch(approved_digest):
        raise PublicationError("A lowercase SHA-256 plan approval digest is required")
    try:
        actual_digest = digest(plan)
    except (TypeError, ValueError, RecursionError):
        raise PublicationError("Reviewed plan cannot be serialized canonically") from None
    if actual_digest != approved_digest:
        raise PublicationError("Reviewed plan SHA-256 does not match the approved digest")


def _validate_plan(plan, local, target):
    if target.endpoint_kind == "isolated_postgresql":
        reviewed_target = plan.get("target")
        if not isinstance(reviewed_target, dict):
            raise PublicationError("Reviewed plan has no isolated target binding")
        try:
            reviewed_instance = validate_isolated_instance_id(reviewed_target.get("instance_id"))
            current_instance = validate_isolated_instance_id(target.instance_id)
        except StagingConfigurationError as exc:
            raise PublicationError(str(exc)) from None
        if reviewed_instance != current_instance:
            raise PublicationError("Reviewed plan belongs to a different isolated database instance")
    state = plan.get("destination")
    _check_destination_plan(state, local.publication)
    hooks = plan.get("ddl_hooks")
    if (
        not isinstance(hooks, dict) or set(hooks) != {"fingerprint", "policy", "recognized", "relevant_enabled"}
        or hooks["policy"] != DDL_HOOK_POLICY
        or hooks["recognized"] not in ([], ["pgrst_ddl_watch"])
        or not isinstance(hooks["fingerprint"], str) or not _HASH.fullmatch(hooks["fingerprint"])
        or type(hooks["relevant_enabled"]) is not int or hooks["relevant_enabled"] < 0
    ):
        raise PublicationError("Invalid DDL event-trigger evidence in reviewed plan")
    if hooks["relevant_enabled"]:
        raise PublicationError("Reviewed plan contains enabled DDL event hooks")
    if canonical_json(plan) != canonical_json(_plan(local, target, state, hooks)):
        raise PublicationError("Reviewed plan does not match this checkpoint, corpus, or staging target")
    return state, hooks


def _prepare(local, root):
    recipe = local.approval["recipe"]
    model = root / "models/bge-small-en-v1.5/onnx/model.onnx"
    tokenizer = Path.home() / (
        ".cache/huggingface/hub/models--BAAI--bge-small-en-v1.5/snapshots/"
        "5c38ec7c405ec4b44b94cc5a9bb96e735b38267a/tokenizer.json"
    )
    try:
        from backend.embedding_client import EmbeddingClient, PinnedEmbeddingAssets

        client = EmbeddingClient(pinned_assets=PinnedEmbeddingAssets(
            model, tokenizer, recipe["model_sha256"], recipe["tokenizer_sha256"],
            recipe["model_provenance"], recipe["tokenizer_provenance"],
        ))
        if (
            client.embedding_recipe_sha256 != APPROVED_RECIPE
            or canonical_json(client.embedding_recipe) != canonical_json(recipe)
        ):
            raise PublicationError("Local embedding runtime does not match the approved recipe")
        return prepare_rows(local.chunks, client, local.publication.membership)
    except PublicationError:
        raise
    except Exception as exc:
        raise PublicationError(f"Embedding preparation failed: {type(exc).__name__}") from None


def _transaction(target, *, writable, action, connection_factory=None, required_role=None):
    from pg8000.dbapi import DatabaseError

    connection = cursor = None
    result = None
    operation = "database connection"
    committed = False
    verification_error = None
    try:
        # The disposable fixture supplies its own guarded connection and
        # substitutes the staging attestor. The stock attestor rejects None.
        if target is None and (not callable(connection_factory) or writable or required_role is not None):
            raise PublicationError("A database target is required outside guarded read-only inspection")
        isolated = target is not None and target.endpoint_kind == "isolated_postgresql"
        if (isolated
                and (required_role not in ("eih_publisher", "eih_reader")
                     or target.username != required_role
                     or (writable and required_role != "eih_publisher"))):
            raise PublicationError("Isolated database role does not match the requested operation")
        # _configured_pooler runs before either live command enters this function.
        if connection_factory is None:
            if isolated:
                from pg8000.dbapi import connect
                parsed = urlsplit(target.url)
                connection_factory = lambda: connect(
                    host=target.host, port=target.port, database=target.database,
                    user=target.username, password=unquote(parsed.password), ssl_context=False,
                    timeout=10,
                )
            else:
                from backend.db import get_connection
                connection_factory = get_connection
        connection = connection_factory()
        operation = "transaction initialization"
        if connection.autocommit is not False:
            raise PublicationError("Provisioning requires a non-autocommit connection")
        cursor = connection.cursor()
        with database_operation("set_transaction_mode"):
            cursor.execute(
                "SET TRANSACTION ISOLATION LEVEL READ COMMITTED, READ WRITE" if writable else
                "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"
            )
        if not writable:
            _verify_access_mode(cursor, "on")
        with database_operation("set_transaction_search_path"):
            cursor.execute("SET LOCAL search_path = pg_catalog, pg_temp")
        operation = "connection identity verification"
        if isolated:
            try:
                verify_isolated_connection_identity(connection, target)
            except StagingPreflightError as exc:
                raise PublicationError(f"Isolated connection identity verification failed: {exc}") from None
        else:
            verify_staging_connection_identity(connection, target, require_pooler_marker=True)
        if writable:
            _verify_access_mode(cursor, "off")
        operation = "destination inspection or publication"
        pending = action(cursor)
        if writable and pending["status"] == "published":
            try:
                connection.commit()
            except BaseException as exc:
                sqlstate = database_sqlstate(exc) if isinstance(exc, DatabaseError) else None
                detail = f" (commit_publication, SQLSTATE {sqlstate})" if sqlstate else ""
                raise PublicationError(
                    f"Commit outcome is unknown; run read-only inspection before any retry{detail}"
                ) from None
            committed = True
        result = pending
    except PublicationVerificationError as exc:
        verification_error = exc
        raise
    except PublicationError:
        raise
    except DatabaseError as exc:
        verification_error = PublicationDatabaseError(operation.replace(" ", "_"), exc)
        raise verification_error from None
    except Exception as exc:
        raise PublicationError(f"Provisioning failed during {operation}: {type(exc).__name__}") from None
    finally:
        if connection is not None:
            cleanup_error = None
            failed_steps = []
            steps = []
            if cursor is not None:
                steps.append((cursor, "close", "cursor closure"))
            if not committed:
                steps.append((connection, "rollback", "rollback"))
            steps.append((connection, "close", "connection closure"))
            for resource, method, label in steps:
                try:
                    getattr(resource, method)()
                except BaseException as exc:
                    failed_steps.append(method)
                    if cleanup_error is None:
                        cleanup_error = f"Provisioning cleanup failed during {label}: {type(exc).__name__}"
            if verification_error is not None:
                verification_error.diagnostic["rollback"] = (
                    "failed" if "rollback" in failed_steps else "acknowledged"
                )
                if failed_steps:
                    verification_error.diagnostic["cleanup_failures"] = failed_steps
            if cleanup_error and result is not None:
                if committed:
                    cleanup_error += "; commit returned successfully, verify by read-only inspection"
                raise PublicationError(cleanup_error) from None
    return result


def _verify_access_mode(cursor, expected):
    with database_operation("verify_transaction_access_mode"):
        cursor.execute("SHOW transaction_read_only")
        mode = cursor.fetchone()
    if not isinstance(mode, (tuple, list)) or len(mode) != 1 or mode[0] != expected:
        raise PublicationError("Database transaction access mode does not match the command")


def inspect_staging(root, *, isolated=False):
    local = _load_local(root)
    target = _configured_target(isolated, role="eih_publisher")
    def inspect(cursor):
        require_strict_role_capabilities(cursor)
        state = (inspect_destination(cursor, local.publication, allow_reader=True)
                 if isolated else inspect_destination(cursor, local.publication))
        return _plan(
            local, target, state,
            inspect_ddl_hooks(cursor),
        )

    return _transaction(target, writable=False, action=inspect,
                        required_role="eih_publisher" if isolated else None)


def _check_current_permissions(target):
    _transaction(
        target, writable=False, action=require_strict_role_capabilities,
        required_role="eih_publisher" if target.endpoint_kind == "isolated_postgresql" else None,
    )


def apply_reviewed_plan(root, plan, approved_digest, *, isolated=False):
    _require_plan_digest(plan, approved_digest)
    local = _load_local(root)
    target = _configured_target(isolated, role="eih_publisher")
    expected_state, expected_hooks = _validate_plan(plan, local, target)
    _check_current_permissions(target)
    # Inspection attests only stored state. Reuse needs its own independent
    # expectations, prepared before connecting or taking publication locks.
    prepared = _prepare(local, root)
    if _checkpoint(root) != local.checkpoint:
        raise PublicationError("The checkout changed after plan validation")
    publication = local.publication

    def execute(cursor):
        with database_operation("set_publication_lock_timeout"):
            cursor.execute("SET LOCAL lock_timeout = '5s'")
        acquire_publication_lock(cursor, publication)
        require_strict_role_capabilities(cursor)
        state = (inspect_destination(cursor, publication, lock_existing=True, allow_reader=True)
                 if isolated else inspect_destination(cursor, publication, lock_existing=True))
        if canonical_json(state) != canonical_json(expected_state):
            raise PublicationError("Destination changed after review; run read-only inspection again")
        vector_schema = state["vector_extension"][0]
        if state["kind"] == "complete":
            require_safe_ddl_hooks(cursor, expected_hooks)
            verify_expected_embeddings(cursor, publication, prepared, vector_schema)
            status = "already_published"
        else:
            if isolated:
                publish_absent(cursor, publication, prepared, vector_schema, ddl_hooks=expected_hooks,
                               allow_reader=True)
            else:
                publish_absent(cursor, publication, prepared, vector_schema, ddl_hooks=expected_hooks)
            status = "published"
        return {
            "status": status,
            "schema": publication.schema,
            "publication_sha256": publication.publication_sha256,
            "approved_plan_sha256": approved_digest,
            "independent_embeddings_verified": True,
        }

    return _transaction(target, writable=True, action=execute,
                        required_role="eih_publisher" if isolated else None)


class ProvisionParser(argparse.ArgumentParser):
    def error(self, _message):
        self.print_usage()
        self.exit(2, "Invalid provisioning arguments; use --help\n")


def main(argv=None):
    parser = ProvisionParser(description=__doc__, allow_abbrev=False)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--inspect-staging", action="store_true")
    modes.add_argument("--apply", action="store_true")
    parser.add_argument("--plan-out", type=Path)
    parser.add_argument("--plan", type=Path)
    parser.add_argument("--approve-plan-sha256")
    parser.add_argument("--isolated-evaluation", action="store_true")
    args = parser.parse_args(argv)
    if (
        args.inspect_staging != (args.plan_out is not None)
        or (args.apply and (args.plan is None or args.approve_plan_sha256 is None))
        or (not args.apply and (args.plan is not None or args.approve_plan_sha256 is not None))
    ):
        parser.error("invalid combination")
    try:
        if args.inspect_staging:
            # Exclusive creation prevents overwriting a prior plan or any other file.
            if args.plan_out.exists():
                raise PublicationError("Plan output already exists")
            plan = inspect_staging(PROJECT_ROOT, isolated=args.isolated_evaluation)
            try:
                with args.plan_out.open("xb") as output:
                    output.write(canonical_json(plan) + b"\n")
            except OSError:
                raise PublicationError("Unable to create the new provisioning plan file") from None
            result = {"mode": "inspection", "plan_sha256": digest(plan), "destination": plan["destination"]["kind"]}
        elif args.apply:
            plan = _read_object(args.plan, _MAX_PLAN_BYTES)
            plan_target = plan.get("target")
            if not isinstance(plan_target, dict):
                raise PublicationError("Reviewed plan has no valid target binding")
            if plan_target.get("endpoint_kind") == "isolated_postgresql" and not args.isolated_evaluation:
                raise PublicationError("Isolated plans require --isolated-evaluation")
            if plan_target.get("endpoint_kind") != "isolated_postgresql" and args.isolated_evaluation:
                raise PublicationError("Supabase plans cannot use --isolated-evaluation")
            result = apply_reviewed_plan(PROJECT_ROOT, plan, args.approve_plan_sha256,
                                         isolated=args.isolated_evaluation)
        else:
            result = build_preview()
    except (PublicationError, CorpusValidationError, StagingConfigurationError) as exc:
        parser.exit(1, f"Frozen corpus provisioning failed: {exc}\n")
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
