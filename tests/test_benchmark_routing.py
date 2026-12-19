import json
import sys
from types import SimpleNamespace

import pytest

from backend import db, embedding_client, retrieval
from evaluation import provision_staging_corpus as provisioning
from evaluation import benchmark_routing as routing, diagnose_keyword, run_eval
from evaluation.benchmark_corpus import benchmark_identity
from evaluation.staging import StagingDatabaseTarget


SCHEMA, PUBLICATION = benchmark_identity(routing.APPROVED_CORPUS, routing.APPROVED_RECIPE)
ARGS = ["--frozen-benchmark", "--publication-sha256", PUBLICATION]
METADATA = (
    True, 1, PUBLICATION, routing.APPROVED_CORPUS, routing.APPROVED_RECIPE, 44, 641, 28,
)


class QueryClient:
    embedding_recipe_sha256 = routing.APPROVED_RECIPE
    cache = None

    def __init__(self):
        self.texts = []

    def embed(self, texts):
        self.texts.extend(texts)
        return [[1.0] + [0.0] * 383]


class Connection:
    autocommit = False

    def __init__(self, metadata=(METADATA,), read_only="on", isolation="repeatable read"):
        self.read_only = read_only
        self.isolation = isolation
        self.rolled_back = False
        self.metadata = metadata
        self.queries = []
        self.closed = False
        self.description = [(name,) for name in ("chunk_id", "source_path", "similarity")]

    def cursor(self):
        return self

    def execute(self, sql, params=()):
        self.queries.append((sql, params))
        if sql == "SHOW transaction_read_only":
            self.rows = [(self.read_only,)]
        elif sql == "SHOW transaction_isolation":
            self.rows = [(self.isolation,)]
        elif ".metadata" in sql:
            if self.metadata is None:
                raise OSError("private database connection detail")
            self.rows = self.metadata
        elif "pg_catalog.pg_extension" in sql:
            self.rows = [("extensions", "0.8.1")]
        elif "SELECT count(*)" in sql:
            self.rows = [(3,)] if f"{SCHEMA}.chunks" in sql else [(99,)]
        elif "public.chunks" in sql:
            self.rows = [("upload", "uploads/competing", 1.0)]
        else:
            self.rows = [("frozen", "knowledge_base/frozen", 0.8)]

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.rows[0]

    def rollback(self):
        self.rolled_back = True

    def commit(self):
        pytest.fail("benchmark committed")

    def close(self):
        self.closed = True


@pytest.fixture
def route():
    return routing.BenchmarkRoute(SCHEMA, PUBLICATION)


@pytest.fixture
def verified(monkeypatch, route):
    publication = SimpleNamespace(
        schema=SCHEMA, publication_sha256=PUBLICATION, required_sources=28,
        membership=SimpleNamespace(documents=range(44), chunks=range(641)),
    )
    target = StagingDatabaseTarget(
        "postgresql://postgres.synthetic@localhost:5432/postgres",
        "localhost", "postgres.synthetic", 5432, "postgres", "session_pooler",
    )
    prepared = object()
    monkeypatch.setattr(routing, "_require_database_integration", lambda: None)
    monkeypatch.setattr(routing, "_load_local", lambda _: SimpleNamespace(publication=publication))
    monkeypatch.setattr(routing, "_configured_pooler", lambda: target)
    monkeypatch.setattr(routing, "_prepare", lambda *_: prepared)

    def verify_identity(conn, supplied_target, *, require_pooler_marker):
        assert supplied_target is target and require_pooler_marker
        assert conn.queries[:2] == [
            ("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY", ()),
            ("SHOW transaction_read_only", ()),
        ]
        conn.execute("identity check")

    def inspect(cursor, supplied_publication):
        assert supplied_publication is publication
        assert ("identity check", ()) in cursor.queries
        cursor.execute(f"SELECT fixture FROM {SCHEMA}.metadata")
        state = "complete" if cursor.fetchall() == (METADATA,) else "conflict"
        return {"kind": state, "vector_extension": ("extensions", "0.8.1")}

    def verify_vectors(cursor, supplied_publication, expected, schema):
        assert supplied_publication is publication and expected is prepared and schema == "extensions"
        cursor.execute("vector check")

    monkeypatch.setattr(provisioning, "verify_staging_connection_identity", verify_identity)
    monkeypatch.setattr(routing, "inspect_destination", inspect)
    monkeypatch.setattr(routing, "verify_expected_embeddings", verify_vectors)

    def bind(conn):
        monkeypatch.setattr(db, "get_connection", conn if callable(conn) else lambda: conn)
        return routing.require_benchmark_execution(route)

    return bind


@pytest.mark.parametrize(("schema", "digest"), [
    ("public", PUBLICATION),
    ("bench_0000000000000000", PUBLICATION),
    (f"{SCHEMA}; SELECT 1", PUBLICATION),
    (SCHEMA, PUBLICATION[:16]),
    (SCHEMA, "f" * 64),
    (SCHEMA, None),
])
def test_route_rejects_unapproved_names_and_digests(schema, digest):
    with pytest.raises(routing.BenchmarkRoutingError, match="not approved") as exc:
        routing.BenchmarkRoute(schema, digest)
    assert str(exc.value) == "Frozen benchmark schema or publication identity is not approved"


def test_cli_explicitly_binds_isolated_reader_route():
    import argparse

    parser = argparse.ArgumentParser()
    routing.add_benchmark_arguments(parser)
    args = parser.parse_args([
        "--frozen-benchmark", "--publication-sha256", PUBLICATION,
        "--isolated-evaluation",
    ])
    route = routing.parse_benchmark_route(args)
    assert route.isolated is True


def test_isolated_retrieval_selects_reader_and_read_only_transaction(monkeypatch):
    route = routing.BenchmarkRoute(SCHEMA, PUBLICATION, isolated=True)
    publication = SimpleNamespace(
        schema=SCHEMA, publication_sha256=PUBLICATION, required_sources=28,
        membership=SimpleNamespace(documents=range(44), chunks=range(641)),
    )
    target = StagingDatabaseTarget(
        "postgresql://eih_reader:synthetic@127.0.0.1:55432/eih_eval",
        "127.0.0.1", "eih_reader", 55432, "eih_eval", "isolated_postgresql", "eih-eval-012345abcdef",
    )
    monkeypatch.setattr(routing, "_load_local", lambda _: SimpleNamespace(publication=publication))
    monkeypatch.setattr(routing, "_prepare", lambda *_: object())
    monkeypatch.setattr(routing, "_configured_target", lambda isolated, *, role: (
        target if isolated and role == "eih_reader" else pytest.fail("reader role bypass")
    ))
    monkeypatch.setattr(routing, "inspect_destination", lambda *_args, **kwargs: (
        {"kind": "complete", "vector_extension": ("extensions", "0.8.2")}
        if kwargs.get("allow_reader") else pytest.fail("reader ACL policy was not verified")
    ))
    monkeypatch.setattr(routing, "verify_expected_embeddings", lambda *_: None)
    captured = {}

    class Cursor:
        def execute(self, sql):
            captured.setdefault("sql", []).append(sql)

        def fetchone(self):
            return ("repeatable read",)

    def transaction(supplied_target, *, writable, action, required_role):
        captured.update(target=supplied_target, writable=writable, role=required_role)
        return action(Cursor())

    monkeypatch.setattr(routing, "_transaction", transaction)
    execution = routing.require_benchmark_execution(route)
    assert execution._verified_operation(lambda _cursor, schema: schema) == "extensions"
    assert captured["target"] is target
    assert captured["writable"] is False
    assert captured["role"] == "eih_reader"
    assert captured["sql"] == ["SHOW transaction_isolation"]


@pytest.mark.parametrize("schema", [None, "abl_abcdef01"])
def test_existing_public_and_ablation_routes_remain_unchanged(monkeypatch, schema):
    conn = Connection()
    monkeypatch.setattr(retrieval, "get_connection", lambda: conn)
    rows = retrieval.search_chunks("timeout", 1, None, mode="keyword", schema_name=schema)
    assert len(conn.queries) == 1
    assert f"{schema or 'public'}.chunks" in conn.queries[0][0]
    assert rows[0]["chunk_id"] == ("upload" if schema is None else "frozen")


@pytest.mark.parametrize(("mode", "leg", "relation_count", "filter_count"), [
    ("vector", "legacy", 1, 1),
    ("keyword", "legacy", 1, 1),
    ("keyword_or", "legacy", 1, 1),
    ("keyword_identifier", "legacy", 1, 1),
    ("keyword_combined", "legacy", 1, 1),
    ("hybrid", "legacy", 3, 2),
    ("hybrid", "combined", 3, 2),
])
def test_frozen_candidates_and_limits_stay_within_corpus(
    monkeypatch, route, verified, mode, leg, relation_count, filter_count,
):
    conn = Connection()
    client = QueryClient()
    monkeypatch.setattr(routing, "benchmark_embedding_client", lambda *_args, **_kwargs: client)
    monkeypatch.setattr(retrieval, "get_connection", lambda: pytest.fail("public fallback"))
    rows = retrieval.search_chunks(
        "  request timeout  ", 2, None, mode=mode, hybrid_keyword_mode=leg,
        filters={"repo": "fixture"}, benchmark=route, benchmark_connection_factory=verified(conn),
    )
    assert conn.closed and conn.rolled_back
    assert f"FROM {SCHEMA}.metadata" in conn.queries[-3][0]
    assert conn.queries[-2] == ("vector check", ())
    sql, params = conn.queries[-1]
    assert "public.chunks" not in sql
    assert sql.count(f"{SCHEMA}.chunks") == relation_count
    assert sql.count("c.repo = %s") == params.count("fixture") == filter_count
    assert sql.count("LIMIT %s") >= filter_count
    assert params.count(2 * retrieval.CANDIDATE_MULTIPLIER) >= filter_count
    assert rows[0]["chunk_id"] == "frozen"
    if mode in {"vector", "hybrid"}:
        assert client.texts == ["  request timeout  "]
        assert '::"extensions".vector' in sql and 'OPERATOR("extensions".<=>)' in sql
    else:
        assert not client.texts


@pytest.mark.parametrize("metadata", [(), (METADATA, METADATA), (METADATA[:-1] + (29,),), None])
def test_unavailable_or_mismatched_identity_never_searches_or_falls_back(monkeypatch, route, verified, metadata):
    conn = Connection(metadata)
    monkeypatch.setattr(retrieval, "get_connection", lambda: pytest.fail("public fallback"))
    with pytest.raises(routing.BenchmarkRoutingError) as exc:
        retrieval.count_keyword_matches(
            "timeout", benchmark=route, benchmark_connection_factory=verified(conn),
        )
    assert "private database" not in str(exc.value)
    assert conn.closed and conn.rolled_back
    assert ".metadata" in conn.queries[-1][0]


def test_benchmark_route_cannot_use_legacy_schema_or_implicit_connection(route, monkeypatch):
    monkeypatch.setattr(retrieval, "get_connection", lambda: pytest.fail("database opened"))
    with pytest.raises(ValueError, match="abl_"):
        retrieval.count_keyword_matches("timeout", schema_name=SCHEMA)
    with pytest.raises(routing.BenchmarkRoutingError, match="explicit connection"):
        retrieval.count_keyword_matches("timeout", benchmark=route)
    with pytest.raises(routing.BenchmarkRoutingError, match="conflicting"):
        retrieval.count_keyword_matches(
            "timeout", schema_name="abl_abcdef01", benchmark=route,
            benchmark_connection_factory=lambda: pytest.fail("database opened"),
        )


@pytest.mark.parametrize("vector", [[1.0], [float("nan")] * 384, [0.0] * 384])
def test_bad_embedding_is_rejected_before_connecting(route, verified, vector, monkeypatch):
    client = QueryClient()
    client.embed = lambda _: [vector]
    monkeypatch.setattr(routing, "benchmark_embedding_client", lambda *a, **kw: client)
    with pytest.raises(routing.BenchmarkRoutingError, match="embedding is invalid"):
        retrieval.search_chunks(
            "timeout", 1, None, benchmark=route,
            benchmark_connection_factory=verified(lambda: pytest.fail("database opened")),
        )


def test_embedding_recipe_mismatch_rejected_before_inference(route, verified, monkeypatch):
    client = QueryClient()
    client.embedding_recipe_sha256 = "0" * 64
    monkeypatch.setattr(routing, "benchmark_embedding_client", lambda *a, **kw: client)
    with pytest.raises(routing.BenchmarkRoutingError, match="approved query embedding recipe"):
        retrieval.search_chunks(
            "timeout", 1, None, benchmark=route,
            benchmark_connection_factory=verified(lambda: pytest.fail("database opened")),
        )
    assert not client.texts


def test_pinned_client_uses_approved_asset_pins_and_keyword_does_not_initialize(monkeypatch, route):
    monkeypatch.setattr(routing, "validate_frozen_corpus", lambda _: SimpleNamespace(
        corpus_sha256=routing.APPROVED_CORPUS,
    ))
    approval = routing.load_approval(routing.PROJECT_ROOT, routing.APPROVED_CORPUS)["recipe"]
    calls = []

    def create(*, pinned_assets):
        calls.append(pinned_assets)
        return SimpleNamespace(
            embedding_recipe_sha256=routing.APPROVED_RECIPE, embedding_recipe=approval, cache=None,
        )

    monkeypatch.setattr(embedding_client, "EmbeddingClient", create)
    assert routing.benchmark_embedding_client(route, "keyword_combined") is None
    assert not calls
    routing.benchmark_embedding_client(route, "hybrid")
    assert len(calls) == 1
    assert calls[0].model_sha256 == approval["model_sha256"]
    assert calls[0].tokenizer_sha256 == approval["tokenizer_sha256"]
    assert calls[0].model_path.name == "model.onnx"
    assert calls[0].tokenizer_path.name == "tokenizer.json"
    approval = {**approval, "runtime_provider": "private incompatible provider"}
    with pytest.raises(routing.BenchmarkRoutingError, match="does not match"):
        routing.benchmark_embedding_client(route, "vector")


@pytest.mark.parametrize("runner", [run_eval, diagnose_keyword])
def test_cli_live_benchmark_gate_precedes_output_database_and_model(runner, tmp_path, monkeypatch, capsys):
    directory = tmp_path / "new"
    output = ["--output", str(directory / "diag.json")] if runner is diagnose_keyword else [
        "--output-dir", str(directory),
    ]
    monkeypatch.setattr(sys, "argv", ["fixture", *ARGS, *output])
    monkeypatch.setattr(runner, "require_clean_tree", lambda *_: pytest.fail("live gate passed"))
    with pytest.raises(SystemExit) as exc:
        runner.main()
    assert exc.value.code == 2
    assert "requires --isolated-evaluation" in capsys.readouterr().err
    assert not directory.exists()


@pytest.mark.parametrize("flags", [
    ["--frozen-benchmark"],
    ["--publication-sha256", PUBLICATION],
    [*ARGS, "--schema", "abl_abcdef01"],
    [*ARGS, "--chunks-file", "unapproved.jsonl"],
])
def test_eval_cli_requires_unambiguous_approved_route(monkeypatch, flags, capsys):
    monkeypatch.setattr(sys, "argv", ["fixture", *flags])
    monkeypatch.setattr(run_eval, "require_clean_tree", lambda *_: pytest.fail("invalid routing accepted"))
    with pytest.raises(SystemExit) as exc:
        run_eval.main()
    assert exc.value.code == 2
    assert PUBLICATION not in capsys.readouterr().err


@pytest.mark.parametrize("runner", [run_eval, diagnose_keyword])
def test_benchmark_output_provenance_under_mock_connection_gate(
    runner, monkeypatch, route, verified, tmp_path,
):
    monkeypatch.setattr(routing, "validate_frozen_corpus", lambda _: SimpleNamespace(
        corpus_sha256=routing.APPROVED_CORPUS,
    ))
    # The production gate never returns an adapter in this step.
    connections = []

    def connect():
        conn = Connection()
        connections.append(conn)
        return conn

    adapter = verified(connect)
    monkeypatch.setattr(runner, "require_benchmark_execution", lambda value: (
        adapter if value == route else pytest.fail("unexpected benchmark identity")
    ))
    monkeypatch.setattr(runner, "require_clean_tree", lambda *_: "fixture")
    monkeypatch.setattr(retrieval, "get_connection", lambda: pytest.fail("public fallback"))
    if runner is diagnose_keyword:
        path = tmp_path / SCHEMA / "diagnostics.json"
        output = ["--output", str(tmp_path / path.name)]
    else:
        output = ["--output-dir", str(tmp_path), "--mode", "keyword"]
        monkeypatch.setattr(run_eval, "EmbeddingClient", lambda: pytest.fail("model initialized"))
        monkeypatch.setattr(run_eval, "load_checkpoint", lambda *_: pytest.fail("benchmark resumed"))
    monkeypatch.setattr(sys, "argv", ["fixture", *ARGS, *output])
    runner.main()
    assert len(connections) == 47 and all(conn.closed and conn.rolled_back for conn in connections)
    assert all(f"{SCHEMA}.chunks" in conn.queries[-1][0] for conn in connections[1:-1])
    assert all(conn.queries[-1][0] == "vector check" for conn in (connections[0], connections[-1]))
    if runner is run_eval:
        path, = (tmp_path / SCHEMA).glob("keyword*.json")
    report = json.loads(path.read_text(encoding="utf-8"))
    metadata = report if runner is diagnose_keyword else report["metadata"]
    assert metadata["benchmark"] == route.provenance("keyword")



def test_metadata_only_factory_rejected_without_connecting(route):
    with pytest.raises(routing.BenchmarkRoutingError, match="explicit connection adapter"):
        retrieval.count_keyword_matches(
            "timeout", benchmark=route,
            benchmark_connection_factory=lambda: pytest.fail("raw connection factory was called"),
        )


@pytest.mark.parametrize("read_only,isolation", [("off", "repeatable read"), ("on", "read committed")])
def test_adapter_rejects_unverified_transaction(route, verified, read_only, isolation):
    conn = Connection(read_only=read_only, isolation=isolation)
    adapter = verified(conn)
    with pytest.raises(routing.BenchmarkRoutingError):
        retrieval.count_keyword_matches("timeout", benchmark=route, benchmark_connection_factory=adapter)
    assert conn.rolled_back and conn.closed
    assert not any(SCHEMA in sql for sql, _ in conn.queries)


def test_preflight_rejects_changed_publication_on_retrieval(route, verified):
    connections = iter((Connection(), Connection(metadata=())))
    adapter = verified(lambda: next(connections))
    report = adapter.preflight()
    assert report["integrity"] == "independently_verified"
    assert report["active_chunk_count"] == report["backup_chunk_count"] == 641
    with pytest.raises(routing.BenchmarkRoutingError, match="structural verification"):
        retrieval.count_keyword_matches("timeout", benchmark=route, benchmark_connection_factory=adapter)


def test_independent_verification_failure_never_returns_results(route, verified, monkeypatch):
    conn = Connection()
    adapter = verified(conn)

    def reject(*_):
        raise routing.PublicationError("Persisted embeddings differ from independently prepared vectors")

    monkeypatch.setattr(routing, "verify_expected_embeddings", reject)
    with pytest.raises(routing.BenchmarkRoutingError, match="independently prepared"):
        retrieval.count_keyword_matches("timeout", benchmark=route, benchmark_connection_factory=adapter)
    assert not any(".chunks" in sql for sql, _ in conn.queries)
    assert conn.rolled_back and conn.closed


def test_adapter_rejects_identity_failure_before_publication(route, verified, monkeypatch):
    conn = Connection()
    adapter = verified(conn)

    def reject(*_, **__):
        raise OSError("sensitive fixture")

    monkeypatch.setattr(provisioning, "verify_staging_connection_identity", reject)
    with pytest.raises(routing.BenchmarkRoutingError, match="connection identity verification") as exc:
        adapter.preflight()
    assert "sensitive fixture" not in str(exc.value)
    assert not any(SCHEMA in sql for sql, _ in conn.queries)
    assert conn.rolled_back and conn.closed



def test_transaction_callback_is_no_longer_a_supported_adapter_operation(verified):
    adapter = verified(lambda: pytest.fail("opened database"))
    attempted = []

    def end_transaction(cursor, _):
        attempted.append(True)
        cursor.execute("COMMIT")
        cursor.execute("SELECT 1")

    with pytest.raises(AttributeError):
        adapter.run(end_transaction)
    with pytest.raises(routing.BenchmarkRoutingError, match="parameters"):
        adapter.search(end_transaction, 1)
    with pytest.raises(TypeError):
        adapter.search("timeout", 1, sql="COMMIT")
    assert not attempted


@pytest.mark.parametrize("parameters", [
    {"mode": "commit"}, {"hybrid_keyword_mode": "rollback"}, {"rrf_k": True},
    {"vector_weight": float("nan")}, {"filters": {"repo": ["bad"]}},
    {"filters": {"repo; COMMIT": "bad"}},
])
def test_adapter_rejects_untyped_or_unsupported_search_parameters(verified, parameters):
    adapter = verified(lambda: pytest.fail("opened database"))
    with pytest.raises(ValueError):
        adapter.search("timeout", 1, **parameters)


def test_filter_and_query_are_bound_data_and_rows_are_materialized(verified):
    conn = Connection()
    adapter = verified(conn)
    data = "x'); COMMIT; --"
    rows = adapter.search(data, 1, mode="keyword", filters={"repo": data})
    sql, params = conn.queries[-1]
    assert data not in sql and params[1] == data
    assert all(type(row) is dict for row in rows)
    assert conn.closed and conn.rolled_back


def test_verified_lookup_and_keyword_count_return_data_only(verified):
    connections = iter((Connection(), Connection()))
    adapter = verified(lambda: next(connections))
    assert adapter.source_chunk("a" * 64)["chunk_id"] == "frozen"
    assert adapter.keyword_count("timeout") == 3
    with pytest.raises(routing.BenchmarkRoutingError):
        adapter.source_chunk("COMMIT")
    with pytest.raises(routing.BenchmarkRoutingError):
        adapter.keyword_count("timeout", "SET TRANSACTION READ WRITE")
