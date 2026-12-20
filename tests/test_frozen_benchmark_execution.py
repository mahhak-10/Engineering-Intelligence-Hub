import json
import hashlib
import os
from copy import deepcopy
from pathlib import Path

import pytest

from evaluation import benchmark_reports, review_isolated_baseline, run_ablation, run_eval
from evaluation.benchmark_routing import APPROVED_CORPUS, APPROVED_RECIPE, BenchmarkRoute, BenchmarkRoutingError
from evaluation.benchmark_corpus import benchmark_identity


def approved_route():
    return BenchmarkRoute(*benchmark_identity(APPROVED_CORPUS, APPROVED_RECIPE))


@pytest.mark.parametrize(("working_bytes", "failure", "reason"), [
    (b"token\n", RuntimeError, "synthetic builder failure"),
    (b"token\r\n", RuntimeError, "synthetic builder failure"),
    (b"other\r\n", BenchmarkRoutingError, "SHA-256 differs"),
])
def test_chunk_tokenizer_cache_pins_lf_without_changing_checkout(
    tmp_path, monkeypatch, working_bytes, failure, reason,
):
    monkeypatch.setattr(run_ablation, "ROOT", tmp_path)
    monkeypatch.setattr(run_ablation, "CHUNK_TOKENIZER_SHA256", hashlib.sha256(b"token\n").hexdigest())
    monkeypatch.delenv("TIKTOKEN_CACHE_DIR", raising=False)
    monkeypatch.delenv("DATA_GYM_CACHE_DIR", raising=False)
    source = tmp_path / "data" / "tokenizers" / run_ablation.CHUNK_TOKENIZER_CACHE_KEY
    source.parent.mkdir(parents=True)
    source.write_bytes(working_bytes)
    with pytest.raises(failure, match=reason):
        with run_ablation.verified_chunk_tokenizer_cache(tmp_path):
            assert (Path(os.environ["TIKTOKEN_CACHE_DIR"]) / source.name).read_bytes() == b"token\n"
            raise RuntimeError("synthetic builder failure")
    assert "TIKTOKEN_CACHE_DIR" not in os.environ
    assert source.read_bytes() == working_bytes


def test_frozen_ablation_plan_binds_all_18_namespaces(monkeypatch):
    route = approved_route()
    validated = []
    monkeypatch.setattr(run_ablation, "validate_local_benchmark", validated.append)
    monkeypatch.setattr(run_ablation, "git_code_version", lambda: "a" * 40)
    plans = run_ablation.plan_frozen_variants(route, "hybrid", "keyword", "or")
    assert validated == [run_ablation.ROOT]
    assert len(plans) == len({plan["schema"] for plan in plans}) == 18
    for plan in plans:
        assert run_ablation.validate_ablation_schema(plan["schema"]) == plan["schema"]
        assert plan["baseline"]["publication_sha256"] == route.publication_sha256
        assert plan["embedding_recipe_sha256"] == APPROVED_RECIPE
        assert len(plan["variant_sha256"]) == 64
    by_name = {plan["label"]: plan for plan in plans}
    assert by_name["header_off"]["chunking_recipe"]["header_prefix"] is False
    assert by_name["chunk_size_500"]["chunking_recipe"]["header_prefix"] is True
    assert by_name["keyword_only"]["mode"] == "keyword"


@pytest.mark.parametrize("switches", [[], ["--run"], ["--cleanup-schema", "abl_00000000"]])
def test_baseline_probes_only_print_read_only_matrix(monkeypatch, capsys, switches):
    monkeypatch.setattr("sys.argv", [
        "run_ablation", "--isolated-evaluation", "--frozen-benchmark", "--dry-run",
        "--publication-sha256", approved_route().publication_sha256, "--baseline-probes", *switches,
    ])
    monkeypatch.setattr(run_ablation, "validate_local_benchmark", lambda root: None)
    monkeypatch.setattr(run_ablation, "get_connection", lambda: pytest.fail("opened database"))
    if switches:
        with pytest.raises(SystemExit) as exc:
            run_ablation.main()
        assert exc.value.code == 2
    else:
        run_ablation.main()
        probes = json.loads(capsys.readouterr().out)
        assert len({probe["label"] for probe in probes}) == 7
        assert len({(p["mode"], p["top_k"], p["source_cap"]) for p in probes}) == 7
        assert all(probe["label"].startswith("baseline_") for probe in probes)


def test_manual_packets_separate_reference_answers_and_verify_provenance():
    chunk = dict(
        source_path="knowledge_base/test.md", repo="test", doc_type="doc", heading_path=None,
        symbol=None, start_line=5, end_line=6, text="review evidence",
    )
    hit = {**chunk, "rank": 1, "chunk_id": "fixture"}
    row = dict(
        id="q001", question="A question", answerable=True, expected_sources=[chunk["source_path"]],
        reference_answer="reference only", retrieved=[hit],
    )
    prompts, rubric = review_isolated_baseline.manual_packets([row], {"fixture": chunk})
    assert prompts[0]["passages"][0]["citation"] == 1
    assert prompts[0]["passages"][0]["text"] == chunk["text"]
    assert set(prompts[0]) == {"id", "question", "passages", "answer", "abstain"}
    assert rubric[0]["reference_answer"] == "reference only"
    hit["start_line"] = 7
    with pytest.raises(ValueError, match="does not match"):
        review_isolated_baseline.manual_packets([row], {"fixture": chunk})


@pytest.mark.parametrize("problem", [None, "unlisted", "missing", "digest", "duplicate", "too_long"])
def test_variant_content_evidence_checks_membership_and_content(problem):
    docs = [{"path": f"knowledge_base/{name}.md", "repo": "fixture", "type": "doc"} for name in ("a", "b")]
    rows = []
    for doc in docs:
        text = "synthetic chunk"
        chunk_id = hashlib.sha256(f"{doc['path']}|1|{text}".encode()).hexdigest()
        rows.append({
            "chunk_id": chunk_id, "content_hash": chunk_id, "source_path": doc["path"],
            "repo": "fixture", "doc_type": "doc", "heading_path": None, "symbol": None,
            "start_line": 1, "end_line": 1, "text": text, "token_count": 2,
        })
    if problem == "unlisted":
        rows[0]["source_path"] = "knowledge_base/other.md"
    elif problem == "missing":
        rows.pop()
    elif problem == "digest":
        rows[0]["text"] = "changed text"
    elif problem == "duplicate":
        rows.append(rows[0].copy())
    elif problem == "too_long":
        rows[0]["token_count"] = 4
    if problem:
        with pytest.raises(BenchmarkRoutingError):
            run_ablation.variant_content_evidence(docs, rows, 3)
    else:
        evidence = run_ablation.variant_content_evidence(docs, rows, 3)
        assert evidence["chunk_count"] == evidence["document_count"] == 2
        assert len(evidence["membership_sha256"]) == 64
        assert run_ablation.variant_content_evidence(docs, rows[::-1], 3) == evidence


@pytest.mark.parametrize("args", [
    ["--run"], ["--cleanup-schema", "abl_00000000", "--confirm-cleanup"],
    ["--cleanup-schema", "public", "--confirm-cleanup"],
])
def test_frozen_ablation_mutation_never_reaches_legacy_code(monkeypatch, args):
    monkeypatch.setattr("sys.argv", [
        "run_ablation", "--staging", "--frozen-benchmark",
        "--publication-sha256", approved_route().publication_sha256, *args,
    ])
    monkeypatch.setattr(run_ablation, "configure_staging_database", lambda: pytest.fail("configured staging"))
    monkeypatch.setattr(run_ablation, "get_connection", lambda: pytest.fail("opened database"))
    with pytest.raises(SystemExit) as exc:
        run_ablation.main()
    assert exc.value.code == 2


def test_frozen_progress_accepts_only_valid_unambiguous_prefix(tmp_path):
    q1 = {"id": "q1", "question": "One", "type": "test", "answerable": False}
    q2 = {**q1, "id": "q2", "question": "Two"}
    row = run_eval.score_question(q1, [], 0.0)
    out = tmp_path / ".progress.json"
    identity = {"benchmark": approved_route().provenance("keyword"), "top_k": 1}
    run_eval.write_checkpoint(out, identity, [row])
    loader = benchmark_reports.load_frozen_progress
    assert loader(out, identity, [q1, q2], {}, run_eval.validate_checkpoint) == [row]
    with pytest.raises(BenchmarkRoutingError, match="incompatible"):
        loader(out, {**identity, "top_k": 2}, [q1, q2], {}, run_eval.validate_checkpoint)
    for invalid in ([row, row], [None], [{**row, "retrieved": [None]}]):
        run_eval.write_checkpoint(out, identity, invalid)
        with pytest.raises(BenchmarkRoutingError, match="malformed"):
            loader(out, identity, [q1, q2], {}, run_eval.validate_checkpoint)


def report(mode):
    route = approved_route()
    baseline = route.provenance(mode)
    execution = {
        "benchmark": baseline, "schema": route.schema, "mode": mode, "git_commit": "a" * 40,
        "question_sha256": "b" * 64, "corpus_sha256": "c" * 64, "report_format_version": 1,
        "top_k": 5, "llm_model": "synthetic",
    }
    return {
        "metadata": {**execution, "execution": execution},
        "questions": [{"id": f"q{i}"} for i in range(45)],
    }


def test_comparison_only_allows_declared_differences():
    left, right = report("vector"), report("keyword")
    benchmark_reports.validate_report_comparison([left, right], experimental_fields=["mode"])
    with pytest.raises(BenchmarkRoutingError, match="incompatible execution"):
        benchmark_reports.validate_report_comparison([left, right])
    copy = deepcopy(right)
    copy["metadata"]["execution"]["llm_model"] = "different"
    with pytest.raises(BenchmarkRoutingError, match="incompatible execution"):
        benchmark_reports.validate_report_comparison([left, copy], experimental_fields=["mode"])
    right["metadata"]["benchmark"]["publication_sha256"] = "0" * 64
    with pytest.raises(BenchmarkRoutingError, match="not approved"):
        benchmark_reports.validate_report_comparison([left, right], experimental_fields=["mode"])


def test_comparison_rejects_duplicate_and_legacy_reports():
    left = report("keyword")
    right = deepcopy(left)
    right["questions"][-1] = right["questions"][0]
    with pytest.raises(BenchmarkRoutingError, match="IDs are invalid"):
        benchmark_reports.validate_report_comparison([left, right])
    with pytest.raises(BenchmarkRoutingError, match="legacy"):
        benchmark_reports.validate_report_comparison([left, {"metadata": {}}])


def test_atomic_report_replaces_contents_without_leaving_temp_file(tmp_path):
    path = tmp_path / "report.json"
    benchmark_reports.atomic_write(path, json.dumps({"version": 1}))
    benchmark_reports.atomic_write(path, json.dumps({"version": 2}))
    assert json.loads(path.read_text()) == {"version": 2}
    assert list(tmp_path.iterdir()) == [path]
