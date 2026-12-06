"""Deterministic, provider-independent evaluation metrics for EIH.

This module is intentionally independent of application startup, database,
provider SDKs, embedding models, and environment variables.
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Iterable, Mapping, Optional, Sequence


SCHEMA_VERSION = "eih-evaluation-input/v1"
METRIC_CONTRACT_VERSION = "eih-deterministic-metrics/v2"


class AnswerLabel(str, Enum):
    CORRECT = "correct"
    PARTIALLY_CORRECT = "partially_correct"
    INCORRECT = "incorrect"
    UNREVIEWED = "unreviewed"


class ClaimSupport(str, Enum):
    SUPPORTED = "supported"
    PARTIALLY_SUPPORTED = "partially_supported"
    UNSUPPORTED = "unsupported"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class MetricResult:
    value: Optional[float]
    numerator: Optional[int] = None
    denominator: Optional[int] = None
    eligible_count: Optional[int] = None
    excluded_count: Optional[int] = None
    reason: Optional[str] = None


@dataclass(frozen=True)
class Scope:
    kind: str
    repository: Optional[str] = None
    document_type: Optional[str] = None
    source_path: Optional[str] = None


@dataclass(frozen=True)
class ClaimAnnotation:
    claim_id: str
    material: bool
    citation_ids: Optional[tuple[int, ...]]
    support: str
    requires_evidence: bool = True


@dataclass(frozen=True)
class EvaluationItem:
    question_id: str
    answerability: Optional[bool] = None
    retrieval_mode: str = "unspecified"
    top_k: Optional[int] = None
    expected_document_ids: Optional[tuple[str, ...] | list[str]] = None
    expected_chunk_ids: Optional[tuple[str, ...] | list[str]] = None
    ranked_document_ids: Optional[tuple[str, ...] | list[str]] = None
    ranked_chunk_ids: Optional[tuple[str, ...] | list[str]] = None
    relevance_grades: Optional[Mapping[str, int]] = None
    outcome: Optional[str] = None
    citation_indices: Optional[tuple[int, ...] | list[int]] = None
    available_source_positions: Optional[tuple[int, ...] | list[int]] = None
    reviewed_answer_label: Optional[str] = None
    claim_annotations: Optional[tuple[ClaimAnnotation, ...] | list[ClaimAnnotation]] = None
    research_scope: Optional[Scope] = None
    scope: Optional[Scope] = None
    latency_ms: Optional[float] = None
    operational_error: Optional[str] = None


@dataclass(frozen=True)
class ReproductionMetadata:
    schema_version: str = SCHEMA_VERSION
    metric_contract_version: str = METRIC_CONTRACT_VERSION
    dataset_sha256: Optional[str] = None
    corpus_fingerprint: Optional[str] = None
    retrieval_configuration: Optional[dict] = None
    embedding_model_identifier: Optional[str] = None
    generation_model_identifier: Optional[str] = None
    judge_identifier: Optional[str] = None
    code_revision: Optional[str] = None
    dirty_worktree_indicator: Optional[bool] = None
    run_timestamp_supplied_by_caller: Optional[str] = None


@dataclass(frozen=True)
class RetrievalQuestionMetrics:
    hit: MetricResult
    precision: MetricResult
    recall: MetricResult
    reciprocal_rank: MetricResult
    all_relevant: MetricResult
    ndcg: MetricResult


def _valid_identity(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _unique_valid_ids(values: Optional[Sequence[str]]) -> tuple[list[str], str]:
    if values is None:
        return [], "missing_ground_truth"
    if not isinstance(values, (list, tuple)):
        return [], "invalid_ground_truth"
    if not values:
        return [], "empty_ground_truth"
    if any(not _valid_identity(value) for value in values):
        return [], "invalid_identities"
    return list(dict.fromkeys(values)), ""


def _ranked_ids(values: Optional[Sequence[str]]) -> tuple[list[str], str]:
    if values is None:
        return [], "missing_ranked_results"
    if not isinstance(values, (list, tuple)):
        return [], "invalid_ranked_results"
    if any(not _valid_identity(value) for value in values):
        return [], "invalid_identities"
    return list(values), ""


def _metric(value: Optional[float], numerator: Optional[int] = None,
            denominator: Optional[int] = None, reason: Optional[str] = None) -> MetricResult:
    if value is not None and not math.isfinite(value):
        return MetricResult(None, reason="nonfinite_value")
    return MetricResult(value, numerator, denominator, reason=reason)


def dcg(grades: Sequence[int]) -> float:
    return sum((2 ** grade - 1) / math.log2(rank + 1)
               for rank, grade in enumerate(grades, 1))


def reciprocal_rank(ranked: Sequence[str], relevant: set[str]) -> MetricResult:
    for rank, identity in enumerate(ranked, 1):
        if identity in relevant:
            return _metric(1 / rank, 1, rank)
    return _metric(0.0, 0, len(ranked))


def graded_retrieval_metrics(item: EvaluationItem, level: str, k: int,
                             minimum_grade: int) -> RetrievalQuestionMetrics:
    """Return a graded retrieval view using only grades >= minimum_grade."""
    if not isinstance(minimum_grade, int) or isinstance(minimum_grade, bool):
        unavailable = _metric(None, reason="invalid_minimum_grade")
        return RetrievalQuestionMetrics(unavailable, unavailable, unavailable,
                                        unavailable, unavailable, unavailable)
    if item.relevance_grades is None:
        unavailable = _metric(None, reason="missing_relevance_grades")
        return RetrievalQuestionMetrics(unavailable, unavailable, unavailable,
                                        unavailable, unavailable, unavailable)
    relevant_ids = tuple(
        identity for identity, grade in item.relevance_grades.items()
        if isinstance(grade, int) and not isinstance(grade, bool)
        and grade >= minimum_grade
    )
    if not relevant_ids:
        hit = _metric(0.0, 0, 1)
        precision = _metric(0.0, 0, item.top_k or 0)
        recall = _metric(0.0, 0, 0)
        rr = _metric(0.0, 0, len(item.ranked_chunk_ids or []) if level == "chunk"
                     else len(item.ranked_document_ids or []))
        all_relevant = _metric(0.0, 0, 0)
        ndcg = _metric(None, reason="empty_answer_bearing_ground_truth")
        return RetrievalQuestionMetrics(hit, precision, recall, rr, all_relevant, ndcg)
    graded_item = EvaluationItem(
        question_id=item.question_id,
        answerability=item.answerability,
        retrieval_mode=item.retrieval_mode,
        top_k=item.top_k,
        expected_document_ids=relevant_ids if level == "document" else item.expected_document_ids,
        expected_chunk_ids=relevant_ids if level == "chunk" else item.expected_chunk_ids,
        ranked_document_ids=item.ranked_document_ids,
        ranked_chunk_ids=item.ranked_chunk_ids,
        relevance_grades=item.relevance_grades,
    )
    return retrieval_metrics(graded_item, level, k)


def required_evidence_metrics(ranked_chunk_ids: Optional[Sequence[str]],
                              required_chunk_ids: Optional[Sequence[str]],
                              k: Optional[int] = None) -> MetricResult:
    if required_chunk_ids is None:
        return _metric(None, reason="missing_required_evidence")
    if not isinstance(required_chunk_ids, (list, tuple)):
        return _metric(None, reason="invalid_required_evidence")
    if not required_chunk_ids:
        return _metric(None, reason="empty_required_evidence")
    if ranked_chunk_ids is None:
        return _metric(None, reason="missing_ranked_results")
    if not isinstance(ranked_chunk_ids, (list, tuple)):
        return _metric(None, reason="invalid_ranked_results")
    if k is not None and (isinstance(k, bool) or not isinstance(k, int) or k < 1):
        return _metric(None, reason="invalid_k")
    ranked = list(ranked_chunk_ids[:k] if k is not None else ranked_chunk_ids)
    required = set(required_chunk_ids)
    found = required.intersection(dict.fromkeys(ranked))
    return _metric(len(found) / len(required), len(found), len(required))


def retrieval_metrics(item: EvaluationItem, level: str, k: int) -> RetrievalQuestionMetrics:
    if level not in ("document", "chunk"):
        raise ValueError("level must be 'document' or 'chunk'")
    if isinstance(k, bool) or not isinstance(k, int) or k < 1:
        unavailable = _metric(None, reason="invalid_k")
        return RetrievalQuestionMetrics(unavailable, unavailable, unavailable,
                                        unavailable, unavailable, unavailable)

    expected_value = item.expected_chunk_ids if level == "chunk" else item.expected_document_ids
    ranked_value = item.ranked_chunk_ids if level == "chunk" else item.ranked_document_ids
    expected, ground_reason = _unique_valid_ids(expected_value)
    if ground_reason:
        unavailable = _metric(None, reason=ground_reason)
        return RetrievalQuestionMetrics(unavailable, unavailable, unavailable,
                                        unavailable, unavailable, unavailable)
    ranked, rank_reason = _ranked_ids(ranked_value)
    if rank_reason:
        unavailable = _metric(None, reason=rank_reason)
        return RetrievalQuestionMetrics(unavailable, unavailable, unavailable,
                                        unavailable, unavailable, unavailable)

    relevant = set(expected)
    top = ranked[:k]
    found = relevant.intersection(top)
    hit = _metric(1.0 if found else 0.0, 1 if found else 0, 1)
    precision = _metric(len(found) / k, len(found), k)
    recall = _metric(len(found) / len(relevant), len(found), len(relevant))
    rr = reciprocal_rank(ranked, relevant)
    rr = _metric(rr.value, rr.numerator, rr.denominator)
    all_relevant = _metric(1.0 if len(found) == len(relevant) else 0.0,
                           len(found), len(relevant))

    ndcg = _metric(None, reason="missing_relevance_grades")
    if item.relevance_grades is not None:
        grades = item.relevance_grades
        if not isinstance(grades, Mapping):
            ndcg = _metric(None, reason="invalid_relevance_grades")
        elif any(not _valid_identity(identity) or isinstance(grade, bool)
                 or not isinstance(grade, int) or grade < 0
                 for identity, grade in grades.items()):
            ndcg = _metric(None, reason="invalid_relevance_grades")
        else:
            seen: set[str] = set()
            actual = []
            for identity in ranked[:k]:
                if identity in seen:
                    actual.append(0)
                else:
                    seen.add(identity)
                    actual.append(grades.get(identity, 0))
            # Ideal ranking is based on all explicitly graded identities.
            ideal_grades = sorted(
                [grades[identity] for identity in dict.fromkeys(grades)],
                reverse=True,
            )[:k]
            ideal_dcg = dcg(ideal_grades)
            ndcg_value = dcg(actual) / ideal_dcg if ideal_dcg else 0.0
            ndcg = _metric(ndcg_value)

    return RetrievalQuestionMetrics(hit, precision, recall, rr, all_relevant, ndcg)


@dataclass(frozen=True)
class RetrievalAggregate:
    level: str
    k: int
    total_input_count: int
    eligible_count: int
    excluded_count: int
    duplicate_question_ids: list[str]
    hit: MetricResult
    precision: MetricResult
    recall: MetricResult
    mrr: MetricResult
    all_relevant: MetricResult
    ndcg: MetricResult
    averaging: str = "macro_per_question"


def aggregate_retrieval(items: Sequence[EvaluationItem], level: str, k: int) -> RetrievalAggregate:
    counts: dict[str, int] = {}
    for item in items:
        counts[item.question_id] = counts.get(item.question_id, 0) + 1
    duplicate_ids = sorted(identity for identity, count in counts.items() if count > 1)

    eligible = []
    excluded = 0
    for item in items:
        if item.operational_error is not None or item.outcome == "operational_error":
            excluded += 1
            continue
        if item.answerability is False:
            excluded += 1
            continue
        result = retrieval_metrics(item, level, k)
        if result.hit.value is None:
            excluded += 1
        else:
            eligible.append(result)

    def macro(field_name: str) -> MetricResult:
        values = [getattr(result, field_name).value for result in eligible]
        values = [value for value in values if value is not None]
        if not values:
            return MetricResult(None, eligible_count=len(eligible),
                                excluded_count=excluded,
                                reason="no_eligible_questions")
        return MetricResult(sum(values) / len(values),
                            eligible_count=len(eligible),
                            excluded_count=excluded)

    ndcg_values = [result.ndcg.value for result in eligible
                   if result.ndcg.value is not None]
    ndcg = (MetricResult(sum(ndcg_values) / len(ndcg_values),
                         eligible_count=len(ndcg_values), excluded_count=len(eligible) - len(ndcg_values),
                         reason="missing_relevance_grades" if not ndcg_values else None)
            if ndcg_values else MetricResult(None, eligible_count=0,
                                             excluded_count=len(eligible),
                                             reason="missing_relevance_grades"))

    return RetrievalAggregate(
        level, k, len(items), len(eligible), excluded, duplicate_ids,
        macro("hit"), macro("precision"), macro("recall"),
        macro("reciprocal_rank"), macro("all_relevant"), ndcg,
    )


@dataclass(frozen=True)
class CitationValidity:
    metadata_status: str
    total_declared_references: int
    unique_declared_references: int
    valid_unique_references: list[int]
    unavailable_references: list[int]
    malformed_references: int
    invalid_references: int
    duplicate_references: int
    structural_validity: MetricResult


def _raw_citation_key(value: object) -> tuple[str, object]:
    return (type(value).__name__, value)


def citation_validity(declared: Optional[Sequence[object]],
                      available: Optional[Sequence[object]]) -> CitationValidity:
    if declared is None:
        return CitationValidity("missing", 0, 0, [], [], 0, 0, 0,
                                MetricResult(None, reason="missing_citation_metadata"))
    if not isinstance(declared, (list, tuple)):
        return CitationValidity("malformed", 0, 0, [], [], 1, 1, 0,
                                MetricResult(None, reason="malformed_citation_metadata"))
    if not declared:
        return CitationValidity("empty", 0, 0, [], [], 0, 0, 0,
                                MetricResult(None, reason="zero_denominator"))

    available_positions: set[int] = set()
    malformed_available = 0
    if available is not None and isinstance(available, (list, tuple)):
        for position in available:
            if isinstance(position, int) and not isinstance(position, bool) and position >= 1:
                available_positions.add(position)
            else:
                malformed_available += 1

    raw_counts: dict[tuple[str, object], int] = {}
    valid_values: list[int] = []
    malformed = 0
    for value in declared:
        key = _raw_citation_key(value)
        raw_counts[key] = raw_counts.get(key, 0) + 1
        if isinstance(value, int) and not isinstance(value, bool) and value >= 1:
            valid_values.append(value)
        else:
            malformed += 1

    duplicate = sum(count - 1 for count in raw_counts.values() if count > 1)
    unique_valid = sorted(set(valid_values))
    valid_unique = [value for value in unique_valid if value in available_positions]
    unavailable = [value for value in unique_valid if value not in available_positions]
    invalid = malformed + len(unavailable)
    unique_declared = len(raw_counts)
    total_declared = len(declared)
    denominator = unique_declared
    validity = (MetricResult(len(valid_unique) / unique_declared,
                             len(valid_unique), unique_declared,
                             reason=None)
                if unique_declared else
                MetricResult(None, 0, 0, reason="zero_denominator"))
    status = "malformed" if malformed or malformed_available else "valid"
    return CitationValidity(status, total_declared, unique_declared,
                            valid_unique, unavailable, malformed,
                            invalid, duplicate, validity)


@dataclass(frozen=True)
class ClaimSupportAggregate:
    annotation_count: int
    material_claim_count: int
    evidence_requiring_count: int
    reviewed_claim_count: int
    citation_coverage: MetricResult
    fully_supported: MetricResult
    partially_supported: MetricResult
    unsupported: MetricResult
    unknown_or_unreviewed_count: int
    coverage_reason: Optional[str] = None
    annotation_status: str = "explicit"


def claim_support(claim_annotations: Optional[Sequence[ClaimAnnotation]]) -> ClaimSupportAggregate:
    if claim_annotations is None:
        unavailable = MetricResult(None, reason="missing_semantic_annotations")
        return ClaimSupportAggregate(0, 0, 0, 0, unavailable, unavailable,
                                     unavailable, unavailable, 0,
                                     "missing_semantic_annotations", "missing")
    if not isinstance(claim_annotations, (list, tuple)):
        unavailable = MetricResult(None, reason="invalid_semantic_annotations")
        return ClaimSupportAggregate(0, 0, 0, 0, unavailable, unavailable,
                                     unavailable, unavailable, 0,
                                     "invalid_semantic_annotations", "invalid")

    if not claim_annotations:
        unavailable = MetricResult(None, reason="empty_semantic_annotations")
        return ClaimSupportAggregate(0, 0, 0, 0, unavailable, unavailable,
                                     unavailable, unavailable, 0,
                                     "empty_semantic_annotations", "empty")

    material = [claim for claim in claim_annotations if claim.material]
    requires = [claim for claim in material if claim.requires_evidence]
    with_citation = sum(bool(claim.citation_ids) for claim in requires)
    reviewed = [
        claim for claim in requires
        if claim.support in {
            ClaimSupport.SUPPORTED.value,
            ClaimSupport.PARTIALLY_SUPPORTED.value,
            ClaimSupport.UNSUPPORTED.value,
        }
    ]
    reviewed_count = len(reviewed)
    unknown = sum(
        claim.support in ("unknown", "unreviewed")
        for claim in requires
    )

    evidence_denominator = len(requires)
    coverage = (MetricResult(with_citation / evidence_denominator, with_citation,
                             evidence_denominator)
                if evidence_denominator else
                MetricResult(None, 0, 0, reason="zero_evidence_requiring_claims"))

    supported = sum(claim.support == ClaimSupport.SUPPORTED.value for claim in reviewed)
    partially_supported = sum(
        claim.support == ClaimSupport.PARTIALLY_SUPPORTED.value for claim in reviewed
    )
    unsupported = sum(
        claim.support == ClaimSupport.UNSUPPORTED.value for claim in reviewed
    )
    fully = (MetricResult(supported / reviewed_count, supported, reviewed_count)
             if reviewed_count else
             MetricResult(None, 0, 0, reason="zero_reviewed_claims"))
    partially = (MetricResult(partially_supported / reviewed_count,
                              partially_supported, reviewed_count)
                 if reviewed_count else
                 MetricResult(None, 0, 0, reason="zero_reviewed_claims"))
    unsupported_result = (
        MetricResult(unsupported / reviewed_count, unsupported, reviewed_count)
        if reviewed_count else
        MetricResult(None, 0, 0, reason="zero_reviewed_claims")
    )
    return ClaimSupportAggregate(
        len(claim_annotations), len(material), evidence_denominator,
        reviewed_count, coverage, fully, partially, unsupported_result, unknown,
    )


@dataclass(frozen=True)
class AbstentionAggregate:
    true_positives: int
    false_positives: int
    false_negatives: int
    true_negatives: int
    operational_failures: int
    excluded_missing_answerability: int
    total_input_count: int
    abstention_precision: MetricResult
    abstention_recall: MetricResult
    abstention_f1: MetricResult
    answer_coverage: MetricResult
    answerable_question_coverage: MetricResult
    false_abstention_rate: MetricResult
    answer_rate_on_unanswerable: MetricResult
    operational_failure_rate: MetricResult


def _rate(numerator: int, denominator: int) -> MetricResult:
    return (MetricResult(numerator / denominator, numerator, denominator)
            if denominator else MetricResult(None, 0, 0, reason="zero_denominator"))


def abstention_metrics(items: Sequence[EvaluationItem]) -> AbstentionAggregate:
    tp = fp = fn = tn = operational = missing = 0
    for item in items:
        if item.outcome == "operational_error" or item.operational_error is not None:
            operational += 1
            continue
        if item.answerability is None:
            missing += 1
            continue
        if item.outcome not in ("answer", "abstain"):
            missing += 1
            continue
        abstains = item.outcome == "abstain"
        if not item.answerability and abstains:
            tp += 1
        elif item.answerability and abstains:
            fp += 1
        elif not item.answerability and not abstains:
            fn += 1
        else:
            tn += 1

    precision = _rate(tp, tp + fp)
    recall = _rate(tp, tp + fn)
    f1_numerator = 2 * tp
    f1_denominator = 2 * tp + fp + fn
    f1 = (MetricResult(f1_numerator / f1_denominator,
                       f1_numerator, f1_denominator)
          if f1_denominator else
          MetricResult(None, 0, 0, reason="zero_denominator"))
    completed = tp + fp + fn + tn
    answers = fn + tn
    answerable = fp + tn
    unanswerable = tp + fn
    return AbstentionAggregate(
        tp, fp, fn, tn, operational, missing, len(items),
        precision, recall, f1,
        _rate(answers, completed),
        _rate(tn, answerable),
        _rate(fp, answerable),
        _rate(fn, unanswerable),
        _rate(operational, len(items)),
    )


@dataclass(frozen=True)
class AnswerCorrectnessAggregate:
    reviewed_answer_count: int
    correct_answer_count: int
    partially_correct_answer_count: int
    incorrect_answer_count: int
    unreviewed_answer_count: int
    review_coverage: MetricResult
    correctness_among_reviewed: MetricResult


def answer_correctness_metrics(items: Sequence[EvaluationItem]) -> AnswerCorrectnessAggregate:
    answer_items = [item for item in items if item.outcome == "answer"]
    labels = [item.reviewed_answer_label for item in answer_items]
    correct = sum(label in (AnswerLabel.CORRECT.value, "Correct") for label in labels)
    partial = sum(label in (AnswerLabel.PARTIALLY_CORRECT.value, "Partially correct") for label in labels)
    incorrect = sum(label in (AnswerLabel.INCORRECT.value, "Incorrect") for label in labels)
    unreviewed = len(answer_items) - correct - partial - incorrect
    reviewed = correct + partial + incorrect
    coverage = _rate(reviewed, len(answer_items))
    among = _rate(correct, reviewed)
    return AnswerCorrectnessAggregate(
        reviewed, correct, partial, incorrect, unreviewed,
        coverage, among,
    )


def strict_json_dumps(value: object, **kwargs: object) -> str:
    def reject_nonfinite(obj: object) -> None:
        if isinstance(obj, float) and not math.isfinite(obj):
            raise ValueError("strict JSON rejects NaN and infinity")
        if isinstance(obj, dict):
            for nested in obj.values():
                reject_nonfinite(nested)
        elif isinstance(obj, (list, tuple)):
            for nested in obj:
                reject_nonfinite(nested)

    reject_nonfinite(value)
    kwargs.setdefault("allow_nan", False)
    return json.dumps(value, **kwargs)


def synthetic_report() -> dict:
    items = [
        EvaluationItem("a1", True, "vector", 5, ("doc-a",),
                       ranked_document_ids=("doc-a",), outcome="answer",
                       citation_indices=(1,), available_source_positions=(1,),
                       reviewed_answer_label="correct"),
        EvaluationItem("a2", True, "vector", 5, ("doc-b",),
                       ranked_document_ids=("doc-b",), outcome="abstain"),
        EvaluationItem("u1", False, "vector", 5, expected_document_ids=(),
                       ranked_document_ids=(), outcome="abstain"),
        EvaluationItem("u2", False, "vector", 5, expected_document_ids=(),
                       ranked_document_ids=(), outcome="answer"),
        EvaluationItem("e1", None, "vector", 5, outcome="operational_error",
                       operational_error="provider_error"),
        EvaluationItem("c1", True, "vector", 5, ("doc-c",),
                       ranked_chunk_ids=("chunk-c", "chunk-c"),
                       expected_chunk_ids=("chunk-c",),
                       relevance_grades={"chunk-c": 2},
                       reviewed_answer_label="unreviewed",
                       citation_indices=(1, 2, 3),
                       available_source_positions=(1, 3, 4)),
    ]
    retrieval = aggregate_retrieval(items, "document", 5)
    chunk_retrieval = aggregate_retrieval(items, "chunk", 5)
    abstention = abstention_metrics(items)
    correctness = answer_correctness_metrics(items)
    citations = citation_validity([1, 2, 3], [1, 3, 4])
    missing_claims = claim_support(None)
    unsupported_claims = claim_support([
        ClaimAnnotation("claim-1", True, (1,), "unsupported"),
    ])
    return {
        "schema_version": SCHEMA_VERSION,
        "metric_contract_version": METRIC_CONTRACT_VERSION,
        "synthetic": True,
        "measured_eih_performance": False,
        "retrieval_document": asdict(retrieval),
        "retrieval_chunk": asdict(chunk_retrieval),
        "abstention": asdict(abstention),
        "answer_correctness": asdict(correctness),
        "citation_validity": asdict(citations),
        "claim_support_missing": asdict(missing_claims),
        "claim_support_explicit": asdict(unsupported_claims),
    }
