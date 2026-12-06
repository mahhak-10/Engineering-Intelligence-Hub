import copy
import json
import unittest
from pathlib import Path

from evaluation.metrics import (
    ClaimAnnotation,
    EvaluationItem,
    abstention_metrics,
    citation_validity,
    claim_support,
    retrieval_metrics,
    strict_json_dumps,
)
from evaluation.supplemental.validate import validate_benchmark


ROOT = Path(__file__).resolve().parents[1]
CORPUS_PATH = ROOT / "evaluation" / "supplemental" / "corpus.json"
QUESTIONS_PATH = ROOT / "evaluation" / "supplemental" / "questions.json"


class SupplementalBenchmarkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.corpus = json.loads(CORPUS_PATH.read_text(encoding="utf-8"))
        cls.questions = json.loads(QUESTIONS_PATH.read_text(encoding="utf-8"))

    def test_valid_corpus_and_benchmark(self):
        errors = validate_benchmark(self.corpus, self.questions)
        self.assertEqual(errors, [])

    def test_duplicate_chunk_ids_are_rejected(self):
        corpus = copy.deepcopy(self.corpus)
        corpus["chunks"][1]["chunk_id"] = corpus["chunks"][0]["chunk_id"]
        errors = validate_benchmark(corpus, self.questions)
        self.assertTrue(any("duplicate chunk_id" in error for error in errors))

    def test_duplicate_case_ids_are_rejected(self):
        questions = copy.deepcopy(self.questions)
        questions["questions"][1]["case_id"] = questions["questions"][0]["case_id"]
        errors = validate_benchmark(self.corpus, questions)
        self.assertTrue(any("duplicate case_id" in error for error in errors))

    def test_missing_referenced_chunk_is_rejected(self):
        questions = copy.deepcopy(self.questions)
        questions["questions"][0]["expected_answer_chunks"] = ["synth:no-such-chunk"]
        errors = validate_benchmark(self.corpus, questions)
        self.assertTrue(any("unknown chunk" in error for error in errors))

    def test_invalid_relevance_grade_is_rejected(self):
        questions = copy.deepcopy(self.questions)
        question = questions["questions"][0]
        chunk_id = question["relevance_grades"][0]["chunk_id"]
        question["relevance_grades"][0]["grade"] = 4
        errors = validate_benchmark(self.corpus, questions)
        self.assertTrue(any("relevance grade" in error and chunk_id in error for error in errors))

    def test_invalid_document_type_is_rejected(self):
        corpus = copy.deepcopy(self.corpus)
        corpus["chunks"][0]["document_type"] = "presentation"
        errors = validate_benchmark(corpus, self.questions)
        self.assertTrue(any("invalid document_type" in error for error in errors))

    def test_evidence_outside_scope_is_rejected(self):
        questions = copy.deepcopy(self.questions)
        question = questions["questions"][0]
        question["scope"] = {"kind": "repository", "repository": "synthetic/unrelated"}
        errors = validate_benchmark(self.corpus, questions)
        self.assertTrue(any("reference evidence outside scope" in error for error in errors))

    def test_combined_filter_requires_all_fields(self):
        questions = copy.deepcopy(self.questions)
        question = questions["questions"][0]
        question["scope"] = {
            "kind": "combined",
            "repository": "synth-http",
            "document_type": "doc",
            "source_path": "docs/retries.md",
        }
        errors = validate_benchmark(self.corpus, questions)
        self.assertFalse(any("scope" in error and "invalid" in error for error in errors))

    def test_same_question_can_have_distinct_valid_scopes(self):
        questions = copy.deepcopy(self.questions)
        pair = [q for q in questions["questions"] if q["case_id"].startswith("scope-")]
        self.assertGreaterEqual(len(pair), 2)
        self.assertTrue(any(q["answerable"] for q in pair))
        self.assertTrue(any(not q["answerable"] for q in pair))

    def test_standalone_document_type_scope_is_valid(self):
        cases = [q for q in self.questions["questions"]
                 if q["scope"]["kind"] == "document_type"]
        self.assertEqual(len(cases), 1)
        self.assertEqual(cases[0]["scope"]["document_type"], "doc")

    def test_missing_reference_answer_and_abstention_rationale_are_rejected(self):
        questions = copy.deepcopy(self.questions)
        answerable = next(q for q in questions["questions"] if q["answerable"])
        answerable.pop("reference_answer", None)
        unanswerable = next(q for q in questions["questions"] if not q["answerable"])
        unanswerable.pop("abstention_rationale", None)
        errors = validate_benchmark(self.corpus, questions)
        self.assertTrue(any("missing reference_answer" in error for error in errors))
        self.assertTrue(any("missing abstention_rationale" in error for error in errors))

    def test_invalid_claim_mapping_is_rejected(self):
        questions = copy.deepcopy(self.questions)
        question = next(q for q in questions["questions"] if q["answerable"])
        question["claims"][0]["evidence_chunk_ids"] = ["synth:no-such-chunk"]
        errors = validate_benchmark(self.corpus, questions)
        self.assertTrue(any("claim evidence chunk" in error for error in errors))

    def test_same_filename_across_repositories_is_preserved(self):
        repos = {chunk["repository"] for chunk in self.corpus["chunks"]
                 if chunk["source_path"].endswith("client.py")}
        self.assertGreaterEqual(len(repos), 2)

    def test_unknown_is_not_the_same_as_irrelevant(self):
        questions = copy.deepcopy(self.questions)
        question = next(q for q in questions["questions"] if q["case_id"].startswith("mislead"))
        unknown = next((claim for claim in question["claims"]
                        if claim["support"] == "unknown"), None)
        irrelevant = [grade["grade"] for grade in question["relevance_grades"] if grade["grade"] == 0]
        self.assertTrue(unknown is not None)
        self.assertTrue(irrelevant)

    def test_loading_is_deterministic_and_strict_json(self):
        first = json.dumps(self.corpus, sort_keys=True, allow_nan=False)
        second = json.dumps(json.loads(CORPUS_PATH.read_text(encoding="utf-8")),
                            sort_keys=True, allow_nan=False)
        strict_json_dumps(self.questions, sort_keys=True)
        self.assertEqual(first, second)

    def test_correct_document_wrong_chunk_and_correct_chunk(self):
        wrong_chunk = EvaluationItem(
            "ev-001", True, "synthetic", 5,
            expected_document_ids=("synth-http|docs/session.md",),
            expected_chunk_ids=("synth:http-doc-1",),
            ranked_document_ids=("synth-http|docs/session.md",),
            ranked_chunk_ids=("synth:http-doc-2",),
        )
        document = retrieval_metrics(wrong_chunk, "document", 5)
        chunk = retrieval_metrics(wrong_chunk, "chunk", 5)
        self.assertEqual(document.hit.value, 1.0)
        self.assertEqual(chunk.hit.value, 0.0)

        correct = EvaluationItem(
            "ev-001", True, "synthetic", 5,
            expected_document_ids=("synth-http|docs/session.md",),
            expected_chunk_ids=("synth:http-doc-1",),
            ranked_document_ids=("synth-http|docs/session.md",),
            ranked_chunk_ids=("synth:http-doc-1",),
        )
        self.assertEqual(retrieval_metrics(correct, "chunk", 5).hit.value, 1.0)

    def test_duplicate_chunks_and_required_evidence_metrics(self):
        duplicate = EvaluationItem(
            "ev-003", True, "synthetic", 3,
            expected_chunk_ids=("synth:http-code-1",),
            ranked_chunk_ids=("synth:http-code-1", "synth:http-code-1", "x"),
        )
        result = retrieval_metrics(duplicate, "chunk", 3)
        self.assertEqual(result.hit.value, 1.0)
        self.assertEqual(result.precision.value, 1 / 3)
        self.assertEqual(result.reciprocal_rank.value, 1.0)

        one_of_two = EvaluationItem(
            "multi-001", True, "synthetic", 5,
            expected_chunk_ids=("synth:http-doc-3", "synth:http-code-3"),
            ranked_chunk_ids=("synth:http-doc-3",),
        )
        both = EvaluationItem(
            "multi-001", True, "synthetic", 5,
            expected_chunk_ids=("synth:http-doc-3", "synth:http-code-3"),
            ranked_chunk_ids=("synth:http-doc-3", "synth:http-code-3"),
        )
        self.assertEqual(retrieval_metrics(one_of_two, "chunk", 5).recall.value, 1 / 2)
        self.assertEqual(retrieval_metrics(one_of_two, "chunk", 5).all_relevant.value, 0.0)
        self.assertEqual(retrieval_metrics(both, "chunk", 5).recall.value, 1.0)
        self.assertEqual(retrieval_metrics(both, "chunk", 5).all_relevant.value, 1.0)

    def test_scope_abstention_and_operational_failure_are_separate(self):
        items = [
            EvaluationItem("scope-001", True, "synthetic", 5, outcome="answer"),
            EvaluationItem("scope-002", False, "synthetic", 5, outcome="abstain"),
            EvaluationItem("ua-001", False, "synthetic", 5, outcome="answer"),
            EvaluationItem("e-001", None, "synthetic", 5, outcome="operational_error"),
        ]
        result = abstention_metrics(items)
        self.assertEqual((result.true_positives, result.false_negatives), (1, 1))
        self.assertEqual((result.true_negatives, result.false_positives), (1, 0))
        self.assertEqual(result.operational_failures, 1)

    def test_valid_citation_is_not_claim_support(self):
        citation = citation_validity([1], [1])
        support = claim_support([
            ClaimAnnotation("claim", True, (), "unsupported", requires_evidence=True),
        ])
        self.assertEqual(citation.structural_validity.value, 1.0)
        self.assertEqual(support.citation_coverage.value, 0.0)
        self.assertEqual(support.unsupported.value, 1.0)


if __name__ == "__main__":
    unittest.main()
