"""Offline validator for the synthetic supplemental benchmark."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Iterable, Mapping, Sequence


SCHEMA_VERSION = "eih-supplemental-benchmark/v2"
CORPUS_SCHEMA_VERSION = "eih-supplemental-corpus/v1"
METRIC_CONTRACT_VERSION = "eih-deterministic-metrics/v1"
DOCUMENT_TYPES = {"doc", "code", "issue", "incident"}
SUPPORT_TYPES = {"supported", "partially_supported", "unsupported", "unknown", "unreviewed"}


def strict_json_dumps(value: object, **kwargs: object) -> str:
    def walk(item: object) -> None:
        if isinstance(item, float) and not math.isfinite(item):
            raise ValueError("strict JSON rejects NaN and infinity")
        if isinstance(item, dict):
            for nested in item.values():
                walk(nested)
        elif isinstance(item, (list, tuple)):
            for nested in item:
                walk(nested)

    walk(value)
    kwargs.setdefault("allow_nan", False)
    return json.dumps(value, **kwargs)


def corpus_fingerprint(corpus: Mapping[str, object]) -> str:
    payload = strict_json_dumps(corpus, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def dataset_fingerprint(questions: Mapping[str, object]) -> str:
    payload = strict_json_dumps(questions, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _record(value: object) -> bool:
    return isinstance(value, dict)


def _nonempty_string(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def scope_matches(chunk: Mapping[str, object], scope: Mapping[str, object]) -> bool:
    kind = scope.get("kind")
    if kind == "unfiltered":
        return True
    if kind == "repository":
        return chunk.get("repository") == scope.get("repository")
    if kind == "document_type":
        return chunk.get("document_type") == scope.get("document_type")
    if kind == "source_path":
        return chunk.get("source_path") == scope.get("source_path")
    if kind == "combined":
        return (
            chunk.get("repository") == scope.get("repository")
            and chunk.get("document_type") == scope.get("document_type")
            and chunk.get("source_path") == scope.get("source_path")
        )
    return False


def validate_benchmark(corpus: object, questions: object) -> list[str]:
    errors: list[str] = []

    if not _record(corpus):
        return ["corpus: root must be a JSON object"]
    if not _record(questions):
        return ["questions: root must be a JSON object"]

    if corpus.get("schema_version") != CORPUS_SCHEMA_VERSION:
        errors.append("corpus: invalid schema_version")
    if corpus.get("synthetic") is not True:
        errors.append("corpus: synthetic must be true")
    if questions.get("schema_version") != SCHEMA_VERSION:
        errors.append("questions: invalid schema_version")
    if questions.get("metric_contract_version") != METRIC_CONTRACT_VERSION:
        errors.append("questions: invalid metric_contract_version")
    if questions.get("synthetic") is not True:
        errors.append("questions: synthetic must be true")

    chunks = corpus.get("chunks")
    if not isinstance(chunks, list):
        return errors + ["corpus: chunks must be a list"]

    chunk_by_id: dict[str, dict] = {}
    document_ids: set[str] = set()
    for index, chunk in enumerate(chunks):
        field = f"corpus chunk {index}"
        if not _record(chunk):
            errors.append(f"{field}: must be an object")
            continue
        chunk_id = chunk.get("chunk_id")
        if not _nonempty_string(chunk_id):
            errors.append(f"{field}: missing chunk_id")
        elif chunk_id in chunk_by_id:
            errors.append(f"{field}: duplicate chunk_id {chunk_id}")
        else:
            chunk_by_id[chunk_id] = chunk
        document_id = chunk.get("document_id")
        if not _nonempty_string(document_id):
            errors.append(f"{field}: missing document_id")
        else:
            document_ids.add(document_id)
        if chunk.get("document_type") not in DOCUMENT_TYPES:
            errors.append(f"{field}: invalid document_type {chunk.get('document_type')}")
        for required in ("repository", "source_path", "text"):
            if not _nonempty_string(chunk.get(required)):
                errors.append(f"{field}: missing {required}")

    question_doc = questions.get("questions")
    if not isinstance(question_doc, list):
        return errors + ["questions: questions must be a list"]

    case_ids: set[str] = set()
    for index, question in enumerate(question_doc):
        label = f"question {index}"
        if not _record(question):
            errors.append(f"{label}: must be an object")
            continue
        case_id = question.get("case_id")
        if not _nonempty_string(case_id):
            errors.append(f"{label}: missing case_id")
        else:
            label = f"case {case_id}"
            if case_id in case_ids:
                errors.append(f"{label}: duplicate case_id")
            case_ids.add(case_id)

        for required in ("question", "primary_category"):
            if not _nonempty_string(question.get(required)):
                errors.append(f"{label}: missing {required}")
        scope = question.get("scope")
        if not _record(scope):
            errors.append(f"{label}: invalid scope structure")
            scope = {}
        else:
            kind = scope.get("kind")
            valid_scope = kind in {"unfiltered", "repository", "document_type", "source_path", "combined"}
            if not valid_scope:
                errors.append(f"{label}: invalid scope kind")
            required_scope_fields = {
                "repository": ("repository",),
                "document_type": ("document_type",),
                "source_path": ("source_path",),
                "combined": ("repository", "document_type", "source_path"),
            }.get(kind, ())
            for scope_field in required_scope_fields:
                if not _nonempty_string(scope.get(scope_field)):
                    errors.append(f"{label}: invalid scope missing {scope_field}")
            if kind == "document_type" and scope.get("document_type") not in DOCUMENT_TYPES:
                errors.append(f"{label}: invalid scope document_type")

        answerable = question.get("answerable")
        if not isinstance(answerable, bool):
            errors.append(f"{label}: invalid answerable")

        if answerable is True:
            if not _nonempty_string(question.get("reference_answer")):
                errors.append(f"{label}: missing reference_answer")
            expected_chunks = question.get("expected_answer_chunks")
            if not isinstance(expected_chunks, list) or not expected_chunks:
                if answerable:
                    errors.append(f"{label}: answerable case missing expected_answer_chunks")
        else:
            if not _nonempty_string(question.get("abstention_rationale")):
                errors.append(f"{label}: missing abstention_rationale")
            if question.get("expected_answer_chunks") not in ([], None):
                errors.append(f"{label}: unanswerable case must not list expected answer chunks")

        expected_documents = question.get("expected_documents")
        if not isinstance(expected_documents, list):
            errors.append(f"{label}: invalid expected_documents")
            expected_documents = []
        for document_id in expected_documents:
            if document_id not in document_ids:
                errors.append(f"{label}: unknown document {document_id}")

        expected_chunks = question.get("expected_answer_chunks")
        if not isinstance(expected_chunks, list):
            errors.append(f"{label}: invalid expected_answer_chunks")
            expected_chunks = []
        for chunk_id in expected_chunks:
            chunk = chunk_by_id.get(chunk_id)
            if chunk is None:
                errors.append(f"{label}: unknown chunk {chunk_id}")
                continue
            if chunk.get("document_id") not in expected_documents:
                errors.append(f"{label}: reference chunk {chunk_id} outside expected documents")
            if _record(scope) and not scope_matches(chunk, scope):
                errors.append(f"{label}: reference evidence outside scope: {chunk_id}")

        grades = question.get("relevance_grades")
        if grades is not None:
            if not isinstance(grades, list):
                errors.append(f"{label}: invalid relevance_grades")
            else:
                seen_grade_ids: set[str] = set()
                for grade_row in grades:
                    if not _record(grade_row):
                        errors.append(f"{label}: invalid relevance grade row")
                        continue
                    chunk_id = grade_row.get("chunk_id")
                    grade = grade_row.get("grade")
                    if chunk_id in seen_grade_ids:
                        errors.append(f"{label}: duplicate relevance grade {chunk_id}")
                    seen_grade_ids.add(chunk_id)
                    if chunk_id not in chunk_by_id:
                        errors.append(f"{label}: unknown relevance chunk {chunk_id}")
                    if isinstance(grade, bool) or not isinstance(grade, int) or grade not in range(4):
                        errors.append(f"{label}: invalid relevance grade for {chunk_id}: {grade}")

        claims = question.get("claims")
        if claims is not None:
            if not isinstance(claims, list):
                errors.append(f"{label}: invalid claims")
            else:
                claim_ids: set[str] = set()
                for claim in claims:
                    if not _record(claim):
                        errors.append(f"{label}: invalid claim row")
                        continue
                    claim_id = claim.get("claim_id")
                    if not _nonempty_string(claim_id):
                        errors.append(f"{label}: missing claim_id")
                    elif claim_id in claim_ids:
                        errors.append(f"{label}: duplicate claim_id {claim_id}")
                    claim_ids.add(claim_id)
                    if not isinstance(claim.get("material"), bool):
                        errors.append(f"{label}: claim {claim_id} invalid material")
                    if not isinstance(claim.get("requires_evidence"), bool):
                        errors.append(f"{label}: claim {claim_id} invalid requires_evidence")
                    if claim.get("support") not in SUPPORT_TYPES:
                        errors.append(f"{label}: claim {claim_id} invalid support")
                    evidence_ids = claim.get("evidence_chunk_ids")
                    if not isinstance(evidence_ids, list):
                        errors.append(f"{label}: claim evidence chunk mapping invalid")
                        evidence_ids = []
                    for evidence_id in evidence_ids:
                        evidence_chunk = chunk_by_id.get(evidence_id)
                        if evidence_chunk is None:
                            errors.append(f"{label}: claim evidence chunk unknown: {evidence_id}")
                        elif _record(scope) and not scope_matches(evidence_chunk, scope):
                            errors.append(f"{label}: claim evidence outside scope: {evidence_id}")

    return errors


def load_benchmark(root: Path) -> tuple[dict, dict]:
    corpus_path = root / "corpus.json"
    questions_path = root / "questions.json"
    corpus = json.loads(corpus_path.read_text(encoding="utf-8"))
    questions = json.loads(questions_path.read_text(encoding="utf-8"))
    return corpus, questions
