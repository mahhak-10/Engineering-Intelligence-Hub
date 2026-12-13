"""Validate the committed frozen benchmark artifacts without runtime clients."""

import hashlib
import json
import re
import subprocess
from collections import Counter
from dataclasses import dataclass
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = "knowledge_base/manifest.json"
CHUNKS_PATH = "data/chunks.jsonl"
QUESTIONS_PATH = "evaluation/questions.json"
ARTIFACT_PATHS = (MANIFEST_PATH, CHUNKS_PATH, QUESTIONS_PATH)
DOCUMENT_COUNT = 44
CHUNK_COUNT = 641
QUESTION_COUNT = 45
REQUIRED_SOURCE_COUNT = 28
EMBEDDING_DIMENSIONS = 384

_SHA256 = re.compile(r"[0-9a-f]{64}")
_SCHEMA = re.compile(r"bench_[0-9a-f]{16}")
_PATH_COMPONENT = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*")
_WINDOWS_DEVICES = {"CON", "PRN", "AUX", "NUL"} | {
    f"{prefix}{digit}" for prefix in ("COM", "LPT") for digit in range(1, 10)
}
_CHUNK_FIELDS = {
    "chunk_id", "content_hash", "source_path", "repo", "doc_type", "text",
    "heading_path", "symbol", "start_line", "end_line", "token_count",
}
_QUESTION_FIELDS = {
    "id", "question", "type", "answerable", "expected_sources", "reference_answer",
}


class CorpusValidationError(ValueError):
    """A fixed, safe diagnostic for invalid frozen benchmark inputs."""


@dataclass(frozen=True)
class FrozenCorpus:
    document_count: int
    chunk_count: int
    chunk_source_count: int
    question_count: int
    required_source_count: int
    covered_required_sources: int
    corpus_sha256: str
    artifacts: dict


def canonical_text(data: bytes) -> bytes:
    """Use UTF-8 and convert CRLF to LF, preserving every other byte."""
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        raise CorpusValidationError("Frozen artifact is not UTF-8") from None
    normalized = data.replace(b"\r\n", b"\n")
    if b"\r" in normalized:
        raise CorpusValidationError("Frozen artifact contains unsupported line endings")
    return normalized


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _identity(kind: str, values: dict) -> str:
    data = json.dumps(
        {"contract": kind, **values}, sort_keys=True, separators=(",", ":"),
        ensure_ascii=True, allow_nan=False,
    )
    return _sha256(data.encode("ascii"))


def _nonblank(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _digest(value) -> bool:
    return isinstance(value, str) and _SHA256.fullmatch(value) is not None


def _source_key(path: str) -> str:
    """Accept the frozen corpus's portable, repository-relative path syntax."""
    if not isinstance(path, str):
        raise CorpusValidationError("Invalid benchmark source path")
    parts = path.split("/")
    if len(parts) < 2 or parts[0] != "knowledge_base" or any(
        not _PATH_COMPONENT.fullmatch(part)
        or part.endswith(".")
        or part.partition(".")[0].upper() in _WINDOWS_DEVICES
        for part in parts
    ):
        raise CorpusValidationError("Invalid benchmark source path")
    return path.lower()


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise CorpusValidationError("Duplicate field in frozen JSON")
        result[key] = value
    return result


def _reject_constant(_value):
    raise CorpusValidationError("Invalid constant in frozen JSON")


def _read_json(data):
    try:
        return json.loads(
            data, object_pairs_hook=_unique_object, parse_constant=_reject_constant
        )
    except (ValueError, RecursionError) as exc:
        if isinstance(exc, CorpusValidationError):
            raise
        raise CorpusValidationError("Malformed frozen JSON") from None


def validate_records(manifest, chunks, questions, *, tracked_paths, available_paths):
    """Validate parsed inputs using exact names from Git and the filesystem."""
    if not isinstance(manifest, dict) or set(manifest) != {"documents"}:
        raise CorpusValidationError("Malformed frozen manifest")
    documents = manifest["documents"]
    if not isinstance(documents, list) or len(documents) != DOCUMENT_COUNT:
        raise CorpusValidationError("Expected 44 frozen manifest documents")

    by_source = {}
    normalized_sources = set()
    for record in documents:
        if not isinstance(record, dict) or set(record) != {"path", "repo", "type"}:
            raise CorpusValidationError("Malformed frozen document record")
        path = record["path"]
        key = _source_key(path)
        if key in normalized_sources:
            raise CorpusValidationError("Duplicate normalized manifest source")
        if path not in tracked_paths or path not in available_paths:
            raise CorpusValidationError("Frozen source missing or filename casing differs")
        if not _nonblank(record["repo"]) or record["type"] not in (
            "code", "doc", "issue", "incident"
        ):
            raise CorpusValidationError("Invalid frozen document metadata")
        normalized_sources.add(key)
        by_source[path] = (record["repo"], record["type"])

    if not isinstance(chunks, list) or len(chunks) != CHUNK_COUNT:
        raise CorpusValidationError("Expected 641 frozen chunks")
    seen_ids = set()
    source_counts = Counter()
    for record in chunks:
        if not isinstance(record, dict) or set(record) != _CHUNK_FIELDS:
            raise CorpusValidationError("Malformed frozen chunk record")
        path = record["source_path"]
        _source_key(path)
        if by_source.get(path) != (record["repo"], record["doc_type"]):
            raise CorpusValidationError("Frozen chunk metadata differs from manifest")
        _validate_chunk_fields(record)
        chunk_id = record["chunk_id"]
        if chunk_id in seen_ids:
            raise CorpusValidationError("Duplicate frozen chunk ID")
        start_line = record["start_line"]
        offset = source_counts[path] if start_line is None else start_line
        try:
            computed = _sha256(f"{path}|{offset}|{record['text']}".encode("utf-8"))
        except UnicodeEncodeError:
            raise CorpusValidationError("Invalid frozen chunk text") from None
        if record["content_hash"] != computed:
            raise CorpusValidationError("Frozen chunk content hash mismatch")
        if chunk_id != computed:
            raise CorpusValidationError("Frozen deterministic chunk ID mismatch")
        seen_ids.add(chunk_id)
        source_counts[path] += 1
    if set(source_counts) != set(by_source):
        raise CorpusValidationError("Frozen chunks must cover all 44 manifest sources")

    if not isinstance(questions, list) or len(questions) != QUESTION_COUNT:
        raise CorpusValidationError("Expected 45 frozen questions")
    question_ids = set()
    required = set()
    expected_spellings = set()
    for question in questions:
        if (
            not isinstance(question, dict) or set(question) != _QUESTION_FIELDS
            or not all(_nonblank(question[field]) for field in ("id", "question", "type"))
            or not isinstance(question["reference_answer"], str)
            or not isinstance(question["answerable"], bool)
            or not isinstance(question["expected_sources"], list)
        ):
            raise CorpusValidationError("Malformed frozen question record")
        if question["id"] in question_ids:
            raise CorpusValidationError("Duplicate frozen question ID")
        question_ids.add(question["id"])
        question_sources = {_source_key(path) for path in question["expected_sources"]}
        if len(question_sources) != len(question["expected_sources"]):
            raise CorpusValidationError("Duplicate normalized source in frozen question")
        required.update(question_sources)
        expected_spellings.update(question["expected_sources"])
    if len(required) != REQUIRED_SOURCE_COUNT:
        raise CorpusValidationError("Expected 28 required benchmark sources")
    if required - normalized_sources:
        raise CorpusValidationError("Frozen benchmark source coverage is incomplete")
    if expected_spellings - by_source.keys():
        raise CorpusValidationError("Frozen question source filename casing differs")
    return len(source_counts), len(required)


def _validate_chunk_fields(record):
    if not _digest(record["chunk_id"]) or not _digest(record["content_hash"]):
        raise CorpusValidationError("Invalid frozen chunk digest")
    if not _nonblank(record["text"]):
        raise CorpusValidationError("Invalid frozen chunk text")
    for field in ("heading_path", "symbol"):
        if record[field] is not None and not isinstance(record[field], str):
            raise CorpusValidationError("Invalid frozen chunk label")
    start, end = record["start_line"], record["end_line"]
    if (
        any(value is not None and (type(value) is not int or value < 1)
            for value in (start, end))
        or (start is None) != (end is None)
        or (start is not None and end < start)
        or type(record["token_count"]) is not int
        or record["token_count"] < 1
    ):
        raise CorpusValidationError("Invalid frozen chunk offsets or token count")


def _git(root: Path, *args: str) -> bytes:
    try:
        return subprocess.run(
            ["git", "-C", str(root), *args], check=True, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, timeout=30,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        raise CorpusValidationError("Unable to read frozen Git metadata") from None


def load_frozen_corpus(root: Path = PROJECT_ROOT) -> tuple[FrozenCorpus, list, list]:
    """Validate checked-out artifacts against HEAD without updating the index."""
    try:
        root = root.resolve()
        entries = {}
        for record in _git(root, "ls-tree", "-rz", "HEAD", "--", *ARTIFACT_PATHS,
                           "knowledge_base").split(b"\0"):
            if not record:
                continue
            header, path = record.split(b"\t", 1)
            mode, kind, blob = header.decode("ascii").split()
            if kind == "blob" and mode in ("100644", "100755"):
                entries[path.decode("utf-8")] = blob

        artifacts = {}
        raw = {}
        for path in ARTIFACT_PATHS:
            if path not in entries:
                raise CorpusValidationError("Frozen artifact is not tracked at HEAD")
            file = root / path
            if not file.is_file() or file.resolve() != file:
                raise CorpusValidationError("Frozen artifact must be a local regular file")
            data = canonical_text(file.read_bytes())
            blob = entries[path]
            if data != canonical_text(_git(root, "cat-file", "blob", blob)):
                raise CorpusValidationError("Frozen artifact differs from HEAD")
            raw[path] = data
            artifacts[path] = {"git_blob": blob, "lf_sha256": _sha256(data)}
        available = {
            path.relative_to(root).as_posix()
            for path in (root / "knowledge_base").rglob("*")
            if path.is_file() and path.resolve() == path
        }
        manifest = _read_json(raw[MANIFEST_PATH])
        chunks = [_read_json(line) for line in raw[CHUNKS_PATH].splitlines()]
        sources, coverage = validate_records(
            manifest,
            chunks,
            _read_json(raw[QUESTIONS_PATH]),
            tracked_paths=entries,
            available_paths=available,
        )
    except (OSError, UnicodeError, RuntimeError):
        raise CorpusValidationError("Unable to read frozen benchmark files") from None
    identity = FrozenCorpus(
        DOCUMENT_COUNT, CHUNK_COUNT, sources, QUESTION_COUNT, REQUIRED_SOURCE_COUNT,
        coverage, _identity("frozen-corpus-v1", {"artifacts": artifacts}), artifacts,
    )
    return identity, manifest["documents"], chunks


def validate_frozen_corpus(root: Path = PROJECT_ROOT) -> FrozenCorpus:
    return load_frozen_corpus(root)[0]


def embedding_recipe_sha256(recipe: dict) -> str:
    """Fingerprint a complete recipe. A valid digest does not imply approval."""
    descriptions = {
        "model_provenance", "tokenizer_provenance", "tokenization", "truncation",
        "pooling", "normalization", "document_input", "query_input", "runtime_provider",
    }
    digests = {"model_sha256", "tokenizer_sha256"}
    fields = descriptions | digests | {"dimensions", "dependency_versions"}
    if not isinstance(recipe, dict) or set(recipe) != fields:
        raise CorpusValidationError("Incomplete or invalid embedding recipe")
    versions = recipe["dependency_versions"]
    if (
        not all(_nonblank(recipe[key]) for key in descriptions)
        or not all(_digest(recipe[key]) for key in digests)
        or type(recipe["dimensions"]) is not int
        or recipe["dimensions"] != EMBEDDING_DIMENSIONS
        or not isinstance(versions, dict)
        or not {"python", "numpy", "onnxruntime", "tokenizers"} <= versions.keys()
        or not all(_nonblank(key) and _nonblank(value) for key, value in versions.items())
    ):
        raise CorpusValidationError("Incomplete or invalid embedding recipe")
    return _identity("benchmark-embedding-recipe-v1", {"recipe": recipe})


def validate_benchmark_schema_name(name: str) -> str:
    if not isinstance(name, str) or not _SCHEMA.fullmatch(name):
        raise CorpusValidationError("Schema must match bench_<16 lowercase hex>")
    return name


def benchmark_identity(corpus_sha256: str, recipe_sha256: str) -> tuple[str, str]:
    """Compute a candidate schema and retain its full digest for collision checks."""
    if not _digest(corpus_sha256) or not _digest(recipe_sha256):
        raise CorpusValidationError("Invalid benchmark identity digest")
    digest = _identity("benchmark-publication-v1", {
        "corpus_sha256": corpus_sha256, "recipe_sha256": recipe_sha256,
    })
    return validate_benchmark_schema_name(f"bench_{digest[:16]}"), digest
