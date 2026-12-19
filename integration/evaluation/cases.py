"""Synthetic integration cases for the isolated evaluation database only."""

import hashlib
import os
import re
import unittest
from contextlib import closing, suppress
from urllib.parse import unquote, urlsplit

import pg8000.dbapi

from evaluation import benchmark_publication as publication
from evaluation import provision_staging_corpus as provisioning
from evaluation.staging import (
    StagingPreflightError,
    _isolated_marker_matches,
    _isolated_row_matches,
    _verify_isolated_session,
    resolve_isolated_role,
    verify_isolated_connection_identity,
)
from integration.evaluation.initialize import initialize


def _connect(role, *, verify=True):
    target = resolve_isolated_role(role)
    parsed = urlsplit(target.url)
    connection = pg8000.dbapi.connect(
        host=target.host,
        port=target.port,
        database=target.database,
        user=target.username,
        password=unquote(parsed.password),
        ssl_context=False,
        timeout=10,
    )
    try:
        if verify:
            verify_isolated_connection_identity(connection, target)
        return connection, target
    except BaseException:
        with suppress(Exception):
            connection.close()
        raise


def _admin_connect():
    connection = None
    operation = "connection"
    try:
        connection = pg8000.dbapi.connect(
            host="127.0.0.1", port=55432, database="eih_eval", user="eih_local_admin",
            password=os.environ["EIH_EVAL_ADMIN_PASSWORD"], ssl_context=False, timeout=10,
        )
        operation = "session identity"
        with closing(connection.cursor()) as cursor:
            _verify_isolated_session(cursor, "eih_local_admin")
            operation = "persistent marker"
            cursor.execute("SELECT marker FROM eih_local_identity.marker WHERE identity_key='evaluation'")
            row = cursor.fetchone()
            if (not isinstance(row, (tuple, list)) or len(row) != 1
                    or not _isolated_marker_matches(row[0], os.environ["EIH_ISOLATED_IDENTITY_MARKER"])):
                raise StagingPreflightError("Isolated administrator marker verification failed")
    except BaseException as exc:
        if connection is not None:
            with suppress(Exception):
                connection.close()
        if not isinstance(exc, Exception) or isinstance(exc, StagingPreflightError):
            raise
        raise StagingPreflightError(f"Isolated administrator check failed during {operation} ({type(exc).__name__})") from None
    return connection


def _synthetic_fixture():
    run_id = os.environ["EIH_EVAL_ID"]
    text = "Synthetic isolated evaluation fixture for transaction timeout retrieval."
    source = "knowledge_base/synthetic-fixtures/isolated-evaluation.md"
    chunk = {
        "chunk_id": hashlib.sha256((run_id + text).encode()).hexdigest(),
        "content_hash": hashlib.sha256((source + text).encode()).hexdigest(),
        "source_path": source,
        "repo": "synthetic-fixture",
        "doc_type": "doc",
        "heading_path": "Synthetic fixture",
        "symbol": None,
        "start_line": 1,
        "end_line": 1,
        "text": text,
    }
    corpus_digest = publication.digest({"isolated_fixture": run_id})
    recipe_digest = publication.digest("synthetic unit vector; no model invocation")
    approved_publication_digest = publication.digest([corpus_digest, recipe_digest])
    benchmark = publication.Publication(
        "bench_" + approved_publication_digest[:16], approved_publication_digest,
        corpus_digest, recipe_digest, 1,
        publication.Membership.from_corpus(
            [{"path": source, "repo": "synthetic-fixture", "type": "doc"}], [chunk],
        ),
    )

    class SyntheticVectors:
        def embed(self, values):
            vector = [0.6, 0.8] + [0.0] * 382
            return [vector[:] for _ in values]

    prepared = publication.prepare_rows([chunk], SyntheticVectors(), benchmark.membership)
    return benchmark, prepared, [0.6, 0.8] + [0.0] * 382


class IsolatedPostgresCases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.environ.get("PYTHON_DOTENV_DISABLED") != "1":
            raise RuntimeError("Offline dotenv guard is required")
        if any(key.startswith(("EIH_STAGING_", "SUPABASE", "PG")) or key == "DATABASE_URL"
               for key in os.environ):
            raise RuntimeError("Staging and inherited database settings are not allowed")
        cls.identity = os.environ["EIH_EVAL_ID"]
        if not re.fullmatch(r"eih-eval-[0-9a-f]{12}", cls.identity):
            raise RuntimeError("Malformed disposable evaluation identity")
        cls.publication, cls.prepared, cls.vector = _synthetic_fixture()
        cls.publication_result = cls._publish()

    @classmethod
    def tearDownClass(cls):
        cls._remove_owned_synthetic_schema()

    @classmethod
    def _remove_owned_synthetic_schema(cls):
        connection = _admin_connect()
        try:
            cursor = connection.cursor()
            try:
                cursor.execute("""SELECT n.nspowner = p.oid
                                  FROM pg_catalog.pg_namespace n
                                  CROSS JOIN pg_catalog.pg_roles p
                                  WHERE n.nspname=%s AND p.rolname='eih_publisher'""",
                               (cls.publication.schema,))
                ownership = cursor.fetchone()
                if ownership is None:
                    connection.rollback()
                    return
                if not _isolated_row_matches(ownership, (True,)):
                    raise RuntimeError("Synthetic schema ownership changed; cleanup refused")
                cursor.execute("""SELECT count(*) FROM pg_catalog.pg_class c
                                  JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
                                  WHERE n.nspname=%s AND c.relkind IN ('r','i')
                                    AND c.relowner=(SELECT oid FROM pg_catalog.pg_roles
                                                    WHERE rolname='eih_publisher')""",
                               (cls.publication.schema,))
                if not _isolated_row_matches(cursor.fetchone(), (11,)):
                    raise RuntimeError("Synthetic schema objects changed; cleanup refused")
                cursor.execute("""SELECT array_agg(c.relname::text ORDER BY c.relname::text COLLATE "C")
                                  FROM pg_catalog.pg_class c
                                  JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
                                  WHERE n.nspname=%s AND c.relkind IN ('r','i')""",
                               (cls.publication.schema,))
                expected_relations = sorted((
                    "chunks", "chunks_backup", "documents", "metadata",
                    "chunks_pkey", "chunks_backup_pkey", "documents_pkey", "metadata_pkey",
                    "chunks_source_path_idx", "chunks_fts_gin", "chunks_fts_simple_gin",
                ))
                inventory = cursor.fetchone()
                if (not isinstance(inventory, (tuple, list)) or len(inventory) != 1
                        or not _isolated_row_matches(inventory[0], expected_relations)):
                    raise RuntimeError("Synthetic schema objects changed; cleanup refused")
                cursor.execute(f"DROP SCHEMA {cls.publication.schema} CASCADE")
                connection.commit()
                cursor.execute("SELECT pg_catalog.to_regnamespace(%s)", (cls.publication.schema,))
                if not _isolated_row_matches(cursor.fetchone(), (None,)):
                    raise RuntimeError("Synthetic schema cleanup was not verified")
                connection.rollback()
            finally:
                cursor.close()
        finally:
            connection.close()

    @classmethod
    def _publish(cls):
        target = resolve_isolated_role("eih_publisher")

        def publish(cursor):
            publication.acquire_publication_lock(cursor, cls.publication)
            provisioning.require_strict_role_capabilities(cursor)
            hooks = publication.inspect_ddl_hooks(cursor)
            state = publication.inspect_destination(
                cursor, cls.publication, allow_reader=True,
            )
            if state["kind"] != "absent":
                raise publication.PublicationError("Synthetic publication destination is not empty")
            publication.publish_absent(
                cursor, cls.publication, cls.prepared, "extensions",
                ddl_hooks=hooks, allow_reader=True,
            )
            final = publication.inspect_destination(
                cursor, cls.publication, allow_reader=True,
            )
            if final["kind"] != "complete":
                raise publication.PublicationVerificationError(
                    "synthetic_post_publication", final["kind"], final["conflicts"],
                )
            publication.verify_expected_embeddings(
                cursor, cls.publication, cls.prepared, "extensions",
            )
            return {"status": "published"}

        return provisioning._transaction(
            target, writable=True, action=publish, required_role="eih_publisher",
        )

    def _verify_reuse(self, cursor, *, lock_existing=False):
        state = publication.inspect_destination(
            cursor, self.publication, lock_existing=lock_existing, allow_reader=True,
        )
        if state["kind"] != "complete":
            raise publication.PublicationError("Synthetic reuse verification failed")
        publication.verify_expected_embeddings(
            cursor, self.publication, self.prepared, "extensions",
        )
        return state

    def test_bootstrap_is_idempotent_and_persistent_identity_matches(self):
        result = initialize()
        self.assertEqual(result["status"], "already_initialized")
        connection, _ = _connect("eih_reader")
        try:
            cursor = connection.cursor()
            cursor.execute("SELECT instance_id FROM eih_local_identity.instance WHERE singleton")
            self.assertTrue(_isolated_row_matches(cursor.fetchone(), (self.identity,)),
                            "Unexpected persisted instance identity")
            connection.rollback()
            cursor.close()
        finally:
            connection.close()

    def test_identity_mismatch_fails_before_inspection(self):
        original = os.environ["EIH_EVAL_ID"]
        os.environ["EIH_EVAL_ID"] = "eih-eval-000000000000"
        connection = None
        try:
            target = resolve_isolated_role("eih_reader")
            connection, _ = _connect("eih_reader", verify=False)
            with self.assertRaises(StagingPreflightError):
                verify_isolated_connection_identity(connection, target)
        finally:
            os.environ["EIH_EVAL_ID"] = original
            if connection is not None:
                connection.close()

    def test_reader_privilege_drift_is_detected_and_restored(self):
        admin = _admin_connect()
        try:
            cursor = admin.cursor()
            cursor.execute("ALTER ROLE eih_reader CREATEDB")
            admin.commit()
            with self.assertRaisesRegex(StagingPreflightError, "role capabilities"):
                reader, _ = _connect("eih_reader")
                reader.close()
        finally:
            cursor = admin.cursor()
            cursor.execute("ALTER ROLE eih_reader NOCREATEDB")
            admin.commit()
            cursor.close()
            admin.close()
        self.assertEqual(initialize()["status"], "already_initialized")

    def test_publication_and_idempotent_reuse(self):
        self.assertEqual(self.__class__.publication_result["status"], "published")
        target = resolve_isolated_role("eih_publisher")
        checked = provisioning._transaction(
            target, writable=True,
            action=lambda cursor: {"status": "already_published",
                                   **self._verify_reuse(cursor, lock_existing=True)},
            required_role="eih_publisher",
        )
        self.assertEqual(checked["status"], "already_published")

    def test_reader_can_retrieve_but_cannot_mutate(self):
        from backend import retrieval

        target = resolve_isolated_role("eih_reader")

        def checked(cursor):
            self._verify_reuse(cursor)
            return {"result": retrieval._search_in_relation(
                "synthetic timeout", 1, "vector", None, "legacy", 1.0, 1.0, None,
                f"{self.publication.schema}.chunks", lambda operation: operation(cursor, "extensions"),
                lambda: self.vector,
            )}

        rows = provisioning._transaction(
            target, writable=False, action=checked, required_role="eih_reader",
        )["result"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["source_path"], "knowledge_base/synthetic-fixtures/isolated-evaluation.md")

        connection, _ = _connect("eih_reader")
        try:
            connection.rollback()
            cursor = connection.cursor()
            cursor.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED, READ WRITE")
            with self.assertRaises(pg8000.dbapi.DatabaseError):
                cursor.execute(
                    f"DELETE FROM {self.publication.schema}.documents WHERE source_path=%s",
                    ("knowledge_base/synthetic-fixtures/isolated-evaluation.md",),
                )
            connection.rollback()
            cursor.close()
        finally:
            connection.close()

    def test_failed_publication_mutation_rolls_back(self):
        target = resolve_isolated_role("eih_publisher")

        def fail_after_mutation(cursor):
            cursor.execute(
                f"UPDATE {self.publication.schema}.metadata SET chunk_count=0 WHERE singleton"
            )
            raise publication.PublicationError("synthetic forced rollback")

        with self.assertRaises(publication.PublicationError):
            provisioning._transaction(
                target, writable=True, action=fail_after_mutation,
                required_role="eih_publisher",
            )
        reader, _ = _connect("eih_reader")
        try:
            cursor = reader.cursor()
            cursor.execute(f"SELECT chunk_count FROM {self.publication.schema}.metadata")
            self.assertTrue(_isolated_row_matches(cursor.fetchone(), (1,)),
                            "Rollback did not preserve the original chunk count")
            reader.rollback()
            cursor.close()
        finally:
            reader.close()


def main():
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(IsolatedPostgresCases)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
