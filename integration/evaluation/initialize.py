"""Idempotently initialize the isolated evaluation database using admin credentials."""
import argparse
from base64 import b64encode
import ipaddress
import os
import re
import sys

import pg8000.dbapi
from scramp import ScramMechanism


IDENTITY_RE = re.compile(r"eih-eval-[0-9a-f]{12}\Z")
MARKER_RE = re.compile(r"[A-Za-z0-9_-]{43}\Z")
HOST_NOT_READY = 75
BOOTSTRAP_LOCK_KEY = 723891742101
SCRAM_VERIFIER_RE = re.compile(
    r"SCRAM-SHA-256\$[1-9][0-9]*:[A-Za-z0-9+/]+={0,2}\$"
    r"[A-Za-z0-9+/]{43}=:[A-Za-z0-9+/]{43}=\Z"
)


def _database_failure(operation, exc):
    fields = exc.args[0] if exc.args else None
    sqlstate = fields.get("C") if isinstance(fields, dict) else None
    suffix = (f" (SQLSTATE {sqlstate})"
              if isinstance(sqlstate, str) and re.fullmatch(r"[0-9A-Z]{5}", sqlstate) else "")
    return RuntimeError(f"Isolated bootstrap failed during {operation}{suffix}")


def _create_login_role(cursor, role, password):
    if role not in ("eih_publisher", "eih_reader"):
        raise ValueError("Unexpected isolated bootstrap role")
    try:
        # PostgreSQL accepts a SCRAM verifier as a PASSWORD string literal.
        # Validate its alphabet before quoting so no password text reaches SQL.
        salt, stored_key, server_key, iterations = ScramMechanism("SCRAM-SHA-256").make_auth_info(password)
        salt, stored_key, server_key = (
            b64encode(value).decode("ascii") for value in (salt, stored_key, server_key)
        )
        verifier = f"SCRAM-SHA-256${iterations}:{salt}${stored_key}:{server_key}"
        if not SCRAM_VERIFIER_RE.fullmatch(verifier):
            raise ValueError("Unexpected SCRAM verifier format")
        cursor.execute(
            f"CREATE ROLE {role} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
            f"NOINHERIT NOREPLICATION NOBYPASSRLS PASSWORD '{verifier}'"
        )
        return
    except Exception as exc:
        failure = _database_failure(f"role creation for {role}", exc)
    # Raise outside the handler so the original driver error is not attached.
    raise failure


def _close(resource):
    handling_failure = sys.exc_info()[0] is not None
    try:
        resource.close()
    except Exception:
        if not handling_failure:
            raise


def _row_matches(row, expected):
    # pg8000 returns lists. Match scalar types too, since True == 1 in Python.
    return (isinstance(row, (list, tuple)) and len(row) == len(expected)
            and all(type(value) is type(wanted) and value == wanted
                    for value, wanted in zip(row, expected)))


def _connect_admin(connect, password):
    return connect(host="127.0.0.1", port=55432, database="eih_eval",
                   user="eih_local_admin", password=password, ssl_context=False, timeout=3)


def _verify_admin_identity(cursor, env):
    cursor.execute("SELECT current_database(), current_user, session_user, inet_server_addr(), inet_server_port(), current_setting('cluster_name')")
    row = cursor.fetchone()
    try:
        address = ipaddress.ip_address(env.get("EIH_EVAL_DB_IP", ""))
    except ValueError:
        address = None
    if (not isinstance(row, (list, tuple)) or len(row) != 6 or tuple(row[:3]) !=
            ("eih_eval", "eih_local_admin", "eih_local_admin")
            or address is None or not (address.is_private or address.is_loopback)
            or str(row[3]) != str(address) or row[4] != 5432
            or row[5] != env.get("EIH_EVAL_ID")):
        raise RuntimeError("Unexpected isolated database or volume identity")


def check_ready(environ=None, connect=None):
    env = os.environ if environ is None else environ
    connect = pg8000.dbapi.connect if connect is None else connect
    secret = env.get("EIH_EVAL_ADMIN_PASSWORD", "")
    if not IDENTITY_RE.fullmatch(env.get("EIH_EVAL_ID", "")) or not secret:
        raise RuntimeError("Incomplete isolated database readiness configuration")
    try:
        connection = _connect_admin(connect, secret)
    except pg8000.dbapi.InterfaceError as exc:
        if isinstance(exc.__cause__, OSError):
            print("Host PostgreSQL connection is not ready.")
            return HOST_NOT_READY
        raise
    except OSError:
        print("Host PostgreSQL connection is not ready.")
        return HOST_NOT_READY
    try:
        cursor = connection.cursor()
        try:
            cursor.execute("SET TRANSACTION READ ONLY")
            _verify_admin_identity(cursor, env)
        finally:
            cursor.close()
    finally:
        connection.close()
    return 0


def initialize(environ=None, connect=None):
    try:
        return _initialize(environ, connect)
    except (pg8000.dbapi.Error, OSError) as exc:
        failure = _database_failure("database operation", exc)
    raise failure


def _initialize(environ, connect):
    env = os.environ if environ is None else environ
    connect = pg8000.dbapi.connect if connect is None else connect
    identity = env.get("EIH_EVAL_ID", "")
    marker = env.get("EIH_ISOLATED_IDENTITY_MARKER", "")
    passwords = tuple(env.get(name, "") for name in (
        "EIH_EVAL_ADMIN_PASSWORD", "EIH_EVAL_PUBLISHER_PASSWORD", "EIH_EVAL_READER_PASSWORD",
    ))
    if not IDENTITY_RE.fullmatch(identity) or not MARKER_RE.fullmatch(marker):
        raise RuntimeError("Malformed isolated database identity configuration")
    if any(not p or any(c in p for c in ("\x00", "\r", "\n")) for p in passwords):
        raise RuntimeError("Local database passwords are missing or malformed")
    admin_password, publisher_password, reader_password = passwords
    connection = _connect_admin(connect, admin_password)
    try:
        if connection.autocommit is not False:
            raise RuntimeError("Isolated bootstrap requires a non-autocommit connection")
        cursor = connection.cursor()
        try:
            _verify_admin_identity(cursor, env)
            cursor.execute("SELECT pg_catalog.pg_try_advisory_xact_lock(%s::bigint)", (BOOTSTRAP_LOCK_KEY,))
            lock = cursor.fetchone()
            if _row_matches(lock, (False,)):
                raise RuntimeError("Isolated bootstrap lock is unavailable")
            if not _row_matches(lock, (True,)):
                raise RuntimeError("Malformed isolated bootstrap lock result")
            cursor.execute("""SELECT pg_catalog.to_regclass('eih_local_identity.instance') IS NOT NULL,
                                     pg_catalog.to_regclass('eih_local_identity.marker') IS NOT NULL""")
            presence = cursor.fetchone()
            if (not isinstance(presence, (list, tuple)) or len(presence) != 2
                    or any(type(value) is not bool for value in presence)):
                raise RuntimeError("Malformed isolated identity table presence result")
            has_identity, has_marker = presence
            if has_identity or has_marker:
                if not (has_identity and has_marker):
                    raise RuntimeError("Partial isolated bootstrap state requires manual review")
                cursor.execute("SELECT instance_id, marker FROM eih_local_identity.instance WHERE singleton")
                persisted = cursor.fetchone()
                if (not isinstance(persisted, (list, tuple)) or tuple(persisted) != (identity, marker)):
                    raise RuntimeError("Persistent volume identity differs from operator configuration")
                expected_roles = {
                    "eih_publisher": (True, False, False, False, False, False),
                    "eih_reader": (True, False, False, False, False, False),
                }
                for role, expected in expected_roles.items():
                    cursor.execute("""SELECT rolcanlogin, rolsuper, rolcreatedb, rolcreaterole,
                                      rolreplication, rolbypassrls FROM pg_catalog.pg_roles
                                      WHERE rolname=%s""", (role,))
                    if not _row_matches(cursor.fetchone(), expected):
                        raise RuntimeError("Existing isolated role attributes have drifted")
                    cursor.execute("""SELECT count(*) FROM pg_catalog.pg_auth_members m
                                      JOIN pg_catalog.pg_roles r ON r.oid=m.roleid
                                      WHERE m.member=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname=%s)""", (role,))
                    if not _row_matches(cursor.fetchone(), (0,)):
                        raise RuntimeError("Existing isolated role has unexpected memberships")
                cursor.execute("SELECT pg_catalog.has_database_privilege('eih_publisher','eih_eval','CREATE'), pg_catalog.has_database_privilege('eih_reader','eih_eval','CREATE')")
                if not _row_matches(cursor.fetchone(), (True, False)):
                    raise RuntimeError("Existing isolated database grants have drifted")
                cursor.execute("SELECT pg_catalog.has_schema_privilege('eih_reader','extensions','CREATE'), pg_catalog.has_schema_privilege('eih_reader','extensions','USAGE')")
                if not _row_matches(cursor.fetchone(), (False, True)):
                    raise RuntimeError("Existing isolated extension grants have drifted")
                cursor.execute("""WITH actual AS (
                    SELECT a.grantee, a.grantor,
                           a.privilege_type, a.is_grantable
                    FROM pg_catalog.pg_database d
                    CROSS JOIN LATERAL pg_catalog.aclexplode(
                        coalesce(d.datacl,
                            pg_catalog.acldefault('d', d.datdba))
                    ) a
                    WHERE d.datname = 'eih_eval'
                      AND a.grantee <> d.datdba
                ), expected AS (
                    SELECT r.oid AS grantee,
                           d.datdba AS grantor,
                           v.privilege_type,
                           false AS is_grantable
                    FROM pg_catalog.pg_database d
                    CROSS JOIN (VALUES
                        ('eih_publisher', 'CONNECT'),
                        ('eih_publisher', 'CREATE'),
                        ('eih_reader', 'CONNECT')
                    ) v(role_name, privilege_type)
                    JOIN pg_catalog.pg_roles r
                        ON r.rolname = v.role_name
                    WHERE d.datname = 'eih_eval'
                )
                SELECT count(*) FROM (
                    (SELECT * FROM actual
                     EXCEPT ALL SELECT * FROM expected)
                    UNION ALL
                    (SELECT * FROM expected
                     EXCEPT ALL SELECT * FROM actual)
                ) differences""")
                if not _row_matches(cursor.fetchone(), (0,)):
                    raise RuntimeError("Existing isolated database ACL has drifted")
                cursor.execute("""SELECT count(*) FROM pg_catalog.pg_default_acl
                                  WHERE defaclnamespace=0 OR defaclnamespace=(
                                    SELECT oid FROM pg_catalog.pg_namespace WHERE nspname='eih_local_identity')""")
                if not _row_matches(cursor.fetchone(), (0,)):
                    raise RuntimeError("Unexpected isolated default privileges exist")
                cursor.execute("""SELECT n.nspowner=(SELECT oid FROM pg_roles WHERE rolname='eih_publisher'),
                    NOT EXISTS (SELECT FROM aclexplode(coalesce(n.nspacl,acldefault('n',n.nspowner))) a
                                WHERE a.grantee <> n.nspowner
                                  AND NOT (a.grantee=(SELECT oid FROM pg_roles WHERE rolname='eih_reader')
                                           AND a.privilege_type='USAGE' AND NOT a.is_grantable))
                    FROM pg_namespace n WHERE nspname='eih_local_identity'""")
                if not _row_matches(cursor.fetchone(), (True, True)):
                    raise RuntimeError("Isolated identity schema ownership or grants have drifted")
                for table in ("instance", "marker"):
                    cursor.execute("""SELECT c.relowner=(SELECT oid FROM pg_roles WHERE rolname='eih_publisher'),
                        NOT EXISTS (SELECT FROM aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a
                                    WHERE a.grantee <> c.relowner
                                      AND NOT (a.grantee=(SELECT oid FROM pg_roles WHERE rolname='eih_reader')
                                               AND a.privilege_type='SELECT' AND NOT a.is_grantable))
                        FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                        WHERE n.nspname='eih_local_identity' AND c.relname=%s""", (table,))
                    if not _row_matches(cursor.fetchone(), (True, True)):
                        raise RuntimeError("Isolated identity table ownership or grants have drifted")
                connection.rollback()
                return {"status": "already_initialized", "identity": identity}
            _create_login_role(cursor, "eih_publisher", publisher_password)
            _create_login_role(cursor, "eih_reader", reader_password)
            cursor.execute("GRANT CONNECT ON DATABASE eih_eval TO eih_publisher, eih_reader")
            cursor.execute("GRANT CREATE ON DATABASE eih_eval TO eih_publisher")
            cursor.execute("GRANT USAGE ON SCHEMA extensions TO eih_publisher, eih_reader")
            cursor.execute("CREATE SCHEMA eih_local_identity AUTHORIZATION eih_publisher")
            cursor.execute("REVOKE ALL ON SCHEMA eih_local_identity FROM PUBLIC")
            cursor.execute("CREATE TABLE eih_local_identity.instance (singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton), instance_id text NOT NULL, marker text NOT NULL CHECK(marker ~ '^[A-Za-z0-9_-]{43}$'))")
            cursor.execute("CREATE TABLE eih_local_identity.marker (identity_key text PRIMARY KEY CHECK(identity_key='evaluation'), marker text NOT NULL CHECK(marker ~ '^[A-Za-z0-9_-]{43}$'))")
            cursor.execute("INSERT INTO eih_local_identity.instance(singleton, instance_id, marker) VALUES (true,%s,%s)", (identity, marker))
            cursor.execute("INSERT INTO eih_local_identity.marker(identity_key, marker) VALUES ('evaluation',%s)", (marker,))
            for table in ("instance", "marker"):
                cursor.execute(f"ALTER TABLE eih_local_identity.{table} OWNER TO eih_publisher")
                cursor.execute(f"REVOKE ALL ON TABLE eih_local_identity.{table} FROM PUBLIC")
                cursor.execute(f"GRANT SELECT ON TABLE eih_local_identity.{table} TO eih_publisher, eih_reader")
            cursor.execute("GRANT USAGE ON SCHEMA eih_local_identity TO eih_publisher, eih_reader")
            connection.commit()
            return {"status": "initialized", "identity": identity}
        except BaseException:
            try:
                connection.rollback()
            except Exception:
                pass  # Preserve the original failure. Connection closure is still attempted.
            raise
        finally:
            _close(cursor)
    finally:
        _close(connection)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--check-ready", action="store_true")
    args = parser.parse_args()
    if args.check_ready:
        try:
            raise SystemExit(check_ready())
        except Exception as exc:
            print(f"Isolated host readiness check failed ({type(exc).__name__}).")
            raise SystemExit(1) from None
    print(initialize())
