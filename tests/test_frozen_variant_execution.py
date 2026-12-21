import json
from unittest.mock import Mock

import pytest

from evaluation import frozen_variant_execution as variants
from evaluation import provision_staging_corpus as provision
from evaluation.benchmark_publication import Membership, PublicationError, digest
from evaluation.benchmark_routing import BenchmarkRoutingError
from evaluation.review_readonly_probes import at_depth
from evaluation.run_eval import score_question
from evaluation.staging import StagingDatabaseTarget
from integration.evaluation import resume_frozen_run


PUBLISHER = StagingDatabaseTarget(
    "", "127.0.0.1", "eih_publisher", 55432, "eih_eval", "isolated_postgresql", "eih-eval-123456789abc",
)
READER = StagingDatabaseTarget(
    "", "127.0.0.1", "eih_reader", 55432, "eih_eval", "isolated_postgresql", "eih-eval-123456789abc",
)
PUBLICATION = variants.VariantPublication("abl_" + "a" * 8, "a" * 64, "b" * 64, "c" * 64, 28,
                                         Membership([], []))


@pytest.mark.parametrize("fail_twice", [False, True])
def test_evaluation_only_checkpoints_and_bounds_snapshot_recovery(tmp_path, monkeypatch, fail_twice):
    from backend import retrieval
    from evaluation.benchmark_publication import PublicationVerificationError

    schema = PUBLICATION.schema
    spec = {"label": "synthetic", "schema": schema, "mode": "keyword", "hybrid_keyword_mode": None,
            "retrieval": {"top_k": 3, "per_source_cap": 1}}
    local = {"git_commit": "synthetic", "variants": [spec]}
    plan = {**local, "destinations": {schema: {"kind": "absent"}}, "ddl_hooks": {}}
    approval = digest(plan)
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(json.dumps(plan))
    output = tmp_path / "results"
    output.mkdir()
    (output / "publication.json").write_text(json.dumps({
        "plan_sha256": approval, "instance_id": READER.instance_id,
        "independently_verified": 1, "status": "published", "created": [schema],
    }))
    questions = [
        {"id": qid, "question": qid, "type": "single_source", "answerable": True,
         "expected_sources": ["knowledge_base/example.md"]}
        for qid in ("q1", "q2", "q3")
    ]
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    for key in ("DATABASE_URL", "EIH_ISOLATED_DATABASE_URL", "PYTHONPATH"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr("sys.argv", [
        "resume", "--evaluation-only", "--baseline-instance", "eih-eval-000000000000",
        "--plan", str(plan_path), "--approve-plan-sha256", approval, "--output", str(output),
    ])
    monkeypatch.setattr(variants, "build_inputs", lambda *_: (local, None, {schema: PUBLICATION}, {schema: []}))
    monkeypatch.setattr(variants, "apply_plan", lambda *_: pytest.fail("attempted publication"))
    monkeypatch.setattr(variants, "inspect_plan", lambda *_: pytest.fail("connected as publisher"))
    monkeypatch.setattr(variants, "benchmark_embedding_client", lambda *_, **__: object())
    monkeypatch.setattr(variants, "prepare_rows", lambda *_: [])
    monkeypatch.setattr(variants, "resolve_isolated_role", lambda role: READER if role == "eih_reader"
                        else pytest.fail("requested publisher credentials"))
    monkeypatch.setattr(variants, "require_clean_tree", lambda _: "synthetic")
    read_json = variants.read_json
    monkeypatch.setattr(variants, "read_json", lambda path: questions if path.name == "questions.json" else read_json(path))
    snapshots, queried = [], []

    def verified(reader, publication, prepared, hooks, action):
        cursor = Mock()
        snapshots.append(cursor)
        action(cursor, "extensions")

    def search(query, *args):
        queried.append(query)

        def sql(cursor, _):
            assert cursor is snapshots[-1]
            if query == "q2" and (len(snapshots) == 1 or fail_twice):
                raise PublicationVerificationError("variant_question", "unverified", ("database_error",),
                                                   sqlstate="57014")
            return []

        return args[-2](sql)

    monkeypatch.setattr(variants, "verified_read", verified)
    monkeypatch.setattr(retrieval, "_search_in_relation", search)
    if fail_twice:
        with pytest.raises(SystemExit) as err:
            resume_frozen_run.main()
        assert err.value.code == 1
        assert not (output / "synthetic.json").exists()
        assert queried == ["q1", "q2", "q2"]
    else:
        resume_frozen_run.main()
        assert queried == ["q1", "q2", "q2", "q3"]
        resume_frozen_run.main()
        assert len(queried) == 4
        assert (output / "synthetic.json").is_file()
    assert len(snapshots) == 2
    progress = read_json(output / ".synthetic.progress.json")
    assert [row["id"] for row in progress["questions"]] == (["q1"] if fail_twice else ["q1", "q2", "q3"])


def test_metrics_compare_actual_depth_and_count_complete_multi_source_answers():
    question = {"id": "q001", "question": "Compare", "type": "multi_source",
                "answerable": True, "expected_sources": ["a.md", "b.md"]}
    row = score_question(question, [{"source_path": path, "similarity": 0.0}
                                   for path in ("other.md", "a.md", "b.md")], 1.0)
    assert at_depth([row], 1)["hit_rate"] == 0.0
    assert at_depth([row], 2)["source_recall"] == 0.5
    assert at_depth([row], 2)["all_expected_sources_count"] == 0
    assert at_depth([row], 3)["all_expected_sources_count"] == 1


@pytest.mark.parametrize("schema", ["bench_aaaaaaaaaaaaaaaa", "public", "abl_aaaaaaaa;"])
def test_variant_schema_cannot_name_baseline_or_other_relations(schema):
    with pytest.raises(PublicationError):
        variants.VariantPublication(schema, "a" * 64, "b" * 64, "c" * 64, 28, Membership([], []))


@pytest.mark.parametrize("row", [None, [True], [False], [1], ["0"], [0, 0]])
def test_variant_instance_check_fails_closed(row):
    cursor = Mock()
    cursor.fetchone.return_value = row
    with pytest.raises(PublicationError, match="without a baseline schema"):
        variants.require_variant_instance(cursor)


def test_same_baseline_instance_rejected_before_inputs_are_loaded(monkeypatch):
    monkeypatch.setattr(variants, "require_clean_tree", lambda _: pytest.fail("build started"))
    with pytest.raises(PublicationError, match="separate instance"):
        variants.build_inputs(None, PUBLISHER.instance_id, PUBLISHER, READER)


@pytest.mark.parametrize(("failure", "detail"), [
    (BenchmarkRoutingError("Reviewed local chunk tokenizer cache SHA-256 differs"), "SHA-256 differs"),
    (RuntimeError("synthetic credential"), "RuntimeError"),
])
def test_variant_cli_explains_safe_routing_failures_without_leaking_other_errors(
    tmp_path, monkeypatch, capsys, failure, detail,
):
    monkeypatch.setattr("sys.argv", [
        "variant", "--isolated-evaluation", "--baseline-instance", "eih-eval-000000000000",
        "--plan", str(tmp_path / "unused.json"),
    ])
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("EIH_ISOLATED_DATABASE_URL", raising=False)
    monkeypatch.setattr(variants, "resolve_isolated_role", lambda role: PUBLISHER if role == "eih_publisher" else READER)
    monkeypatch.setattr(variants, "build_inputs", Mock(side_effect=failure))
    monkeypatch.setattr(variants, "inspect_plan", lambda *_: pytest.fail("database was opened"))
    with pytest.raises(SystemExit) as exc:
        variants.main()
    assert exc.value.code == 1
    diagnostic = capsys.readouterr().err
    assert "local variant inputs" in diagnostic and detail in diagnostic
    assert "synthetic credential" not in diagnostic


def test_plan_digest_and_instance_binding_precede_embedding_and_writes(monkeypatch):
    current = {"variant_instance_id": PUBLISHER.instance_id}
    old = {"variant_instance_id": "eih-eval-000000000000"}
    monkeypatch.setattr(variants, "inspect_plan", lambda *_: current)
    monkeypatch.setattr(variants, "benchmark_embedding_client", lambda *_: pytest.fail("embedding initialized"))
    monkeypatch.setattr(variants, "_transaction", lambda *_: pytest.fail("write started"))
    for plan, approval, message in (
        (old, "a" * 64, "approved digest"),
        (old, digest(old), "current checkout, instance or destinations"),
    ):
        with pytest.raises(PublicationError, match=message):
            variants.apply_plan(plan, approval, {}, None, {}, {}, PUBLISHER, READER, None)


@pytest.mark.parametrize("failure", [None, "writes", "drift", "stale", "reuse"])
def test_variant_apply_uses_batch_transaction_and_rolls_back_on_failure(monkeypatch, failure):
    local = {"git_commit": "commit"}
    hooks = {"fingerprint": "unmodified"}
    absent = {"kind": "complete" if failure == "reuse" else "absent", "vector_extension": ["extensions", "0.8.2"]}
    state = {"destinations": {PUBLICATION.schema: absent}, "ddl_hooks": hooks}
    plan = {**local, **state}
    transaction = Mock(autocommit=False)
    cursor = transaction.cursor.return_value
    cursor.fetchone.return_value = ["off"]
    monkeypatch.setattr(variants, "inspect_plan", lambda *_: plan)
    monkeypatch.setattr(variants, "require_clean_tree", lambda _: local["git_commit"])
    monkeypatch.setattr(variants, "benchmark_embedding_client", lambda *_, **__: object())
    monkeypatch.setattr(variants, "prepare_rows", lambda *_: [])
    monkeypatch.setattr(variants, "require_variant_instance", lambda _: None)
    monkeypatch.setattr(provision, "verify_isolated_connection_identity", lambda *_: None)
    monkeypatch.setattr(variants, "_transaction", lambda target, **kwargs: provision._transaction(
        target, **kwargs, connection_factory=lambda: transaction,
    ))

    def destination(*_, lock):
        assert lock is True
        return {"destinations": {}, "ddl_hooks": hooks} if failure == "stale" else state

    def final_hooks(*_):
        if failure == "drift":
            raise PublicationError("hook inventory drift")

    def publish(*_, **__):
        if failure == "writes":
            raise PublicationError("insert failed")

    writer = Mock(side_effect=publish)
    parity = Mock()
    monkeypatch.setattr(variants, "destination_evidence", destination)
    monkeypatch.setattr(variants, "publish_absent", writer)
    monkeypatch.setattr(variants, "verify_expected_embeddings", parity)
    monkeypatch.setattr(variants, "require_safe_ddl_hooks", final_hooks)
    args = (plan, digest(plan), local, None, {PUBLICATION.schema: PUBLICATION},
            {PUBLICATION.schema: []}, PUBLISHER, READER, None)
    if failure is None:
        result, _, _ = variants.apply_plan(*args)
        assert result["created"] == [PUBLICATION.schema]
        transaction.commit.assert_called_once_with()
        transaction.rollback.assert_not_called()
        parity.assert_called_once()
    elif failure == "reuse":
        result, _, _ = variants.apply_plan(*args)
        assert result["status"] == "already_published"
        transaction.commit.assert_not_called()
        transaction.rollback.assert_called_once_with()
        parity.assert_called_once()
    else:
        with pytest.raises(PublicationError):
            variants.apply_plan(*args)
        transaction.commit.assert_not_called()
        transaction.rollback.assert_called_once_with()
    assert writer.called == (failure not in ("stale", "reuse"))
    transaction.close.assert_called_once_with()


def test_verified_reader_rejects_parity_failure_before_retrieval(monkeypatch):
    cursor = Mock()
    cursor.fetchone.return_value = [0]
    monkeypatch.setattr(variants, "require_safe_ddl_hooks", lambda *_: None)
    monkeypatch.setattr(variants, "inspect_destination", lambda *_, **__: {
        "kind": "complete", "vector_extension": ["extensions", "0.8.2"],
    })
    monkeypatch.setattr(variants, "verify_expected_embeddings", Mock(side_effect=PublicationError("parity")))

    def read(target, *, writable, action, required_role):
        assert target == READER and writable is False and required_role == "eih_reader"
        return action(cursor)

    monkeypatch.setattr(variants, "_transaction", read)
    search = Mock()
    with pytest.raises(PublicationError, match="parity"):
        variants.verified_read(READER, PUBLICATION, [], {}, search)
    search.assert_not_called()
