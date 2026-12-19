"""Synthetic variant integration for the owned disposable evaluation fixture."""

import os
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import retrieval
from evaluation import frozen_variant_execution as variants
from evaluation.benchmark_publication import PublicationDatabaseError, PublicationError, digest
from evaluation.provision_staging_corpus import _transaction
from evaluation.staging import resolve_isolated_role
from integration.evaluation.cases import _synthetic_fixture


class VariantPostgresCases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.environ.get("PYTHON_DOTENV_DISABLED") != "1" or any(
            key.startswith(("EIH_STAGING_", "SUPABASE", "PG")) or key == "DATABASE_URL" for key in os.environ
        ):
            raise RuntimeError("Synthetic variant cases require the disposable evaluation environment")
        cls.publisher = resolve_isolated_role("eih_publisher")
        cls.reader = resolve_isolated_role("eih_reader")
        cls.fixture, cls.prepared, cls.vector = _synthetic_fixture()
        cls.local = {"git_commit": "disposable-synthetic", "variant_instance_id": cls.publisher.instance_id}

    def publication(self, label):
        identity = digest([self.fixture.publication_sha256, label])
        return variants.VariantPublication(
            "abl_" + identity[:8], identity, self.fixture.corpus_sha256, self.fixture.recipe_sha256,
            1, self.fixture.membership,
        )

    def apply(self, items, prepared=None):
        publications = {item.schema: item for item in items}
        plan = variants.inspect_plan(self.local, publications, self.publisher, self.reader)
        chunks = dict.fromkeys(publications, [])
        with (
            patch.object(variants, "benchmark_embedding_client"),
            patch.object(variants, "prepare_rows", return_value=self.prepared if prepared is None else prepared),
            patch.object(variants, "require_clean_tree", return_value=self.local["git_commit"]),
        ):
            result, rows, _ = variants.apply_plan(
                plan, digest(plan), self.local, None, publications, chunks, self.publisher, self.reader, Path.cwd(),
            )
        return plan, rows, result

    def test_variant_publication_reuse_reader_and_retrieval(self):
        item = self.publication("publish")
        plan, rows, result = self.apply([item])
        self.assertEqual(result["created"], [item.schema])

        def read(action):
            return variants.verified_read(self.reader, item, rows[item.schema], plan["ddl_hooks"], action)

        matches = retrieval._search_in_relation(
            "transaction timeout", 1, "hybrid", None, "legacy", 1.0, 1.0, 60,
            f"{item.schema}.chunks", read, lambda: self.vector,
        )
        self.assertEqual([row["chunk_id"] for row in matches], [self.fixture.membership.chunks[0][0]])
        with self.assertRaises(PublicationDatabaseError) as failure:
            read(lambda cursor, _: cursor.execute(f"DELETE FROM {item.schema}.chunks"))
        self.assertEqual(failure.exception.diagnostic["sqlstate"], "25006")
        self.assertEqual(self.apply([item])[2]["status"], "already_published")

    def test_baseline_namespace_fails_closed(self):
        # Roll back this synthetic sentinel on the same transaction. It is never published.
        def check(cursor):
            cursor.execute(f"CREATE SCHEMA {self.fixture.schema}")
            with self.assertRaisesRegex(PublicationError, "without a baseline schema"):
                variants.require_variant_instance(cursor)
            return {"status": "sentinel_checked"}

        _transaction(self.publisher, writable=True, action=check, required_role="eih_publisher")
        _transaction(self.reader, writable=False, action=variants.require_variant_instance, required_role="eih_reader")

    def test_batch_failure_rolls_back_all_variants(self):
        items = [self.publication(label) for label in ("rollback-a", "rollback-b")]
        first, second = sorted(items, key=lambda item: item.schema)
        original = variants.publish_absent

        def fail_second(cursor, item, *args, **kwargs):
            if item == second:
                # The earlier variant already exists in this transaction.
                cursor.execute("SELECT to_regnamespace(%s) IS NOT NULL", (first.schema,))
                self.assertEqual(cursor.fetchone(), [True])
                raise PublicationError("synthetic second-variant failure")
            return original(cursor, item, *args, **kwargs)

        with patch.object(variants, "publish_absent", side_effect=fail_second):
            with self.assertRaisesRegex(PublicationError, "synthetic second-variant failure"):
                self.apply(items)
        publications = {item.schema: item for item in items}
        plan = variants.inspect_plan(self.local, publications, self.publisher, self.reader)
        self.assertEqual({row["kind"] for row in plan["destinations"].values()}, {"absent"})


if __name__ == "__main__":
    unittest.main()
