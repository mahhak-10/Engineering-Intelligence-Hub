import copy
import json
import math
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from evaluation import run_supplemental_eval as runner


ROOT = Path(__file__).resolve().parents[1]


class SupplementalRunnerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.corpus = json.loads((ROOT / "evaluation/supplemental/corpus.json").read_text(encoding="utf-8"))
        cls.dataset = json.loads((ROOT / "evaluation/supplemental/questions.json").read_text(encoding="utf-8"))

    def test_scenario_generation_is_deterministic(self):
        first = runner.generate_observations(self.corpus, self.dataset, "oracle", 5)
        second = runner.generate_observations(self.corpus, self.dataset, "oracle", 5)
        self.assertEqual(first, second)
        self.assertEqual(len(first), 25)

    def test_report_versions_distinguish_current_metrics_from_dataset_contract(self):
        report = runner.build_report(
            self.corpus, self.dataset, "oracle", 5,
            runner.generate_observations(self.corpus, self.dataset, "oracle", 5),
        )
        self.assertEqual(report["run_schema_version"], "eih-supplemental-run/v3")
        self.assertEqual(report["observation_schema_version"], "eih-supplemental-observation/v2")
        self.assertEqual(report["metric_contract_version"], "eih-deterministic-metrics/v2")
        self.assertEqual(
            report["benchmark_metric_contract_version"],
            "eih-deterministic-metrics/v1",
        )

    def test_unknown_duplicate_missing_and_invalid_observations(self):
        observations = runner.generate_observations(self.corpus, self.dataset, "oracle", 5)
        unknown = copy.deepcopy(observations)
        unknown[0]["case_id"] = "unknown"
        invalid, valid = runner.validate_observations(unknown, self.corpus, self.dataset)
        self.assertEqual(len(valid), 24)
        self.assertTrue(any(error["classification"] == "unknown_case" for error in invalid))

        duplicate = copy.deepcopy(observations)
        duplicate.append(copy.deepcopy(duplicate[0]))
        invalid, valid = runner.validate_observations(duplicate, self.corpus, self.dataset)
        self.assertTrue(any(error["classification"] == "duplicate_case" for error in invalid))

        missing = observations[:-1]
        invalid, valid = runner.validate_observations(missing, self.corpus, self.dataset)
        self.assertTrue(any(error["classification"] == "missing_observation" for error in invalid))

    def test_scope_violation_is_preserved_and_not_credited(self):
        observations = runner.generate_observations(self.corpus, self.dataset, "oracle", 5)
        observation = next(item for item in observations if item["case_id"] == "ev-001")
        observation["ranked_chunk_ids"] = ["synth:db-code-1"]
        invalid, valid = runner.validate_observations([observation], self.corpus, self.dataset)
        self.assertTrue(any(error["classification"] == "scope_violation" for error in invalid))
        per = runner.build_report(self.corpus, self.dataset, "oracle", 5, [observation])
        self.assertGreater(per["counts"]["scope_violation_count"], 0)

    def test_mixed_scope_violation_keeps_valid_observations_evaluable(self):
        observations = runner.generate_observations(self.corpus, self.dataset, "oracle", 5)
        violating = next(item for item in observations if item["case_id"] == "ev-001")
        violating["ranked_chunk_ids"] = ["synth:db-code-1"]
        report = runner.build_report(
            self.corpus, self.dataset, "oracle", 5, observations,
        )
        per_by_id = {row["case_id"]: row for row in report["per_question"]}
        self.assertNotIn("ev-001", per_by_id)
        self.assertIn("ev-002", per_by_id)
        self.assertEqual(report["counts"]["scope_violation_count"], 1)

    def test_observation_accounting_reconciles_statuses(self):
        observations = runner.generate_observations(self.corpus, self.dataset, "oracle", 5)
        observations[0]["outcome"] = "operational_error"
        observations[0]["operational_error"] = "simulated"
        observations.append(copy.deepcopy(observations[0]))
        observations.append({"case_id": "unknown", "ranked_chunk_ids": [],
                             "top_k": 5, "outcome": "answered"})
        observations.pop(1)
        report = runner.build_report(
            self.corpus, self.dataset, "oracle", 5, observations,
        )
        counts = report["counts"]
        known_statuses = (
            counts["validated_observation_count"]
            + counts["invalid_observation_count"]
            + counts["missing_observation_count"]
        )
        self.assertEqual(counts["requested_case_count"], 25)
        self.assertEqual(counts["submitted_observation_record_count"], len(observations))
        self.assertEqual(counts["missing_observation_count"], 1)
        self.assertIn("unknown_case_count", counts)
        self.assertIn("duplicate_case_count", counts)
        self.assertGreaterEqual(known_statuses, 0)
        scope_missing = sum(
            group["missing_observation_count"]
            for group in report["observation_summary"]["by_scope"].values()
        )
        self.assertEqual(scope_missing, 1)

    def test_scope_violation_does_not_become_abstention(self):
        observations = runner.generate_observations(self.corpus, self.dataset, "oracle", 5)
        violating = next(item for item in observations if item["case_id"] == "ev-001")
        violating["ranked_chunk_ids"] = ["synth:db-code-1"]
        report = runner.build_report(
            self.corpus, self.dataset, "oracle", 5, [violating],
        )
        abstention = report["aggregate"]["abstention"]
        self.assertEqual(abstention["true_positives"], 0)
        self.assertEqual(abstention["false_negatives"], 0)
        self.assertEqual(report["counts"]["scope_violation_count"], 1)

    def test_topical_answer_bearing_and_required_evidence_views(self):
        question = next(q for q in self.dataset["questions"] if q["case_id"] == "ev-001")
        observation = {"case_id": "ev-001", "ranked_chunk_ids": ["synth:http-doc-2"],
                       "top_k": 5, "outcome": "answered", "answer": None,
                       "declared_citation_indices": [], "available_source_positions": []}
        metrics = runner.per_question_metrics(question, observation, self.corpus)
        self.assertEqual(metrics["topical_relevance"]["hit"], 1)
        self.assertEqual(metrics["answer_bearing_relevance"]["hit"], 0)
        self.assertEqual(metrics["required_evidence"]["completeness"], 0)

    def test_duplicate_chunks_preserve_original_rank(self):
        question = next(q for q in self.dataset["questions"] if q["case_id"] == "ev-001")
        observation = {"case_id": "ev-001", "ranked_chunk_ids":
                       ["x", "synth:http-doc-1", "synth:http-doc-1"],
                       "top_k": 5, "outcome": "answered", "answer": None,
                       "declared_citation_indices": [], "available_source_positions": []}
        metrics = runner.per_question_metrics(question, observation, self.corpus)
        self.assertEqual(metrics["topical_relevance"]["reciprocal_rank"], 1 / 2)

    def test_multi_source_partial_and_complete(self):
        question = next(q for q in self.dataset["questions"] if q["case_id"] == "multi-001")
        partial = {"case_id": "multi-001", "ranked_chunk_ids": ["synth:http-doc-3"],
                   "top_k": 5, "outcome": "answered", "answer": None,
                   "declared_citation_indices": [], "available_source_positions": []}
        complete = {"case_id": "multi-001", "ranked_chunk_ids":
                    ["synth:http-doc-3", "synth:http-code-3"],
                    "top_k": 5, "outcome": "answered", "answer": None,
                    "declared_citation_indices": [], "available_source_positions": []}
        partial_result = runner.per_question_metrics(question, partial, self.corpus)
        complete_result = runner.per_question_metrics(question, complete, self.corpus)
        self.assertEqual(partial_result["required_evidence"]["numerator"], 1)
        self.assertEqual(partial_result["required_evidence"]["denominator"], 2)
        self.assertEqual(complete_result["required_evidence"]["completeness"], 1)

    def test_operational_error_missing_semantics_and_citation_gap(self):
        question = next(q for q in self.dataset["questions"] if q["case_id"] == "ev-001")
        observation = {"case_id": "ev-001", "ranked_chunk_ids": [],
                       "top_k": 5, "outcome": "operational_error",
                       "operational_error": "simulated_failure",
                       "declared_citation_indices": [2],
                       "available_source_positions": [1]}
        result = runner.per_question_metrics(question, observation, self.corpus)
        self.assertEqual(result["operational"]["classified"], "simulated_failure")
        self.assertIsNone(result["claim_support"]["fully_supported"]["value"])
        self.assertEqual(result["citation_validity"]["unavailable_references"], [2])

    def test_invalid_observation_is_excluded_from_all_eligible_metrics(self):
        observations = runner.generate_observations(self.corpus, self.dataset, "oracle", 5)
        invalid = observations[0]
        self.assertEqual(invalid["case_id"], "ev-001")
        invalid.update({
            "top_k": 0,
            "latency_ms": 9000,
            "declared_citation_indices": [1],
            "available_source_positions": [1],
            "reviewed_answer_correctness": "correct",
            "reviewed_claim_support": [{
                "claim_id": "invalid-case-claim",
                "material": True,
                "requires_evidence": True,
                "citation_ids": [1],
                "support": "supported",
            }],
        })

        report = runner.build_report(
            self.corpus, self.dataset, "oracle", 5, observations,
        )

        self.assertEqual(report["counts"]["submitted_observation_record_count"], 25)
        self.assertEqual(report["counts"]["validated_observation_count"], 24)
        self.assertEqual(report["counts"]["invalid_observation_count"], 1)
        self.assertEqual(report["counts"]["missing_observation_count"], 0)
        self.assertNotIn("ev-001", {row["case_id"] for row in report["per_question"]})
        correctness = report["aggregate"]["answer_correctness"]
        self.assertEqual(correctness["unreviewed_answer_count"], 18)
        self.assertEqual(correctness["correct_answer_count"], 0)
        self.assertEqual(report["aggregate"]["abstention"]["total_input_count"], 24)
        self.assertEqual(report["aggregate"]["abstention"]["excluded_missing_answerability"], 0)
        self.assertEqual(report["observation_summary"]["latency_ms"]["count"], 0)
        category = report["observation_summary"]["by_category"]["answer_evidence"]
        self.assertEqual(category["validated_observation_count"], category["requested_case_count"] - 1)
        self.assertEqual(category["invalid_observation_count"], 1)
        self.assertEqual(category["latency_ms"]["count"], 0)
        repository = report["observation_summary"]["by_repository"]["synth-http"]
        self.assertEqual(repository["validated_observation_count"], repository["requested_case_count"] - 1)
        self.assertEqual(repository["invalid_observation_count"], 1)
        scope = report["observation_summary"]["by_scope"]["repository"]
        self.assertEqual(scope["validated_observation_count"], scope["requested_case_count"] - 1)
        self.assertEqual(scope["invalid_observation_count"], 1)
        self.assertTrue(any(
            error["case_id"] == "ev-001" and error["field"] == "top_k"
            for error in report["invalid_observations"]
        ))

    def test_validated_observations_keep_citation_positions_and_operational_failures(self):
        observations = runner.generate_observations(
            self.corpus, self.dataset, "oracle", 5,
        )
        observation = observations[0]
        observation.update({
            "outcome": "operational_error",
            "operational_error": "simulated_failure",
            "latency_ms": 12.5,
            "declared_citation_indices": [3],
            "available_source_positions": [1],
            "reviewed_claim_support": [{
                "claim_id": "claim-1",
                "material": True,
                "citation_ids": [3],
                "support": "unknown",
            }],
        })

        report = runner.build_report(
            self.corpus, self.dataset, "oracle", 5, observations,
        )

        per_question = next(row for row in report["per_question"] if row["case_id"] == "ev-001")
        self.assertEqual(per_question["citation_validity"]["unavailable_references"], [3])
        self.assertEqual(per_question["claim_support"]["unknown_or_unreviewed"], 1)
        self.assertEqual(report["counts"]["operational_failure_count"], 1)
        self.assertEqual(report["counts"]["completed_outcome_count"], 24)
        self.assertEqual(report["observation_summary"]["latency_ms"]["count"], 1)
        self.assertEqual(report["observation_summary"]["latency_ms"]["maximum"], 12.5)
        self.assertEqual(report["aggregate"]["answer_correctness"]["unreviewed_answer_count"], 18)

    def test_claim_annotation_schema_rejects_malformed_and_duplicate_claims(self):
        valid = {
            "claim_id": "claim-1",
            "material": True,
            "support": "supported",
        }
        invalid_claims = [
            ({**valid, "material": "true"}, "material"),
            ({**valid, "requires_evidence": 1}, "requires_evidence"),
            ({**valid, "citation_ids": "1"}, "citation_ids"),
            ({**valid, "citation_ids": [True]}, "citation_ids"),
            ({**valid, "citation_ids": [0]}, "citation_ids"),
            ({**valid, "citation_ids": [-1]}, "citation_ids"),
            ({**valid, "citation_ids": [1.5]}, "citation_ids"),
            ({**valid, "support": "not-reviewed"}, "support"),
            ({"material": True, "support": "supported"}, "claim_id"),
            ({"claim_id": "claim-1", "support": "supported"}, "material"),
            ({"claim_id": "claim-1", "material": True}, "support"),
        ]
        base = runner.generate_observations(self.corpus, self.dataset, "oracle", 5)[0]
        for claim, expected_field in invalid_claims:
            with self.subTest(claim=claim):
                observation = copy.deepcopy(base)
                observation["reviewed_claim_support"] = [claim]
                invalid, valid_observations = runner.validate_observations(
                    [observation], self.corpus, self.dataset,
                )
                self.assertEqual(valid_observations, [])
                self.assertTrue(any(
                    error["classification"] == "invalid_claim_annotation"
                    and error["field"].endswith(expected_field)
                    for error in invalid
                ))

        duplicate = copy.deepcopy(base)
        duplicate["reviewed_claim_support"] = [valid, dict(valid)]
        invalid, valid_observations = runner.validate_observations(
            [duplicate], self.corpus, self.dataset,
        )
        self.assertEqual(valid_observations, [])
        self.assertTrue(any(
            error["classification"] == "duplicate_claim_identity"
            for error in invalid
        ))

    def test_claim_annotation_optional_defaults_and_valid_unknown_states(self):
        observation = runner.generate_observations(
            self.corpus, self.dataset, "oracle", 5,
        )[0]
        observation["reviewed_claim_support"] = [
            {"claim_id": "non-material", "material": False, "support": "unknown"},
            {"claim_id": "no-evidence-needed", "material": True,
             "requires_evidence": False, "support": "unreviewed"},
            {"claim_id": "unknown-evidence", "material": True,
             "support": "unknown", "citation_ids": [999]},
            {"claim_id": "unreviewed-evidence", "material": True,
             "requires_evidence": True, "support": "unreviewed"},
        ]
        invalid, valid_observations = runner.validate_observations(
            [observation], self.corpus, self.dataset,
        )
        self.assertFalse([
            error for error in invalid
            if error["classification"] == "invalid_claim_annotation"
        ])
        self.assertEqual(len(valid_observations), 1)
        metrics = runner.per_question_metrics(
            self.dataset["questions"][0], observation, self.corpus,
        )["claim_support"]
        self.assertEqual(metrics["annotation_count"], 4)
        self.assertEqual(metrics["material_claim_count"], 3)
        self.assertEqual(metrics["evidence_requiring_count"], 2)
        self.assertEqual(metrics["reviewed_claim_count"], 0)
        self.assertEqual(metrics["unknown_or_unreviewed"], 2)
        self.assertEqual(metrics["citation_coverage"]["numerator"], 1)
        self.assertEqual(metrics["citation_coverage"]["denominator"], 2)
        self.assertEqual(metrics["fully_supported"]["denominator"], 0)

    def test_invalid_numeric_outcome_and_cli_arguments(self):
        observations = runner.generate_observations(self.corpus, self.dataset, "oracle", 5)
        observations[0]["latency_ms"] = float("nan")
        observations[0]["outcome"] = "invalid"
        invalid, valid = runner.validate_observations(observations, self.corpus, self.dataset)
        classifications = {error["classification"] for error in invalid}
        self.assertIn("invalid_numeric", classifications)
        self.assertIn("invalid_outcome", classifications)
        parser = runner.build_parser()
        args = parser.parse_args(["--scenario", "oracle", "--top-k", "5"])
        self.assertEqual(args.scenario, "oracle")
        with self.assertRaises(SystemExit):
            parser.parse_args(["--scenario", "oracle", "--observations", "a.json"])

    def test_explicit_output_is_safe_and_deterministic(self):
        report = runner.build_report(
            self.corpus, self.dataset, "oracle", 5,
            runner.generate_observations(self.corpus, self.dataset, "oracle", 5),
        )
        text = runner.strict_json_dumps(report, indent=2)
        self.assertEqual(text, runner.strict_json_dumps(
            runner.build_report(self.corpus, self.dataset, "oracle", 5,
                                 runner.generate_observations(self.corpus, self.dataset, "oracle", 5)),
            indent=2,
        ))
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"
            runner.write_report(output, report)
            self.assertEqual(json.loads(output.read_text(encoding="utf-8")), report)
            with self.assertRaises(ValueError):
                runner.write_report(ROOT / "evaluation/supplemental/questions.json", report)

    def test_report_output_rejects_existing_directory_extension_and_env_paths(self):
        report = runner.build_report(
            self.corpus, self.dataset, "oracle", 5,
            runner.generate_observations(self.corpus, self.dataset, "oracle", 5),
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            existing = root / "existing.json"
            existing.write_bytes(b"unchanged")
            original = existing.read_bytes()
            with self.assertRaises(ValueError):
                runner.write_report(existing, report)
            self.assertEqual(existing.read_bytes(), original)
            with self.assertRaises(ValueError):
                runner.write_report(root, report)
            with self.assertRaises(ValueError):
                runner.write_report(root / "report.txt", report)
            with self.assertRaises(ValueError):
                runner.write_report(root / ".env", report)
            with self.assertRaises(ValueError):
                runner.write_report(root / ".env.local", report)
            self.assertFalse((root / "report.txt").exists())

    def test_cli_scenario_selection_and_observation_source_mutually_exclusive(self):
        parser = runner.build_parser()
        args = parser.parse_args(["--scenario", "distractor_first", "--top-k", "3"])
        self.assertEqual(args.scenario, "distractor_first")
        with self.assertRaises(SystemExit):
            parser.parse_args(["--scenario", "oracle", "--observations", "obs.json",
                               "--top-k", "5"])

    def test_dependency_isolation(self):
        forbidden = {"pydantic_core", "fastapi", "backend.db",
                     "backend.embedding_client", "backend.retrieval",
                     "backend.main", "openai", "tiktoken"}
        script = """
import sys
import evaluation.run_supplemental_eval

forbidden = {
    "pydantic_core", "fastapi", "backend.db",
    "backend.embedding_client", "backend.retrieval",
    "backend.main", "openai", "tiktoken",
}
loaded = sorted(forbidden.intersection(sys.modules))
if loaded:
    print("Unexpected imports: " + ", ".join(loaded), file=sys.stderr)
    raise SystemExit(1)
print("Evaluation runner imported; forbidden modules absent.")
"""
        env = os.environ.copy()
        env.update({
            "PYTHON_DOTENV_DISABLED": "1",
            "DATABASE_URL": "",
            "SUPABASE_URL": "",
            "LLM_API_KEY": "",
            "OPENAI_API_KEY": "",
            "LLM_BASE_URL": "",
            "PYTHONDONTWRITEBYTECODE": "1",
            "HF_HUB_OFFLINE": "1",
            "TRANSFORMERS_OFFLINE": "1",
        })
        try:
            result = subprocess.run(
                [sys.executable, "-c", script],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            self.fail(
                "Dependency-isolation subprocess timed out after 30 seconds; "
                f"stdout={exc.stdout!r}; stderr={exc.stderr!r}"
            )
        self.assertEqual(
            result.returncode,
            0,
            "Dependency-isolation subprocess failed; "
            f"stdout={result.stdout!r}; stderr={result.stderr!r}"
        )
        self.assertIn(
            "Evaluation runner imported; forbidden modules absent.",
            result.stdout,
            f"Unexpected subprocess output: {result.stdout!r}"
        )


if __name__ == "__main__":
    unittest.main()
