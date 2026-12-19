"""Fail-closed configuration and read-only checks for staging evaluation."""

from __future__ import annotations

import argparse
import hmac
import ipaddress
import json
import math
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping, Optional
from urllib.parse import parse_qsl, unquote, urlsplit


AUTHORIZED_PROJECT_REF = "mwkbmmtispqsqykfajiq"
AUTHORIZED_PROJECT_NAME = "engineering-hub-staging"
STAGING_DATABASE_URL_ENV = "EIH_STAGING_DATABASE_URL"
STAGING_IDENTITY_MARKER_ENV = "EIH_STAGING_IDENTITY_MARKER"
STAGING_FLAG = "--staging"
ISOLATED_FLAG = "--isolated-evaluation"
PROJECT_ROOT = Path(__file__).resolve().parents[1]
QUESTIONS_FILE = PROJECT_ROOT / "evaluation" / "questions.json"
_POOLER_HOST = re.compile(
    r"aws-[0-9]+-[a-z0-9]+(?:-[a-z0-9]+)*\.pooler\.supabase\.com\Z"
)
_IDENTITY_MARKER = re.compile(r"[A-Za-z0-9_-]{43}\Z")
_LOCAL_IDENTITY = re.compile(r"[A-Za-z0-9_-]{43}\Z")
_ISOLATED_IDENTITY = re.compile(r"eih-eval-[0-9a-f]{12}\Z")
_CONNECTION_OVERRIDES = (
    "PGHOST",
    "PGHOSTADDR",
    "PGPORT",
    "PGDATABASE",
    "PGUSER",
    "PGPASSWORD",
    "PGSERVICE",
    "PGSERVICEFILE",
    "PGTARGETSESSIONATTRS",
    "PGSSLMODE",
    "PGSSLROOTCERT",
    "PGSSLCERT",
    "PGSSLKEY",
    "PGSSLCRL",
    "PGSSLCRLDIR",
    "PGSSLNEGOTIATION",
)


class StagingConfigurationError(RuntimeError):
    """A staging target or provider configuration failed closed validation."""


class StagingPreflightError(RuntimeError):
    """A read-only staging preflight could not establish readiness."""


@dataclass(frozen=True)
class StagingDatabaseTarget:
    url: str = field(repr=False)
    host: str
    username: str
    port: int
    database: str
    endpoint_kind: str
    instance_id: Optional[str] = None

    @property
    def endpoint(self) -> tuple[str, int, str, str, str]:
        """The validated routing fields, without the credential-bearing URL."""
        return self.host, self.port, self.username, self.database, self.endpoint_kind


@dataclass(frozen=True)
class StagingConnectionIdentity:
    database: str
    session_user: str
    current_user: str
    client_tls_version: str
    server_tls_metadata: Optional[dict]


@dataclass(frozen=True)
class ProviderReadiness:
    answer_model: str
    judge_model: str
    max_answer_requests: int
    max_judge_requests: int
    hard_request_limit: bool = False
    hard_token_limit: bool = False
    hard_spend_limit: bool = False
    token_estimate_basis: str = (
        "cl100k_base prompt and completion counts measured during the run"
    )
    cost_estimate_basis: str = (
        "measured token counts multiplied by configured per-1K prices; estimate only"
    )


def bootstrap_staging_cli() -> bool:
    """Disable dotenv before backend imports when an evaluation opts into staging."""
    if STAGING_FLAG not in sys.argv:
        return False
    os.environ["PYTHON_DOTENV_DISABLED"] = "1"
    return True


def bootstrap_isolated_cli() -> bool:
    """Disable dotenv before backend imports for an explicit local target."""
    if ISOLATED_FLAG not in sys.argv:
        return False
    os.environ["PYTHON_DOTENV_DISABLED"] = "1"
    return True


bootstrap_staging_cli()
bootstrap_isolated_cli()


def add_staging_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        STAGING_FLAG,
        action="store_true",
        help="Require a validated, explicitly configured staging database target.",
    )


def add_isolated_evaluation_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        ISOLATED_FLAG, action="store_true",
        help="Use the explicitly configured isolated local evaluation database.",
    )


def validate_staging_database_url(value: str) -> StagingDatabaseTarget:
    """Validate the URL shape and exact Supabase project target without logging it."""
    if not isinstance(value, str) or not value:
        raise StagingConfigurationError("Staging database URL is missing")

    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        raise StagingConfigurationError("Staging database URL is malformed") from None

    if (
        parsed.scheme != "postgresql"
        or parsed.query not in ("", "sslmode=verify-full")
        or parsed.fragment
        or not parsed.netloc
        or parsed.netloc.count("@") != 1
        or parsed.path != "/postgres"
    ):
        raise StagingConfigurationError(
            "Staging database URL has unsupported or ambiguous components"
        )

    if parsed.query:
        try:
            query = parse_qsl(parsed.query, keep_blank_values=True, strict_parsing=True)
        except ValueError:
            raise StagingConfigurationError(
                "Staging database URL has malformed TLS options"
            ) from None
        if query != [("sslmode", "verify-full")]:
            raise StagingConfigurationError(
                "Staging database URL must use verified TLS"
            )

    username = parsed.username or ""
    password = parsed.password
    decoded_password = unquote(password) if password else ""
    if (
        not username
        or "%" in username
        or unquote(username) != username
        or not password
        or re.search(r"%(?![0-9A-Fa-f]{2})", password)
        or not decoded_password
        or any(character in decoded_password for character in ("\x00", "\r", "\n"))
        or parsed.hostname is None
        or port != 5432
    ):
        raise StagingConfigurationError(
            "Staging database URL is missing required connection fields"
        )

    host = parsed.hostname.lower()
    direct_host = f"db.{AUTHORIZED_PROJECT_REF}.supabase.co"
    if host == direct_host and username == "postgres":
        endpoint_kind = "direct"
    elif (
        _POOLER_HOST.fullmatch(host)
        and username == f"postgres.{AUTHORIZED_PROJECT_REF}"
    ):
        endpoint_kind = "session_pooler"
    else:
        raise StagingConfigurationError(
            "Staging database host and username do not identify the authorized project"
        )

    return StagingDatabaseTarget(
        url=value,
        host=host,
        username=username,
        port=port,
        database="postgres",
        endpoint_kind=endpoint_kind,
    )


def resolve_staging_database(
    environ: Optional[Mapping[str, str]] = None,
) -> StagingDatabaseTarget:
    env = os.environ if environ is None else environ
    value = env.get(STAGING_DATABASE_URL_ENV)
    if not value:
        raise StagingConfigurationError(
            f"{STAGING_DATABASE_URL_ENV} must contain the authorized staging target"
        )
    target = validate_staging_database_url(value)

    inherited_url = env.get("DATABASE_URL")
    if inherited_url and inherited_url != target.url:
        raise StagingConfigurationError(
            "Conflicting DATABASE_URL and staging database configuration"
        )
    for name in _CONNECTION_OVERRIDES:
        if env.get(name):
            raise StagingConfigurationError(
                f"Conflicting database connection override: {name}"
            )
    return target


def configure_staging_database() -> StagingDatabaseTarget:
    if os.environ.get("PYTHON_DOTENV_DISABLED") != "1":
        raise StagingConfigurationError(
            "Staging mode requires PYTHON_DOTENV_DISABLED=1 before backend imports"
        )
    target = resolve_staging_database()
    os.environ["DATABASE_URL"] = target.url
    os.environ["EIH_STAGING_MODE"] = "1"
    return target


def validate_runtime_database_url(database_url: str) -> StagingDatabaseTarget:
    """Revalidate the exact URL consumed by the DB driver in staging mode."""
    target = resolve_staging_database()
    if database_url != target.url:
        raise StagingConfigurationError(
            "Database driver URL differs from the validated staging target"
        )
    return target


def _validate_https_provider(env: Mapping[str, str]) -> None:
    api_key = env.get("LLM_API_KEY") or env.get("OPENAI_API_KEY")
    if not api_key or not api_key.strip():
        raise StagingConfigurationError(
            "LLM_API_KEY or OPENAI_API_KEY must be configured"
        )
    base_url = env.get("LLM_BASE_URL") or "https://api.openai.com/v1"
    try:
        parsed = urlsplit(base_url)
        hostname = parsed.hostname
        _ = parsed.port
    except ValueError:
        raise StagingConfigurationError("LLM_BASE_URL is malformed") from None
    if (
        parsed.scheme != "https"
        or not hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise StagingConfigurationError(
            "LLM_BASE_URL must be an unambiguous HTTPS endpoint"
        )


def validate_llm_provider_config(
    environ: Optional[Mapping[str, str]] = None,
) -> str:
    env = os.environ if environ is None else environ
    _validate_https_provider(env)
    answer_model = env.get("LLM_MODEL") or "gpt-4o-mini"
    if not answer_model.strip():
        raise StagingConfigurationError("LLM_MODEL must be configured")
    return answer_model


def validate_answer_provider_config(
    environ: Optional[Mapping[str, str]], question_count: int
) -> ProviderReadiness:
    env = os.environ if environ is None else environ
    answer_model = validate_llm_provider_config(env)
    if (
        not isinstance(question_count, int)
        or isinstance(question_count, bool)
        or question_count < 1
    ):
        raise StagingConfigurationError(
            "Proposed answer-evaluation question count must be positive"
        )

    judge_model = env.get("JUDGE_MODEL")
    if not judge_model or not judge_model.strip():
        raise StagingConfigurationError("JUDGE_MODEL must be configured")

    price_names = (
        "EVAL_ANSWER_INPUT_PRICE_PER_1K",
        "EVAL_ANSWER_OUTPUT_PRICE_PER_1K",
        "EVAL_JUDGE_INPUT_PRICE_PER_1K",
        "EVAL_JUDGE_OUTPUT_PRICE_PER_1K",
    )
    for name in price_names:
        try:
            value = float(env[name])
        except (KeyError, TypeError, ValueError):
            raise StagingConfigurationError(
                f"{name} must be a finite, nonnegative number"
            ) from None
        if not math.isfinite(value) or value < 0:
            raise StagingConfigurationError(
                f"{name} must be a finite, nonnegative number"
            )

    # Each answer and judge can retry at the rubric/JSON level and the HTTP level.
    return ProviderReadiness(
        answer_model=answer_model,
        judge_model=judge_model,
        max_answer_requests=question_count * 4,
        max_judge_requests=question_count * 4,
    )


def require_hard_provider_budgets(readiness: ProviderReadiness) -> None:
    if not (
        readiness.hard_request_limit
        and readiness.hard_token_limit
        and readiness.hard_spend_limit
    ):
        require_provider_budget_controls(
            readiness.max_answer_requests, readiness.max_judge_requests
        )


def require_provider_budget_controls(
    max_answer_requests: int, max_judge_requests: int = 0
) -> None:
    raise StagingConfigurationError(
        "Staging provider evaluation is blocked: proposed retry-bound "
        f"maximum is {max_answer_requests} answer and {max_judge_requests} "
        "judge HTTP attempts, but no enforced total-request, token, or "
        "spending limits are configured"
    )


def verify_database_identity(
    target: StagingDatabaseTarget,
    *,
    database: str,
    session_user: str,
    current_user: str,
    client_tls_version: Optional[str],
) -> None:
    if client_tls_version not in ("TLSv1.2", "TLSv1.3"):
        raise StagingPreflightError(
            "Verified client TLS connection did not negotiate TLS 1.2 or newer"
        )
    if database != target.database:
        raise StagingPreflightError(
            "Authenticated database name does not match the staging target contract"
        )
    expected_user = (
        "postgres" if target.endpoint_kind == "session_pooler" else target.username
    )
    if session_user != expected_user or current_user != expected_user:
        raise StagingPreflightError(
            "Authenticated database role does not match the endpoint role contract"
        )


def validate_staging_identity_marker(
    environ: Optional[Mapping[str, str]] = None,
) -> str:
    env = os.environ if environ is None else environ
    marker = env.get(STAGING_IDENTITY_MARKER_ENV, "")
    if not isinstance(marker, str) or not _IDENTITY_MARKER.fullmatch(marker):
        raise StagingConfigurationError(
            f"{STAGING_IDENTITY_MARKER_ENV} must be a 32-byte URL-safe identity marker"
        )
    return marker


def validate_isolated_instance_id(value: object) -> str:
    if type(value) is not str or not _ISOLATED_IDENTITY.fullmatch(value):
        raise StagingConfigurationError("Isolated instance ID must use the eih-eval-<12 lowercase hex> format")
    return value


def resolve_isolated_database(environ: Optional[Mapping[str, str]] = None) -> StagingDatabaseTarget:
    env = os.environ if environ is None else environ
    instance_id = validate_isolated_instance_id(env.get("EIH_EVAL_ID"))
    value = env.get("EIH_ISOLATED_DATABASE_URL")
    marker = env.get("EIH_ISOLATED_IDENTITY_MARKER", "")
    if not isinstance(marker, str) or not _LOCAL_IDENTITY.fullmatch(marker):
        raise StagingConfigurationError("EIH_ISOLATED_IDENTITY_MARKER must be a 32-byte URL-safe marker")
    if not isinstance(value, str) or not value:
        raise StagingConfigurationError("EIH_ISOLATED_DATABASE_URL is required")
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        raise StagingConfigurationError("Isolated database URL is malformed") from None
    if (parsed.scheme != "postgresql" or parsed.hostname not in ("127.0.0.1", "localhost")
            or port != 55432 or parsed.path != "/eih_eval" or parsed.query or parsed.fragment
            or parsed.username not in ("eih_publisher", "eih_reader") or not parsed.password
            or any(ch in unquote(parsed.password) for ch in ("\x00", "\r", "\n"))):
        raise StagingConfigurationError("Isolated target must use the dedicated loopback evaluation endpoint")
    return StagingDatabaseTarget(value, parsed.hostname, parsed.username, port,
                                 "eih_eval", "isolated_postgresql", instance_id)


def resolve_isolated_role(role: str, environ: Optional[Mapping[str, str]] = None) -> StagingDatabaseTarget:
    env = os.environ if environ is None else environ
    if role not in ("eih_publisher", "eih_reader"):
        raise StagingConfigurationError("Unsupported isolated database role")
    if env.get("PYTHON_DOTENV_DISABLED") != "1":
        raise StagingConfigurationError("Isolated mode requires PYTHON_DOTENV_DISABLED=1")
    if env.get("EIH_STAGING_MODE") == "1" or env.get(STAGING_DATABASE_URL_ENV):
        raise StagingConfigurationError("Isolated evaluation refuses configured staging credentials")
    role_name = role.removeprefix("eih_").upper()
    role_url = env.get(f"EIH_ISOLATED_{role_name}_URL")
    value = role_url or env.get("EIH_ISOLATED_DATABASE_URL")
    if not isinstance(value, str) or not value:
        raise StagingConfigurationError(f"An isolated {role} database URL is required")
    role_env = dict(env)
    role_env["EIH_ISOLATED_DATABASE_URL"] = value
    target = resolve_isolated_database(role_env)
    parsed = urlsplit(target.url)
    if parsed.username != role:
        raise StagingConfigurationError("Isolated database URL role does not match the requested operation")
    return target


def configure_isolated_database(environ: Optional[Mapping[str, str]] = None) -> StagingDatabaseTarget:
    env = os.environ if environ is None else environ
    return resolve_isolated_role("eih_publisher", env)


def _isolated_row_matches(row, expected):
    return (isinstance(row, (tuple, list)) and len(row) == len(expected)
            and all(type(value) is type(wanted) and value == wanted
                    for value, wanted in zip(row, expected)))


def _verify_isolated_session(cursor, role, *, instance_id=None):
    cursor.execute("""SELECT current_database(), session_user, current_user,
                      pg_catalog.host(inet_server_addr()), inet_server_port(), current_setting('cluster_name')""")
    row = cursor.fetchone()
    expected_instance = os.environ.get("EIH_EVAL_ID", "") if instance_id is None else instance_id
    try:
        expected_address = ipaddress.ip_address(os.environ.get("EIH_EVAL_DB_IP", ""))
    except ValueError:
        expected_address = None
    if not isinstance(row, (tuple, list)) or len(row) != 6:
        raise StagingPreflightError("Isolated database session identity returned a malformed row")
    if not _isolated_row_matches(row[:3], ("eih_eval", role, role)):
        raise StagingPreflightError("Isolated database or authenticated role does not match the local target")
    try:
        actual_address = ipaddress.ip_address(row[3]) if type(row[3]) is str else None
    except ValueError:
        actual_address = None
    if (expected_address is None or not (expected_address.is_private or expected_address.is_loopback)
            or actual_address != expected_address or not _isolated_row_matches(row[4:5], (5432,))):
        raise StagingPreflightError("Isolated database server address or port does not match the local target")
    if not _ISOLATED_IDENTITY.fullmatch(expected_instance) or not _isolated_row_matches(row[5:], (expected_instance,)):
        raise StagingPreflightError("Isolated database cluster identity does not match the local target")
    return {"database": row[0], "session_user": row[1], "current_user": row[2]}


def _isolated_marker_matches(value, expected):
    return (type(value) is str and _LOCAL_IDENTITY.fullmatch(value) is not None
            and _LOCAL_IDENTITY.fullmatch(expected) is not None and hmac.compare_digest(value, expected))


def verify_isolated_connection_identity(connection, target: StagingDatabaseTarget) -> dict:
    if target.endpoint_kind != "isolated_postgresql":
        raise StagingPreflightError("Isolated identity policy requires the local evaluation target")
    if getattr(connection, "staging_endpoint", None) is not None:
        raise StagingPreflightError("Isolated target cannot use a staging connection")
    try:
        expected_instance = validate_isolated_instance_id(target.instance_id)
    except StagingConfigurationError as exc:
        raise StagingPreflightError(str(exc)) from None
    cursor = None
    operation = "session identity"
    try:
        cursor = connection.cursor()
        session = _verify_isolated_session(cursor, target.username, instance_id=expected_instance)
        operation = "role capabilities"
        cursor.execute("""SELECT rolcanlogin, rolsuper, rolcreatedb, rolcreaterole,
                          rolreplication, rolbypassrls, rolinherit
                          FROM pg_catalog.pg_roles WHERE rolname=current_user""")
        expected_capabilities = (True, False, False, False, False, False, False)
        if not _isolated_row_matches(cursor.fetchone(), expected_capabilities):
            raise StagingPreflightError("Isolated database role capabilities have drifted")
        cursor.execute("""SELECT count(*) FROM pg_catalog.pg_auth_members
                          WHERE member=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname=current_user)""")
        if not _isolated_row_matches(cursor.fetchone(), (0,)):
            raise StagingPreflightError("Isolated database role memberships have drifted")
        cursor.execute("""SELECT pg_catalog.has_database_privilege(current_user, current_database(), 'CREATE'),
                          EXISTS (SELECT FROM pg_catalog.pg_roles r
                                  WHERE r.rolname IN ('pg_read_all_data','pg_write_all_data')
                                    AND (pg_catalog.pg_has_role(current_user, r.oid, 'USAGE')
                                         OR pg_catalog.pg_has_role(current_user, r.oid, 'SET')))""")
        capabilities = cursor.fetchone()
        expected_create = target.username == "eih_publisher"
        if (not isinstance(capabilities, (tuple, list)) or len(capabilities) != 2
                or capabilities[0] is not expected_create or capabilities[1] is not False):
            raise StagingPreflightError("Isolated database effective privileges have drifted")
        cursor.execute("""SELECT r.rolname, r.rolcanlogin, r.rolsuper, r.rolcreatedb,
                          r.rolcreaterole, r.rolreplication, r.rolbypassrls, r.rolinherit,
                          pg_catalog.has_database_privilege(r.oid, current_database(), 'CREATE'),
                          (SELECT count(*) FROM pg_catalog.pg_auth_members m WHERE m.member=r.oid)
                          FROM pg_catalog.pg_roles r
                          WHERE r.rolname IN ('eih_publisher','eih_reader') ORDER BY r.rolname""")
        role_inventory = cursor.fetchall()
        expected_inventory = [
            ("eih_publisher", True, False, False, False, False, False, False, True, 0),
            ("eih_reader", True, False, False, False, False, False, False, False, 0),
        ]
        if (not isinstance(role_inventory, (tuple, list)) or len(role_inventory) != len(expected_inventory)
                or not all(_isolated_row_matches(row, expected)
                           for row, expected in zip(role_inventory, expected_inventory))):
            raise StagingPreflightError("Isolated publisher and reader role inventory has drifted")
        cursor.execute("""SELECT count(*) FROM pg_catalog.pg_auth_members m
                          WHERE m.roleid IN (SELECT oid FROM pg_catalog.pg_roles
                                             WHERE rolname IN ('eih_publisher','eih_reader'))
                             OR m.member IN (SELECT oid FROM pg_catalog.pg_roles
                                             WHERE rolname IN ('eih_publisher','eih_reader'))""")
        if not _isolated_row_matches(cursor.fetchone(), (0,)):
            raise StagingPreflightError("Isolated publisher and reader memberships have drifted")
        operation = "persistent identity markers"
        cursor.execute("SELECT instance_id, marker FROM eih_local_identity.instance WHERE singleton")
        instance_row = cursor.fetchone()
        cursor.execute("SELECT identity_key, marker FROM eih_local_identity.marker WHERE identity_key='evaluation'")
        marker_row = cursor.fetchone()
        expected = os.environ.get("EIH_ISOLATED_IDENTITY_MARKER", "")
        if (not isinstance(instance_row, (tuple, list)) or len(instance_row) != 2
                or not _isolated_row_matches(instance_row[:1], (expected_instance,))
                or not _isolated_marker_matches(instance_row[1], expected)
                or not isinstance(marker_row, (tuple, list)) or len(marker_row) != 2
                or not _isolated_row_matches(marker_row[:1], ("evaluation",))
                or not _isolated_marker_matches(marker_row[1], expected)):
            raise StagingPreflightError("Isolated database identity marker does not match")
        return session
    except StagingPreflightError:
        raise
    except Exception as exc:
        raise StagingPreflightError(f"Isolated database identity check failed during {operation} ({type(exc).__name__})") from None
    finally:
        if cursor is not None:
            failed = sys.exc_info()[0] is not None
            try:
                cursor.close()
            except Exception:
                if not failed:
                    raise StagingPreflightError("Isolated database identity cursor cleanup failed") from None


def verify_staging_project_identity(
    *,
    project_name: str,
    project_ref: str,
    marker: str,
    expected_marker: str,
) -> None:
    if (
        project_name != AUTHORIZED_PROJECT_NAME
        or project_ref != AUTHORIZED_PROJECT_REF
        or not isinstance(marker, str)
        or not _IDENTITY_MARKER.fullmatch(marker)
        or not hmac.compare_digest(marker, expected_marker)
    ):
        raise StagingPreflightError(
            "Staging project identity marker is missing or does not match the authorized project"
        )


def _verified_client_tls_version(connection) -> str:
    version = getattr(connection, "client_tls_version", None)
    if version not in ("TLSv1.2", "TLSv1.3"):
        raise StagingPreflightError(
            "Verified client TLS version is unavailable or below TLS 1.2"
        )
    return version


def verify_staging_connection_identity(
    connection, target: StagingDatabaseTarget, *, require_pooler_marker: bool = False
) -> StagingConnectionIdentity:
    """Verify identity on the caller's connection and within its transaction.

    The caller establishes the required transaction mode and owns rollback and
    connection closure. This function opens and closes only its own cursor.
    """
    if target is None:
        raise StagingPreflightError("Staging connection requires a verified target")
    if validate_staging_database_url(target.url) != target:
        raise StagingConfigurationError("Staging identity target is inconsistent")
    is_pooler = target.endpoint_kind == "session_pooler"
    if require_pooler_marker and not is_pooler:
        raise StagingPreflightError("Staging identity policy requires a marked session pooler")
    expected_marker = validate_staging_identity_marker() if is_pooler else None
    cursor = None
    identity = None
    try:
        if getattr(connection, "staging_endpoint", None) != target.endpoint:
            raise StagingPreflightError(
                "Connected endpoint does not match the validated staging target"
            )
        client_tls_version = _verified_client_tls_version(connection)
        cursor = connection.cursor()
        cursor.execute("SELECT current_database(), session_user, current_user")
        roles = cursor.fetchone()
        if not isinstance(roles, (tuple, list)) or len(roles) != 3:
            raise StagingPreflightError("Authenticated database identity evidence is malformed")
        database, session_user, current_user = roles
        verify_database_identity(
            target,
            database=database,
            session_user=session_user,
            current_user=current_user,
            client_tls_version=client_tls_version,
        )
        if expected_marker is not None:
            cursor.execute(
                "SELECT project_name, project_ref, marker "
                "FROM eih_staging_identity.project_identity "
                "WHERE identity_key = %s",
                ("project",),
            )
            marker_rows = cursor.fetchall()
            if not isinstance(marker_rows, (tuple, list)) or len(marker_rows) != 1:
                raise StagingPreflightError("Staging project identity marker is missing or ambiguous")
            marker_row = marker_rows[0]
            if not isinstance(marker_row, (tuple, list)) or len(marker_row) != 3:
                raise StagingPreflightError("Staging project identity marker evidence is malformed")
            project_name, project_ref, marker = marker_row
            verify_staging_project_identity(
                project_name=project_name,
                project_ref=project_ref,
                marker=marker,
                expected_marker=expected_marker,
            )

        cursor.execute(
            "SELECT ssl, version, cipher FROM pg_stat_ssl WHERE pid = pg_backend_pid()"
        )
        server_tls_row = cursor.fetchone()
        if server_tls_row is not None and (
            not isinstance(server_tls_row, (tuple, list)) or len(server_tls_row) != 3
        ):
            raise StagingPreflightError("Staging server TLS diagnostic row is malformed")
        identity = StagingConnectionIdentity(
            database, session_user, current_user, client_tls_version,
            dict(zip(("ssl", "version", "cipher"), server_tls_row))
            if server_tls_row is not None else None,
        )
    except StagingPreflightError:
        raise
    except Exception as exc:
        raise StagingPreflightError(
            f"Staging identity verification failed: {type(exc).__name__}"
        ) from None
    finally:
        if cursor is not None:
            try:
                cursor.close()
            except Exception as exc:
                if identity is not None:
                    raise StagingPreflightError(
                        "Staging identity cursor closure failed: "
                        f"{type(exc).__name__}"
                    ) from None
    return identity


def _normalize_source(path: str) -> str:
    return path.replace("\\", "/").strip().lower()


def _rows(cursor, query: str):
    cursor.execute(query)
    return cursor.fetchall()


def run_read_only_preflight(
    target: StagingDatabaseTarget,
    questions: list[dict],
    *,
    connection_factory=None,
) -> dict:
    """Inspect authenticated database identity, schema, and frozen-source coverage."""
    configured_target = configure_staging_database()
    if target != configured_target:
        raise StagingConfigurationError(
            "Preflight target differs from the validated staging configuration"
        )
    if target.endpoint_kind == "session_pooler":
        validate_staging_identity_marker()
    if connection_factory is None:
        from backend.db import get_connection

        connection_factory = get_connection

    connection = None
    cursor = None
    report = None
    operation = "database connection"
    try:
        connection = connection_factory()
        _verified_client_tls_version(connection)
        operation = "read-only transaction verification"
        cursor = connection.cursor()
        cursor.execute("SET TRANSACTION READ ONLY")
        cursor.execute("SHOW transaction_read_only")
        read_only_value = cursor.fetchone()[0]
        if read_only_value not in (True, "on", "ON"):
            raise StagingPreflightError("Database transaction is not read-only")

        operation = "staging identity verification"
        identity = verify_staging_connection_identity(connection, target)

        operation = "schema-table inspection"
        cursor.execute(
            "SELECT to_regclass('public.documents'), to_regclass('public.chunks'), "
            "to_regclass('public.eval_runs')"
        )
        document_table, chunk_table, eval_runs_table = cursor.fetchone()
        if not document_table or not chunk_table or not eval_runs_table:
            raise StagingPreflightError(
                "Required public schema table public.documents, public.chunks, "
                "or public.eval_runs is missing"
            )

        operation = "schema-column inspection"
        columns_query = (
            "SELECT table_name, column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND ("
            "(table_name = 'documents' AND column_name IN "
            "('source_path', 'repo', 'doc_type')) OR "
            "(table_name = 'chunks' AND column_name IN "
            "('chunk_id', 'source_path', 'repo', 'doc_type', 'text', 'embedding')) OR "
            "(table_name = 'eval_runs' AND column_name IN "
            "('git_commit', 'mode', 'config', 'metrics', 'per_question'))"
            ")"
        )
        available_columns = {tuple(row) for row in _rows(cursor, columns_query)}
        required_columns = {
            ("documents", column)
            for column in ("source_path", "repo", "doc_type")
        } | {
            ("chunks", column)
            for column in ("chunk_id", "source_path", "repo", "doc_type", "text", "embedding")
        } | {
            ("eval_runs", column)
            for column in ("git_commit", "mode", "config", "metrics", "per_question")
        }
        missing_columns = sorted(required_columns - available_columns)
        if missing_columns:
            missing_labels = ", ".join(
                f"public.{table}.{column}" for table, column in missing_columns
            )
            raise StagingPreflightError(
                f"Required staging schema columns are missing: {missing_labels}"
            )

        operation = "embedding metadata inspection"
        cursor.execute("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
        extension = cursor.fetchone()
        if not extension:
            raise StagingPreflightError("Required vector extension is unavailable")

        cursor.execute(
            "SELECT format_type(a.atttypid, a.atttypmod) FROM pg_attribute a "
            "WHERE a.attrelid = 'public.chunks'::regclass "
            "AND a.attname = 'embedding' AND NOT a.attisdropped"
        )
        embedding_type = cursor.fetchone()
        if not embedding_type or embedding_type[0] != "vector(384)":
            raise StagingPreflightError(
                "Chunk embedding column is missing or is not vector(384)"
            )

        operation = "corpus inspection"
        cursor.execute("SELECT count(*) FROM public.documents")
        document_count = int(cursor.fetchone()[0])
        cursor.execute("SELECT count(*) FROM public.chunks")
        chunk_count = int(cursor.fetchone()[0])
        cursor.execute("SELECT count(*) FROM public.chunks WHERE embedding IS NULL")
        missing_embedding_count = int(cursor.fetchone()[0])
        if missing_embedding_count:
            raise StagingPreflightError(
                f"Corpus contains {missing_embedding_count} chunks without embeddings"
            )

        document_distribution = _rows(
            cursor,
            "SELECT repo, doc_type, count(*) FROM public.documents "
            "GROUP BY repo, doc_type ORDER BY repo, doc_type",
        )
        chunk_distribution = _rows(
            cursor,
            "SELECT repo, doc_type, count(*) FROM public.chunks "
            "GROUP BY repo, doc_type ORDER BY repo, doc_type",
        )
        database_sources = {
            _normalize_source(row[0])
            for row in _rows(
                cursor,
                "SELECT source_path FROM public.documents ORDER BY source_path",
            )
        }
        expected_sources = {
            _normalize_source(source)
            for question in questions
            for source in question.get("expected_sources", [])
            if isinstance(source, str)
        }
        missing_sources = sorted(expected_sources - database_sources)
        if missing_sources:
            sample = ", ".join(missing_sources[:10])
            remainder = len(missing_sources) - min(10, len(missing_sources))
            if remainder:
                sample += f", and {remainder} more"
            raise StagingPreflightError(
                f"Frozen benchmark source coverage is incomplete "
                f"({len(missing_sources)} expected sources missing: {sample})"
            )

        operation = "report construction"
        report = {
            "ready": True,
            "endpoint_kind": target.endpoint_kind,
            "configured_project_ref": AUTHORIZED_PROJECT_REF,
            "project_name": AUTHORIZED_PROJECT_NAME,
            "identity_evidence": (
                "Validated endpoint hostname, certificate-verified client TLS, "
                "authenticated database role, and "
                + (
                    "manually provisioned project identity marker matched."
                if target.endpoint_kind == "session_pooler"
                    else "direct endpoint and database identity matched."
                )
            ),
            "identity_limitation": (
                "This evidence does not independently attest a Supabase project "
                "identifier returned by PostgreSQL."
            ),
            "tls_scope": (
                "client-to-direct-PostgreSQL"
                if target.endpoint_kind == "direct"
                else "client-to-session-pooler"
            ),
            "pooler_to_database_tls": (
                "not independently verified by the client connection"
                if target.endpoint_kind == "session_pooler"
                else None
            ),
            "client_tls_version": identity.client_tls_version,
            "server_tls_metadata": identity.server_tls_metadata,
            "database": identity.database,
            "session_user": identity.session_user,
            "current_user": identity.current_user,
            "vector_extension_version": extension[0],
            "embedding_type": embedding_type[0],
            "document_count": document_count,
            "chunk_count": chunk_count,
            "missing_embedding_count": missing_embedding_count,
            "expected_source_count": len(expected_sources),
            "missing_expected_sources": missing_sources,
            "document_distribution": [
                {"repo": repo, "doc_type": doc_type, "count": count}
                for repo, doc_type, count in document_distribution
            ],
            "chunk_distribution": [
                {"repo": repo, "doc_type": doc_type, "count": count}
                for repo, doc_type, count in chunk_distribution
            ],
            "transaction_read_only": True,
        }
    except StagingPreflightError:
        raise
    except Exception as exc:
        raise StagingPreflightError(
            f"Read-only staging preflight failed during {operation}: {type(exc).__name__}"
        ) from None
    finally:
        if connection is not None:
            cleanup_failure = None
            for resource, method, operation in (
                (cursor, "close", "cursor closure"),
                (connection, "rollback", "transaction rollback"),
                (connection, "close", "connection closure"),
            ):
                if resource is None:
                    continue
                try:
                    getattr(resource, method)()
                except Exception as exc:
                    if cleanup_failure is None:
                        cleanup_failure = (
                            f"Read-only staging preflight failed during {operation}: "
                            f"{type(exc).__name__}"
                        )
            if cleanup_failure is not None and report is not None:
                raise StagingPreflightError(cleanup_failure) from None
    return report


def staging_preflight_main() -> int:
    from evaluation.provenance import require_clean_tree

    require_clean_tree(PROJECT_ROOT)
    target = configure_staging_database()
    questions = json.loads(QUESTIONS_FILE.read_text(encoding="utf-8"))
    report = run_read_only_preflight(target, questions)
    print(json.dumps(report, indent=2))
    return 0
