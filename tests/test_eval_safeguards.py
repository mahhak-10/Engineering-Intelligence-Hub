import json
import copy
import uuid

import pytest

from evaluation import run_ablation, run_eval


def sample_question(qid="q1"):
    return {"id": qid}


def sample_row(qid="q1"):
    return {
        "id": qid, "question": "q", "type": "t", "answerable": True,
        "expected_sources": [], "top1_score": None, "first_relevant_rank": None,
        "reciprocal_rank": 0.0, "latency_ms": 1.0, "retrieved": [],
    }


def frozen_questions():
    return [{"id": f"q{i}", "answerable": i < 33, "expected_sources": []} for i in range(45)]


def sample_phase1_report(questions=None):
    questions = questions or frozen_questions()
    return {
        "metadata": {"question_count": 45, "answerable_count": 33, "unanswerable_count": 12,
                     "chunk_count": 641, "embedding_model": "model", "created_at_utc": "now",
                     "git_commit": "commit", "retrieval_mode": "vector", "max_chunks_per_source": 2,
                     "corpus_sha256": "corpus-sha", "corrections_sha256": "corrections-sha",
                     "config": {"mode": "vector", "schema": None, "run_label": "trial",
                                "top_k": 10, "max_chunks_per_source": 2}},
        "questions": questions,
        "summary": {"answerable": {"count": 33, "hit_at_1": 0.5, "hit_at_5": 0.8, "mrr": 0.6}},
    }


def test_checkpoint_metadata_mismatch_rejected():
    valid, reason = run_eval.validate_checkpoint({"mode": "other", "questions": []}, {"mode": "expected"}, [])
    assert not valid and "metadata" in reason


def test_checkpoint_corrupt_json_is_reported_as_parse_error(tmp_path):
    path = tmp_path / "broken.json"
    path.write_text("{", encoding="utf-8")
    messages = []
    assert run_eval.load_checkpoint(path, {"mode": "vector"}, [sample_question()], messages.append) == []
    assert "JSONDecodeError" in messages[0]


def test_checkpoint_invalid_question_record_rejected():
    valid, reason = run_eval.validate_checkpoint({"mode": 1, "questions": [{"id": "q1"}]}, {"mode": 1}, [sample_question()])
    assert not valid and "missing required" in reason


def test_checkpoint_question_prefix_mismatch_rejected():
    valid, reason = run_eval.validate_checkpoint({"mode": 1, "questions": [sample_row("other")]}, {"mode": 1}, [sample_question()])
    assert not valid and "prefix" in reason


def test_valid_checkpoint_resumes_and_atomic_writer_produces_valid_json():
    question = {"id": "q1", "question": "q", "type": "t", "answerable": True, "expected_sources": []}
    metadata = {"mode": "vector", "run_label": "run"}
    run_eval.RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    path = run_eval.RESULTS_DIR / f".test_checkpoint_{uuid.uuid4().hex}.progress.json"
    try:
        run_eval.write_checkpoint(path, metadata, [sample_row()])
        messages = []
        assert run_eval.load_checkpoint(path, metadata, [question], messages.append) == [sample_row()]
        assert "Resuming valid checkpoint" in messages[0]
        assert not path.with_suffix(path.suffix + ".tmp").exists()
    finally:
        path.unlink(missing_ok=True)


def test_checkpoint_paths_include_all_run_metadata():
    left = {"mode": "vector", "schema": "abl_11111111", "run_label": "one"}
    right = {"mode": "vector", "schema": "abl_22222222", "run_label": "two"}
    assert run_eval.checkpoint_identity(left) != run_eval.checkpoint_identity(right)


@pytest.mark.parametrize("field,value", [
    ("latency_ms", True), ("latency_ms", float("nan")),
    ("reciprocal_rank", float("inf")), ("top1_score", False),
])
def test_checkpoint_rejects_boolean_or_nonfinite_numeric_fields(field, value):
    question = {"id": "q1", "question": "q", "type": "t", "answerable": True, "expected_sources": []}
    row = sample_row()
    row[field] = value
    valid, _ = run_eval.validate_checkpoint({"mode": "x", "questions": [row]}, {"mode": "x"}, [question])
    assert not valid


@pytest.mark.parametrize("record", [
    {},
    {"rank": 1, "chunk_id": "id", "source_path": "x", "similarity": True, "relevant_source": True},
    {"rank": 1, "chunk_id": "id", "source_path": "x", "similarity": float("nan"), "relevant_source": True},
    {"rank": 1, "chunk_id": "id", "source_path": "x", "similarity": float("inf"), "relevant_source": True},
])
def test_checkpoint_rejects_malformed_retrieved_records(record):
    question = {"id": "q1", "question": "q", "type": "t", "answerable": True, "expected_sources": []}
    row = sample_row()
    row["retrieved"] = [record]
    valid, _ = run_eval.validate_checkpoint({"mode": "x", "questions": [row]}, {"mode": "x"}, [question])
    assert not valid


@pytest.mark.parametrize("retrieved", [
    [
        {"rank": 1, "chunk_id": "a", "source_path": "x", "similarity": 0.5, "relevant_source": False},
        {"rank": 2, "chunk_id": "b", "source_path": "x", "similarity": 0.4, "relevant_source": False},
    ],
    [
        {"rank": 2, "chunk_id": "a", "source_path": "x", "similarity": 0.5, "relevant_source": False},
    ],
    [
        {"rank": 1, "chunk_id": "a", "source_path": "x", "similarity": 0.5, "relevant_source": False},
        {"rank": 2, "chunk_id": "a", "source_path": "x", "similarity": 0.4, "relevant_source": False},
    ],
])
def test_checkpoint_rejects_over_top_k_bad_ranks_and_duplicate_chunks(retrieved):
    question = {"id": "q1", "question": "q", "type": "t", "answerable": True, "expected_sources": []}
    row = sample_row()
    row["retrieved"] = retrieved
    valid, _ = run_eval.validate_checkpoint(
        {"mode": "x", "top_k": 1, "questions": [row]},
        {"mode": "x", "top_k": 1}, [question],
    )
    assert not valid


def test_checkpoint_rejects_inconsistent_first_relevant_rank():
    question = {"id": "q1", "question": "q", "type": "t", "answerable": True, "expected_sources": []}
    row = sample_row()
    row["retrieved"] = [{"rank": 1, "chunk_id": "a", "source_path": "x", "similarity": 0.5, "relevant_source": False}]
    row["first_relevant_rank"] = 1
    row["reciprocal_rank"] = 1.0
    valid, _ = run_eval.validate_checkpoint({"mode": "x", "top_k": 1, "questions": [row]},
                                            {"mode": "x", "top_k": 1}, [question])
    assert not valid


def test_checkpoint_rejects_later_relevant_rank_when_earlier_result_is_relevant():
    question = {"id": "q1", "question": "q", "type": "t", "answerable": True, "expected_sources": []}
    row = sample_row()
    row["retrieved"] = [
        {"rank": 1, "chunk_id": "a", "source_path": "x", "similarity": 0.5, "relevant_source": True},
        {"rank": 2, "chunk_id": "b", "source_path": "x", "similarity": 0.4, "relevant_source": True},
    ]
    row["first_relevant_rank"] = 2
    row["reciprocal_rank"] = 0.5
    valid, _ = run_eval.validate_checkpoint(
        {"mode": "x", "top_k": 2, "questions": [row]},
        {"mode": "x", "top_k": 2}, [question],
    )
    assert not valid


def test_checkpoint_accepts_earliest_relevant_rank():
    question = {"id": "q1", "question": "q", "type": "t", "answerable": True, "expected_sources": []}
    row = sample_row()
    row["retrieved"] = [
        {"rank": 1, "chunk_id": "a", "source_path": "x", "similarity": 0.5, "relevant_source": True},
        {"rank": 2, "chunk_id": "b", "source_path": "x", "similarity": 0.4, "relevant_source": True},
    ]
    row["first_relevant_rank"] = 1
    row["reciprocal_rank"] = 1.0
    valid, reason = run_eval.validate_checkpoint(
        {"mode": "x", "top_k": 2, "questions": [row]},
        {"mode": "x", "top_k": 2}, [question],
    )
    assert valid, reason


@pytest.mark.parametrize("mode,hybrid_label,expected", [
    ("vector", None, "vector_v0.0.4_cap2_trial.json"),
    ("keyword", None, "keyword_v0.1.0_cap2_trial.json"),
    ("keyword_or", None, "keyword_or_v0.1.0_cap2_trial.json"),
    ("hybrid", "hybrid_or", "hybrid_hybrid_or_cap2_trial.json"),
])
def test_eval_report_filename_matches_mode_rules(mode, hybrid_label, expected):
    assert run_eval.expected_report_filename(mode, 2, "trial", hybrid_label) == expected


def test_run_eval_sha256_helper_matches_standard_file_digest(tmp_path):
    import hashlib
    path = tmp_path / "fingerprint.bin"
    path.write_bytes(b"phase-one provenance\x00")
    assert run_eval.sha256_file(path) == hashlib.sha256(path.read_bytes()).hexdigest()


def test_checkpoint_write_failure_preserves_existing_checkpoint(tmp_path, monkeypatch):
    path = tmp_path / "checkpoint.json"
    metadata = {"mode": "vector"}
    run_eval.write_checkpoint(path, metadata, [sample_row()])
    original = path.read_bytes()
    temporary = path.with_suffix(path.suffix + ".tmp")
    original_write_text = run_eval.Path.write_text

    def fail_temporary_write(self, *args, **kwargs):
        if self == temporary:
            raise OSError("simulated temporary-file write failure")
        return original_write_text(self, *args, **kwargs)

    monkeypatch.setattr(run_eval.Path, "write_text", fail_temporary_write)
    with pytest.raises(OSError, match="temporary-file write failure"):
        run_eval.write_checkpoint(path, metadata, [sample_row("q2")])

    assert path.read_bytes() == original
    assert not temporary.exists()


def test_checkpoint_replace_failure_preserves_existing_checkpoint(tmp_path, monkeypatch):
    path = tmp_path / "checkpoint.json"
    metadata = {"mode": "vector"}
    run_eval.write_checkpoint(path, metadata, [sample_row()])
    original = path.read_bytes()
    temporary = path.with_suffix(path.suffix + ".tmp")
    original_replace = run_eval.Path.replace

    def fail_temporary_replace(self, target):
        if self == temporary:
            raise OSError("simulated checkpoint replacement failure")
        return original_replace(self, target)

    monkeypatch.setattr(run_eval.Path, "replace", fail_temporary_replace)
    with pytest.raises(OSError, match="checkpoint replacement failure"):
        run_eval.write_checkpoint(path, metadata, [sample_row("q2")])

    assert path.read_bytes() == original
    assert not temporary.exists()


def test_embedding_model_provenance_matches_keyword_and_vector_modes():
    from backend.embedding_client import EmbeddingClient
    assert run_eval.expected_embedding_model("keyword_or") == "none (PostgreSQL simple full-text search)"
    assert run_eval.expected_embedding_model("vector") == EmbeddingClient.MODEL_IDENTIFIER


def test_ablation_schema_collision_fails_without_create():
    class Cursor:
        def execute(self, *args): pass
        def fetchone(self): return (True,)
        def close(self): pass
    class Connection:
        def cursor(self): return Cursor()
        def close(self): pass
    assert run_ablation.schema_exists("abl_1234abcd", lambda: Connection())


def test_create_variant_schema_refuses_collision_before_insert(monkeypatch):
    monkeypatch.setattr(run_ablation, "schema_exists", lambda schema: True)
    with pytest.raises(RuntimeError, match="already exists"):
        run_ablation.create_variant_schema("abl_1234abcd", None, None, "cfg", "corpus")


def test_schema_identity_includes_corpus_fingerprint():
    assert run_ablation.ablation_schema_name("variant", "corpus-a") != run_ablation.ablation_schema_name("variant", "corpus-b")


def test_existing_schema_requires_matching_count_content_and_metadata():
    chunks = [{"chunk_id": "a", "content_hash": "hash-a"}, {"chunk_id": "b", "content_hash": "hash-b"}]

    class Cursor:
        def __init__(self): self.result = None
        def execute(self, query, params=None):
            if "information_schema.tables" in query: self.result = (True,)
            elif "count(*)" in query: self.result = (2,)
            elif "SELECT chunk_id" in query: self.result = [("a", "hash-a"), ("b", "hash-b")]
            else: self.result = ("cfg", "corpus", 2, run_ablation.content_identity(chunks))
        def fetchone(self): return self.result
        def fetchall(self): return self.result
        def close(self): pass
    class Connection:
        def cursor(self): return Cursor()
        def close(self): pass
    matches, reason = run_ablation.schema_matches_variant("abl_1234abcd", chunks, "cfg", "corpus", lambda: Connection())
    assert matches and reason == "matching"


@pytest.mark.parametrize("mismatch", ["count", "content", "metadata"])
def test_existing_schema_rejects_count_content_or_configuration_mismatch(mismatch):
    chunks = [{"chunk_id": "a", "content_hash": "hash-a"}]
    expected_content = run_ablation.content_identity(chunks)
    class Cursor:
        def __init__(self): self.result = None
        def execute(self, query, params=None):
            if "information_schema.tables" in query: self.result = (True,)
            elif "count(*)" in query: self.result = (0 if mismatch == "count" else 1,)
            elif "SELECT chunk_id" in query:
                self.result = [("wrong", "hash-x")] if mismatch == "content" else [("a", "hash-a")]
            else:
                cfg = "wrong-config" if mismatch == "metadata" else "cfg"
                self.result = (cfg, "corpus", 1, expected_content)
        def fetchone(self): return self.result
        def fetchall(self): return self.result
        def close(self): pass
    class Connection:
        def cursor(self): return Cursor()
        def close(self): pass
    matched, _ = run_ablation.schema_matches_variant("abl_1234abcd", chunks, "cfg", "corpus", lambda: Connection())
    assert not matched


def test_incremental_ablation_summary_append(tmp_path):
    path = tmp_path / "runs.jsonl"
    run_ablation.append_completed_run({"label": "first"}, path)
    run_ablation.append_completed_run({"label": "second"}, path)
    assert [json.loads(line)["label"] for line in path.read_text(encoding="utf-8").splitlines()] == ["first", "second"]


def test_ablation_cleanup_only_accepts_exact_ablation_schema():
    for schema in ("public", "other_12345678", "abl_1234567", "abl_1234567z"):
        with pytest.raises(ValueError):
            run_ablation.validate_ablation_schema(schema)


def test_cleanup_requires_confirmation_flag(monkeypatch):
    monkeypatch.setattr("sys.argv", ["run_ablation", "--cleanup-schema", "abl_1234abcd"])
    with pytest.raises(SystemExit):
        run_ablation.main()


@pytest.mark.parametrize("namespace", [
    "abl_1234abcd", "abl_deadbeef", "public", "bench_38ed314c813d561b", "pg_catalog",
    "information_schema", "eih_staging_identity", "abl_1234abcd;DROP SCHEMA public",
])
def test_cleanup_refuses_without_independent_provenance(monkeypatch, namespace):
    monkeypatch.setattr("sys.argv", [
        "run_ablation", "--staging", "--cleanup-schema", namespace, "--confirm-cleanup",
    ])
    monkeypatch.setattr(run_ablation, "get_connection", lambda: pytest.fail("database opened"))
    monkeypatch.setattr(run_ablation, "schema_exists", lambda *_: pytest.fail("inspected target metadata"))
    monkeypatch.setattr(run_ablation, "configure_staging_database", lambda: pytest.fail("configured staging"))
    with pytest.raises(SystemExit) as exc:
        run_ablation.main()
    assert exc.value.code == 2


def test_cleanup_flags_cannot_fall_through_to_legacy_run(monkeypatch):
    monkeypatch.setattr("sys.argv", [
        "run_ablation", "--staging", "--run", "--cleanup-schema", "abl_1234abcd", "--confirm-cleanup",
    ])
    monkeypatch.setattr(run_ablation, "configure_staging_database", lambda: pytest.fail("configured staging"))
    monkeypatch.setattr(run_ablation, "run_one", lambda *_: pytest.fail("started a variant"))
    with pytest.raises(SystemExit) as exc:
        run_ablation.main()
    assert exc.value.code == 2


def test_cleanup_confirmation_without_schema_is_rejected(monkeypatch):
    monkeypatch.setattr("sys.argv", ["run_ablation", "--confirm-cleanup"])
    with pytest.raises(SystemExit):
        run_ablation.main()


def test_expected_report_path_is_exact_and_not_progress_file():
    assert run_ablation.expected_report_name("hybrid", 2, "hybrid_or") == "hybrid_hybrid_or_cap2_hybrid_or.json"
    assert not run_ablation.expected_report_name("vector", 2, "vec").endswith("progress.json")


def test_reuse_requires_exact_complete_report_and_provenance(tmp_path, monkeypatch):
    questions = frozen_questions()
    qpath = tmp_path / "questions.json"
    qpath.write_text(json.dumps(questions), encoding="utf-8")
    monkeypatch.setattr(run_ablation, "QUESTIONS_PATH", qpath)
    root = tmp_path / "results"
    monkeypatch.setattr(run_ablation, "RESULTS_ROOT", root)
    import hashlib
    qsha = hashlib.sha256(qpath.read_bytes()).hexdigest()
    csha = "corpus-fingerprint"
    configsha = "config-fingerprint"
    config = {"per_source_cap": 2, "top_k": 5, "config_sha256": configsha,
              "embedding_model": "model", "corrections_sha256": "corr"}
    report = {
        "metadata": {
            "question_count": 45, "answerable_count": 33, "unanswerable_count": 12,
            "chunk_count": 641, "embedding_model": "model", "created_at_utc": "now",
            "git_commit": "abc", "retrieval_mode": "vector", "corpus_sha256": csha,
            "corrections_sha256": "corr",
            "config": {"mode": "vector", "schema": "abl_1234abcd", "run_label": "trial",
                       "top_k": 5, "max_chunks_per_source": 2,
                       "chunk_config": {"question_sha256": qsha, "corpus_sha256": csha,
                                        "config_sha256": configsha, "embedding_model": "model",
                                        "corrections_sha256": "corr"}},
        },
        "questions": questions,
        "summary": {"answerable": {"count": 33, "hit_at_1": 0.5, "hit_at_5": 0.8, "mrr": 0.6}},
    }
    path = root / "run1" / "trial" / "vector_v0.0.4_cap2_trial.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(report), encoding="utf-8")
    selected, loaded = run_ablation.find_reusable_report("abl_1234abcd", "vector", config,
                                                          "trial", "abc", qsha, csha, "model", "corr")
    assert selected == path
    assert loaded["metadata"]["git_commit"] == "abc"


def test_incomplete_and_mismatched_reports_are_rejected():
    with pytest.raises(ValueError, match="incomplete"):
        run_ablation.validate_report({"metadata": {"question_count": 45}, "questions": []}, mode="vector", config={}, schema="abl_1234abcd", label="x", commit="abc", questions=[{}] * 45)


def test_report_configuration_mismatch_is_rejected():
    questions = frozen_questions()
    report = {
        "metadata": {"question_count": 45, "answerable_count": 33, "unanswerable_count": 12,
                     "chunk_count": 641, "embedding_model": "m", "created_at_utc": "now",
                     "git_commit": "abc", "retrieval_mode": "vector",
                     "config": {"mode": "vector", "schema": "abl_1234abcd",
                                "run_label": "trial", "top_k": 3,
                                "max_chunks_per_source": 2}},
        "questions": questions, "summary": {"answerable": {"count": 33, "hit_at_1": 0, "hit_at_5": 0, "mrr": 0}},
    }
    with pytest.raises(ValueError, match="config.top_k"):
        run_ablation.validate_report(report, mode="vector",
                                     config={"top_k": 5, "per_source_cap": 2},
                                     schema="abl_1234abcd", label="trial", commit="abc",
                                     questions=questions)


def test_phase1_report_validation_cli_accepts_exact_complete_report(tmp_path, monkeypatch, capsys):
    questions = frozen_questions()
    question_path = tmp_path / "questions.json"
    question_path.write_text(json.dumps(questions), encoding="utf-8")
    monkeypatch.setattr(run_ablation, "QUESTIONS_PATH", question_path)
    report = sample_phase1_report(questions)
    report["metadata"].update({"corpus_sha256": "corpus-sha", "corrections_sha256": "corrections-sha"})
    report_path = tmp_path / "vector_v0.0.4_cap2_trial.json"
    report_path.write_text(json.dumps(report), encoding="utf-8")
    monkeypatch.setattr("sys.argv", ["run_ablation", "--validate-report", str(report_path),
                                     "--validate-mode", "vector", "--validate-label", "trial",
                                     "--validate-commit", "commit", "--validate-source-cap", "2",
                                     "--validate-corpus-sha256", "corpus-sha",
                                     "--validate-corrections-sha256", "corrections-sha",
                                     "--validate-embedding-model", "model"])
    run_ablation.main()
    assert "Validated report:" in capsys.readouterr().out


def test_phase1_report_validation_cli_allows_optional_provenance_omission(tmp_path, monkeypatch, capsys):
    questions = frozen_questions()
    question_path = tmp_path / "questions.json"
    question_path.write_text(json.dumps(questions), encoding="utf-8")
    monkeypatch.setattr(run_ablation, "QUESTIONS_PATH", question_path)
    path = tmp_path / "report.json"
    path.write_text(json.dumps(sample_phase1_report(questions)), encoding="utf-8")
    monkeypatch.setattr("sys.argv", ["run_ablation", "--validate-report", str(path),
                                     "--validate-mode", "vector", "--validate-label", "trial",
                                     "--validate-commit", "commit", "--validate-source-cap", "2"])
    run_ablation.main()
    assert "Validated report:" in capsys.readouterr().out


@pytest.mark.parametrize("field,value", [("answerable", False), ("expected_sources", ["wrong/path.md"])])
def test_report_question_labels_must_match_frozen_questions(field, value):
    questions = frozen_questions()
    report = sample_phase1_report(questions)
    report["questions"] = copy.deepcopy(report["questions"])
    report["questions"][0][field] = value
    with pytest.raises(ValueError, match="answerability|expected_sources"):
        run_ablation.validate_report(report, mode="vector", config={"top_k": 10, "per_source_cap": 2},
                                     schema=None, label="trial", commit="commit", questions=questions)


@pytest.mark.parametrize("metric", ["hit_at_1", "hit_at_5", "mrr"])
def test_report_rejects_boolean_metrics(metric):
    questions = frozen_questions()
    report = sample_phase1_report(questions)
    report["summary"]["answerable"][metric] = True
    with pytest.raises(ValueError, match="invalid answerable metrics"):
        run_ablation.validate_report(report, mode="vector", config={"top_k": 10, "per_source_cap": 2},
                                     schema=None, label="trial", commit="commit", questions=questions)


@pytest.mark.parametrize("expected_field,metadata_field,expected_value", [
    ("expected_corpus_sha256", "corpus_sha256", "corpus-sha"),
    ("expected_corrections_sha256", "corrections_sha256", "corrections-sha"),
    ("expected_embedding_model", "embedding_model", "model"),
])
def test_report_validates_supplied_provenance(expected_field, metadata_field, expected_value):
    questions = frozen_questions()
    report = sample_phase1_report(questions)
    report["metadata"].pop(metadata_field)
    with pytest.raises(ValueError, match=f"metadata\\.{metadata_field}"):
        run_ablation.validate_report(report, mode="vector", config={"top_k": 10, "per_source_cap": 2},
                                     schema=None, label="trial", commit="commit", questions=questions,
                                     **{expected_field: expected_value})


@pytest.mark.parametrize("expected_field,expected_value", [
    ("expected_corpus_sha256", "different-corpus"),
    ("expected_corrections_sha256", "different-corrections"),
    ("expected_embedding_model", "different-model"),
])
def test_report_rejects_mismatched_provenance(expected_field, expected_value):
    questions = frozen_questions()
    report = sample_phase1_report(questions)
    with pytest.raises(ValueError, match="metadata\\."):
        run_ablation.validate_report(report, mode="vector", config={"top_k": 10, "per_source_cap": 2},
                                     schema=None, label="trial", commit="commit", questions=questions,
                                     **{expected_field: expected_value})


def test_report_validation_precedes_eval_run_insert(monkeypatch):
    called = []
    monkeypatch.setattr(run_ablation, "store_eval_run", lambda *a: called.append(True))
    with pytest.raises(ValueError):
        run_ablation.validate_then_store({}, {}, mode="vector", schema="abl_1234abcd", label="x", commit="abc", questions=[{}] * 45)
    assert called == []
