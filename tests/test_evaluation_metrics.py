import json
import math
import sys
import unittest

from evaluation import metrics


class RetrievalMetricTests(unittest.TestCase):
    def test_duplicate_retrieval_and_expected_ids_do_not_inflate_scores(self):
        record = metrics.EvaluationItem(
            question_id="q1",
            answerability=True,
            retrieval_mode="vector",
            top_k=3,
            expected_document_ids=("doc-a", "doc-b"),
            ranked_document_ids=("doc-a", "doc-a", "doc-b"),
        )
        result = metrics.retrieval_metrics(record, level="document", k=3)
        self.assertEqual(result.hit.value, 1.0)
        self.assertEqual(result.precision.numerator, 2)
        self.assertEqual(result.precision.denominator, 3)
        self.assertEqual(result.precision.value, 2 / 3)
        self.assertEqual(result.recall.numerator, 2)
        self.assertEqual(result.recall.denominator, 2)
        self.assertEqual(result.reciprocal_rank.value, 1.0)
        self.assertEqual(result.all_relevant.value, 1.0)

    def test_missing_empty_and_invalid_ground_truth_are_unavailable(self):
        missing = metrics.EvaluationItem(
            question_id="q1", answerability=True, retrieval_mode="vector",
            top_k=5, expected_document_ids=None, ranked_document_ids=("a",),
        )
        empty = metrics.EvaluationItem(
            question_id="q2", answerability=True, retrieval_mode="vector",
            top_k=5, expected_document_ids=(), ranked_document_ids=("a",),
        )
        invalid_k = metrics.EvaluationItem(
            question_id="q3", answerability=True, retrieval_mode="vector",
            top_k=0, expected_document_ids=("a",), ranked_document_ids=("a",),
        )
        self.assertEqual(metrics.retrieval_metrics(missing, "document", 5).hit.reason, "missing_ground_truth")
        self.assertEqual(metrics.retrieval_metrics(empty, "document", 5).hit.reason, "empty_ground_truth")
        self.assertEqual(metrics.retrieval_metrics(invalid_k, "document", 0).hit.reason, "invalid_k")

    def test_duplicate_ranked_positions_preserve_reciprocal_rank_position(self):
        record = metrics.EvaluationItem(
            question_id="q1", answerability=True, retrieval_mode="vector",
            top_k=4, expected_document_ids=("a",),
            ranked_document_ids=("x", "a", "a", "a"),
        )
        result = metrics.retrieval_metrics(record, "document", 4)
        self.assertEqual(result.reciprocal_rank.value, 1 / 2)

    def test_ndcg_is_unavailable_without_grades_and_uses_deduplicated_ids(self):
        record = metrics.EvaluationItem(
            question_id="q1", answerability=True, retrieval_mode="vector",
            top_k=3, expected_chunk_ids=("a", "b"),
            ranked_chunk_ids=("a", "a", "b"),
            relevance_grades={"a": 2, "b": 1},
        )
        result = metrics.retrieval_metrics(record, "chunk", 3)
        self.assertIsNotNone(result.ndcg.value)
        missing = metrics.EvaluationItem(
            question_id="q2", answerability=True, retrieval_mode="vector",
            top_k=3, expected_chunk_ids=("a",),
            ranked_chunk_ids=("a",), relevance_grades=None,
        )
        self.assertEqual(metrics.retrieval_metrics(missing, "chunk", 3).ndcg.reason, "missing_relevance_grades")

    def test_grade_one_is_topical_but_not_answer_bearing(self):
        record = metrics.EvaluationItem(
            question_id="q1", answerability=True, retrieval_mode="vector",
            top_k=5, expected_chunk_ids=("chunk-background",),
            ranked_chunk_ids=("chunk-background",),
            relevance_grades={"chunk-background": 1},
        )
        topical = metrics.graded_retrieval_metrics(record, "chunk", 5, 1)
        answer_bearing = metrics.graded_retrieval_metrics(record, "chunk", 5, 2)
        self.assertEqual(topical.hit.value, 1.0)
        self.assertEqual(answer_bearing.hit.value, 0.0)


class CitationAndClaimTests(unittest.TestCase):
    def test_citation_metadata_is_structurally_classified(self):
        result = metrics.citation_validity([1, 2, 3], [1, 3, 4])
        self.assertEqual(result.valid_unique_references, [1, 3])
        self.assertEqual(result.unavailable_references, [2])
        self.assertEqual(result.duplicate_references, 0)
        self.assertEqual(result.invalid_references, 1)
        self.assertEqual(result.structural_validity.value, 2 / 3)

    def test_citation_malformed_empty_and_missing_are_distinct(self):
        empty = metrics.citation_validity([], [1, 2])
        malformed = metrics.citation_validity([1, True, 0, -2, 2.5], [1, 2])
        missing = metrics.citation_validity(None, [1, 2])
        self.assertEqual(empty.metadata_status, "empty")
        self.assertEqual(empty.structural_validity.reason, "zero_denominator")
        self.assertEqual(malformed.metadata_status, "malformed")
        self.assertEqual(malformed.malformed_references, 4)
        self.assertEqual(missing.metadata_status, "missing")

    def test_claim_support_requires_explicit_annotations(self):
        claims = [
            metrics.ClaimAnnotation("c1", True, (1,), "supported"),
            metrics.ClaimAnnotation("c2", True, (2,), "partially_supported"),
            metrics.ClaimAnnotation("c3", True, (), "unsupported"),
            metrics.ClaimAnnotation("c4", False, (), "unknown"),
            metrics.ClaimAnnotation("c5", True, (), "unknown"),
        ]
        result = metrics.claim_support(claims)
        self.assertEqual(result.annotation_count, 5)
        self.assertEqual(result.material_claim_count, 4)
        self.assertEqual(result.evidence_requiring_count, 4)
        self.assertEqual(result.reviewed_claim_count, 3)
        self.assertEqual(result.citation_coverage.numerator, 2)
        self.assertEqual(result.citation_coverage.denominator, 4)
        self.assertEqual(result.fully_supported.value, 1 / 3)
        self.assertEqual(result.fully_supported.denominator, 3)
        self.assertEqual(result.partially_supported.numerator, 1)
        self.assertEqual(result.partially_supported.denominator, 3)
        self.assertEqual(result.unsupported.value, 1 / 3)
        self.assertEqual(result.unsupported.denominator, 3)
        self.assertEqual(result.unknown_or_unreviewed_count, 1)

    def test_missing_claim_annotations_are_unavailable(self):
        result = metrics.claim_support(None)
        self.assertEqual(result.coverage_reason, "missing_semantic_annotations")
        self.assertIsNone(result.fully_supported.value)

    def test_claim_requires_evidence_is_distinct_from_material_claim(self):
        claims = [
            metrics.ClaimAnnotation("c1", True, (1,), "supported", requires_evidence=True),
            metrics.ClaimAnnotation("c2", True, (), "unknown", requires_evidence=False),
        ]
        result = metrics.claim_support(claims)
        self.assertEqual(result.material_claim_count, 2)
        self.assertEqual(result.evidence_requiring_count, 1)
        self.assertEqual(result.reviewed_claim_count, 1)
        self.assertEqual(result.citation_coverage.numerator, 1)


class AbstentionAndCorrectnessTests(unittest.TestCase):
    def test_abstention_confusion_matrix_and_operational_exclusion(self):
        items = [
            metrics.EvaluationItem(question_id="u1", answerability=False, retrieval_mode="vector",
                                   top_k=5, outcome="abstain"),
            metrics.EvaluationItem(question_id="u2", answerability=False, retrieval_mode="vector",
                                   top_k=5, outcome="answer"),
            metrics.EvaluationItem(question_id="a1", answerability=True, retrieval_mode="vector",
                                   top_k=5, outcome="answer"),
            metrics.EvaluationItem(question_id="a2", answerability=True, retrieval_mode="vector",
                                   top_k=5, outcome="abstain"),
            metrics.EvaluationItem(question_id="e1", answerability=None, retrieval_mode="vector",
                                   top_k=5, outcome="operational_error"),
        ]
        result = metrics.abstention_metrics(items)
        self.assertEqual((result.true_positives, result.false_negatives), (1, 1))
        self.assertEqual((result.false_positives, result.true_negatives), (1, 1))
        self.assertEqual(result.operational_failures, 1)
        self.assertEqual(result.abstention_precision.value, 0.5)
        self.assertEqual(result.abstention_recall.value, 0.5)
        self.assertEqual(result.abstention_f1.value, 0.5)
        self.assertEqual(result.answerable_question_coverage.value, 0.5)

    def test_answer_correctness_is_separate_from_answer_coverage(self):
        items = [
            metrics.EvaluationItem("a1", True, "vector", 5, outcome="answer", reviewed_answer_label="correct"),
            metrics.EvaluationItem("a2", True, "vector", 5, outcome="answer", reviewed_answer_label="partially_correct"),
            metrics.EvaluationItem("u1", False, "vector", 5, outcome="abstain", reviewed_answer_label="unreviewed"),
            metrics.EvaluationItem("e1", None, "vector", 5, outcome="operational_error"),
        ]
        result = metrics.answer_correctness_metrics(items)
        self.assertEqual(result.reviewed_answer_count, 2)
        self.assertEqual(result.correct_answer_count, 1)
        self.assertEqual(result.partially_correct_answer_count, 1)
        self.assertEqual(result.correctness_among_reviewed.value, 0.5)
        self.assertEqual(result.review_coverage.numerator, 2)


class ScopeMetadataAndReportTests(unittest.TestCase):
    def test_scope_can_distinguish_unfiltered_and_scoped_answerability(self):
        unfiltered = metrics.Scope("unfiltered")
        scoped = metrics.Scope("repository", repository="org/repo")
        unfiltered_item = metrics.EvaluationItem("q1", True, "vector", 5, scope=unfiltered)
        scoped_item = metrics.EvaluationItem("q1", False, "vector", 5, scope=scoped)
        self.assertTrue(unfiltered_item.answerability)
        self.assertFalse(scoped_item.answerability)

    def test_synthetic_report_is_deterministic_and_strict_json(self):
        report = metrics.synthetic_report()
        first = json.dumps(report, indent=2, allow_nan=False)
        second = json.dumps(metrics.synthetic_report(), indent=2, allow_nan=False)
        self.assertEqual(first, second)

    def test_strict_json_rejects_nonfinite_numbers(self):
        with self.assertRaises(ValueError):
            metrics.strict_json_dumps({"bad": float("nan")})
        with self.assertRaises(ValueError):
            metrics.strict_json_dumps({"bad": math.inf})


class AggregateAndMacroTests(unittest.TestCase):
    def test_empty_and_duplicate_question_ids_are_reported(self):
        empty = metrics.aggregate_retrieval([], "document", 5)
        items = [
            metrics.EvaluationItem("dup", True, "vector", 5, expected_document_ids=("a",), ranked_document_ids=("a",)),
            metrics.EvaluationItem("dup", True, "vector", 5, expected_document_ids=("a",), ranked_document_ids=("x",)),
        ]
        aggregate = metrics.aggregate_retrieval(items, "document", 5)
        self.assertEqual(empty.total_input_count, 0)
        self.assertEqual(aggregate.duplicate_question_ids, ["dup"])


if __name__ == "__main__":
    unittest.main()
