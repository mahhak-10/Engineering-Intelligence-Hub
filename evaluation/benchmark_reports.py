"""Atomic output and provenance checks for frozen benchmark results."""

import json
import tempfile
from pathlib import Path

from evaluation.benchmark_routing import BenchmarkRoute, BenchmarkRoutingError


def atomic_write(path, contents):
    path = Path(path)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False,
        ) as stream:
            temporary = Path(stream.name)
            stream.write(contents)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def load_frozen_progress(path, identity, questions, corrections, validate):
    if not path.exists():
        return []
    try:
        checkpoint = json.loads(path.read_text(encoding="utf-8"))
        valid, _ = validate(checkpoint, identity, questions)
        if not valid:
            raise ValueError
        rows = checkpoint["questions"]
        if len({row["id"] for row in rows}) != len(rows):
            raise ValueError
        if identity.get("corrections_sha256") is not None:
            corrected_questions = [
                {**q, "expected_sources": corrections.get(q["id"], {}).get(
                    "expected_sources", q.get("expected_sources", []),
                )}
                for q in questions
            ]
            corrected = {**identity, "questions": [row.get("corrected") for row in rows]}
            valid, _ = validate(corrected, identity, corrected_questions)
            if not valid:
                raise ValueError
        return rows
    except (OSError, UnicodeError, ValueError, TypeError, KeyError):
        raise BenchmarkRoutingError("Frozen benchmark checkpoint is incompatible or malformed") from None


EXPERIMENT_FIELDS = frozenset({
    "mode", "cap", "top_k", "hybrid_keyword_mode", "vector_weight", "keyword_weight",
    "rrf_k", "threshold", "variant", "embedding_model", "chunk_config",
})


def validate_report_comparison(reports, *, experimental_fields=()):
    metadata = [report["metadata"] for report in reports]
    if all("benchmark" not in item for item in metadata):
        return
    if any("benchmark" not in item for item in metadata):
        raise BenchmarkRoutingError("Cannot compare frozen benchmark and legacy reports")
    ignored = {"run_label", "benchmark", *experimental_fields}
    if not set(experimental_fields) <= EXPERIMENT_FIELDS:
        raise BenchmarkRoutingError("Invalid experimental comparison field")
    fingerprints = []
    for report, item in zip(reports, metadata):
        baseline = item.get("benchmark")
        execution = item.get("execution")
        if not isinstance(baseline, dict) or not isinstance(execution, dict):
            raise BenchmarkRoutingError("Frozen benchmark report provenance is incomplete")
        route = BenchmarkRoute(baseline.get("schema"), baseline.get("publication_sha256"))
        if (
            baseline != route.provenance(execution.get("mode"))
            or execution.get("benchmark") != baseline
            or execution.get("schema") != route.schema
            or execution.get("report_format_version") != 1
            or any(not execution.get(key) or execution[key] != item.get(key)
                   for key in ("git_commit", "question_sha256", "corpus_sha256"))
        ):
            raise BenchmarkRoutingError("Frozen benchmark report provenance is mismatched")
        rows = report.get("questions")
        if not isinstance(rows, list) or len(rows) != 45:
            raise BenchmarkRoutingError("Frozen benchmark report must contain 45 questions")
        ids = [row.get("id") if isinstance(row, dict) else None for row in rows]
        if any(not isinstance(value, str) or not value for value in ids) or len(set(ids)) != len(ids):
            raise BenchmarkRoutingError("Frozen benchmark report question IDs are invalid")
        fingerprints.append((
            route.publication_sha256, ids,
            {key: value for key, value in execution.items() if key not in ignored},
        ))
    if any(value != fingerprints[0] for value in fingerprints[1:]):
        raise BenchmarkRoutingError("Frozen benchmark reports have incompatible execution identities")
