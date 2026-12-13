"""Opt-in integration cases. Run only inside the verified disposable client."""

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import socket
import unittest
from unittest.mock import patch

from boundary import connect, validate_environment


def require_fixture():
    validate_environment(
        os.environ, socket.gethostname(), Path("/proc/net/route").read_text(),
        Path("/proc/net/ipv6_route").read_text() if Path("/proc/net/ipv6_route").exists() else "",
    )


@contextmanager
def session(role="fixture_owner"):
    connection = connect(role)
    try:
        cursor = connection.cursor()
        try:
            yield connection, cursor
        finally:
            cursor.close()
    finally:
        try:
            connection.rollback()
        finally:
            connection.close()


class IntegrationCases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        require_fixture()

    def setUp(self):
        from evaluation import benchmark_publication as publication

        self.pub = publication
        path = "fixtures/synthetic.md"
        text = "fixture connection timeout"
        chunk = {
            "chunk_id": hashlib.sha256(text.encode()).hexdigest(),
            "content_hash": hashlib.sha256((path + text).encode()).hexdigest(),
            "source_path": path, "repo": "fixture", "doc_type": "doc",
            "heading_path": None, "symbol": None, "start_line": 1, "end_line": 1, "text": text,
        }
        corpus = publication.digest({"fixture_run": os.environ["EIH_FIXTURE_ID"], "case": self.id()})
        self.vector = [1.0, -0.0] + [0.0] * 382
        self.publication = publication.Publication(
            "bench_" + corpus[:16], corpus, publication.digest(chunk), publication.digest("synthetic"),
            1, publication.Membership.from_corpus(
                [{"path": path, "repo": "fixture", "type": "doc"}], [chunk],
            ),
        )
        self.schema = self.publication.schema
        self.chunk_id = chunk["chunk_id"]
        self.prepared = publication.prepare_rows([chunk], self, self.publication.membership)

    def embed(self, texts):
        return [self.vector.copy() for _ in texts]

    def publish(self, cursor, rows=None):
        self.pub.publish_absent(
            cursor, self.publication, self.prepared if rows is None else rows,
            "extensions", ddl_hooks=self.pub.inspect_ddl_hooks(cursor),
        )

    def seed(self):
        with session() as (connection, cursor):
            self.publish(cursor)
            connection.commit()

    def verify(self, cursor):
        state = self.pub.inspect_destination(cursor, self.publication)
        if state["kind"] != "complete":
            raise self.pub.PublicationError("Fixture publication failed structural verification")
        self.pub.verify_expected_embeddings(cursor, self.publication, self.prepared, "extensions")
        return state

    def run_verified(self, action):
        from evaluation import provision_staging_corpus as provisioning

        def attest(connection, _target, *, require_pooler_marker):
            self.assertTrue(require_pooler_marker)
            cursor = connection.cursor()
            try:
                cursor.execute("""
                    SELECT current_database(), current_user, session_user,
                           current_setting('cluster_name')
                """)
                self.assertEqual(
                    tuple(cursor.fetchone()), ("eih_fixture", "fixture_owner", "fixture_owner",
                                                os.environ["EIH_FIXTURE_ID"]),
                )
                cursor.execute("SELECT fixture_id FROM fixture_identity.marker")
                self.assertEqual([tuple(row) for row in cursor.fetchall()], [(os.environ["EIH_FIXTURE_ID"],)])
            finally:
                cursor.close()

        def checked(cursor):
            cursor.execute("SHOW transaction_isolation")
            self.assertEqual(tuple(cursor.fetchone()), ("repeatable read",))
            self.verify(cursor)
            return {"result": action(cursor, "extensions")}

        # Only this disposable process substitutes the fixture identity helper.
        with patch.object(provisioning, "verify_staging_connection_identity", attest):
            return provisioning._transaction(
                None, writable=False, action=checked, connection_factory=connect,
            )["result"]

    def test_publication_catalog_membership_and_idempotent_inspection(self):
        self.seed()
        baseline = self.run_verified(lambda cursor, _: self.verify(cursor)["fingerprint"])
        self.assertEqual(baseline, self.run_verified(lambda cursor, _: self.verify(cursor)["fingerprint"]))
        with session() as (_, cursor):
            cursor.execute("SELECT chunk_id FROM public.chunks")
            self.assertEqual([tuple(row) for row in cursor.fetchall()], [("upload",)])

    def test_vector_binary_parity_with_signed_zero_and_finite_values(self):
        vectors = [
            self.vector, [0.6, -0.8, -0.0] + [0.0] * 381,
            [0.0, 1.0, 2.0 ** -100, -2.0 ** -126] + [0.0] * 380,
        ]
        with session() as (_, cursor):
            for vector in vectors:
                cursor.execute("""
                    SELECT pg_catalog.encode(pg_catalog.sha256(
                        extensions.vector_send(%s::extensions.vector(384))), 'hex')
                """, (json.dumps(vector),))
                self.assertEqual(cursor.fetchone()[0], self.pub._vector_hash(vector))

    def test_postgres_rejects_invalid_dimensions_and_nonfinite_vectors(self):
        from pg8000.dbapi import DatabaseError

        for value in ("[1,2]", "[NaN," + ",".join(["0"] * 383) + "]",
                      "[Infinity," + ",".join(["0"] * 383) + "]"):
            with self.subTest(value=value[:12]), session() as (_, cursor):
                with self.assertRaises(DatabaseError):
                    cursor.execute("SELECT %s::extensions.vector(384)", (value,))

    def test_forged_matching_backup_and_metadata_fail_independent_verification(self):
        self.seed()
        with session() as (connection, cursor):
            substitute = json.dumps([0.0, 1.0] + [0.0] * 382)
            for relation in ("chunks", "chunks_backup"):
                cursor.execute(f"UPDATE {self.schema}.{relation} SET embedding=%s::extensions.vector",
                               (substitute,))
            active = self.pub._read_chunks(cursor, self.schema, "chunks", "extensions", 1)
            cursor.execute(f"UPDATE {self.schema}.metadata SET chunks_sha256=%s",
                           (self.publication.metadata(active)[-1],))
            self.assertEqual(self.pub.inspect_destination(cursor, self.publication)["kind"], "complete")
            connection.commit()
        with self.assertRaisesRegex(self.pub.PublicationError, "independently prepared"):
            self.run_verified(lambda *_: self.fail("retrieval ran after forged metadata"))

    def test_backup_membership_drift_blocks_retrieval(self):
        self.seed()
        with session() as (connection, cursor):
            cursor.execute(f"DELETE FROM {self.schema}.chunks_backup")
            connection.commit()
        with self.assertRaisesRegex(self.pub.PublicationError, "structural verification"):
            self.run_verified(lambda *_: self.fail("retrieval ran without backup"))

    def test_read_only_transaction_refuses_write(self):
        from pg8000.dbapi import DatabaseError

        self.seed()

        def write(cursor, _):
            cursor.execute(f"DELETE FROM {self.schema}.chunks")

        with self.assertRaises(self.pub.PublicationError):
            self.run_verified(write)
        self.run_verified(lambda *_: None)
        # Confirm the server's own write rejection separately.
        with session() as (_, cursor):
            cursor.execute("SET TRANSACTION READ ONLY")
            with self.assertRaises(DatabaseError):
                cursor.execute(f"DELETE FROM {self.schema}.chunks")

    def test_repeatable_read_excludes_concurrent_write_then_rejects_drift(self):
        self.seed()

        def concurrent_write(cursor, _):
            with session() as (writer, other):
                other.execute(f"DELETE FROM {self.schema}.chunks_backup")
                writer.commit()
            cursor.execute(f"SELECT count(*) FROM {self.schema}.chunks_backup")
            self.assertEqual(cursor.fetchone()[0], 1)

        self.run_verified(concurrent_write)
        with self.assertRaises(self.pub.PublicationError):
            self.run_verified(lambda *_: self.fail("accepted a new snapshot with stale verification"))

    def test_application_and_variant_roles_cannot_access_baseline(self):
        from pg8000.dbapi import DatabaseError

        self.seed()
        for role in ("fixture_app", "fixture_variant"):
            for relation in ("chunks", "chunks_backup"):
                with self.subTest(role=role, relation=relation), session(role) as (_, cursor):
                    with self.assertRaises(DatabaseError):
                        cursor.execute(f"DELETE FROM {self.schema}.{relation}")

    def test_inherited_broad_role_and_default_grants_are_rejected(self):
        self.seed()
        with session("fixture_admin") as (admin, cursor):
            cursor.execute("GRANT pg_read_all_data TO fixture_app WITH INHERIT FALSE, SET TRUE")
            admin.commit()
        try:
            with self.assertRaises(self.pub.PublicationError):
                self.run_verified(lambda *_: self.fail("accepted broad reader"))
        finally:
            with session("fixture_admin") as (admin, cursor):
                cursor.execute("REVOKE pg_read_all_data FROM fixture_app")
                admin.commit()
        with session("fixture_admin") as (_, cursor):
            cursor.execute("ALTER DEFAULT PRIVILEGES FOR ROLE fixture_owner GRANT SELECT ON TABLES TO fixture_app")
            cursor.execute("SET LOCAL ROLE fixture_owner")
            cursor.execute(f"CREATE TABLE {self.schema}.unexpected (id integer)")
            self.assertEqual(self.pub.inspect_destination(cursor, self.publication)["kind"], "conflict")

    def test_default_privilege_drift_rolls_back_publication(self):
        with session("fixture_admin") as (_, cursor):
            cursor.execute("ALTER DEFAULT PRIVILEGES FOR ROLE fixture_owner GRANT SELECT ON TABLES TO fixture_app")
            cursor.execute("SET LOCAL ROLE fixture_owner")
            with self.assertRaises(self.pub.PublicationError):
                self.publish(cursor)
        with session() as (_, cursor):
            self.assertEqual(self.pub.inspect_destination(cursor, self.publication)["kind"], "absent")

    def test_variant_namespace_writer_is_isolated_from_baseline(self):
        from pg8000.dbapi import DatabaseError

        self.seed()
        schema = "abl_" + self.publication.publication_sha256[:8]
        with session("fixture_admin") as (_, cursor):
            cursor.execute(f"CREATE SCHEMA {schema} AUTHORIZATION fixture_variant")
            cursor.execute("SET LOCAL ROLE fixture_variant")
            cursor.execute(f"CREATE TABLE {schema}.chunks (id integer PRIMARY KEY)")
            cursor.execute(f"INSERT INTO {schema}.chunks VALUES (1)")
            cursor.execute(f"SELECT id FROM {schema}.chunks")
            self.assertEqual(cursor.fetchone()[0], 1)
            cursor.execute("SAVEPOINT denied_cross_schema")
            with self.assertRaises(DatabaseError):
                cursor.execute(f"UPDATE {self.schema}.chunks_backup SET text='unexpected'")
            cursor.execute("ROLLBACK TO SAVEPOINT denied_cross_schema")
            cursor.execute("RESET ROLE")
            cursor.execute("SET LOCAL ROLE fixture_owner")
            self.verify(cursor)
        self.run_verified(lambda *_: None)

    def test_owner_and_superuser_are_not_isolated_by_acl(self):
        self.seed()
        with session() as (_, cursor):
            cursor.execute(f"SELECT count(*) FROM {self.schema}.chunks")
            self.assertEqual(cursor.fetchone()[0], 1)
        with session("fixture_admin") as (_, cursor):
            cursor.execute(f"SELECT count(*) FROM {self.schema}.chunks_backup")
            self.assertEqual(cursor.fetchone()[0], 1)
            self.assertEqual(self.pub.inspect_destination(cursor, self.publication)["kind"], "conflict")

    def test_ddl_hook_rejected_before_publication_and_sentinel_unchanged(self):
        with session("fixture_admin") as (_, cursor):
            cursor.execute("""
                CREATE FUNCTION public.modify_fixture_sentinel() RETURNS event_trigger
                LANGUAGE plpgsql SECURITY DEFINER AS $$
                BEGIN INSERT INTO public.fixture_sentinel VALUES (2); END $$
            """)
            cursor.execute("""
                CREATE EVENT TRIGGER fixture_ddl_hook ON ddl_command_end
                WHEN TAG IN ('CREATE SCHEMA') EXECUTE FUNCTION public.modify_fixture_sentinel()
            """)
            cursor.execute("SET LOCAL ROLE fixture_owner")
            with self.assertRaisesRegex(self.pub.PublicationError, "event hooks"):
                self.publish(cursor)
            cursor.execute("SELECT id FROM public.fixture_sentinel ORDER BY id")
            self.assertEqual([tuple(row) for row in cursor.fetchall()], [(1,)])

    def test_permission_and_constraint_drift(self):
        self.seed()
        with session() as (_, cursor):
            cursor.execute(f"GRANT USAGE ON SCHEMA {self.schema} TO fixture_app")
            self.assertEqual(self.pub.inspect_destination(cursor, self.publication)["kind"], "conflict")
        with session() as (_, cursor):
            cursor.execute(f"ALTER TABLE {self.schema}.metadata DROP CONSTRAINT metadata_singleton_check")
            self.assertEqual(self.pub.inspect_destination(cursor, self.publication)["kind"], "conflict")

    def test_advisory_lock_contention_and_release(self):
        with session() as (owner, cursor), session() as (other, contender):
            self.pub.acquire_publication_lock(cursor, self.publication)
            with self.assertRaisesRegex(self.pub.PublicationError, "holds the benchmark lock"):
                self.pub.acquire_publication_lock(contender, self.publication)
            owner.rollback()
            self.pub.acquire_publication_lock(contender, self.publication)
            other.rollback()

    def test_noncooperating_schema_creation_rejects_stale_inspection(self):
        with session() as (_, inspector):
            absent = self.pub.inspect_destination(inspector, self.publication)
            self.assertEqual(absent["kind"], "absent")
            with session() as (writer, cursor):
                cursor.execute(f"CREATE SCHEMA {self.schema}")
                writer.commit()
            current = self.pub.inspect_destination(inspector, self.publication, lock_existing=True)
            self.assertEqual(current["kind"], "conflict")
            self.assertNotEqual(current["fingerprint"], absent["fingerprint"])

    def test_partial_insert_rolls_back_schema_and_rows(self):
        from pg8000.dbapi import DatabaseError

        bad = [self.prepared[0][0].copy(), self.prepared[0][1]]
        bad[0][-1] = "[1,2]"
        with session() as (_, cursor):
            with self.assertRaises(DatabaseError):
                self.publish(cursor, [self.prepared[0], bad])
        with session() as (_, cursor):
            self.assertEqual(self.pub.inspect_destination(cursor, self.publication)["kind"], "absent")

    def test_commit_ack_loss_reconciled_by_fresh_read(self):
        with session() as (connection, cursor):
            self.publish(cursor)
            try:
                connection.commit()
                raise OSError("synthetic missing commit acknowledgement")
            except OSError:
                pass
        self.run_verified(lambda *_: None)

    def test_retrieval_sql_excludes_public_upload_and_uses_extension_schema(self):
        from backend import retrieval

        self.seed()
        options = [
            ("vector", "legacy"), ("keyword", "legacy"), ("keyword_combined", "legacy"),
            ("hybrid", "legacy"), ("hybrid", "combined"),
        ]
        for mode, leg in options:
            with self.subTest(mode=mode, leg=leg):
                rows = retrieval._search_in_relation(
                    "connection timeout", 1, mode, {"repo": "fixture"}, leg, 1.0, 1.0, 60,
                    f"{self.schema}.chunks", self.run_verified, lambda: self.vector,
                )
                self.assertEqual([row["chunk_id"] for row in rows], [self.chunk_id])
        self.assertEqual(retrieval._count_in_relation(
            "connection", "keyword", f"{self.schema}.chunks", self.run_verified,
        ), 1)
        self.assertEqual(retrieval._lookup_in_relation(
            self.chunk_id, f"{self.schema}.chunks", self.run_verified,
        )["source_path"], "fixtures/synthetic.md")

    def test_restrictive_drop_preserves_external_dependency(self):
        from pg8000.dbapi import DatabaseError

        with session("fixture_admin") as (_, cursor):
            cursor.execute("CREATE SCHEMA abl_fa11ed00 AUTHORIZATION fixture_variant")
            cursor.execute("SET LOCAL ROLE fixture_variant")
            cursor.execute("CREATE TABLE abl_fa11ed00.chunks (id integer)")
            cursor.execute("INSERT INTO abl_fa11ed00.chunks VALUES (1)")
            cursor.execute("RESET ROLE")
            cursor.execute("CREATE VIEW public.fixture_dependency AS SELECT id FROM abl_fa11ed00.chunks")
            cursor.execute("SAVEPOINT before_restrict")
            cursor.execute("SET LOCAL ROLE fixture_variant")
            with self.assertRaises(DatabaseError) as caught:
                cursor.execute("DROP TABLE abl_fa11ed00.chunks RESTRICT")
            self.assertEqual(caught.exception.args[0]["C"], "2BP01")
            cursor.execute("ROLLBACK TO SAVEPOINT before_restrict")
            cursor.execute("SELECT id FROM public.fixture_dependency")
            self.assertEqual(cursor.fetchone()[0], 1)

    def test_read_failure_closes_connection(self):
        self.seed()
        seen = []

        def fail(cursor, _):
            cursor.execute("SELECT pg_backend_pid()")
            seen.append(cursor.fetchone()[0])
            raise RuntimeError("synthetic action failure")

        with self.assertRaises(self.pub.PublicationError):
            self.run_verified(fail)
        with session("fixture_admin") as (_, cursor):
            cursor.execute("SELECT count(*) FROM pg_catalog.pg_stat_activity WHERE pid=%s", (seen[0],))
            self.assertEqual(cursor.fetchone()[0], 0)


if __name__ == "__main__":
    require_fixture()
    unittest.main()
