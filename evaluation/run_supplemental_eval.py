"""Small offline runner for the synthetic supplemental evaluation benchmark."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import subprocess
import sys
import os
import re
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Mapping, Optional, Sequence

from evaluation.metrics import (
    ClaimAnnotation,
    EvaluationItem,
    METRIC_CONTRACT_VERSION,
    abstention_metrics,
    answer_correctness_metrics,
    citation_validity,
    claim_support,
    graded_retrieval_metrics,
    required_evidence_metrics,
    retrieval_metrics,
    strict_json_dumps,
)
from evaluation.supplemental.validate import (
    corpus_fingerprint,
    dataset_fingerprint,
    scope_matches,
    validate_benchmark,
)


ROOT = Path(__file__).resolve().parents[1]
CORPUS_PATH = ROOT / "evaluation" / "supplemental" / "corpus.json"
DATASET_PATH = ROOT / "evaluation" / "supplemental" / "questions.json"
OBSERVATION_SCHEMA_VERSION = "eih-supplemental-observation/v2"
RUN_SCHEMA_VERSION = "eih-supplemental-run/v3"
SCENARIOS = ("oracle", "distractor_first", "partial_evidence", "no_evidence", "operational_failure")
CORRECTNESS_LABELS = {"correct", "partially_correct", "incorrect", "unreviewed"}
OUTCOME_LABELS = {"answered", "abstained", "operational_error"}
SUPPORT_LABELS = {"supported", "partially_supported", "unsupported", "unknown", "unreviewed"}


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_benchmark(corpus_path: Path = CORPUS_PATH,
                   dataset_path: Path = DATASET_PATH) -> tuple[dict, dict]:
    corpus = json.loads(corpus_path.read_text(encoding="utf-8"))
    dataset = json.loads(dataset_path.read_text(encoding="utf-8"))
    errors = validate_benchmark(corpus, dataset)
    if errors:
        raise ValueError("Invalid supplemental benchmark:\n" + "\n".join(errors))
    return corpus, dataset


def _eligible_chunks(corpus: Mapping[str, object], scope: Mapping[str, object]) -> list[dict]:
    return [chunk for chunk in corpus["chunks"]
            if scope_matches(chunk, scope)]


def generate_observations(corpus: Mapping[str, object],
                          dataset: Mapping[str, object],
                          scenario: str,
                          top_k: int) -> list[dict]:
    if scenario not in SCENARIOS:
        raise ValueError("unknown scenario")
    if isinstance(top_k, bool) or not isinstance(top_k, int) or top_k < 1:
        raise ValueError("top_k must be a positive integer")

    chunk_by_id = {chunk["chunk_id"]: chunk for chunk in corpus["chunks"]}
    observations = []
    for question in dataset["questions"]:
        case_id = question["case_id"]
        scope = question["scope"]
        eligible = _eligible_chunks(corpus, scope)
        eligible_ids = [chunk["chunk_id"] for chunk in eligible]
        required = list(question.get("expected_answer_chunks") or [])
        if not question["answerable"] or scenario == "operational_failure":
            if scenario == "operational_failure":
                observation = {
                    "case_id": case_id,
                    "ranked_chunk_ids": [],
                    "top_k": top_k,
                    "retrieval_mode": "simulation:" + scenario,
                    "applied_scope": scope,
                    "answer": None,
                    "outcome": "operational_error",
                    "operational_error": "simulated_failure",
                    "declared_citation_indices": [],
                    "available_source_positions": [],
                }
            else:
                observation = {
                    "case_id": case_id,
                    "ranked_chunk_ids": [],
                    "top_k": top_k,
                    "retrieval_mode": "simulation:" + scenario,
                    "applied_scope": scope,
                    "answer": None,
                    "outcome": "abstained",
                    "declared_citation_indices": [],
                    "available_source_positions": [],
                }
        elif scenario == "oracle":
            ranked = []
            for chunk_id in required:
                if chunk_id in eligible_ids:
                    ranked.append(chunk_id)
            ranked.extend(chunk_id for chunk_id in eligible_ids if chunk_id not in ranked)
            observation = {
                "case_id": case_id, "ranked_chunk_ids": ranked[:top_k],
                "top_k": top_k, "retrieval_mode": "simulation:oracle",
                "applied_scope": scope, "answer": None, "outcome": "answered",
                "declared_citation_indices": [], "available_source_positions": [],
            }
        elif scenario == "distractor_first":
            distractors = [
                chunk_id for chunk_id in eligible_ids
                if chunk_id not in required
            ]
            ranked = distractors[:1] + [
                chunk_id for chunk_id in required if chunk_id in eligible_ids
            ]
            ranked.extend(chunk_id for chunk_id in eligible_ids if chunk_id not in ranked)
            observation = {
                "case_id": case_id, "ranked_chunk_ids": ranked[:top_k],
                "top_k": top_k, "retrieval_mode": "simulation:distractor_first",
                "applied_scope": scope, "answer": None, "outcome": "answered",
                "declared_citation_indices": [], "available_source_positions": [],
            }
        elif scenario == "partial_evidence":
            ranked = required[:1] if required else []
            ranked.extend(chunk_id for chunk_id in eligible_ids if chunk_id not in ranked)
            observation = {
                "case_id": case_id, "ranked_chunk_ids": ranked[:top_k],
                "top_k": top_k, "retrieval_mode": "simulation:partial_evidence",
                "applied_scope": scope, "answer": None, "outcome": "answered",
                "declared_citation_indices": [], "available_source_positions": [],
            }
        else:
            observation = {
                "case_id": case_id, "ranked_chunk_ids": [],
                "top_k": top_k, "retrieval_mode": "simulation:no_evidence",
                "applied_scope": scope, "answer": None, "outcome": "abstained",
                "declared_citation_indices": [], "available_source_positions": [],
            }
        observations.append(observation)
    return observations


def _is_finite(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def validate_observations(observations: object,
                          corpus: Mapping[str, object],
                          dataset: Mapping[str, object]) -> tuple[list[dict], list[dict]]:
    invalid = []
    valid = []
    if not isinstance(observations, list):
        return [{"classification": "invalid_observation", "case_id": None,
                 "field": "root", "reason": "observations must be a list"}], []

    questions = {question["case_id"]: question for question in dataset["questions"]}
    chunks = {chunk["chunk_id"]: chunk for chunk in corpus["chunks"]}
    seen = set()
    for observation in observations:
        if not isinstance(observation, dict):
            invalid.append({"classification": "invalid_observation", "case_id": None,
                            "field": "observation", "reason": "observation must be an object"})
            continue
        case_id = observation.get("case_id")
        if not isinstance(case_id, str) or not case_id:
            invalid.append({"classification": "invalid_observation", "case_id": case_id,
                            "field": "case_id", "reason": "missing or invalid case ID"})
            continue
        if case_id not in questions:
            invalid.append({"classification": "unknown_case", "case_id": case_id,
                            "field": "case_id", "reason": "unknown case ID"})
            continue
        if case_id in seen:
            invalid.append({"classification": "duplicate_case", "case_id": case_id,
                            "field": "case_id", "reason": "duplicate observation"})
            continue
        seen.add(case_id)

        errors = []
        top_k = observation.get("top_k")
        if isinstance(top_k, bool) or not isinstance(top_k, int) or top_k < 1:
            errors.append({"classification": "invalid_observation", "case_id": case_id,
                           "field": "top_k", "reason": "top_k must be positive"})
        outcome = observation.get("outcome")
        if outcome not in OUTCOME_LABELS:
            errors.append({"classification": "invalid_outcome", "case_id": case_id,
                           "field": "outcome", "reason": "invalid outcome"})
        latency = observation.get("latency_ms")
        if latency is not None and not _is_finite(latency):
            errors.append({"classification": "invalid_numeric", "case_id": case_id,
                           "field": "latency_ms", "reason": "nonfinite or nonnumeric latency"})

        if outcome == "operational_error" and not isinstance(
                observation.get("operational_error"), str):
            errors.append({"classification": "contradictory_outcome", "case_id": case_id,
                           "field": "operational_error", "reason": "operational error lacks classification"})
        if outcome != "operational_error" and observation.get("operational_error") is not None:
            errors.append({"classification": "contradictory_outcome", "case_id": case_id,
                           "field": "operational_error", "reason": "classification on non-error outcome"})

        ranked = observation.get("ranked_chunk_ids")
        if not isinstance(ranked, list):
            errors.append({"classification": "invalid_observation", "case_id": case_id,
                           "field": "ranked_chunk_ids", "reason": "ranked IDs must be a list"})
            ranked = []
        scope = questions[case_id]["scope"]
        applied_scope = observation.get("applied_scope", scope)
        if applied_scope != scope:
            errors.append({"classification": "scope_mismatch", "case_id": case_id,
                           "field": "applied_scope", "reason": "observation scope differs from benchmark"})
        for chunk_id in ranked:
            if not isinstance(chunk_id, str) or not chunk_id:
                errors.append({"classification": "invalid_ranked_identity", "case_id": case_id,
                               "field": "ranked_chunk_ids", "reason": "invalid chunk identity"})
            elif chunk_id not in chunks:
                errors.append({"classification": "unknown_chunk", "case_id": case_id,
                               "field": "ranked_chunk_ids", "reason": "unknown chunk " + chunk_id})
            elif applied_scope == scope and not scope_matches(chunks[chunk_id], scope):
                errors.append({"classification": "scope_violation", "case_id": case_id,
                               "field": "ranked_chunk_ids", "reason": "chunk outside scope " + chunk_id})

        citations = observation.get("declared_citation_indices")
        if not isinstance(citations, list):
            errors.append({"classification": "invalid_observation", "case_id": case_id,
                           "field": "declared_citation_indices", "reason": "citations must be a list"})
        else:
            for citation in citations:
                if isinstance(citation, bool) or not isinstance(citation, int) or citation < 1:
                    errors.append({"classification": "invalid_citation", "case_id": case_id,
                                   "field": "declared_citation_indices", "reason": "invalid citation position"})
        positions = observation.get("available_source_positions")
        if not isinstance(positions, list):
            errors.append({"classification": "invalid_observation", "case_id": case_id,
                           "field": "available_source_positions", "reason": "positions must be a list"})
        else:
            for position in positions:
                if isinstance(position, bool) or not isinstance(position, int) or position < 1:
                    errors.append({"classification": "invalid_citation", "case_id": case_id,
                                   "field": "available_source_positions", "reason": "invalid source position"})
        correctness = observation.get("reviewed_answer_correctness")
        if correctness is not None and correctness not in CORRECTNESS_LABELS:
            errors.append({"classification": "invalid_correctness", "case_id": case_id,
                           "field": "reviewed_answer_correctness", "reason": "invalid correctness label"})

        claims = observation.get("reviewed_claim_support")
        if claims is not None:
            if not isinstance(claims, list):
                errors.append({"classification": "invalid_claim_annotation", "case_id": case_id,
                               "field": "reviewed_claim_support", "reason": "claims must be a list"})
            else:
                claim_ids = set()
                for claim in claims:
                    if not isinstance(claim, dict):
                        errors.append({"classification": "invalid_claim_annotation", "case_id": case_id,
                                       "field": "reviewed_claim_support", "reason": "claim must be an object"})
                        continue
                    claim_id = claim.get("claim_id")
                    if not isinstance(claim_id, str) or not claim_id.strip():
                        errors.append({"classification": "invalid_claim_annotation", "case_id": case_id,
                                       "field": "reviewed_claim_support.claim_id", "reason": "claim_id must be a nonempty string"})
                    elif claim_id in claim_ids:
                        errors.append({"classification": "duplicate_claim_identity", "case_id": case_id,
                                       "field": "reviewed_claim_support.claim_id", "reason": "duplicate claim_id"})
                    else:
                        claim_ids.add(claim_id)
                    if "material" not in claim or type(claim.get("material")) is not bool:
                        errors.append({"classification": "invalid_claim_annotation", "case_id": case_id,
                                       "field": "reviewed_claim_support.material", "reason": "material must be a boolean"})
                    if ("requires_evidence" in claim
                            and type(claim.get("requires_evidence")) is not bool):
                        errors.append({"classification": "invalid_claim_annotation", "case_id": case_id,
                                       "field": "reviewed_claim_support.requires_evidence", "reason": "requires_evidence must be a boolean"})
                    citation_ids = claim.get("citation_ids")
                    if citation_ids is not None and not isinstance(citation_ids, list):
                        errors.append({"classification": "invalid_claim_annotation", "case_id": case_id,
                                       "field": "reviewed_claim_support.citation_ids", "reason": "citation_ids must be a list"})
                    elif isinstance(citation_ids, list):
                        for citation_id in citation_ids:
                            if (isinstance(citation_id, bool)
                                    or not isinstance(citation_id, int)
                                    or citation_id < 1):
                                errors.append({"classification": "invalid_claim_annotation", "case_id": case_id,
                                               "field": "reviewed_claim_support.citation_ids",
                                               "reason": "citation IDs must be positive integers"})
                    if not isinstance(claim.get("support"), str) or claim.get("support") not in SUPPORT_LABELS:
                        errors.append({"classification": "invalid_claim_annotation", "case_id": case_id,
                                       "field": "reviewed_claim_support.support", "reason": "invalid support status"})

        invalid.extend(errors)
        if not errors:
            valid.append(observation)

    observed_ids = seen
    for case_id in questions:
        if case_id not in observed_ids:
            invalid.append({"classification": "missing_observation", "case_id": case_id,
                            "field": "observation", "reason": "missing observation"})
    return invalid, valid


def per_question_metrics(question: Mapping[str, object],
                         observation: Mapping[str, object],
                         corpus: Mapping[str, object]) -> dict:
    top_k = observation.get("top_k")
    ranked = observation.get("ranked_chunk_ids") or []
    grades = {grade["chunk_id"]: grade["grade"]
              for grade in question.get("relevance_grades") or []}
    scope = question["scope"]

    item = EvaluationItem(
        question_id=question["case_id"],
        answerability=question["answerability"] if "answerability" in question else question["answerable"],
        retrieval_mode=observation.get("retrieval_mode", "unspecified"),
        top_k=top_k,
        expected_document_ids=tuple(question.get("expected_documents") or []),
        expected_chunk_ids=tuple(question.get("expected_answer_chunks") or []),
        ranked_document_ids=tuple(
            chunk["document_id"] for chunk_id in ranked
            if (chunk := next((c for c in corpus["chunks"] if c["chunk_id"] == chunk_id), None)) is not None
        ),
        ranked_chunk_ids=tuple(ranked),
        relevance_grades=grades,
        outcome=("operational_error" if observation.get("outcome") == "operational_error"
                 else "abstain" if observation.get("outcome") == "abstained"
                 else "answer"),
        citation_indices=tuple(observation.get("declared_citation_indices") or [])
        if observation.get("declared_citation_indices") is not None else None,
        available_source_positions=tuple(observation.get("available_source_positions") or [])
        if observation.get("available_source_positions") is not None else None,
        reviewed_answer_label=observation.get("reviewed_answer_correctness"),
    )

    topical = graded_retrieval_metrics(item, "chunk", top_k, 1)
    answer_bearing = graded_retrieval_metrics(item, "chunk", top_k, 2)
    required = required_evidence_metrics(ranked, tuple(question.get("expected_answer_chunks") or []), top_k)
    ndcg_result = retrieval_metrics(item, "chunk", top_k).ndcg

    citations = citation_validity(
        observation.get("declared_citation_indices"),
        observation.get("available_source_positions"),
    )
    claim_annotations = None
    reviewed_claims = observation.get("reviewed_claim_support")
    if reviewed_claims is not None:
        claim_annotations = [
            ClaimAnnotation(
                claim["claim_id"],
                claim["material"],
                tuple(claim.get("citation_ids") or []),
                claim["support"],
                claim.get("requires_evidence", True),
            )
            for claim in reviewed_claims
        ]
    claims = claim_support(claim_annotations)

    chunk_by_id = {chunk["chunk_id"]: chunk for chunk in corpus["chunks"]}
    violations = [
        chunk_id for chunk_id in ranked
        if chunk_id in chunk_by_id and not scope_matches(chunk_by_id[chunk_id], scope)
    ]

    operational = None
    if observation.get("outcome") == "operational_error":
        operational = observation.get("operational_error")

    return {
        "case_id": question["case_id"],
        "primary_category": question["primary_category"],
        "scope": scope,
        "answerable": question["answerable"],
        "topical_relevance": {
            "hit": topical.hit.value,
            "precision": topical.precision.value,
            "recall": topical.recall.value,
            "reciprocal_rank": topical.reciprocal_rank.value,
            "numerator": topical.hit.numerator,
            "denominator": topical.hit.denominator,
        },
        "answer_bearing_relevance": {
            "hit": answer_bearing.hit.value,
            "precision": answer_bearing.precision.value,
            "recall": answer_bearing.recall.value,
            "reciprocal_rank": answer_bearing.reciprocal_rank.value,
            "numerator": answer_bearing.hit.numerator,
            "denominator": answer_bearing.hit.denominator,
        },
        "required_evidence": {
            "completeness": required.value,
            "numerator": required.numerator,
            "denominator": required.denominator,
            "reason": required.reason,
        },
        "ndcg": ndcg_result.value,
        "citation_validity": {
            "structural_validity": citations.structural_validity.value,
            "valid_unique_references": citations.valid_unique_references,
            "unavailable_references": citations.unavailable_references,
        },
        "claim_support": {
            "annotation_count": claims.annotation_count,
            "material_claim_count": claims.material_claim_count,
            "evidence_requiring_count": claims.evidence_requiring_count,
            "reviewed_claim_count": claims.reviewed_claim_count,
            "citation_coverage": asdict(claims.citation_coverage),
            "fully_supported": asdict(claims.fully_supported),
            "partially_supported": asdict(claims.partially_supported),
            "unsupported": asdict(claims.unsupported),
            "unknown_or_unreviewed": claims.unknown_or_unreviewed_count,
            "coverage_reason": claims.coverage_reason,
            "annotation_status": claims.annotation_status,
        },
        "scope_violations": violations,
        "operational": {"classified": operational} if operational else {"classified": None},
        "observed_outcome": observation.get("outcome"),
        "latency_ms": observation.get("latency_ms"),
    }


def _latency_summary(observations: Sequence[Mapping[str, object]]) -> dict:
    values = [
        observation["latency_ms"] for observation in observations
        if _is_finite(observation.get("latency_ms"))
    ]
    ordered = sorted(values)
    count = len(ordered)
    median = None
    if count:
        middle = count // 2
        median = (ordered[middle] if count % 2
                  else (ordered[middle - 1] + ordered[middle]) / 2)
    return {
        "count": count,
        "minimum": ordered[0] if count else None,
        "maximum": ordered[-1] if count else None,
        "mean": math.fsum(ordered) / count if count else None,
        "median": median,
    }


def _group_summary(
    questions: Sequence[Mapping[str, object]],
    valid_by_case: Mapping[str, Mapping[str, object]],
    invalid_cases: set[str],
    missing_cases: set[str],
    scope_violation_cases: set[str],
) -> dict:
    case_ids = [question["case_id"] for question in questions]
    observations = [valid_by_case[case_id] for case_id in case_ids
                    if case_id in valid_by_case]
    return {
        "requested_case_count": len(case_ids),
        "validated_observation_count": len(observations),
        "invalid_observation_count": sum(case_id in invalid_cases for case_id in case_ids),
        "missing_observation_count": sum(case_id in missing_cases for case_id in case_ids),
        "scope_violation_count": sum(case_id in scope_violation_cases for case_id in case_ids),
        "operational_failure_count": sum(
            observation.get("outcome") == "operational_error"
            for observation in observations
        ),
        "answered_count": sum(
            observation.get("outcome") == "answered"
            for observation in observations
        ),
        "abstained_count": sum(
            observation.get("outcome") == "abstained"
            for observation in observations
        ),
        "latency_ms": _latency_summary(observations),
    }


def source_fingerprints() -> dict:
    paths = [
        ROOT / "evaluation" / "metrics.py",
        ROOT / "evaluation" / "run_supplemental_eval.py",
        ROOT / "evaluation" / "supplemental" / "validate.py",
        ROOT / "evaluation" / "supplemental" / "corpus.json",
        ROOT / "evaluation" / "supplemental" / "questions.json",
    ]
    return {str(path.relative_to(ROOT)).replace("\\", "/"): sha256_file(path)
            for path in paths}


def git_metadata() -> dict:
    try:
        commit = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        status = subprocess.check_output(
            ["git", "status", "--porcelain"], cwd=ROOT, text=True,
            stderr=subprocess.DEVNULL,
        )
        dirty = bool(status.strip())
    except Exception:
        commit = None
        dirty = None
    return {"code_revision": commit, "dirty_worktree_indicator": dirty}


def build_report(corpus: Mapping[str, object],
                 dataset: Mapping[str, object],
                 scenario: str,
                 top_k: int,
                 observations: Sequence[dict],
                 timestamp: Optional[str] = None) -> dict:
    invalid, valid = validate_observations(list(observations), corpus, dataset)
    observed_ids = {observation["case_id"] for observation in valid}
    scope_violation_entries = [
        error for error in invalid
        if error["classification"] == "scope_violation"
    ]
    scope_violation_cases = {
        error["case_id"] for error in scope_violation_entries
    }
    question_by_id = {question["case_id"]: question for question in dataset["questions"]}

    valid_by_case = {observation["case_id"]: observation for observation in valid}
    per_question = []
    scope_violation_count = 0
    for case_id, observation in valid_by_case.items():
        question = question_by_id[case_id]
        metrics = per_question_metrics(question, observation, corpus)
        if metrics["scope_violations"]:
            scope_violation_count += len(metrics["scope_violations"])
            scope_violation_cases.add(case_id)
            continue
        per_question.append(metrics)

    abstention_items = []
    correctness_items = []
    for question in dataset["questions"]:
        observation = valid_by_case.get(question["case_id"])
        if observation is None:
            continue
        outcome = observation.get("outcome")
        if outcome not in OUTCOME_LABELS:
            continue
        abstention_items.append(EvaluationItem(
            question["case_id"], question["answerable"],
            observation.get("retrieval_mode", "unspecified"), top_k,
            outcome=("operational_error" if outcome == "operational_error"
                     else "abstain" if outcome == "abstained" else "answer"),
            operational_error=observation.get("operational_error"),
            reviewed_answer_label=observation.get("reviewed_answer_correctness"),
        ))
        correctness_items.append(EvaluationItem(
            question["case_id"], question["answerable"],
            observation.get("retrieval_mode", "unspecified"), top_k,
            outcome=("operational_error" if outcome == "operational_error"
                     else "abstain" if outcome == "abstained" else "answer"),
            reviewed_answer_label=observation.get("reviewed_answer_correctness"),
        ))

    abstention = abstention_metrics(abstention_items)
    correctness = answer_correctness_metrics(correctness_items)

    category = {}
    for question in dataset["questions"]:
        category.setdefault(question["primary_category"], [])
        category[question["primary_category"]].append(question["case_id"])
    scope_counts = {}
    for question in dataset["questions"]:
        kind = question["scope"]["kind"]
        scope_counts[kind] = scope_counts.get(kind, 0) + 1

    missing_count = sum(error["classification"] == "missing_observation" for error in invalid)
    scope_violation_count = len(scope_violation_entries)
    unknown_count = sum(error["classification"] == "unknown_case" for error in invalid)
    duplicate_count = sum(error["classification"] == "duplicate_case" for error in invalid)
    invalid_case_ids = {
        error["case_id"] for error in invalid
        if error["case_id"] in question_by_id
        and error["classification"] not in (
            "missing_observation", "scope_violation", "unknown_case", "duplicate_case",
        )
    }
    missing_case_ids = {
        error["case_id"] for error in invalid
        if error["classification"] == "missing_observation"
    }
    invalid_count = sum(error["classification"] not in (
                        "missing_observation", "scope_violation",
                        "unknown_case", "duplicate_case")
                        for error in invalid)
    submitted_count = len(observations)
    unique_known_ids = {
        observation.get("case_id")
        for observation in observations
        if isinstance(observation, dict)
        and observation.get("case_id") in question_by_id
    }
    validated_count = len(valid)
    completed_count = sum(
        item.outcome in ("answer", "abstain")
        for item in abstention_items
    )
    operational_count = sum(item.operational_error is not None
                            for item in abstention_items)
    questions_by_category = {}
    questions_by_repository = {}
    questions_by_scope = {}
    for question in dataset["questions"]:
        questions_by_category.setdefault(question["primary_category"], []).append(question)
        scope = question["scope"]
        repository = scope.get("repository")
        if isinstance(repository, str) and repository:
            questions_by_repository.setdefault(repository, []).append(question)
        questions_by_scope.setdefault(scope["kind"], []).append(question)
    observation_summary = {
        "latency_ms": _latency_summary(list(valid_by_case.values())),
        "by_category": {
            key: _group_summary(
                value, valid_by_case, invalid_case_ids, missing_case_ids,
                scope_violation_cases,
            )
            for key, value in sorted(questions_by_category.items())
        },
        "by_repository": {
            key: _group_summary(
                value, valid_by_case, invalid_case_ids, missing_case_ids,
                scope_violation_cases,
            )
            for key, value in sorted(questions_by_repository.items())
        },
        "by_scope": {
            key: _group_summary(
                value, valid_by_case, invalid_case_ids, missing_case_ids,
                scope_violation_cases,
            )
            for key, value in sorted(questions_by_scope.items())
        },
    }

    report = {
        "run_schema_version": RUN_SCHEMA_VERSION,
        "observation_schema_version": OBSERVATION_SCHEMA_VERSION,
        "dataset_schema_version": dataset["schema_version"],
        "metric_contract_version": METRIC_CONTRACT_VERSION,
        "benchmark_metric_contract_version": dataset["metric_contract_version"],
        "run_type": "synthetic_simulation",
        "scenario": scenario,
        "top_k": top_k,
        "synthetic": True,
        "measured_eih_performance": False,
        "dataset_fingerprints": {
            "raw_sha256": sha256_file(DATASET_PATH),
            "canonical_sha256": dataset_fingerprint(dataset),
        },
        "corpus_fingerprints": {
            "raw_sha256": sha256_file(CORPUS_PATH),
            "canonical_sha256": corpus_fingerprint(corpus),
        },
        "reproducibility": {
            "scenario_configuration": {"scenario": scenario, "top_k": top_k},
            "python_executable": sys.executable,
            "python_version": sys.version,
            "source_file_fingerprints": source_fingerprints(),
            "run_timestamp_supplied_by_caller": timestamp,
            **git_metadata(),
        },
        "counts": {
            "requested_case_count": len(dataset["questions"]),
            "submitted_observation_record_count": submitted_count,
            "unique_known_observed_case_count": len(unique_known_ids),
            "observed_case_count": len(observed_ids),
            "validated_observation_count": validated_count,
            "missing_observation_count": missing_count,
            "invalid_observation_count": invalid_count,
            "unknown_case_count": unknown_count,
            "duplicate_case_count": duplicate_count,
            "completed_outcome_count": completed_count,
            "operational_failure_count": operational_count,
            "scope_violation_count": scope_violation_count,
        },
        "stratification": {
            "category_case_ids": category,
            "answerability": {
                "answerable": sum(question["answerable"] for question in dataset["questions"]),
                "unanswerable": sum(not question["answerable"] for question in dataset["questions"]),
            },
            "scope_counts": scope_counts,
        },
        "invalid_observations": invalid,
        "per_question": per_question,
        "observation_summary": observation_summary,
        "aggregate": {
            "abstention": asdict(abstention),
            "answer_correctness": asdict(correctness),
        },
        "limitations": [
            "Synthetic simulation results are not actual EIH retrieval or answer quality.",
            "Observed semantic correctness and claim support remain unavailable unless supplied.",
            "No live provider or retrieval adapter is used.",
        ],
    }
    return report


def write_report(output: Path, report: Mapping[str, object]) -> None:
    path = Path(output)
    if path.suffix.lower() != ".json":
        raise ValueError("Output path must use a .json extension")

    name = path.name.lower()
    credential_names = {
        ".env", ".git", "gitconfig", "git-credentials",
        "credentials.json", "secrets.json", "api-key.json",
        "apikey.json", "private-key.json",
    }
    if name in credential_names or name.startswith(".env.") or name.endswith((".pem", ".key", ".p12", ".pfx")):
        raise ValueError("Refusing credential-like output filename")
    if re.match(r"^(con|prn|aux|nul|com[1-9]|lpt[1-9])(\.|$)", name):
        raise ValueError("Refusing reserved Windows device name")

    try:
        resolved = path.resolve(strict=False)
    except (OSError, RuntimeError) as exc:
        raise ValueError("Cannot safely resolve output path") from exc

    protected = {
        (ROOT / "evaluation" / "questions.json").resolve(),
        (ROOT / "evaluation" / "supplemental" / "corpus.json").resolve(),
        (ROOT / "evaluation" / "supplemental" / "questions.json").resolve(),
        (ROOT / "evaluation" / "metrics.py").resolve(),
        (ROOT / "evaluation" / "run_supplemental_eval.py").resolve(),
        (ROOT / ".git").resolve(),
    }
    protected.update({
        (ROOT / ".env").resolve(),
        (ROOT / ".env.local").resolve(),
    })
    if resolved in protected:
        raise ValueError("Refusing to overwrite benchmark or evaluation source files")
    protected_dirs = [
        (ROOT / "evaluation" / "results").resolve(),
        (ROOT / ".git").resolve(),
        (ROOT / "backend").resolve(),
        (ROOT / "frontend").resolve(),
        (ROOT / "database").resolve(),
        (ROOT / "scripts").resolve(),
        (ROOT / "certs").resolve(),
    ]
    if any(resolved == directory or directory in resolved.parents for directory in protected_dirs):
        raise ValueError("Refusing protected project directory")
    if not resolved.parent.exists() or not resolved.parent.is_dir():
        raise ValueError("Output parent directory must already exist")

    try:
        if resolved.is_symlink():
            raise ValueError("Refusing symlink destination")
        for parent in resolved.parents:
            if parent.exists() and parent.is_symlink():
                raise ValueError("Refusing symlinked output parent")
    except OSError as exc:
        raise ValueError("Cannot safely inspect output destination") from exc

    if resolved.exists():
        raise ValueError("Refusing to overwrite existing output file")

    payload = strict_json_dumps(report, indent=2, ensure_ascii=False) + "\n"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_BINARY"):
        flags |= os.O_BINARY
    try:
        descriptor = os.open(str(resolved), flags, 0o600)
    except FileExistsError as exc:
        raise ValueError("Refusing to overwrite existing output file") from exc
    except OSError as exc:
        raise ValueError("Cannot create output file safely") from exc
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(payload)
    except Exception:
        try:
            os.unlink(resolved)
        except OSError:
            pass
        raise


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run the offline synthetic supplemental EIH evaluation benchmark."
    )
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--scenario", choices=SCENARIOS, default=None)
    source.add_argument("--observations", type=Path)
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--case", action="append", dest="cases")
    parser.add_argument("--category", action="append", dest="categories")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--timestamp")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if isinstance(args.top_k, bool) or args.top_k < 1:
        parser.error("--top-k must be a positive integer")
    corpus, dataset = load_benchmark()
    if args.cases:
        allowed = set(args.cases)
        dataset = {
            **dataset,
            "questions": [question for question in dataset["questions"]
                          if question["case_id"] in allowed],
        }
    if args.categories:
        allowed = set(args.categories)
        dataset = {
            **dataset,
            "questions": [question for question in dataset["questions"]
                          if question["primary_category"] in allowed],
        }
    if not dataset["questions"]:
        parser.error("No supplemental cases matched the requested filters")

    if args.observations:
        raw = json.loads(args.observations.read_text(encoding="utf-8"))
        observations = raw.get("observations") if isinstance(raw, dict) else raw
        invalid, valid = validate_observations(observations, corpus, dataset)
        fatal = [
            error for error in invalid
            if error["classification"] not in ("scope_violation", "missing_observation")
        ]
        if fatal:
            raise ValueError("Observation validation failed:\n" +
                             "\n".join(json.dumps(error, sort_keys=True) for error in fatal))
        scenario = "observation_file"
    else:
        scenario = args.scenario or "oracle"
        observations = generate_observations(corpus, dataset, scenario, args.top_k)

    report = build_report(corpus, dataset, scenario, args.top_k, observations,
                          timestamp=args.timestamp)
    text = strict_json_dumps(report, indent=2, ensure_ascii=False) + "\n"
    if args.output:
        write_report(args.output, report)
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
