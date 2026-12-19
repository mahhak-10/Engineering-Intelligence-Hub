from base64 import b64decode
import hashlib
import hmac
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import traceback

import pytest
from pg8000.dbapi import convert_paramstyle

from evaluation.staging import (
    StagingDatabaseTarget,
    StagingConfigurationError,
    StagingPreflightError,
    resolve_isolated_role,
    verify_isolated_connection_identity,
)
from integration.evaluation import cases


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "isolated_initialize", ROOT / "integration/evaluation/initialize.py",
)
bootstrap = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bootstrap)

IDENTITY = "eih-eval-012345abcdef"
MARKER = "M" * 43
ENV = {
    "EIH_EVAL_ID": IDENTITY,
    "EIH_EVAL_DB_IP": "127.0.0.1",
    "EIH_ISOLATED_IDENTITY_MARKER": MARKER,
    "EIH_EVAL_ADMIN_PASSWORD": "admin synthetic",
    "EIH_EVAL_PUBLISHER_PASSWORD": "publisher synthetic",
    "EIH_EVAL_READER_PASSWORD": "reader synthetic",
}


class Cursor:
    def __init__(self, connection, replies):
        self.connection = connection
        self.replies = list(replies)
        self.sql = []

    def execute(self, query, params=()):
        self.sql.append((query, params))
        self.connection.calls.append((query, params))

    def fetchone(self):
        return self.replies.pop(0)

    def fetchall(self):
        return self.replies.pop(0)

    def close(self):
        self.connection.cursor_closed = True


class Connection:
    autocommit = False

    def __init__(self, replies):
        self.calls = []
        self.cursor_instance = Cursor(self, replies)
        self.committed = False
        self.rolled_back = False
        self.closed = False

    def cursor(self):
        return self.cursor_instance

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True

    def close(self):
        self.closed = True


def fake_connect(connection):
    def connect(**kwargs):
        assert kwargs == {
            "host": "127.0.0.1", "port": 55432, "database": "eih_eval",
            "user": "eih_local_admin", "password": ENV["EIH_EVAL_ADMIN_PASSWORD"],
            "ssl_context": False, "timeout": 3,
        }
        return connection
    return connect


def first_run_replies():
    return [["eih_eval", "eih_local_admin", "eih_local_admin", "127.0.0.1", 5432, IDENTITY],
            [True], [False, False]]


def test_host_readiness_uses_read_only_identity_query_and_closes():
    row = list(first_run_replies()[0])
    connection = Connection([row])
    assert bootstrap.check_ready(ENV, fake_connect(connection)) == 0
    assert [sql for sql, _ in connection.calls][0] == "SET TRANSACTION READ ONLY"
    assert len(connection.calls) == 2
    assert connection.closed and connection.cursor_closed and not connection.committed


def test_host_readiness_reports_retryable_refusal_without_exception_details(capsys):
    def refused(**_kwargs):
        try:
            raise ConnectionRefusedError(10061, "synthetic private details")
        except ConnectionRefusedError as exc:
            raise bootstrap.pg8000.dbapi.InterfaceError("synthetic driver details") from exc

    assert bootstrap.check_ready(ENV, refused) == bootstrap.HOST_NOT_READY
    assert capsys.readouterr().out == "Host PostgreSQL connection is not ready.\n"


def test_host_readiness_rejects_wrong_identity():
    row = list(first_run_replies()[0])
    row[-1] = "wrong-cluster"
    connection = Connection([row])
    with pytest.raises(RuntimeError, match="Unexpected isolated database or volume identity"):
        bootstrap.check_ready(ENV, fake_connect(connection))
    assert connection.closed and not connection.committed


def test_first_initialization_is_transactional_and_binds_marker():
    connection = Connection(first_run_replies())
    result = bootstrap.initialize(ENV, fake_connect(connection))
    assert result == {"status": "initialized", "identity": IDENTITY}
    assert connection.committed and not connection.rolled_back and connection.closed
    assert connection.calls[1] == (
        "SELECT pg_catalog.pg_try_advisory_xact_lock(%s::bigint)", (723891742101,),
    )
    assert any("CREATE ROLE eih_publisher" in q for q, _ in connection.calls)
    assert any("INSERT INTO eih_local_identity.instance" in q and (IDENTITY, MARKER) == p
               for q, p in connection.calls)
    statements = " ".join(query for query, _ in connection.calls)
    assert ENV["EIH_EVAL_PUBLISHER_PASSWORD"] not in statements
    assert ENV["EIH_EVAL_READER_PASSWORD"] not in statements


def repeated_replies():
    replies = first_run_replies()[:2] + [[True, True], [IDENTITY, MARKER]]
    replies += [[True, False, False, False, False, False], [0]] * 2
    replies += [[True, False], [False, True], [0], [0], [True, True]]
    replies += [[True, True]] * 2
    return replies


@pytest.mark.parametrize(("result", "message"), [
    ([False], "lock is unavailable"),
    (None, "Malformed"),
    ([], "Malformed"),
    ([None], "Malformed"),
    ([1], "Malformed"),
    (["t"], "Malformed"),
    ([True, True], "Malformed"),
    (True, "Malformed"),
])
def test_lock_failure_rolls_back_before_bootstrap_inspection(result, message):
    connection = Connection([first_run_replies()[0], result])
    with pytest.raises(RuntimeError, match=message):
        bootstrap.initialize(ENV, fake_connect(connection))
    assert len(connection.calls) == 2
    assert connection.rolled_back and connection.cursor_closed and connection.closed
    assert not connection.committed


def test_autocommit_is_rejected_before_lock_acquisition():
    connection = Connection([])
    connection.autocommit = True
    with pytest.raises(RuntimeError, match="non-autocommit"):
        bootstrap.initialize(ENV, fake_connect(connection))
    assert not connection.calls and not connection.committed and connection.closed


def test_repeated_initialization_verifies_roles_memberships_and_grants():
    connection = Connection(repeated_replies())
    result = bootstrap.initialize(ENV, fake_connect(connection))
    assert result == {"status": "already_initialized", "identity": IDENTITY}
    assert connection.rolled_back and not connection.committed
    assert not any("CREATE ROLE" in q for q, _ in connection.calls)
    schema_acl = next(q for q, _ in connection.calls if "FROM pg_namespace n WHERE nspname='eih_local_identity'" in q)
    table_acl = next(q for q, _ in connection.calls if "WHERE n.nspname='eih_local_identity'" in q)
    assert "eih_reader" in schema_acl and "privilege_type='USAGE'" in schema_acl
    assert "eih_reader" in table_acl and "privilege_type='SELECT'" in table_acl
    assert "is_grantable" in schema_acl and "is_grantable" in table_acl


@pytest.mark.parametrize("replies", [first_run_replies, repeated_replies])
def test_bootstrap_bind_parameters_are_only_used_for_expression_values(replies):
    connection = Connection(replies())
    bootstrap.initialize(ENV, fake_connect(connection))
    bound = [(sql, params) for sql, params in connection.calls if params]
    assert bound
    for sql, params in bound:
        assert sql.lstrip().startswith(("SELECT ", "INSERT INTO "))
        converted, values = convert_paramstyle("format", sql, params)
        assert "%s" not in converted and tuple(values) == params


@pytest.mark.parametrize("reply_index,replacement", [
    (4, (True, True, False, False, False, False)),
    (5, (1,)),
    (8, (False, True)),
    (13, (True, False)),
])
def test_repeated_initialization_rejects_privilege_drift(reply_index, replacement):
    replies = repeated_replies()
    replies[reply_index] = replacement
    connection = Connection(replies)
    with pytest.raises(RuntimeError, match="drifted|memberships"):
        bootstrap.initialize(ENV, fake_connect(connection))
    assert connection.rolled_back and connection.closed


def test_partial_identity_state_is_rejected_and_rolled_back():
    connection = Connection([
        ("eih_eval", "eih_local_admin", "eih_local_admin", "127.0.0.1", 5432, IDENTITY),
        [True], [True, False],
    ])
    with pytest.raises(RuntimeError, match="Partial isolated bootstrap"):
        bootstrap.initialize(ENV, fake_connect(connection))
    assert connection.rolled_back and connection.closed


@pytest.mark.parametrize("identity_row", [
    ("other-volume", MARKER), (IDENTITY, "X" * 43), None,
])
def test_repeated_initialization_rejects_volume_or_marker_mismatch(identity_row):
    replies = repeated_replies()
    replies[3] = identity_row
    connection = Connection(replies)
    with pytest.raises(RuntimeError, match="identity differs"):
        bootstrap.initialize(ENV, fake_connect(connection))
    assert connection.rolled_back and connection.closed


def test_first_initialization_failure_rolls_back_and_closes():
    connection = Connection([
        ("eih_eval", "eih_local_admin", "eih_local_admin", "127.0.0.1", 5432, IDENTITY),
        [True], [False, False],
    ])
    original = connection.cursor_instance.execute

    def fail_on_schema(query, params=()):
        if query.startswith("CREATE SCHEMA eih_local_identity"):
            raise RuntimeError("synthetic DDL failure")
        original(query, params)

    connection.cursor_instance.execute = fail_on_schema
    with pytest.raises(RuntimeError, match="synthetic DDL failure"):
        bootstrap.initialize(ENV, fake_connect(connection))
    assert connection.rolled_back and connection.closed and not connection.committed


@pytest.mark.parametrize("role", ["eih_publisher", "eih_reader"])
def test_create_role_uses_a_quoted_scram_verifier_without_bind_parameters(role):
    password = r"synthetic '' %s ; -- value"
    connection = Connection([])
    bootstrap._create_login_role(connection.cursor(), role, password)
    [(statement, params)] = connection.calls
    prefix, verifier, end = statement.split("'")
    assert prefix == (
        f"CREATE ROLE {role} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
        "NOINHERIT NOREPLICATION NOBYPASSRLS PASSWORD "
    )
    assert end == "" and params == () and password not in statement
    scheme, salt_fields, key_fields = verifier.split("$")
    iterations, salt = salt_fields.split(":")
    stored_key, server_key = key_fields.split(":")
    assert scheme == "SCRAM-SHA-256"
    salted = hashlib.pbkdf2_hmac("sha256", password.encode(), b64decode(salt), int(iterations))
    client_key = hmac.digest(salted, b"Client Key", "sha256")
    assert b64decode(stored_key) == hashlib.sha256(client_key).digest()
    assert b64decode(server_key) == hmac.digest(salted, b"Server Key", "sha256")


@pytest.mark.parametrize("role", ["eih_publisher", "eih_reader"])
def test_role_creation_failure_preserves_sqlstate_without_sensitive_diagnostics(role):
    connection = Connection(first_run_replies())
    original = connection.cursor_instance.execute
    leaked = []

    def execute(sql, params=()):
        if sql.startswith(f"CREATE ROLE {role} "):
            leaked.append(sql.split("'")[1])
            raise bootstrap.pg8000.dbapi.DatabaseError({
                "C": "42601", "M": sql, "D": ENV["EIH_EVAL_ADMIN_PASSWORD"],
            })
        original(sql, params)

    connection.cursor_instance.execute = execute
    with pytest.raises(RuntimeError, match=f"role creation for {role} .*42601") as failure:
        bootstrap.initialize(ENV, fake_connect(connection))
    rendered = "".join(traceback.format_exception(type(failure.value), failure.value, failure.tb))
    assert leaked and leaked[0] not in rendered
    assert ENV["EIH_EVAL_ADMIN_PASSWORD"] not in rendered
    assert failure.value.__context__ is None
    assert connection.rolled_back and connection.cursor_closed and connection.closed
    assert not connection.committed


@pytest.mark.parametrize("presence", [None, [0, 0], [False], [False, False, False]])
def test_malformed_table_presence_fails_before_role_creation(presence):
    connection = Connection(first_run_replies()[:2] + [presence])
    with pytest.raises(RuntimeError, match="Malformed isolated identity table presence"):
        bootstrap.initialize(ENV, fake_connect(connection))
    assert len(connection.calls) == 3
    assert connection.rolled_back and connection.closed and not connection.committed


class IdentityCursor:
    def __init__(self, replies):
        self.replies = list(replies)
        self.statements = []
        self.closed = False

    def execute(self, sql, params=()):
        self.statements.append(sql)

    def fetchone(self):
        return self.replies.pop(0)

    def fetchall(self):
        return self.replies.pop(0)

    def close(self):
        self.closed = True


class IdentityConnection:
    staging_endpoint = None

    def __init__(self, replies):
        self.cursor_instance = IdentityCursor(replies)

    def cursor(self):
        return self.cursor_instance


TARGET = StagingDatabaseTarget(
    "postgresql://eih_reader:synthetic@127.0.0.1:55432/eih_eval",
    "127.0.0.1", "eih_reader", 55432, "eih_eval", "isolated_postgresql", IDENTITY,
)


@pytest.fixture
def isolated_identity_env(monkeypatch):
    monkeypatch.setenv("EIH_EVAL_ID", IDENTITY)
    monkeypatch.setenv("EIH_EVAL_DB_IP", "127.0.0.1")
    monkeypatch.setenv("EIH_ISOLATED_IDENTITY_MARKER", MARKER)


def isolated_identity_rows():
    return [
        ["eih_eval", "eih_reader", "eih_reader", "127.0.0.1", 5432, IDENTITY],
        [True, False, False, False, False, False, False], [0], [False, False],
        [["eih_publisher", True, False, False, False, False, False, False, True, 0],
         ["eih_reader", True, False, False, False, False, False, False, False, 0]], [0],
        [IDENTITY, MARKER], ["evaluation", MARKER],
    ]


def test_persistent_identity_verification_binds_cluster_volume_and_marker(isolated_identity_env):
    connection = IdentityConnection(isolated_identity_rows())
    result = verify_isolated_connection_identity(connection, TARGET)
    assert result == {"database": "eih_eval", "session_user": "eih_reader", "current_user": "eih_reader"}
    assert connection.cursor_instance.closed


def test_persistent_identity_verification_rejects_volume_mismatch(isolated_identity_env):
    rows = isolated_identity_rows()
    rows[6][0] = "other-volume"
    connection = IdentityConnection(rows)
    with pytest.raises(StagingPreflightError, match="marker"):
        verify_isolated_connection_identity(connection, TARGET)


def test_resolved_target_does_not_follow_a_later_instance_change(isolated_identity_env, monkeypatch):
    other_instance = "eih-eval-123456789abc"
    monkeypatch.setenv("EIH_EVAL_ID", other_instance)
    rows = isolated_identity_rows()
    rows[0][-1] = other_instance
    rows[6][0] = other_instance
    connection = IdentityConnection(rows)
    with pytest.raises(StagingPreflightError, match="cluster identity"):
        verify_isolated_connection_identity(connection, TARGET)
    assert connection.cursor_instance.closed


@pytest.mark.parametrize(("capabilities", "memberships", "effective"), [
    ((True, True, False, False, False, False, False), (0,), (False, False)),
    ((True, False, False, False, False, False, False), (1,), (False, False)),
    ((True, False, False, False, False, False, False), (0,), (False, True)),
])
def test_persistent_identity_verification_rejects_role_privilege_drift(
    isolated_identity_env, capabilities, memberships, effective,
):
    rows = isolated_identity_rows()
    rows[1:4] = [list(capabilities), list(memberships), list(effective)]
    connection = IdentityConnection(rows)
    with pytest.raises(StagingPreflightError, match="capabilities|memberships|privileges"):
        verify_isolated_connection_identity(connection, TARGET)


@pytest.mark.parametrize(("index", "replacement", "diagnostic"), [
    (1, [1, False, False, False, False, False, False], "role capabilities"),
    (2, [False], "role memberships"),
    (4, [None, None], "role inventory"),
    (5, [False], "publisher and reader memberships"),
    (7, ["evaluation", "é" * 43], "identity marker"),
])
def test_isolated_identity_rejects_malformed_driver_rows(isolated_identity_env, index, replacement, diagnostic):
    rows = isolated_identity_rows()
    rows[index] = replacement
    connection = IdentityConnection(rows)
    with pytest.raises(StagingPreflightError, match=diagnostic) as err:
        verify_isolated_connection_identity(connection, TARGET)
    assert MARKER not in str(err.value)
    assert connection.cursor_instance.closed


def test_isolated_identity_sanitizes_driver_diagnostic(isolated_identity_env, monkeypatch):
    connection = IdentityConnection(isolated_identity_rows())

    def fail(_sql):
        raise bootstrap.pg8000.dbapi.DatabaseError({"M": MARKER})

    monkeypatch.setattr(connection.cursor_instance, "execute", fail)
    with pytest.raises(StagingPreflightError, match="session identity .*DatabaseError") as err:
        verify_isolated_connection_identity(connection, TARGET)
    assert MARKER not in str(err.value)
    assert err.value.__suppress_context__


@pytest.mark.parametrize(("address", "accepted"), [("127.0.0.1", True), ("127.0.0.1/32", False)])
def test_fixture_admin_uses_postgres_host_to_compare_bare_address(isolated_identity_env, monkeypatch, address, accepted):
    connection = Connection([["eih_eval", "eih_local_admin", "eih_local_admin", address, 5432, IDENTITY], [MARKER]])
    monkeypatch.setattr(cases.pg8000.dbapi, "connect", lambda **_: connection)
    monkeypatch.setenv("EIH_EVAL_ADMIN_PASSWORD", "synthetic")
    if accepted:
        assert cases._admin_connect() is connection
    else:
        with pytest.raises(StagingPreflightError, match="address or port"):
            cases._admin_connect()
        assert connection.closed
    assert "pg_catalog.host(inet_server_addr())" in connection.calls[0][0]
    assert connection.cursor_closed


@pytest.mark.parametrize("ownership", [[True], [1]])
def test_owned_fixture_cleanup_accepts_pg8000_list_rows_only_when_verified(monkeypatch, ownership):
    schema = "bench_" + "a" * 16
    names = sorted(("chunks", "chunks_backup", "documents", "metadata", "chunks_pkey",
                    "chunks_backup_pkey", "documents_pkey", "metadata_pkey", "chunks_source_path_idx",
                    "chunks_fts_gin", "chunks_fts_simple_gin"))
    connection = Connection([ownership, [11], [names], [None]])
    monkeypatch.setattr(cases, "_admin_connect", lambda: connection)
    monkeypatch.setattr(cases.IsolatedPostgresCases, "publication", SimpleNamespace(schema=schema), raising=False)
    if ownership[0] is True:
        cases.IsolatedPostgresCases._remove_owned_synthetic_schema()
        assert connection.committed and connection.rolled_back
    else:
        with pytest.raises(RuntimeError, match="ownership changed"):
            cases.IsolatedPostgresCases._remove_owned_synthetic_schema()
        assert not any(sql.startswith("DROP ") for sql, _ in connection.calls)
        assert not connection.committed
    assert connection.closed and connection.cursor_closed


def test_isolated_role_urls_are_distinct_and_bound_to_requested_role():
    env = {
        "EIH_EVAL_ID": IDENTITY,
        "PYTHON_DOTENV_DISABLED": "1",
        "EIH_ISOLATED_IDENTITY_MARKER": MARKER,
        "EIH_ISOLATED_PUBLISHER_URL":
            "postgresql://eih_publisher:synthetic@127.0.0.1:55432/eih_eval",
        "EIH_ISOLATED_READER_URL":
            "postgresql://eih_reader:synthetic@127.0.0.1:55432/eih_eval",
    }
    publisher = resolve_isolated_role("eih_publisher", env)
    assert publisher.username == "eih_publisher" and publisher.instance_id == IDENTITY
    assert resolve_isolated_role("eih_reader", env).username == "eih_reader"
    env["EIH_ISOLATED_READER_URL"] = env["EIH_ISOLATED_PUBLISHER_URL"]
    with pytest.raises(StagingConfigurationError, match="does not match"):
        resolve_isolated_role("eih_reader", env)
    env["EIH_STAGING_DATABASE_URL"] = "synthetic staging URL"
    with pytest.raises(StagingConfigurationError, match="refuses configured staging"):
        resolve_isolated_role("eih_publisher", env)
