import copy
import json
import re
import subprocess
import sys
import traceback
import unittest
from types import SimpleNamespace

import pytest
from pg8000.dbapi import Cursor as PgCursor, DatabaseError

from evaluation import benchmark_publication as db
from evaluation import provision_staging_corpus as loader
from evaluation.benchmark_corpus import PROJECT_ROOT, benchmark_identity
from evaluation.staging import (
    StagingConfigurationError,
    StagingDatabaseTarget,
    resolve_isolated_role,
    resolve_staging_database,
)
from integration.evaluation import cases as isolated_cases
from tests.test_staging_preflight import DIRECT_URL, IDENTITY_MARKER, POOLER_URL, PROJECT_REF


CHECK_CURRENT_PERMISSIONS = loader._check_current_permissions
CHECKPOINT = loader._checkpoint


@pytest.fixture
def local():
    approval = loader.load_approval(PROJECT_ROOT, loader.APPROVED_CORPUS)
    schema, publication_digest = benchmark_identity(loader.APPROVED_CORPUS, loader.APPROVED_RECIPE)
    documents = [{"path": "knowledge_base/a", "repo": "fixture", "type": "doc"}]
    chunks = [{
        "chunk_id": "a" * 64, "content_hash": "a" * 64, "source_path": documents[0]["path"],
        "repo": "fixture", "doc_type": "doc", "heading_path": None, "symbol": None,
        "start_line": 1, "end_line": 1, "text": "private body used only in fixture",
    }]
    publication = db.Publication(
        schema, publication_digest, loader.APPROVED_CORPUS, loader.APPROVED_RECIPE, 1,
        db.Membership.from_corpus(documents, chunks),
    )
    return loader.LocalPublication("f" * 40, approval, publication, chunks)


def state(local, kind="absent"):
    membership = local.publication.membership
    complete = kind == "complete"
    return db._state(
        kind, ["extensions", "0.8.0"], list(db.RELATIONS) if complete else [],
        [kind], documents=[row[0] for row in membership.documents] if complete else [],
        chunks=[row[0] for row in membership.chunks] if complete else [],
        conflicts=("relation conflict",) if kind == "conflict" else (),
    )


SAFE_HOOKS = {
    "fingerprint": db.digest([[["origin", None, True]], []]),
    "policy": db.DDL_HOOK_POLICY, "recognized": [], "relevant_enabled": 0,
}

WATCH_FUNCTION = [
    "supabase_admin", "extensions", "pgrst_ddl_watch", "supabase_admin", "plpgsql",
    "", "event_trigger", "f", False, ['search_path=""'], "v", "u", False, False,
    False, "0d19428db507118f0e3a9451ba8aa9a7d2d7ded28c79ada5e830fa7d80ba022b",
]


def hook_row(name="pgrst_ddl_watch", event="ddl_command_end", enabled="O", tags=None):
    return [19, name, event, 2, 44, enabled, tags, *WATCH_FUNCTION]


def plan_for(local, target, destination):
    return loader._plan(local, target, destination, SAFE_HOOKS)


class Cursor:
    def __init__(self, connection):
        self.connection = connection
        self.value = None

    def execute(self, sql, params=()):
        self.connection.calls.append(("sql", sql, params))
        if sql == "SHOW transaction_read_only":
            self.value = [self.connection.mode]
        elif "current_database()" in sql:
            self.value = self.connection.roles
        elif "project_identity" in sql:
            self.value = self.connection.markers
        elif "pg_stat_ssl" in sql:
            self.value = None
        elif "WITH capability_flags" in sql:
            self.value = self.connection.capability_counts
        elif "pg_try_advisory_xact_lock" in sql:
            self.value = [self.connection.locked]
        elif "current_setting('session_replication_role')" in sql:
            self.value = self.connection.hook_settings
        elif "FROM pg_catalog.pg_event_trigger" in sql:
            if self.connection.hook_error:
                raise OSError("private catalog query details")
            self.value = self.connection.hooks

    def executemany(self, sql, params):
        self.connection.calls.append(("batch", sql, params))

    def fetchone(self):
        return self.value

    def fetchall(self):
        return self.value

    def close(self):
        self.connection.calls.append(("cursor close",))


class Connection:
    autocommit = False

    def __init__(self, target):
        self.calls = []
        self.mode = "off"
        self.client_tls_version = "TLSv1.3"
        self.staging_endpoint = target.endpoint
        self.roles = ["postgres", "postgres", "postgres"]
        self.markers = [["engineering-hub-staging", PROJECT_REF, IDENTITY_MARKER]]
        self.locked = True
        self.commit_error = False
        self.rollback_error = False
        self.close_error = False
        self.hook_settings = [["origin", None, True]]
        self.hooks = []
        self.capability_counts = [[0, 0, 0]]
        self.hook_error = False

    def cursor(self):
        return Cursor(self)

    def commit(self):
        self.calls.append(("commit",))
        if self.commit_error:
            raise OSError("private transport error")

    def rollback(self):
        self.calls.append(("rollback",))
        if self.rollback_error:
            raise OSError("private rollback error")

    def close(self):
        self.calls.append(("close",))
        if self.close_error:
            raise OSError("private closure error")


@pytest.fixture
def environment(local, monkeypatch):
    target = resolve_staging_database({"EIH_STAGING_DATABASE_URL": POOLER_URL})
    monkeypatch.setenv("EIH_STAGING_IDENTITY_MARKER", IDENTITY_MARKER)
    monkeypatch.setattr(loader, "_load_local", lambda _root: local)
    monkeypatch.setattr(loader, "_configured_pooler", lambda: target)
    monkeypatch.setattr(loader, "_checkpoint", lambda _root: local.checkpoint)
    monkeypatch.setattr(loader, "_check_current_permissions", lambda _target: None)
    connection = Connection(target)
    connects = []

    def connect():
        connects.append(connection)
        return connection

    monkeypatch.setattr("backend.db.get_connection", connect)
    return target, connection, connects


def test_approved_draft_preview_is_offline_and_not_live_ready(local, environment, monkeypatch):
    _, _, connects = environment

    def forbidden(*args):
        pytest.fail("Offline preview must not configure staging or load embeddings")

    monkeypatch.setattr(loader, "_configured_pooler", forbidden)
    monkeypatch.setattr(loader, "_prepare", forbidden)
    preview = loader.build_preview()
    assert preview["checkout_status"] in {"approved_uncommitted_draft", "committed"}
    assert preview["corpus_sha256"] == loader.APPROVED_CORPUS
    assert preview["publication_identity"]["schema"] == local.publication.schema
    assert not connects


def test_approved_draft_cannot_enter_live_loader(environment, monkeypatch):
    _, _, connects = environment
    monkeypatch.setattr(loader, "require_clean_tree", lambda _: (_ for _ in ()).throw(
        RuntimeError("synthetic dirty checkout")
    ))
    with pytest.raises(db.PublicationError, match="clean committed checkout"):
        CHECKPOINT(PROJECT_ROOT)
    assert not connects


def test_offline_draft_preview_rejects_unapproved_identity(monkeypatch):
    from scripts import review_frozen_corpus

    def dirty_checkout(_root):
        raise loader.CorpusValidationError("Frozen artifact differs from HEAD")

    candidate = review_frozen_corpus.review_candidate()
    monkeypatch.setattr(loader, "validate_frozen_corpus", dirty_checkout)
    monkeypatch.setattr(review_frozen_corpus, "review_candidate", lambda _root: {
        **candidate, "corpus_sha256": "0" * 64,
    })
    with pytest.raises(db.PublicationError, match="reviewed approval"):
        loader.build_preview()


@pytest.mark.parametrize("argv", [
    ["--ins", "--plan-out", "fixture.json"],
    ["--inspect-staging", "--apply"],
    ["--apply", "--plan", "fixture.json"],
    ["--plan-out", "fixture.json"],
])
def test_cli_rejects_ambiguous_modes(argv, environment, capsys):
    _, _, connects = environment
    with pytest.raises(SystemExit) as failure:
        loader.main(argv)
    assert failure.value.code == 2
    assert "Invalid provisioning arguments" in capsys.readouterr().err
    assert not connects


@pytest.mark.parametrize("key", ["corpus_sha256", "recipe_sha256", "recipe"])
def test_rejects_modified_approval(tmp_path, key):
    approval = loader.load_approval(PROJECT_ROOT, loader.APPROVED_CORPUS)
    if key == "recipe":
        approval[key]["query_input"] = "unexpected new prefix"
    else:
        approval[key] = "0" * 64
    file = tmp_path / loader.APPROVAL_FILE
    file.parent.mkdir()
    file.write_bytes(db.canonical_json(approval))
    with pytest.raises(db.PublicationError, match="reviewed approval"):
        loader.load_approval(tmp_path, loader.APPROVED_CORPUS)


def test_plan_read_only_and_sanitized(local, environment, monkeypatch):
    target, connection, connects = environment
    connection.mode = "on"

    def inspect(cursor, publication):
        assert cursor.connection is connection
        assert publication == local.publication
        assert any("project_identity" in call[1] for call in connection.calls if call[0] == "sql")
        return state(local)

    monkeypatch.setattr(loader, "inspect_destination", inspect)
    plan = loader.inspect_staging(PROJECT_ROOT)
    assert connects == [connection]
    assert connection.calls[0][1].endswith("REPEATABLE READ, READ ONLY")
    assert connection.calls[-2:] == [("rollback",), ("close",)]
    assert plan == plan_for(local, target, state(local))
    assert plan["independent_embeddings_verified"] is False
    encoded = db.canonical_json(plan)
    for private in (IDENTITY_MARKER, POOLER_URL, local.chunks[0]["text"]):
        assert private.encode() not in encoded


@pytest.mark.parametrize("field", ["schema", "git_commit", "recipe_sha256", "corpus_sha256", "chunks", "target"])
def test_valid_digest_cannot_authorize_modified_plan(local, environment, field):
    target, _, connects = environment
    plan = plan_for(local, target, state(local))
    plan[field] = "bad; DROP SCHEMA public"
    with pytest.raises(db.PublicationError, match="does not match this checkpoint"):
        loader.apply_reviewed_plan(PROJECT_ROOT, plan, db.digest(plan))
    assert not connects


@pytest.mark.parametrize("approved_digest", ["bad", "0" * 64])
def test_invalid_plan_approval_never_connects(local, environment, approved_digest):
    target, _, connects = environment
    plan = plan_for(local, target, state(local))
    with pytest.raises(db.PublicationError, match="approval digest|approved digest"):
        loader.apply_reviewed_plan(PROJECT_ROOT, plan, approved_digest)
    assert not connects


def test_checkout_changed_during_preparation_prevents_connection(local, environment, monkeypatch):
    target, _, connects = environment
    plan = plan_for(local, target, state(local))
    monkeypatch.setattr(loader, "_prepare", lambda *_: ["fixture prepared embeddings"])
    monkeypatch.setattr(loader, "_checkpoint", lambda *_: "a" * 40)
    with pytest.raises(db.PublicationError, match="checkout changed"):
        loader.apply_reviewed_plan(PROJECT_ROOT, plan, db.digest(plan))
    assert not connects


def test_malformed_plan_numbers_cannot_reach_checkout_or_database(local, environment):
    target, _, connects = environment
    plan = plan_for(local, target, state(local))
    plan["version"] = float("inf")
    with pytest.raises(db.PublicationError, match="serialized canonically"):
        loader.apply_reviewed_plan(PROJECT_ROOT, plan, "a" * 64)
    assert not connects


def test_wrong_runtime_recipe_is_rejected_before_embedding(local, monkeypatch):
    class Client:
        def __init__(self, **kwargs):
            self.embedding_recipe = local.approval["recipe"]
            self.embedding_recipe_sha256 = "b" * 64

        def embed(self, text):
            pytest.fail("Wrong runtime was used to prepare a corpus embedding")

    monkeypatch.setattr("backend.embedding_client.EmbeddingClient", Client)
    with pytest.raises(db.PublicationError, match="runtime does not match"):
        loader._prepare(local, PROJECT_ROOT)


def test_conflicting_plan_never_connects(local, environment):
    target, _, connects = environment
    plan = plan_for(local, target, state(local, "conflict"))
    with pytest.raises(db.PublicationError, match="conflicting destination"):
        loader.apply_reviewed_plan(PROJECT_ROOT, plan, db.digest(plan))
    assert not connects


@pytest.mark.parametrize("url", [DIRECT_URL, "postgresql://postgres:fixture@db.example.invalid:5432/postgres"])
def test_configured_pooler_rejects_direct_and_unapproved_targets(monkeypatch, url):
    monkeypatch.setenv("EIH_STAGING_DATABASE_URL", url)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises((db.PublicationError, loader.StagingConfigurationError)):
        loader._configured_pooler()
    assert loader.os.environ["PYTHON_DOTENV_DISABLED"] == "1"


@pytest.mark.parametrize("writable, actual", [(True, "on"), (False, "off")])
def test_fails_access_mode_before_destination(environment, writable, actual):
    target, connection, _ = environment
    connection.mode = actual
    with pytest.raises(db.PublicationError, match="access mode"):
        loader._transaction(target, writable=writable, action=lambda _: pytest.fail("destination touched"))
    queries = [call[1] for call in connection.calls if call[0] == "sql"]
    if writable:
        assert queries.index("SELECT current_database(), session_user, current_user") < queries.index(
            "SHOW transaction_read_only"
        )
    else:
        assert not any("current_database" in query for query in queries)
    assert connection.calls[-2:] == [("rollback",), ("close",)]


@pytest.mark.parametrize("problem", ["role", "marker", "endpoint"])
def test_actual_connection_identity_failure_prevents_writes(environment, problem):
    target, connection, connects = environment
    if problem == "role":
        connection.roles = ["wrong database", "postgres", "postgres"]
    elif problem == "marker":
        connection.markers = [["engineering-hub-staging", PROJECT_REF, "B" * 43]]
    else:
        connection.staging_endpoint = resolve_staging_database(
            {"EIH_STAGING_DATABASE_URL": DIRECT_URL}
        ).endpoint
    with pytest.raises(db.PublicationError, match="identity verification") as error:
        loader._transaction(target, writable=True, action=lambda _: pytest.fail("write allowed"))
    assert connects == [connection]
    assert IDENTITY_MARKER not in str(error.value)
    assert connection.calls[-2:] == [("rollback",), ("close",)]


@pytest.fixture
def mock_apply(local, environment, monkeypatch):
    target, connection, connects = environment
    statuses = [state(local)]
    publishes = []

    def inspect(cursor, publication, *, lock_existing):
        assert cursor.connection is connection and lock_existing
        assert any("project_identity" in call[1] for call in connection.calls if call[0] == "sql")
        assert any("pg_try_advisory" in call[1] for call in connection.calls if call[0] == "sql")
        assert publication == local.publication
        return statuses[0]

    def publish(cursor, publication, prepared, extension, *, ddl_hooks):
        db.require_safe_ddl_hooks(cursor, ddl_hooks)
        publishes.append((publication, prepared, extension))
        assert cursor.connection is connection
        statuses[0] = state(local, "complete")

    monkeypatch.setattr(loader, "_prepare", lambda *_: ["prepared fixture"])
    monkeypatch.setattr(loader, "verify_expected_embeddings", lambda *_: None)
    monkeypatch.setattr(loader, "inspect_destination", inspect)
    monkeypatch.setattr(loader, "publish_absent", publish)

    def apply(expected):
        plan = plan_for(local, target, expected)
        return loader.apply_reviewed_plan(PROJECT_ROOT, plan, db.digest(plan))

    return apply, statuses, publishes, connects


def test_apply_commits_once_then_requires_new_plan_for_noop(local, environment, mock_apply, monkeypatch):
    _, connection, _ = environment
    apply, statuses, publishes, connects = mock_apply
    assert apply(state(local))["status"] == "published"
    assert connection.calls[-3:] == [("commit",), ("cursor close",), ("close",)]
    with pytest.raises(db.PublicationError, match="changed after review"):
        apply(state(local))
    reuse_checks = []
    monkeypatch.setattr(
        loader, "verify_expected_embeddings",
        lambda cursor, publication, prepared, extension: reuse_checks.append(
            (cursor.connection, publication, prepared, extension)
        ),
    )
    result = apply(statuses[0])
    assert result["status"] == "already_published" and result["independent_embeddings_verified"]
    assert reuse_checks == [(connection, local.publication, ["prepared fixture"], "extensions")]
    assert connects == [connection] * 3
    assert len(publishes) == 1 and connection.calls.count(("commit",)) == 1


def test_concurrent_publication_lock_refuses_writes(local, environment, mock_apply):
    _, connection, _ = environment
    apply, _, publishes, _ = mock_apply
    connection.locked = False
    with pytest.raises(db.PublicationError, match="holds the benchmark lock"):
        apply(state(local))
    assert not publishes and ("commit",) not in connection.calls
    assert connection.calls[-2:] == [("rollback",), ("close",)]


def test_insertion_error_preserved_through_rollback_and_close_errors(
    local, environment, mock_apply, monkeypatch
):
    _, connection, _ = environment
    apply, _, _, _ = mock_apply
    connection.rollback_error = connection.close_error = True

    def fail(*args, **kwargs):
        raise OSError("private insertion text")

    monkeypatch.setattr(loader, "publish_absent", fail)
    with pytest.raises(db.PublicationError) as error:
        apply(state(local))
    assert str(error.value) == "Provisioning failed during destination inspection or publication: OSError"
    assert connection.calls[-2:] == [("rollback",), ("close",)]
    assert ("commit",) not in connection.calls


def test_ambiguous_commit_demands_read_only_inspection(local, environment, mock_apply):
    _, connection, _ = environment
    apply, _, _, _ = mock_apply
    connection.commit_error = True
    with pytest.raises(db.PublicationError, match="outcome is unknown; run read-only inspection"):
        apply(state(local))
    assert ("commit",) in connection.calls
    assert connection.calls[-2:] == [("rollback",), ("close",)]


def test_validation_error_rolls_back_before_commit(local, environment, mock_apply, monkeypatch):
    _, connection, _ = environment
    apply, _, _, _ = mock_apply

    def fail(*args, **kwargs):
        raise db.PublicationError("Published corpus, backup, or permissions failed verification")

    monkeypatch.setattr(loader, "publish_absent", fail)
    with pytest.raises(db.PublicationError, match="backup, or permissions"):
        apply(state(local))
    assert ("commit",) not in connection.calls
    assert connection.calls[-2:] == [("rollback",), ("close",)]


@pytest.mark.parametrize("bad", [[1.0], [0.0] * 384, [float("nan")] * 384, [float("inf")] * 384])
def test_invalid_embeddings_never_become_insert_rows(local, bad):
    client = type("Client", (), {"embed": lambda self, texts: [bad]})()
    with pytest.raises(db.PublicationError, match="Invalid prepared embedding"):
        db.prepare_rows(local.chunks, client, local.publication.membership)


def test_duplicate_chunk_ids_rejected_before_insert(local):
    chunk = local.chunks[0]
    client = type("Client", (), {"embed": lambda self, texts: [[1.0] + [0.0] * 383] * len(texts)})()
    membership = db.Membership([], local.publication.membership.chunks * 2)
    with pytest.raises(db.PublicationError, match="frozen membership"):
        db.prepare_rows([chunk, copy.deepcopy(chunk)], client, membership)


def test_schema_prefix_must_match_full_publication_identity(local):
    with pytest.raises(db.PublicationError, match="schema and publication identity"):
        db.Publication(
            "bench_" + "0" * 16, local.publication.publication_sha256,
            local.publication.corpus_sha256, local.publication.recipe_sha256,
            1, local.publication.membership,
        )


def _mock_catalog(cursor, namespace_oid, owner):
    table_ids = dict(zip(db.RELATIONS, range(1, 5)))
    indexes = [
        ("chunks_pkey", "chunks", True, "btree", "1"),
        ("chunks_backup_pkey", "chunks_backup", True, "btree", "1"),
        ("documents_pkey", "documents", True, "btree", "1"),
        ("metadata_pkey", "metadata", True, "btree", "1"),
        ("chunks_source_path_idx", "chunks", False, "btree", "3"),
        ("chunks_fts_gin", "chunks", False, "gin", "12"),
        ("chunks_fts_simple_gin", "chunks", False, "gin", "13"),
    ]
    return [
        [name, "r", oid, oid, True, True, True, True] for name, oid in table_ids.items()
    ] + [
        [name, "i", 10 + i, 10 + i, True, True, True, True, table_ids[table], primary,
         method, columns, primary, True]
        for i, (name, table, primary, method, columns) in enumerate(indexes)
    ]


def constraints_fixture(schema):
    primary = [
        [name, "p", "{1}", None, None, None, True, False, False, " ", " ", " ", None, True]
        for name in db.RELATIONS
    ]
    foreign = [
        [name, "f", "{3}", schema, "documents", "{1}", True, False, False,
         "a", "a", "s", None, True]
        for name in ("chunks", "chunks_backup")
    ]
    return primary + foreign + [[
        "metadata", "c", "{1}", None, None, None, True, False, False,
        " ", " ", " ", "singleton", True,
    ]]


@pytest.mark.parametrize("problem", [
    "prefix collision", "missing chunk", "backup differs", "acl grant",
    "missing fk", "wrong fk target", "unvalidated fk", "missing singleton",
    "wrong singleton", "extra uniqueness", "inherited owner", "broad write access",
    "ordinary evaluator access", "no error",
])
def test_destination_verifies_actual_membership_backup_metadata_and_acl(local, monkeypatch, problem):
    publication = local.publication
    active = [publication.membership.chunks[0] + [384, "b" * 64]]
    metadata = publication.metadata(active)
    backup = copy.deepcopy(active)
    constraints = constraints_fixture(publication.schema)
    if problem == "prefix collision":
        metadata[1] = metadata[1][:16] + "1" * 48
    elif problem == "missing chunk":
        active.clear()
    elif problem == "backup differs":
        backup[0][-1] = "c" * 64
    elif problem == "missing fk":
        constraints.pop(4)
    elif problem == "wrong fk target":
        constraints[5][3] = "public"
    elif problem == "unvalidated fk":
        constraints[5][6] = False
    elif problem == "missing singleton":
        constraints.pop()
    elif problem == "wrong singleton":
        constraints[-1][-2] = "NOT singleton"
    elif problem == "extra uniqueness":
        extra = constraints[0].copy()
        extra[1] = "u"
        constraints.append(extra)

    def query(cursor, sql, params=()):
        if "pg_namespace n WHERE n.nspname" in sql:
            return [[1, 2, True, problem != "acl grant"]]
        if "metadata" in sql:
            return [metadata]
        if "documents" in sql:
            return publication.membership.documents
        pytest.fail("Unexpected query")

    monkeypatch.setattr(db, "_catalog_rows", query)
    monkeypatch.setattr(db, "vector_extension", lambda _: ["extensions", "0.8.0"])
    monkeypatch.setattr(db, "_relation_catalog", _mock_catalog)
    monkeypatch.setattr(db, "_relation_layout", lambda *_: db._expected_layout("extensions"))
    monkeypatch.setattr(db, "_constraints", lambda *_: constraints)
    monkeypatch.setattr(db, "_unexpected_effective_roles", lambda *_: (
        [[16500]] if problem in {"inherited owner", "broad write access", "ordinary evaluator access"}
        else []
    ))
    monkeypatch.setattr(db, "_read_chunks", lambda _, s, name, *a: active if name == "chunks" else backup)
    result = db.inspect_destination(None, publication)
    assert result["kind"] == ("complete" if problem == "no error" else "conflict")


def test_effective_permission_query_checks_role_assumption_and_inherited_acl(environment):
    _, connection, _ = environment
    cursor = connection.cursor()
    cursor.value = [[16500]]
    assert db._unexpected_effective_roles(cursor, 123, 456) == [[16500]]
    _, sql, parameters = connection.calls[-1]
    assert parameters == (456, False, 456, 456, False, 123, 123)
    for check in (
        "'USAGE'", "'SET'", "'pg_read_all_data'", "'pg_write_all_data'",
        "'eih_reader'",
        "has_schema_privilege", "has_table_privilege", "has_any_column_privilege",
        "NOT r.rolsuper", "NOT r.rolcanlogin",
    ):
        assert check in sql


def test_isolated_reader_cannot_enter_publication_write_transaction():
    target = StagingDatabaseTarget(
        "postgresql://eih_reader:synthetic@127.0.0.1:55432/eih_eval",
        "127.0.0.1", "eih_reader", 55432, "eih_eval", "isolated_postgresql", "eih-eval-012345abcdef",
    )
    connect = lambda: pytest.fail("unauthorized writer attempted a connection")
    with pytest.raises(db.PublicationError, match="role does not match"):
        loader._transaction(
            target, writable=True, action=lambda _: pytest.fail("reader wrote"),
            connection_factory=connect, required_role="eih_publisher",
        )


def test_cli_preview_does_not_import_postgresql_driver():
    result = subprocess.run(
        [sys.executable, "-B", "-c", """
import sys
def guard(event, args):
    if event == 'import' and args[0].split('.')[0] == 'pg8000':
        raise AssertionError('Offline preview imported the database driver')
    if event.startswith('socket.'):
        raise AssertionError('Offline preview opened a network socket')
sys.addaudithook(guard)
from evaluation.provision_staging_corpus import main
main([])
"""],
        cwd=PROJECT_ROOT, check=True, capture_output=True, text=True,
    )
    assert json.loads(result.stdout)["database_access"] == "not_requested"


def test_guarded_legacy_factory_keeps_read_only_mode_attestation_and_cleanup(environment, monkeypatch):
    _, connection, _ = environment
    connection.mode = "on"
    verified = []

    def attest(active, target, *, require_pooler_marker):
        assert active is connection and target is None and require_pooler_marker
        verified.append(active)

    def inspect(_cursor):
        assert verified == [connection]
        return {"result": "synthetic"}

    monkeypatch.setattr(loader, "verify_staging_connection_identity", attest)
    assert loader._transaction(
        None, writable=False, action=inspect, connection_factory=lambda: connection,
    ) == {"result": "synthetic"}
    assert connection.calls[0][1].endswith("REPEATABLE READ, READ ONLY")
    assert ("rollback",) in connection.calls and ("close",) in connection.calls
    assert ("commit",) not in connection.calls


@pytest.mark.parametrize("writable", [True, False])
def test_missing_target_never_bypasses_production_identity(environment, writable):
    _, connection, _ = environment
    connection.mode = "on"
    with pytest.raises(db.PublicationError, match="target is required|connection identity verification"):
        loader._transaction(
            None, writable=writable, action=lambda _: pytest.fail("unverified operation"),
            connection_factory=lambda: connection,
        )
    assert ("commit",) not in connection.calls
    if not writable:
        assert ("rollback",) in connection.calls and ("close",) in connection.calls
    else:
        assert not connection.calls


def _isolated_plan_target(instance_id):
    return resolve_isolated_role("eih_publisher", {
        "PYTHON_DOTENV_DISABLED": "1",
        "EIH_EVAL_ID": instance_id,
        "EIH_ISOLATED_IDENTITY_MARKER": "S" * 43,
        "EIH_ISOLATED_PUBLISHER_URL": "postgresql://eih_publisher:synthetic-secret@127.0.0.1:55432/eih_eval",
    })


@pytest.mark.parametrize("instance_id", [None, "", "eih-eval-012345ABCDEf", "eih-eval-012345abcdef\n", 123])
def test_isolated_target_rejects_malformed_instance_id(instance_id):
    with pytest.raises(StagingConfigurationError, match="instance ID"):
        _isolated_plan_target(instance_id)


@pytest.mark.parametrize("change", ["cross_instance", "missing", "malformed"])
def test_isolated_apply_rejects_bad_instance_binding_before_database_work(local, monkeypatch, change):
    reviewed = _isolated_plan_target("eih-eval-012345abcdef")
    current = _isolated_plan_target("eih-eval-fedcba543210") if change == "cross_instance" else reviewed
    plan = plan_for(local, reviewed, state(local))
    assert plan["target"]["instance_id"] == reviewed.instance_id
    encoded = db.canonical_json(plan)
    assert b"synthetic-secret" not in encoded and b"S" * 43 not in encoded
    if change == "missing":
        plan["target"].pop("instance_id")
    elif change == "malformed":
        plan["target"]["instance_id"] = "eih-eval-BAD"

    monkeypatch.setattr(loader, "_load_local", lambda _: local)
    monkeypatch.setattr(loader, "_configured_target", lambda *_args, **_kwargs: current)
    monkeypatch.setattr(loader, "_check_current_permissions", lambda _: pytest.fail("database access"))
    monkeypatch.setattr(loader, "_prepare", lambda *_: pytest.fail("embedding preparation"))
    monkeypatch.setattr(loader, "_transaction", lambda *_args, **_kwargs: pytest.fail("database access"))
    with pytest.raises(db.PublicationError, match="different isolated database instance|instance ID"):
        loader.apply_reviewed_plan(PROJECT_ROOT, plan, db.digest(plan), isolated=True)


def test_supabase_plan_still_validates_without_isolated_instance_binding(local, environment):
    target, _, _ = environment
    destination = state(local)
    plan = plan_for(local, target, destination)
    assert "instance_id" not in plan["target"]
    assert loader._validate_plan(plan, local, target) == (destination, plan["ddl_hooks"])


@pytest.mark.parametrize(("reader_acl", "expected"), [
    ([16501, True, False, True, 4, 0], True),
    ([16501, True, True, True, 4, 0], False),
    ([16501, True, False, False, 4, 0], False),
    ([16501, True, False, True, 3, 0], False),
    ([16501, True, False, True, 4, 1], False),
])
def test_isolated_reader_acl_is_select_only(monkeypatch, reader_acl, expected):
    responses = iter(([reader_acl], [[4]]))
    monkeypatch.setattr(db, "_catalog_rows", lambda *_: next(responses))
    assert db._reader_acl_safe(None, 123, 456) is expected


def test_reader_acl_binds_namespace_to_postgres_oid_overload():
    class DriverConnection:
        _in_transaction = True

        def execute_unnamed(self, statement, *, vals, oids, stream):
            assert oids == ()  # pg8000 leaves the parameter types to PostgreSQL.
            if "has_schema_privilege" in statement:
                assert "has_schema_privilege(r.oid, $1::oid, 'USAGE')" in statement
                assert "has_schema_privilege(r.oid, $2::oid, 'CREATE')" in statement
                assert vals == (16500,) * 5
                return SimpleNamespace(rows=[[16501, True, False, True, 4, 0]], columns=[{}] * 6)
            assert vals == (16500,)
            return SimpleNamespace(rows=[[4]], columns=[{}])

    assert db._reader_acl_safe(PgCursor(DriverConnection()), 16500, 16499)


def test_isolated_owner_only_destination_cannot_count_as_reader_verified(local, monkeypatch):
    monkeypatch.setattr(db, "_catalog_rows", lambda *_: [[16500, 16501, True, True]])
    monkeypatch.setattr(db, "vector_extension", lambda _: ["extensions", "0.8.2"])
    monkeypatch.setattr(db, "_relation_catalog", _mock_catalog)
    monkeypatch.setattr(db, "_reader_acl_safe", lambda *_: False)
    state = db.inspect_destination(None, local.publication, allow_reader=True)
    assert state["kind"] == "conflict"
    assert "isolated_reader_acl_mismatch" in state["conflicts"]


@pytest.mark.parametrize(("phase", "sqlstate", "operation"), [
    ("query", "42501", "inspect_ddl_hook_settings"),
    ("ddl", "42601", "create_schema"),
    ("batch", "23503", "insert_documents"),
])
def test_database_failure_preserves_only_operation_sqlstate_and_rollback(
    phase, sqlstate, operation, environment, local, monkeypatch,
):
    target, connection, _ = environment
    native_error = DatabaseError({"C": sqlstate, "M": "private diagnostic", "D": "private SQL parameter"})
    old_execute = Cursor.execute

    def execute(cursor, sql, params=()):
        if ((phase == "query" and "session_replication_role" in sql)
                or (phase == "ddl" and sql.startswith("CREATE SCHEMA"))):
            raise native_error
        old_execute(cursor, sql, params)

    def execute_many(cursor, sql, params):
        raise native_error

    monkeypatch.setattr(Cursor, "execute", execute)
    monkeypatch.setattr(Cursor, "executemany", execute_many)
    with pytest.raises(db.PublicationDatabaseError) as err:
        loader._transaction(
            target, writable=True, connection_factory=lambda: connection,
            action=lambda cursor: db.publish_absent(cursor, local.publication, [], "extensions", ddl_hooks=SAFE_HOOKS),
        )
    assert err.value.diagnostic == {
        "stage": operation, "destination": "unverified", "codes": ["database_error"],
        "sqlstate": sqlstate, "rollback": "acknowledged",
    }
    rendered = "".join(traceback.format_exception(type(err.value), err.value, err.tb))
    assert "private diagnostic" not in rendered and "private SQL parameter" not in rendered
    assert ("rollback",) in connection.calls and ("commit",) not in connection.calls


def test_synthetic_setup_reports_shared_failure_once(monkeypatch):
    calls = []

    def fail(cls):
        calls.append(cls)
        raise db.PublicationError("synthetic setup stopped")

    monkeypatch.setattr(isolated_cases, "os", SimpleNamespace(environ={
        "PYTHON_DOTENV_DISABLED": "1", "EIH_EVAL_ID": "eih-eval-012345abcdef",
    }))
    monkeypatch.setattr(isolated_cases, "_synthetic_fixture", lambda: (None, None, None))
    monkeypatch.setattr(isolated_cases.IsolatedPostgresCases, "_publish", classmethod(fail))

    class Fixture(isolated_cases.IsolatedPostgresCases):
        pass

    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Fixture)
    assert suite.countTestCases() == 6
    result = unittest.TestResult()
    suite.run(result)
    assert calls == [Fixture] and len(result.errors) == 1 and result.testsRun == 0
    assert "synthetic setup stopped" in result.errors[0][1]


def test_grant_only_hook_blocks_publication(environment):
    _, connection, _ = environment
    connection.hooks = [hook_row(name="unexpected_grant_hook", tags=["GRANT"])]
    cursor = connection.cursor()
    review = db.inspect_ddl_hooks(cursor)
    assert review["relevant_enabled"] == 1
    with pytest.raises(db.PublicationError, match="Enabled DDL event hooks"):
        db.require_safe_ddl_hooks(cursor, review)


def test_isolated_reader_ownership_check_uses_publisher(monkeypatch, local):
    queries = []

    def catalog(_cursor, sql, params=()):
        queries.append((sql, params))
        if "pg_extension" in sql:
            return [["extensions", "0.8.2"]]
        assert "'eih_publisher'" in sql and params == (True, local.publication.schema)
        return []

    monkeypatch.setattr(db, "_catalog_rows", catalog)
    assert db.inspect_destination(None, local.publication, allow_reader=True)["kind"] == "absent"
    assert len(queries) == 2


def test_isolated_publication_grants_only_verified_reader_select(local, monkeypatch):
    class Client:
        def embed(self, _texts):
            return [[1.0] + [0.0] * 383]

    class Cursor:
        def __init__(self):
            self.sql = []

        def execute(self, sql, params=()):
            self.sql.append((sql, params))

        def executemany(self, sql, params):
            self.sql.append((sql, params))

    cursor = Cursor()
    prepared = db.prepare_rows(local.chunks, Client(), local.publication.membership)
    expected = [prepared[0][1]]
    inspections = []

    def inspect(_cursor, _publication, *, allow_reader=False):
        inspections.append(allow_reader)
        return {"kind": "complete", "conflicts": [], "matching_documents": ["d"],
                "matching_chunks": ["c"]}

    monkeypatch.setattr(db, "require_safe_ddl_hooks", lambda *_: None)
    monkeypatch.setattr(db, "_read_chunks", lambda *_: expected)
    monkeypatch.setattr(db, "inspect_destination", inspect)
    db.publish_absent(
        cursor, local.publication, prepared, "extensions", ddl_hooks={}, allow_reader=True,
    )
    statements = [sql for sql, _ in cursor.sql]
    assert inspections == [False, True]
    assert f"GRANT USAGE ON SCHEMA {local.publication.schema} TO eih_reader" in statements
    assert any(sql.startswith("GRANT SELECT ON TABLE ") and "TO eih_reader" in sql
               for sql in statements)


def test_isolated_publication_reuse_revalidates_reader_acl_and_embeddings(local, monkeypatch):
    target = StagingDatabaseTarget(
        "postgresql://eih_publisher:synthetic@127.0.0.1:55432/eih_eval",
        "127.0.0.1", "eih_publisher", 55432, "eih_eval", "isolated_postgresql", "eih-eval-012345abcdef",
    )
    destination = state(local, "complete")
    plan = plan_for(local, target, destination)
    transaction_calls = []
    inspected = []
    embedding_checks = []
    monkeypatch.setattr(loader, "_configured_target", lambda isolated, *, role: (
        target if isolated and role == "eih_publisher" else pytest.fail("publisher role bypass")
    ))
    monkeypatch.setattr(loader, "_load_local", lambda _root: local)
    monkeypatch.setattr(loader, "_checkpoint", lambda _root: local.checkpoint)
    monkeypatch.setattr(loader, "_check_current_permissions", lambda supplied: supplied is target)
    monkeypatch.setattr(loader, "_prepare", lambda *_: ["independent synthetic preparation"])
    monkeypatch.setattr(loader, "acquire_publication_lock", lambda *_: None)
    monkeypatch.setattr(loader, "require_strict_role_capabilities", lambda *_: True)
    monkeypatch.setattr(loader, "require_safe_ddl_hooks", lambda *_: None)

    def inspect(_cursor, publication, *, lock_existing, allow_reader=False):
        inspected.append((publication, lock_existing, allow_reader))
        return destination

    monkeypatch.setattr(loader, "inspect_destination", inspect)
    monkeypatch.setattr(loader, "verify_expected_embeddings", lambda *args: embedding_checks.append(args))

    class Cursor:
        def execute(self, *_args):
            pass

    def transaction(supplied_target, *, writable, action, required_role):
        transaction_calls.append((supplied_target, writable, required_role))
        return action(Cursor())

    monkeypatch.setattr(loader, "_transaction", transaction)
    result = loader.apply_reviewed_plan(
        PROJECT_ROOT, plan, db.digest(plan), isolated=True,
    )
    assert result["status"] == "already_published"
    assert inspected == [(local.publication, True, True)]
    assert embedding_checks and embedding_checks[0][1] == local.publication
    assert transaction_calls == [(target, True, "eih_publisher")]


def test_constraint_query_checks_enforcement_and_foreign_key_triggers(local, environment):
    _, connection, _ = environment
    cursor = connection.cursor()
    cursor.value = constraints_fixture(local.publication.schema)
    assert db._valid_constraints(db._constraints(cursor, 123), local.publication.schema)
    _, sql, parameters = connection.calls[-1]
    assert parameters == (123,)
    for check in ("con.convalidated", "'conenforced'", "t.tgconstraint = con.oid", "t.tgenabled"):
        assert check in sql


@pytest.mark.parametrize("substitute", [False, True])
def test_reuse_compares_both_vector_relations_to_independent_expectations(
    local, environment, mock_apply, monkeypatch, substitute
):
    _, connection, _ = environment
    apply, statuses, publishes, _ = mock_apply
    statuses[0] = state(local, "complete")
    client = type("Client", (), {"embed": lambda self, texts: [[1.0] + [0.0] * 383]})()
    expected = db.prepare_rows(local.chunks, client, local.publication.membership)
    stored = copy.deepcopy(expected[0][1])
    if substitute:
        stored[-1] = db._vector_hash([0.0, 1.0] + [0.0] * 382)
    stored_metadata = local.publication.metadata([stored])
    reads = []

    def read(cursor, schema, relation, extension, count):
        assert cursor.connection is connection
        assert schema == local.publication.schema
        reads.append(relation)
        return [stored.copy()]

    monkeypatch.setattr(db, "_read_chunks", read)
    # Run the actual database-state verifier against self-consistent synthetic
    # rows before applying the plan. It cannot establish vector provenance.
    original_query = db._catalog_rows

    def read_catalog(cursor, sql, params=()):
        if "pg_namespace n WHERE n.nspname" in sql:
            return [[1, 2, True, True]]
        if f"{local.publication.schema}.metadata" in sql:
            return [stored_metadata]
        if f"{local.publication.schema}.documents" in sql:
            return local.publication.membership.documents
        return original_query(cursor, sql, params)

    monkeypatch.setattr(db, "_catalog_rows", read_catalog)
    monkeypatch.setattr(db, "vector_extension", lambda _: ["extensions", "0.8.0"])
    monkeypatch.setattr(db, "_relation_catalog", _mock_catalog)
    monkeypatch.setattr(db, "_relation_layout", lambda *_: db._expected_layout("extensions"))
    monkeypatch.setattr(db, "_constraints", lambda *_: constraints_fixture(local.publication.schema))
    monkeypatch.setattr(db, "_unexpected_effective_roles", lambda *_: [])
    statuses[0] = db.inspect_destination(connection.cursor(), local.publication)
    assert statuses[0]["kind"] == "complete"
    assert reads == ["chunks", "chunks_backup"]
    reads.clear()
    monkeypatch.setattr(loader, "_prepare", lambda *_: expected)
    monkeypatch.setattr(loader, "verify_expected_embeddings", db.verify_expected_embeddings)
    if substitute:
        with pytest.raises(db.PublicationError, match="independently prepared vectors"):
            apply(statuses[0])
    else:
        assert apply(statuses[0])["independent_embeddings_verified"] is True
        assert reads == ["chunks", "chunks_backup"]
    assert not publishes and ("commit",) not in connection.calls
    assert connection.calls[-2:] == [("rollback",), ("close",)]


@pytest.mark.parametrize("error_type, message", [
    ("FileNotFoundError", "Pinned model asset is missing"),
    ("EmbeddingValidationError", "Pinned tokenizer asset SHA-256 mismatch"),
])
def test_reuse_requires_valid_runtime_assets(local, environment, monkeypatch, error_type, message):
    from backend.embedding_client import EmbeddingValidationError

    target, _, connects = environment
    plan = plan_for(local, target, state(local, "complete"))
    error = {"FileNotFoundError": FileNotFoundError, "EmbeddingValidationError": EmbeddingValidationError}

    def invalid_assets(**kwargs):
        raise error[error_type](message)

    monkeypatch.setattr("backend.embedding_client.EmbeddingClient", invalid_assets)
    with pytest.raises(db.PublicationError, match=f"Embedding preparation failed: {error_type}"):
        loader.apply_reviewed_plan(PROJECT_ROOT, plan, db.digest(plan))
    assert not connects


def test_reuse_rejects_incompatible_recipe_before_inference_or_connection(local, environment, monkeypatch):
    target, _, connects = environment
    plan = plan_for(local, target, state(local, "complete"))

    class Client:
        embedding_recipe_sha256 = "b" * 64
        embedding_recipe = local.approval["recipe"]

        def __init__(self, **kwargs):
            pass

        def embed(self, texts):
            pytest.fail("Incompatible runtime generated embeddings")

    monkeypatch.setattr("backend.embedding_client.EmbeddingClient", Client)
    with pytest.raises(db.PublicationError, match="runtime does not match"):
        loader.apply_reviewed_plan(PROJECT_ROOT, plan, db.digest(plan))
    assert not connects


@pytest.mark.parametrize(("event", "enabled", "tags", "expected"), [
    ("ddl_command_start", "O", None, 1),
    ("ddl_command_end", "A", ["CREATE SCHEMA"], 1),
    ("ddl_command_end", "O", ["REVOKE"], 1),
    ("ddl_command_start", "D", ["CREATE TABLE"], 0),
    ("ddl_command_end", "R", ["CREATE INDEX"], 0),
    ("ddl_command_end", "O", ["DROP TABLE"], 0),
    ("sql_drop", "A", None, 0),
    ("table_rewrite", "O", None, 0),
    ("login", "O", None, 0),
])
def test_hook_policy_and_first_ddl_gate(local, environment, event, enabled, tags, expected):
    _, connection, _ = environment
    connection.hooks = [hook_row("familiar_name", event, enabled, tags)]
    cursor = connection.cursor()
    approved = db.inspect_ddl_hooks(cursor)
    assert approved["relevant_enabled"] == expected
    if expected:
        with pytest.raises(db.PublicationError, match="Enabled DDL event hooks"):
            db.publish_absent(cursor, local.publication, [], "extensions", ddl_hooks=approved)
        assert not any("CREATE SCHEMA" in call[1] for call in connection.calls if call[0] == "sql")


@pytest.mark.parametrize("problem", ["changed inventory", "visibility", "replica", "catalog error", "unknown event"])
def test_apply_refuses_changed_or_unverifiable_hooks_before_ddl(
    local, environment, mock_apply, problem
):
    _, connection, _ = environment
    apply, _, publishes, _ = mock_apply
    if problem == "changed inventory":
        connection.hooks = [hook_row("new_hook", enabled="D")]
    elif problem == "visibility":
        connection.hook_settings[0][-1] = False
    elif problem == "replica":
        connection.hook_settings[0][0] = "replica"
    elif problem == "catalog error":
        connection.hook_error = True
    else:
        connection.hooks = [hook_row("unknown_hook", event="unrecognized_event")]
    with pytest.raises(db.PublicationError, match="event-trigger|event hook|during destination") as error:
        apply(state(local))
    assert "private catalog query details" not in str(error.value)
    assert not publishes and ("commit",) not in connection.calls
    assert connection.calls[-2:] == [("rollback",), ("close",)]


def test_publication_sql_writes_only_the_versioned_benchmark_schema(local, environment, monkeypatch):
    _, connection, _ = environment
    client = type("Client", (), {"embed": lambda self, texts: [[1.0] + [0.0] * 383]})()
    publication = local.publication
    prepared = db.prepare_rows(local.chunks, client, publication.membership)
    monkeypatch.setattr(db, "_read_chunks", lambda *_: [prepared[0][1]])
    monkeypatch.setattr(db, "inspect_destination", lambda *_: state(local, "complete"))
    db.publish_absent(connection.cursor(), publication, prepared, "extensions", ddl_hooks=SAFE_HOOKS)
    for kind, sql, params in connection.calls:
        if "current_setting('session_replication_role')" in sql or "FROM pg_catalog.pg_event_trigger" in sql:
            assert sql.lstrip().startswith("SELECT")
            continue
        assert publication.schema in sql
        assert not re.search(r"\b(?:UPDATE|DELETE|TRUNCATE|DROP|public\.)\b", sql, re.I)
        assert local.chunks[0]["text"] not in sql
    assert any(
        kind == "batch" and local.chunks[0]["text"] in params[0]
        for kind, _, params in connection.calls
    )
    assert any("chunks_backup" in sql and "SELECT" in sql for _, sql, _ in connection.calls)



def test_reviewed_supabase_watch_recognized_and_any_extra_relevant_hook_blocks(environment):
    _, connection, _ = environment
    connection.hooks = [hook_row()]
    cursor = connection.cursor()
    review = db.inspect_ddl_hooks(cursor)
    assert review["recognized"] == ["pgrst_ddl_watch"]
    assert review["relevant_enabled"] == 0
    db.require_safe_ddl_hooks(cursor, review)
    other = hook_row("pgrst_drop_watch")
    other[0] = 20
    connection.hooks.append(other)
    newer = db.inspect_ddl_hooks(cursor)
    assert newer["recognized"] == review["recognized"]
    assert newer["relevant_enabled"] == 1
    with pytest.raises(db.PublicationError, match="inventory changed"):
        db.require_safe_ddl_hooks(cursor, review)


@pytest.mark.parametrize(("column", "replacement"), [
    (1, "pgrst_drop_watch"), (2, "ddl_command_start"), (5, "A"), (6, ["CREATE SCHEMA"]),
    (7, "postgres"), (8, "public"), (9, "other_function"), (10, "postgres"),
    (11, "sql"), (12, "integer"), (13, "void"), (14, "p"), (15, True),
    (16, None), (16, ["search_path=pg_catalog"]), (17, "s"), (18, "r"),
    (19, True), (20, True), (21, True), (22, "a" * 64),
])
def test_supabase_watch_drift_fails_closed(environment, column, replacement):
    _, connection, _ = environment
    row = hook_row()
    connection.hooks = [row]
    cursor = connection.cursor()
    review = db.inspect_ddl_hooks(cursor)
    row[column] = replacement
    current = db.inspect_ddl_hooks(cursor)
    assert current["recognized"] == []
    assert current["relevant_enabled"] == 1
    with pytest.raises(db.PublicationError, match="inventory changed"):
        db.require_safe_ddl_hooks(cursor, review)
    with pytest.raises(db.PublicationError, match="Enabled DDL event hooks"):
        db.require_safe_ddl_hooks(cursor, current)



@pytest.mark.parametrize("rollback_error,expected", [(False, "acknowledged"), (True, "failed")])
def test_inspection_reports_broad_roles_before_destination_and_model(
    environment, monkeypatch, rollback_error, expected,
):
    _, connection, _ = environment
    connection.mode = "on"
    connection.capability_counts = [[0, 2, 0]]
    connection.rollback_error = rollback_error
    monkeypatch.setattr(loader, "inspect_destination", lambda *_: pytest.fail("touched destination"))
    monkeypatch.setattr(loader, "_prepare", lambda *_: pytest.fail("generated embeddings"))
    with pytest.raises(db.PublicationVerificationError) as failure:
        loader.inspect_staging(PROJECT_ROOT)
    diagnostic = json.loads(str(failure.value))
    assert diagnostic["stage"] == "role_capabilities"
    assert diagnostic["codes"] == ["unauthorized_effective_read"]
    assert diagnostic["role_counts"] == {"unauthorized_effective_read": 2}
    assert diagnostic["rollback"] == expected
    assert "private rollback error" not in str(failure.value)
    assert connection.calls[-2:] == [("rollback",), ("close",)]


def test_final_publication_diagnostic_excludes_record_ids(local, environment, monkeypatch):
    _, connection, _ = environment
    client = type("Client", (), {"embed": lambda self, texts: [[1.0] + [0.0] * 383]})()
    prepared = db.prepare_rows(local.chunks, client, local.publication.membership)
    monkeypatch.setattr(db, "_read_chunks", lambda *_: [prepared[0][1]])
    monkeypatch.setattr(db, "inspect_destination", lambda *_: {
        **state(local, "complete"), "kind": "conflict",
        "conflicts": ["backup_vector_hash_mismatch"],
    })
    with pytest.raises(db.PublicationVerificationError) as failure:
        db.publish_absent(connection.cursor(), local.publication, prepared, "extensions", ddl_hooks=SAFE_HOOKS)
    assert json.loads(str(failure.value)) == {
        "stage": "post_insert_verification", "destination": "conflict",
        "codes": ["backup_vector_hash_mismatch"], "matched_documents": 1, "matched_chunks": 1,
    }

def test_apply_checks_permissions_again_before_preparing_vectors(local, environment, monkeypatch):
    target, connection, _ = environment
    connection.mode = "on"
    connection.capability_counts = [[0, 2, 0]]
    monkeypatch.setattr(loader, "_check_current_permissions", CHECK_CURRENT_PERMISSIONS)
    monkeypatch.setattr(loader, "_prepare", lambda *_: pytest.fail("generated embeddings"))
    plan = plan_for(local, target, state(local))
    with pytest.raises(db.PublicationVerificationError, match="unauthorized_effective_read"):
        loader.apply_reviewed_plan(PROJECT_ROOT, plan, db.digest(plan))
    assert connection.calls[0][1].endswith("REPEATABLE READ, READ ONLY")
    assert connection.calls[-2:] == [("rollback",), ("close",)]
