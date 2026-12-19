import os
import ssl
import sys
from types import SimpleNamespace

import pytest

from evaluation.staging import (
    StagingConfigurationError,
    StagingPreflightError,
    require_hard_provider_budgets,
    resolve_staging_database,
    run_read_only_preflight,
    validate_answer_provider_config,
    validate_staging_identity_marker,
    verify_database_identity,
    verify_staging_connection_identity,
    verify_staging_project_identity,
)


PROJECT_REF = "mwkbmmtispqsqykfajiq"
IDENTITY_MARKER = "A" * 43
PASSWORD = "synthetic%21password"
DIRECT_URL = (
    f"postgresql://postgres:{PASSWORD}@db.{PROJECT_REF}.supabase.co:5432/postgres"
)
POOLER_URL = (
    f"postgresql://postgres.{PROJECT_REF}:{PASSWORD}"
    "@aws-0-us-east-1.pooler.supabase.com:5432/postgres"
)


def test_accepts_authorized_direct_and_session_pooler_formats():
    direct = resolve_staging_database({"EIH_STAGING_DATABASE_URL": DIRECT_URL})
    verified_direct = resolve_staging_database(
        {
            "EIH_STAGING_DATABASE_URL": DIRECT_URL + "?sslmode=verify-full"
        }
    )
    pooler = resolve_staging_database({"EIH_STAGING_DATABASE_URL": POOLER_URL})

    assert direct.endpoint_kind == "direct"
    assert verified_direct.endpoint_kind == "direct"
    assert direct.host == f"db.{PROJECT_REF}.supabase.co"
    assert pooler.endpoint_kind == "session_pooler"
    assert pooler.username == f"postgres.{PROJECT_REF}"


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://postgres:pw@db.wrong-project.supabase.co:5432/postgres",
        f"postgresql://postgres.wrong-project:{PASSWORD}@aws-0-us-east-1.pooler.supabase.com:5432/postgres",
        f"postgresql://postgres:{PASSWORD}@pooler.supabase.com:5432/postgres",
        f"postgresql://postgres:{PASSWORD}@attacker.example.com:5432/postgres",
        f"postgresql://postgres:{PASSWORD}@aws-0-us-east-1.pooler.supabase.com:6543/postgres",
        f"postgresql://postgres:{PASSWORD}@db.{PROJECT_REF}.supabase.co:5432/other",
        f"postgresql://postgres:{PASSWORD}@db.{PROJECT_REF}.supabase.co:5432/postgres?sslmode=require",
        f"postgresql://postgres:{PASSWORD}@db.{PROJECT_REF}.supabase.co:5432/postgres?sslmode=disable",
        f"postgresql://postgres:{PASSWORD}@db.{PROJECT_REF}.supabase.co:5432/postgres#fragment",
    ],
)
def test_rejects_wrong_or_ambiguous_staging_database_urls(url):
    with pytest.raises(StagingConfigurationError):
        resolve_staging_database({"EIH_STAGING_DATABASE_URL": url})


def test_rejects_production_database_target():
    production_url = (
        f"postgresql://postgres:{PASSWORD}@db.production-project.supabase.co:5432/postgres"
    )
    with pytest.raises(StagingConfigurationError):
        resolve_staging_database(
            {"EIH_STAGING_DATABASE_URL": production_url}
        )


@pytest.mark.parametrize(
    "url",
    [
        "not-a-url",
        f"postgresql://postgres@db.{PROJECT_REF}.supabase.co:5432/postgres",
        f"postgresql://postgres:pw@db.{PROJECT_REF}.supabase.co:5432/postgres:5433",
        f"postgresql://postgres:pw@db.{PROJECT_REF}.supabase.co/postgres",
        f"postgresql://postgres:pw@db.{PROJECT_REF}.supabase.co:invalid/postgres",
        f"postgresql://postgres:bad%GZ@db.{PROJECT_REF}.supabase.co:5432/postgres",
    ],
)
def test_rejects_malformed_database_urls(url):
    with pytest.raises(StagingConfigurationError):
        resolve_staging_database({"EIH_STAGING_DATABASE_URL": url})


def test_requires_dedicated_target_and_rejects_conflicting_overrides():
    with pytest.raises(StagingConfigurationError, match="EIH_STAGING_DATABASE_URL"):
        resolve_staging_database({})

    with pytest.raises(StagingConfigurationError, match="(?i)conflicting"):
        resolve_staging_database(
            {
                "EIH_STAGING_DATABASE_URL": DIRECT_URL,
                "DATABASE_URL": "postgresql://postgres:other@db.prod.supabase.co/postgres",
            }
        )

    with pytest.raises(StagingConfigurationError, match="override"):
        resolve_staging_database(
            {
                "EIH_STAGING_DATABASE_URL": DIRECT_URL,
                "PGHOST": "db.prod.supabase.co",
            }
        )


def test_connection_error_never_echoes_database_credentials():
    with pytest.raises(StagingConfigurationError) as error:
        resolve_staging_database(
            {"EIH_STAGING_DATABASE_URL": "postgresql://postgres:top-secret@evil.invalid/postgres"}
        )
    assert "top-secret" not in str(error.value)
    assert "postgresql://" not in str(error.value)
    target = resolve_staging_database({"EIH_STAGING_DATABASE_URL": DIRECT_URL})
    assert PASSWORD not in repr(target)


def test_provider_readiness_checks_models_prices_and_exposes_uncapped_request_bounds():
    env = {
        "LLM_API_KEY": "synthetic-key",
        "LLM_BASE_URL": "https://provider.example/v1",
        "LLM_MODEL": "answer-model",
        "JUDGE_MODEL": "judge-model",
        "EVAL_ANSWER_INPUT_PRICE_PER_1K": "0.1",
        "EVAL_ANSWER_OUTPUT_PRICE_PER_1K": "0.2",
        "EVAL_JUDGE_INPUT_PRICE_PER_1K": "0.3",
        "EVAL_JUDGE_OUTPUT_PRICE_PER_1K": "0.4",
    }

    readiness = validate_answer_provider_config(env, question_count=3)

    assert readiness.answer_model == "answer-model"
    assert readiness.judge_model == "judge-model"
    assert readiness.max_answer_requests == 12
    assert readiness.max_judge_requests == 12
    assert readiness.hard_request_limit is False
    with pytest.raises(StagingConfigurationError, match="no enforced"):
        require_hard_provider_budgets(readiness)


@pytest.mark.parametrize(
    "updates",
    [
        {"JUDGE_MODEL": ""},
        {"LLM_API_KEY": "", "OPENAI_API_KEY": ""},
        {"LLM_BASE_URL": "http://provider.example/v1"},
        {"EVAL_ANSWER_INPUT_PRICE_PER_1K": "nan"},
        {"EVAL_JUDGE_OUTPUT_PRICE_PER_1K": "-0.01"},
        {"EVAL_JUDGE_INPUT_PRICE_PER_1K": "not-a-number"},
    ],
)
def test_provider_readiness_rejects_missing_or_invalid_configuration(updates):
    env = {
        "LLM_API_KEY": "synthetic-key",
        "LLM_BASE_URL": "https://provider.example/v1",
        "LLM_MODEL": "answer-model",
        "JUDGE_MODEL": "judge-model",
        "EVAL_ANSWER_INPUT_PRICE_PER_1K": "0.1",
        "EVAL_ANSWER_OUTPUT_PRICE_PER_1K": "0.2",
        "EVAL_JUDGE_INPUT_PRICE_PER_1K": "0.3",
        "EVAL_JUDGE_OUTPUT_PRICE_PER_1K": "0.4",
    }
    env.update(updates)
    with pytest.raises(StagingConfigurationError):
        validate_answer_provider_config(env, question_count=1)


def test_authenticated_tls_identity_must_match_validated_endpoint():
    target = resolve_staging_database({"EIH_STAGING_DATABASE_URL": DIRECT_URL})

    verify_database_identity(
        target,
        database="postgres",
        session_user="postgres",
        current_user="postgres",
        client_tls_version="TLSv1.3",
    )

    with pytest.raises(StagingPreflightError):
        verify_database_identity(
            target,
            database="postgres",
            session_user="other",
            current_user="other",
            client_tls_version="TLSv1.3",
        )
    with pytest.raises(StagingPreflightError):
        verify_database_identity(
            target,
            database="postgres",
            session_user="postgres",
            current_user="postgres",
            client_tls_version="TLSv1.1",
        )

    pooler = resolve_staging_database({"EIH_STAGING_DATABASE_URL": POOLER_URL})
    verify_database_identity(
        pooler,
        database="postgres",
        session_user="postgres",
        current_user="postgres",
        client_tls_version="TLSv1.3",
    )
    with pytest.raises(StagingPreflightError):
        verify_database_identity(
            pooler,
            database="postgres",
            session_user="production_role",
            current_user="production_role",
            client_tls_version="TLSv1.3",
        )


def test_pooler_role_is_not_project_identity_evidence():
    pooler = resolve_staging_database({"EIH_STAGING_DATABASE_URL": POOLER_URL})
    verify_database_identity(
        pooler,
        database="postgres",
        session_user="postgres",
        current_user="postgres",
        client_tls_version="TLSv1.3",
    )

    with pytest.raises(StagingPreflightError, match="project identity marker"):
        verify_staging_project_identity(
            project_name="engineering-hub-staging",
            project_ref=PROJECT_REF,
            marker="B" * 43,
            expected_marker=IDENTITY_MARKER,
        )


@pytest.mark.parametrize(
    ("project_name", "project_ref", "marker"),
    [
        ("wrong-project", PROJECT_REF, IDENTITY_MARKER),
        ("engineering-hub-staging", "production-project-ref", IDENTITY_MARKER),
        ("engineering-hub-staging", PROJECT_REF, "B" * 43),
        ("engineering-hub-staging", PROJECT_REF, None),
        ("engineering-hub-staging", PROJECT_REF, b"A" * 43),
        ("engineering-hub-staging", PROJECT_REF, 43),
        ("engineering-hub-staging", PROJECT_REF, "A" * 42),
        ("engineering-hub-staging", PROJECT_REF, "A" * 42 + "!"),
        ("engineering-hub-staging", PROJECT_REF, "A" * 42 + "\u00e9"),
    ],
)
def test_project_identity_marker_rejects_missing_or_incorrect_evidence(
    project_name, project_ref, marker
):
    with pytest.raises(StagingPreflightError, match="project identity marker"):
        verify_staging_project_identity(
            project_name=project_name,
            project_ref=project_ref,
            marker=marker,
            expected_marker=IDENTITY_MARKER,
        )


def test_project_identity_marker_requires_a_generated_32_byte_token():
    assert validate_staging_identity_marker(
        {"EIH_STAGING_IDENTITY_MARKER": IDENTITY_MARKER}
    ) == IDENTITY_MARKER

    for marker in ("", "short", "A" * 42, "A" * 44, "A" * 42 + "!"):
        with pytest.raises(StagingConfigurationError, match="32-byte"):
            validate_staging_identity_marker(
                {"EIH_STAGING_IDENTITY_MARKER": marker}
            )


class FakeCursor:
    def __init__(
        self,
        rows,
        identity=("postgres", "postgres", "postgres"),
        tls=(True, "TLSv1.3", "TLS_AES_256_GCM_SHA384"),
    ):
        self.rows = rows
        self.identity = identity
        self.tls = tls
        self.executed = []
        self.executed_parameters = []
        self.current = None
        self.marker_query = False
        self.closed = False

    def execute(self, query, parameters=None):
        assert not self.closed
        self.executed.append(query)
        self.executed_parameters.append(parameters)
        self.marker_query = False
        if query == "SET TRANSACTION READ ONLY":
            self.current = None
        elif query == "SHOW transaction_read_only":
            self.current = ("on",)
        elif "current_database()" in query:
            self.current = self.identity
        elif "pg_stat_ssl" in query:
            self.current = self.tls
        elif "eih_staging_identity.project_identity" in query:
            self.marker_query = True
            identity_query = (
                "SELECT project_name, project_ref, marker "
                "FROM eih_staging_identity.project_identity "
                "WHERE identity_key = %s"
            )
            self.current = self.rows[identity_query]
        elif "information_schema.columns" in query:
            self.current = self.rows[query]
        else:
            self.current = self.rows[query]

    def fetchone(self):
        return self.current

    def fetchall(self):
        if self.marker_query:
            return () if self.current is None else (self.current,)
        return self.current

    def close(self):
        self.closed = True


class FakeConnection:
    def __init__(
        self,
        rows,
        identity=None,
        tls=(True, "TLSv1.3", "TLS_AES_256_GCM_SHA384"),
        client_tls_version="TLSv1.3",
        url=DIRECT_URL,
    ):
        cursor_options = {}
        if identity is not None:
            cursor_options["identity"] = identity
        cursor_options["tls"] = tls
        self.cursor_instance = FakeCursor(rows, **cursor_options)
        self.cursors = []
        self.staging_endpoint = resolve_staging_database(
            {"EIH_STAGING_DATABASE_URL": url}
        ).endpoint
        self.client_tls_version = client_tls_version
        self.autocommit = False
        self.committed = False
        self.rolled_back = False
        self.closed = False

    def cursor(self):
        initial = self.cursor_instance
        cursor = initial
        if self.cursors:
            cursor = FakeCursor(initial.rows, identity=initial.identity, tls=initial.tls)
            cursor.executed = initial.executed
            cursor.executed_parameters = initial.executed_parameters
        self.cursors.append(cursor)
        return cursor

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True

    def close(self):
        self.closed = True


def _preflight_rows(row_type=tuple):
    rows = {
        "SELECT project_name, project_ref, marker "
        "FROM eih_staging_identity.project_identity "
        "WHERE identity_key = %s": (
            "engineering-hub-staging",
            PROJECT_REF,
            IDENTITY_MARKER,
        ),
        "SELECT to_regclass('public.documents'), to_regclass('public.chunks'), "
        "to_regclass('public.eval_runs')": (
            "public.documents",
            "public.chunks",
            "public.eval_runs",
        ),
        "SELECT table_name, column_name FROM information_schema.columns "
        "WHERE table_schema = 'public' AND ("
        "(table_name = 'documents' AND column_name IN "
        "('source_path', 'repo', 'doc_type')) OR "
        "(table_name = 'chunks' AND column_name IN "
        "('chunk_id', 'source_path', 'repo', 'doc_type', 'text', 'embedding')) OR "
        "(table_name = 'eval_runs' AND column_name IN "
        "('git_commit', 'mode', 'config', 'metrics', 'per_question'))"
        ")": [
            ("documents", column)
            for column in ("source_path", "repo", "doc_type")
        ] + [
            ("chunks", column)
            for column in ("chunk_id", "source_path", "repo", "doc_type", "text", "embedding")
        ] + [
            ("eval_runs", column)
            for column in ("git_commit", "mode", "config", "metrics", "per_question")
        ],
        "SELECT extversion FROM pg_extension WHERE extname = 'vector'": ("0.8.0",),
        "SELECT format_type(a.atttypid, a.atttypmod) FROM pg_attribute a "
        "WHERE a.attrelid = 'public.chunks'::regclass AND a.attname = 'embedding' "
        "AND NOT a.attisdropped": ("vector(384)",),
        "SELECT count(*) FROM public.documents": (2,),
        "SELECT count(*) FROM public.chunks": (3,),
        "SELECT count(*) FROM public.chunks WHERE embedding IS NULL": (0,),
        "SELECT repo, doc_type, count(*) FROM public.documents "
        "GROUP BY repo, doc_type ORDER BY repo, doc_type": [
            ("repo-a", "md", 2)
        ],
        "SELECT repo, doc_type, count(*) FROM public.chunks "
        "GROUP BY repo, doc_type ORDER BY repo, doc_type": [
            ("repo-a", "md", 3)
        ],
        "SELECT source_path FROM public.documents ORDER BY source_path": [
            ("docs/known.md",)
        ],
    }
    if row_type is list:
        for query, result in rows.items():
            rows[query] = (
                tuple(map(list, result)) if isinstance(result, list) else list(result)
            )
    return rows


@pytest.mark.parametrize("row_type", [tuple, list])
def test_read_only_preflight_checks_schema_corpus_and_rolls_back(monkeypatch, row_type):
    target = resolve_staging_database({"EIH_STAGING_DATABASE_URL": DIRECT_URL})
    connection = FakeConnection(_preflight_rows(row_type))
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setenv("EIH_STAGING_DATABASE_URL", DIRECT_URL)
    monkeypatch.setenv("DATABASE_URL", DIRECT_URL)

    report = run_read_only_preflight(
        target,
        [{"expected_sources": ["docs/known.md"]}],
        connection_factory=lambda: connection,
    )

    assert report["ready"] is True
    assert report["document_count"] == 2
    assert report["chunk_count"] == 3
    assert report["missing_embedding_count"] == 0
    assert report["missing_expected_sources"] == []
    assert report["client_tls_version"] == "TLSv1.3"
    assert report["server_tls_metadata"]["version"] == "TLSv1.3"
    assert connection.rolled_back is True
    assert connection.committed is False
    assert connection.closed is True
    assert connection.cursor_instance.executed[:2] == [
        "SET TRANSACTION READ ONLY",
        "SHOW transaction_read_only",
    ]
    assert all(
        query == "SET TRANSACTION READ ONLY"
        or query.startswith(("SHOW ", "SELECT "))
        for query in connection.cursor_instance.executed
    )


@pytest.fixture
def preflight_target(monkeypatch):
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setenv("EIH_STAGING_DATABASE_URL", DIRECT_URL)
    monkeypatch.setenv("DATABASE_URL", DIRECT_URL)
    return resolve_staging_database({"EIH_STAGING_DATABASE_URL": DIRECT_URL})


def test_pg8000_sets_read_only_in_implicitly_opened_transaction(
    monkeypatch, preflight_target
):
    from pg8000 import dbapi

    calls = []

    class StubTransport(dbapi.Connection):
        def execute_simple(self, statement):
            calls.append(statement)
            if statement == "begin transaction":
                self._transaction_status = dbapi.IN_TRANSACTION
            if statement == "SHOW transaction_read_only":
                return SimpleNamespace(rows=[["off"]], columns=["mode"])
            return SimpleNamespace(rows=None)

        def execute_unnamed(self, statement):
            calls.append(statement)

        def close(self):
            calls.append("connection closed")

    def initialize_transport(connection, *args, **kwargs):
        connection._transaction_status = None

    monkeypatch.setattr(dbapi.CoreConnection, "__init__", initialize_transport)
    driver_connection = StubTransport("synthetic")
    assert driver_connection.autocommit is False
    from backend.db import StagingDatabaseConnection

    connection = StagingDatabaseConnection(
        driver_connection, "TLSv1.3", preflight_target.endpoint
    )
    with pytest.raises(StagingPreflightError, match="transaction is not read-only"):
        run_read_only_preflight(
            preflight_target, [], connection_factory=lambda: connection
        )
    assert calls == [
        "begin transaction",
        "SET TRANSACTION READ ONLY",
        "SHOW transaction_read_only",
        "rollback",
        "connection closed",
    ]


@pytest.mark.parametrize(
    "failure_operation",
    ["database connection", "schema-column inspection", "transaction rollback"],
)
def test_unexpected_preflight_errors_are_sanitized(
    monkeypatch, preflight_target, failure_operation
):
    connection = FakeConnection(_preflight_rows(list))
    private_text = f"{DIRECT_URL} {PASSWORD} {IDENTITY_MARKER} ('private-parameter',)"

    def fail():
        raise TypeError(private_text)

    factory = lambda: connection
    if failure_operation == "database connection":
        factory = fail
    elif failure_operation == "schema-column inspection":
        monkeypatch.setattr(connection.cursor_instance, "fetchall", fail)
        monkeypatch.setattr(connection, "rollback", fail)
    else:
        monkeypatch.setattr(connection, "rollback", fail)

    with pytest.raises(StagingPreflightError) as failure:
        run_read_only_preflight(
            preflight_target,
            [{"expected_sources": ["docs/known.md"]}],
            connection_factory=factory,
        )
    assert str(failure.value) == (
        f"Read-only staging preflight failed during {failure_operation}: TypeError"
    )
    assert failure.value.__suppress_context__ is True
    if failure_operation != "database connection":
        assert connection.closed is True


def test_cleanup_failure_preserves_intentional_validation_error(
    monkeypatch, preflight_target
):
    connection = FakeConnection(_preflight_rows(), client_tls_version=None)

    def fail_close():
        raise OSError("private transport details")

    monkeypatch.setattr(connection, "close", fail_close)
    with pytest.raises(StagingPreflightError, match="Verified client TLS version"):
        run_read_only_preflight(
            preflight_target, [], connection_factory=lambda: connection
        )
    assert connection.rolled_back is True


@pytest.mark.parametrize(
    ("url", "expected_user", "tls_scope", "pooler_tls"),
    [
        (
            DIRECT_URL,
            "postgres",
            "client-to-direct-PostgreSQL",
            None,
        ),
        (
            POOLER_URL,
            f"postgres.{PROJECT_REF}",
            "client-to-session-pooler",
            "not independently verified by the client connection",
        ),
    ],
)
def test_preflight_uses_client_tls_when_server_tls_metadata_is_missing(
    monkeypatch, url, expected_user, tls_scope, pooler_tls
):
    target = resolve_staging_database({"EIH_STAGING_DATABASE_URL": url})
    if target.endpoint_kind == "session_pooler":
        expected_user = "postgres"
    connection = FakeConnection(
        _preflight_rows(),
        identity=("postgres", expected_user, expected_user),
        tls=None,
        client_tls_version="TLSv1.3",
        url=url,
    )
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setenv("EIH_STAGING_DATABASE_URL", url)
    monkeypatch.setenv("DATABASE_URL", url)
    if target.endpoint_kind == "session_pooler":
        monkeypatch.setenv("EIH_STAGING_IDENTITY_MARKER", IDENTITY_MARKER)

    report = run_read_only_preflight(
        target,
        [{"expected_sources": ["docs/known.md"]}],
        connection_factory=lambda: connection,
    )

    assert report["client_tls_version"] == "TLSv1.3"
    assert report["server_tls_metadata"] is None
    assert report["tls_scope"] == tls_scope
    assert report["pooler_to_database_tls"] == pooler_tls
    assert IDENTITY_MARKER not in repr(report)
    if target.endpoint_kind == "session_pooler":
        marker_query = next(
            index
            for index, query in enumerate(connection.cursor_instance.executed)
            if "eih_staging_identity.project_identity" in query
        )
        assert connection.cursor_instance.executed_parameters[marker_query] == (
            "project",
        )
        assert IDENTITY_MARKER not in connection.cursor_instance.executed[marker_query]
    assert connection.rolled_back is True
    assert connection.closed is True
    assert all(cursor.closed for cursor in connection.cursors)


def test_strict_identity_checks_pooler_on_supplied_pg8000_connection(monkeypatch):
    from pg8000 import dbapi
    from backend.db import StagingDatabaseConnection

    target = resolve_staging_database({"EIH_STAGING_DATABASE_URL": POOLER_URL})
    monkeypatch.setenv("EIH_STAGING_IDENTITY_MARKER", IDENTITY_MARKER)
    calls = []

    def forbid_connection(*args, **kwargs):
        pytest.fail("Identity verification must not create a second connection")

    monkeypatch.setattr("backend.db.get_connection", forbid_connection)
    monkeypatch.setattr(dbapi, "connect", forbid_connection)

    class StubTransport(dbapi.Connection):
        def execute_simple(self, statement):
            calls.append(statement)
            rows = {
                "SELECT current_database(), session_user, current_user":
                    [["postgres", "postgres", "postgres"]],
                "SELECT ssl, version, cipher FROM pg_stat_ssl WHERE pid = pg_backend_pid()":
                    [],
            }
            return SimpleNamespace(rows=rows[statement], columns=["fixture"])

        def execute_unnamed(self, statement, *, vals, oids, stream):
            calls.append(statement)
            assert vals == ("project",)
            return SimpleNamespace(
                rows=[["engineering-hub-staging", PROJECT_REF, IDENTITY_MARKER]],
                columns=["fixture"],
            )

        def close(self):
            pytest.fail("Identity verification must leave the supplied connection open")

    def initialize_transport(connection, *args, **kwargs):
        connection._transaction_status = dbapi.IN_TRANSACTION

    monkeypatch.setattr(dbapi.CoreConnection, "__init__", initialize_transport)
    transport = StubTransport("synthetic")
    connection = StagingDatabaseConnection(transport, "TLSv1.3", target.endpoint)
    identity = verify_staging_connection_identity(
        connection, target, require_pooler_marker=True
    )
    assert identity.database == identity.session_user == identity.current_user == "postgres"
    assert identity.client_tls_version == "TLSv1.3"
    assert identity.server_tls_metadata is None
    assert IDENTITY_MARKER not in repr(identity)
    assert transport._in_transaction
    assert calls == [
        "SELECT current_database(), session_user, current_user",
        "SELECT project_name, project_ref, marker "
        "FROM eih_staging_identity.project_identity WHERE identity_key = $1",
        "SELECT ssl, version, cipher FROM pg_stat_ssl WHERE pid = pg_backend_pid()",
    ]


def test_strict_identity_rejects_direct_connections(preflight_target):
    connection = FakeConnection(_preflight_rows())
    with pytest.raises(StagingPreflightError, match="requires a marked session pooler"):
        verify_staging_connection_identity(connection, preflight_target, require_pooler_marker=True)
    assert not connection.cursors


def test_strict_identity_rejects_connection_endpoint_mismatch(monkeypatch):
    monkeypatch.setenv("EIH_STAGING_IDENTITY_MARKER", IDENTITY_MARKER)
    target = resolve_staging_database({"EIH_STAGING_DATABASE_URL": POOLER_URL})
    connection = FakeConnection(_preflight_rows())
    with pytest.raises(StagingPreflightError, match="Connected endpoint does not match"):
        verify_staging_connection_identity(connection, target, require_pooler_marker=True)
    assert not connection.cursors


def test_strict_identity_rejects_ambiguous_marker_rows(monkeypatch):
    monkeypatch.setenv("EIH_STAGING_IDENTITY_MARKER", IDENTITY_MARKER)
    target = resolve_staging_database({"EIH_STAGING_DATABASE_URL": POOLER_URL})
    connection = FakeConnection(_preflight_rows(), url=POOLER_URL)
    marker_row = ("engineering-hub-staging", PROJECT_REF, IDENTITY_MARKER)
    monkeypatch.setattr(connection.cursor_instance, "fetchall", lambda: (marker_row, marker_row))
    with pytest.raises(StagingPreflightError, match="marker is missing or ambiguous"):
        verify_staging_connection_identity(connection, target, require_pooler_marker=True)
    assert connection.cursor_instance.closed
    assert not connection.closed and not connection.rolled_back


@pytest.mark.parametrize("marker", [None, "short", "\u00e9" * 43])
def test_strict_identity_rejects_missing_or_malformed_configured_marker(monkeypatch, marker):
    monkeypatch.delenv("EIH_STAGING_IDENTITY_MARKER", raising=False)
    if marker is not None:
        monkeypatch.setenv("EIH_STAGING_IDENTITY_MARKER", marker)
    target = resolve_staging_database({"EIH_STAGING_DATABASE_URL": POOLER_URL})
    connection = FakeConnection(_preflight_rows(), url=POOLER_URL)
    with pytest.raises(StagingConfigurationError, match="must be a 32-byte URL-safe"):
        verify_staging_connection_identity(connection, target, require_pooler_marker=True)
    assert not connection.cursors


@pytest.mark.parametrize(("roles", "message"), [
    (("wrong_db", "postgres", "postgres"), "Authenticated database name"),
    (("postgres", "postgres", "wrong_role"), "Authenticated database role"),
    (("postgres",), "identity evidence is malformed"),
])
def test_identity_checks_roles_on_connection_and_closes_only_its_cursor(
    preflight_target, roles, message
):
    connection = FakeConnection(_preflight_rows(), identity=roles)
    with pytest.raises(StagingPreflightError, match=message):
        verify_staging_connection_identity(connection, preflight_target)
    assert connection.cursor_instance.closed
    assert not connection.rolled_back and not connection.committed and not connection.closed


@pytest.mark.parametrize("identity_fails", [True, False])
def test_identity_sanitizes_driver_and_cleanup_errors(
    monkeypatch, preflight_target, identity_fails
):
    connection = FakeConnection(_preflight_rows())

    def fail():
        raise OSError(f"{DIRECT_URL} {IDENTITY_MARKER} private SQL parameter")

    if identity_fails:
        monkeypatch.setattr(connection.cursor_instance, "fetchone", fail)
    monkeypatch.setattr(connection.cursor_instance, "close", fail)
    with pytest.raises(StagingPreflightError) as failure:
        verify_staging_connection_identity(connection, preflight_target)
    assert str(failure.value) == (
        "Staging identity verification failed: OSError" if identity_fails
        else "Staging identity cursor closure failed: OSError"
    )
    assert failure.value.__suppress_context__
    assert not connection.rolled_back and not connection.committed and not connection.closed


@pytest.mark.parametrize(
    "identity_row",
    [
        None,
        ("production", PROJECT_REF, IDENTITY_MARKER),
        ("engineering-hub-staging", "production-project-ref", IDENTITY_MARKER),
        ("engineering-hub-staging", PROJECT_REF, "B" * 43),
        ("engineering-hub-staging", PROJECT_REF, None),
        ("engineering-hub-staging", PROJECT_REF, "\u00e9" * 43),
        ("engineering-hub-staging",),
    ],
)
def test_pooler_preflight_fails_closed_without_matching_project_marker(
    monkeypatch, identity_row
):
    target = resolve_staging_database({"EIH_STAGING_DATABASE_URL": POOLER_URL})
    rows = _preflight_rows()
    rows[
        "SELECT project_name, project_ref, marker "
        "FROM eih_staging_identity.project_identity "
        "WHERE identity_key = %s"
    ] = identity_row
    connection = FakeConnection(
        rows,
        identity=("postgres", "postgres", "postgres"),
        url=POOLER_URL,
    )
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setenv("EIH_STAGING_DATABASE_URL", POOLER_URL)
    monkeypatch.setenv("DATABASE_URL", POOLER_URL)
    monkeypatch.setenv("EIH_STAGING_IDENTITY_MARKER", IDENTITY_MARKER)

    with pytest.raises(StagingPreflightError, match="project identity marker"):
        run_read_only_preflight(
            target,
            [{"expected_sources": ["docs/known.md"]}],
            connection_factory=lambda: connection,
        )

    assert connection.rolled_back is True
    assert connection.closed is True
    assert not any(
        "to_regclass" in query
        for query in connection.cursor_instance.executed
    )


def test_pooler_preflight_requires_marker_before_connecting(monkeypatch):
    target = resolve_staging_database({"EIH_STAGING_DATABASE_URL": POOLER_URL})
    calls = []
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setenv("EIH_STAGING_DATABASE_URL", POOLER_URL)
    monkeypatch.setenv("DATABASE_URL", POOLER_URL)
    monkeypatch.delenv("EIH_STAGING_IDENTITY_MARKER", raising=False)

    with pytest.raises(StagingConfigurationError, match="EIH_STAGING_IDENTITY_MARKER"):
        run_read_only_preflight(
            target,
            [],
            connection_factory=lambda: calls.append("connect"),
        )

    assert calls == []


@pytest.mark.parametrize("client_tls_version", [None, "TLSv1.1"])
def test_preflight_rejects_missing_or_insecure_client_tls(
    monkeypatch, client_tls_version
):
    target = resolve_staging_database({"EIH_STAGING_DATABASE_URL": DIRECT_URL})
    connection = FakeConnection(
        _preflight_rows(),
        client_tls_version=client_tls_version,
    )
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setenv("EIH_STAGING_DATABASE_URL", DIRECT_URL)
    monkeypatch.setenv("DATABASE_URL", DIRECT_URL)

    with pytest.raises(StagingPreflightError, match="client TLS"):
        run_read_only_preflight(
            target,
            [{"expected_sources": ["docs/known.md"]}],
            connection_factory=lambda: connection,
        )

    assert connection.cursor_instance.executed == []
    assert connection.rolled_back is True


def test_read_only_preflight_stops_for_missing_schema_or_corpus_coverage(monkeypatch):
    target = resolve_staging_database({"EIH_STAGING_DATABASE_URL": DIRECT_URL})
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setenv("EIH_STAGING_DATABASE_URL", DIRECT_URL)
    monkeypatch.setenv("DATABASE_URL", DIRECT_URL)
    missing_schema_rows = _preflight_rows()
    missing_schema_rows[
        "SELECT to_regclass('public.documents'), to_regclass('public.chunks'), "
        "to_regclass('public.eval_runs')"
    ] = (None, "public.chunks", "public.eval_runs")
    connection = FakeConnection(missing_schema_rows)

    with pytest.raises(StagingPreflightError, match="schema table"):
        run_read_only_preflight(
            target,
            [{"expected_sources": ["docs/known.md"]}],
            connection_factory=lambda: connection,
        )
    assert connection.rolled_back is True
    assert connection.committed is False
    assert len(connection.cursor_instance.executed) == 5

    connection = FakeConnection(_preflight_rows())
    with pytest.raises(StagingPreflightError, match="coverage"):
        run_read_only_preflight(
            target,
            [{"expected_sources": ["docs/missing.md"]}],
            connection_factory=lambda: connection,
        )
    assert connection.rolled_back is True
    assert connection.committed is False


def test_read_only_preflight_stops_before_schema_checks_on_identity_failure(monkeypatch):
    target = resolve_staging_database({"EIH_STAGING_DATABASE_URL": DIRECT_URL})
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setenv("EIH_STAGING_DATABASE_URL", DIRECT_URL)
    monkeypatch.setenv("DATABASE_URL", DIRECT_URL)
    connection = FakeConnection(
        _preflight_rows(), identity=("postgres", "production", "production")
    )

    with pytest.raises(StagingPreflightError, match="role"):
        run_read_only_preflight(
            target,
            [{"expected_sources": ["docs/known.md"]}],
            connection_factory=lambda: connection,
        )
    assert connection.rolled_back is True
    assert connection.committed is False
    assert not any("to_regclass" in query for query in connection.cursor_instance.executed)


@pytest.mark.parametrize("row_type", [tuple, list])
def test_read_only_preflight_rejects_missing_required_table_columns(monkeypatch, row_type):
    target = resolve_staging_database({"EIH_STAGING_DATABASE_URL": DIRECT_URL})
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setenv("EIH_STAGING_DATABASE_URL", DIRECT_URL)
    monkeypatch.setenv("DATABASE_URL", DIRECT_URL)
    rows = _preflight_rows(row_type)
    columns_query = next(
        query for query in rows if "information_schema.columns" in query
    )
    rows[columns_query] = type(rows[columns_query])(
        row for row in rows[columns_query] if tuple(row) != ("eval_runs", "metrics")
    )
    connection = FakeConnection(rows)

    with pytest.raises(StagingPreflightError, match="public.eval_runs.metrics"):
        run_read_only_preflight(
            target,
            [{"expected_sources": ["docs/known.md"]}],
            connection_factory=lambda: connection,
        )
    assert connection.rolled_back is True
    assert connection.committed is False
    assert connection.closed is True


@pytest.mark.parametrize(
    "query,value,message",
    [
        (
            "SELECT extversion FROM pg_extension WHERE extname = 'vector'",
            None,
            "vector extension",
        ),
        (
            "SELECT format_type(a.atttypid, a.atttypmod) FROM pg_attribute a "
            "WHERE a.attrelid = 'public.chunks'::regclass AND a.attname = 'embedding' "
            "AND NOT a.attisdropped",
            ("vector(768)",),
            "embedding column",
        ),
        (
            "SELECT count(*) FROM public.chunks WHERE embedding IS NULL",
            (1,),
            "without embeddings",
        ),
    ],
)
def test_read_only_preflight_rejects_missing_vector_readiness(
    monkeypatch, query, value, message
):
    target = resolve_staging_database({"EIH_STAGING_DATABASE_URL": DIRECT_URL})
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setenv("EIH_STAGING_DATABASE_URL", DIRECT_URL)
    monkeypatch.setenv("DATABASE_URL", DIRECT_URL)
    rows = _preflight_rows()
    rows[query] = value
    connection = FakeConnection(rows)

    with pytest.raises(StagingPreflightError, match=message):
        run_read_only_preflight(
            target,
            [{"expected_sources": ["docs/known.md"]}],
            connection_factory=lambda: connection,
        )
    assert connection.rolled_back is True
    assert connection.committed is False


def test_invalid_database_configuration_makes_zero_driver_calls(monkeypatch):
    import backend.db as db

    calls = []
    monkeypatch.setattr(db.pg8000.dbapi, "connect", lambda **kwargs: calls.append(kwargs))
    monkeypatch.setenv("EIH_STAGING_MODE", "1")
    monkeypatch.setenv("EIH_STAGING_DATABASE_URL", "postgresql://bad")
    monkeypatch.setenv("DATABASE_URL", "postgresql://bad")

    with pytest.raises(StagingConfigurationError):
        db._create_connection()
    assert calls == []

    monkeypatch.setenv("DATABASE_URL", DIRECT_URL)
    monkeypatch.delenv("EIH_STAGING_DATABASE_URL")
    with pytest.raises(StagingConfigurationError):
        db._create_connection()
    assert calls == []


class FakeSSLSocket:
    def __init__(self, version):
        self._version = version

    def version(self):
        return self._version


class FakeSSLContext:
    def __init__(self, version="TLSv1.3", error=None):
        self.check_hostname = False
        self.verify_mode = None
        self.minimum_version = None
        self.version = version
        self.error = error
        self.server_hostname = None

    def wrap_socket(self, sock, server_hostname=None):
        self.server_hostname = server_hostname
        if self.error is not None:
            raise self.error
        return FakeSSLSocket(self.version)


@pytest.mark.parametrize(
    ("url", "expected_host", "expected_user"),
    [
        (DIRECT_URL, f"db.{PROJECT_REF}.supabase.co", "postgres"),
        (
            POOLER_URL,
            "aws-0-us-east-1.pooler.supabase.com",
            f"postgres.{PROJECT_REF}",
        ),
    ],
)
def test_staging_driver_records_verified_tls_for_direct_and_pooler(
    monkeypatch, tmp_path, url, expected_host, expected_user
):
    import backend.db as db

    calls = []
    context = FakeSSLContext()
    driver_connection = FakeConnection(_preflight_rows())
    ca_file = tmp_path / "ca.crt"
    ca_file.write_text("synthetic CA fixture")
    monkeypatch.setattr(db, "CA_CERT", ca_file)
    monkeypatch.setattr(db.ssl, "create_default_context", lambda cafile: context)
    def connect(**kwargs):
        calls.append(kwargs)
        kwargs["ssl_context"].wrap_socket(
            object(), server_hostname=kwargs["host"]
        )
        return driver_connection

    monkeypatch.setattr(db.pg8000.dbapi, "connect", connect)
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setenv("EIH_STAGING_MODE", "1")
    monkeypatch.setenv("EIH_STAGING_DATABASE_URL", url)
    monkeypatch.setenv("DATABASE_URL", url)

    connection = db.get_connection()

    assert len(calls) == 1
    assert calls[0]["host"] == expected_host
    assert calls[0]["user"] == expected_user
    assert calls[0]["password"] == "synthetic!password"
    assert calls[0]["port"] == 5432
    assert calls[0]["database"] == "postgres"
    assert calls[0]["ssl_context"]._context is context
    assert context.check_hostname is True
    assert context.verify_mode == db.ssl.CERT_REQUIRED
    assert context.minimum_version == db.ssl.TLSVersion.TLSv1_2
    assert context.server_hostname == expected_host
    assert connection.client_tls_version == "TLSv1.3"
    assert connection._connection is driver_connection


@pytest.mark.parametrize(
    "url",
    [
        DIRECT_URL,
        POOLER_URL,
    ],
)
@pytest.mark.parametrize("version", [None, "TLSv1.1"])
def test_staging_driver_rejects_unverified_or_insecure_client_tls(
    monkeypatch, tmp_path, url, version
):
    import backend.db as db

    context = FakeSSLContext(version=version)
    driver_connection = FakeConnection(_preflight_rows())
    ca_file = tmp_path / "ca.crt"
    ca_file.write_text("synthetic CA fixture")
    monkeypatch.setattr(db, "CA_CERT", ca_file)
    monkeypatch.setattr(db.ssl, "create_default_context", lambda cafile: context)

    def connect(**kwargs):
        kwargs["ssl_context"].wrap_socket(
            object(), server_hostname=kwargs["host"]
        )
        return driver_connection

    monkeypatch.setattr(db.pg8000.dbapi, "connect", connect)
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setenv("EIH_STAGING_MODE", "1")
    monkeypatch.setenv("EIH_STAGING_DATABASE_URL", url)
    monkeypatch.setenv("DATABASE_URL", url)

    with pytest.raises(RuntimeError, match="client TLS version"):
        db.get_connection()

    assert driver_connection.closed is True
    assert context.check_hostname is True
    assert context.verify_mode == db.ssl.CERT_REQUIRED
    assert context.minimum_version == db.ssl.TLSVersion.TLSv1_2


@pytest.mark.parametrize("url", [DIRECT_URL, POOLER_URL])
def test_staging_driver_fails_closed_on_certificate_or_hostname_verification(
    monkeypatch, tmp_path, url
):
    import backend.db as db

    context = FakeSSLContext(
        error=ssl.SSLCertVerificationError("synthetic certificate failure")
    )
    ca_file = tmp_path / "ca.crt"
    ca_file.write_text("synthetic CA fixture")
    monkeypatch.setattr(db, "CA_CERT", ca_file)
    monkeypatch.setattr(db.ssl, "create_default_context", lambda cafile: context)
    calls = []

    def connect(**kwargs):
        calls.append(kwargs)
        kwargs["ssl_context"].wrap_socket(
            object(), server_hostname=kwargs["host"]
        )
        raise AssertionError("TLS verification failure must abort connection")

    monkeypatch.setattr(db.pg8000.dbapi, "connect", connect)
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setenv("EIH_STAGING_MODE", "1")
    monkeypatch.setenv("EIH_STAGING_DATABASE_URL", url)
    monkeypatch.setenv("DATABASE_URL", url)

    with pytest.raises(
        RuntimeError, match="Staging database connection failed"
    ) as error:
        db.get_connection()

    assert calls
    assert "synthetic certificate failure" not in str(error.value)
    assert "postgresql://" not in str(error.value)
    assert context.check_hostname is True
    assert context.verify_mode == db.ssl.CERT_REQUIRED
    assert context.minimum_version == db.ssl.TLSVersion.TLSv1_2


def test_staging_mode_bootstrap_disables_dotenv_before_backend_import(monkeypatch):
    from evaluation.staging import bootstrap_staging_cli

    monkeypatch.setattr(sys, "argv", ["run_answer_eval.py", "--staging"])
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "0")

    assert bootstrap_staging_cli() is True
    assert os.environ["PYTHON_DOTENV_DISABLED"] == "1"


def test_staging_preflight_honors_clean_tree_guard_before_database(monkeypatch):
    import evaluation.provenance as provenance
    import evaluation.staging as staging

    calls = []

    def reject_dirty_tree(root):
        raise RuntimeError("dirty worktree")

    monkeypatch.setattr(provenance, "require_clean_tree", reject_dirty_tree)
    monkeypatch.setattr(staging, "configure_staging_database", lambda: calls.append("db"))

    with pytest.raises(RuntimeError, match="dirty worktree"):
        staging.staging_preflight_main()
    assert calls == []


def test_answer_runner_rejects_staging_before_clients_or_database(monkeypatch):
    import evaluation.run_answer_eval as runner

    calls = []

    class Client:
        def __init__(self):
            calls.append("provider")

    def reject_staging_target():
        raise StagingConfigurationError("synthetic target rejected")

    monkeypatch.setattr(sys, "argv", ["run_answer_eval.py", "--staging"])
    monkeypatch.setattr(runner, "require_clean_tree", lambda root: "synthetic-commit")
    monkeypatch.setattr(runner, "configure_staging_database", reject_staging_target)
    monkeypatch.setattr(runner, "open_provider_client", lambda *_: Client())
    monkeypatch.setattr(runner, "require_benchmark_execution", lambda *_: calls.append("database"))

    with pytest.raises(StagingConfigurationError, match="synthetic target rejected"):
        runner.main()
    assert calls == []


def test_answer_runner_blocks_missing_budgets_before_clients_or_database(monkeypatch):
    import evaluation.run_answer_eval as runner
    from evaluation.staging import ProviderReadiness

    calls = []

    class Client:
        def __init__(self):
            calls.append("provider")

    monkeypatch.setattr(sys, "argv", ["run_answer_eval.py", "--staging"])
    monkeypatch.setattr(runner, "require_clean_tree", lambda root: "synthetic-commit")
    monkeypatch.setattr(runner, "configure_staging_database", lambda: None)
    monkeypatch.setattr(
        runner,
        "validate_answer_provider_config",
        lambda env, count: ProviderReadiness(
            "answer", "judge", count * 4, count * 4
        ),
    )
    monkeypatch.setattr(runner, "open_provider_client", lambda *_: Client())
    monkeypatch.setattr(runner, "require_benchmark_execution", lambda *_: calls.append("database"))

    with pytest.raises(StagingConfigurationError, match="no enforced"):
        runner.main()
    assert calls == []
