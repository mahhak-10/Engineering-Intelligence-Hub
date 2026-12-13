import json
from copy import deepcopy

import pytest

from evaluation import benchmark_reports, run_ablation, run_eval
from evaluation.benchmark_routing import APPROVED_CORPUS, APPROVED_RECIPE, BenchmarkRoute, BenchmarkRoutingError
from evaluation.benchmark_corpus import benchmark_identity


def approved_route():
    return BenchmarkRoute(*benchmark_identity(APPROVED_CORPUS, APPROVED_RECIPE))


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
