import hashlib
import json
import subprocess
import sys

import pytest

from evaluation import benchmark_corpus as corpus
from evaluation import provision_staging_corpus as provision
from scripts.review_frozen_corpus import review_candidate


@pytest.fixture
def records():
    paths = [f"knowledge_base/fixture/Source{i}.md" for i in range(44)]
    manifest = {"documents": [
        {"path": path, "repo": "fixture", "type": "doc"} for path in paths
    ]}
    chunks = []
    for i in range(641):
        ordinal, source_index = divmod(i, len(paths))
        path = paths[source_index]
        text = f"fixture chunk {i}"
        start = ordinal + 1 if source_index % 2 else None
        offset = ordinal if start is None else start
        digest = hashlib.sha256(f"{path}|{offset}|{text}".encode()).hexdigest()
        chunks.append({
            "source_path": path, "repo": "fixture", "doc_type": "doc", "text": text,
            "start_line": start, "end_line": start, "token_count": 3,
            "symbol": None, "heading_path": None, "content_hash": digest,
            "chunk_id": digest,
        })
    questions = [
        {
            "id": f"q{i}", "question": "Fixture?", "type": "fixture",
            "reference_answer": "Fixture", "answerable": True,
            "expected_sources": [paths[i % 28]],
        }
        for i in range(45)
    ]
    return manifest, chunks, questions, set(paths)


def validate(records, *, available_paths=None):
    manifest, chunks, questions, paths = records
    return corpus.validate_records(
        manifest, chunks, questions, tracked_paths=paths,
        available_paths=paths if available_paths is None else available_paths,
    )


def test_synthetic_candidate_is_valid_and_approved_for_local_use():
    preview = review_candidate()
    assert (
        preview["document_count"], preview["chunk_count"], preview["chunk_source_count"],
        preview["question_count"], preview["required_sources_covered"],
    ) == (44, 641, 44, 45, 28)
    assert preview["unaffected_chunks"] == 608
    assert preview["status"] == "approved_revision"
    assert preview["corpus_sha256"] == provision.APPROVED_CORPUS
    assert preview["embedding_recipe_sha256"] == provision.APPROVED_RECIPE
    assert preview["schema"].startswith("bench_")


@pytest.mark.parametrize(("index", "message"), [
    (0, "44 frozen manifest documents"),
    (1, "641 frozen chunks"),
    (2, "45 frozen questions"),
])
def test_wrong_record_counts(records, index, message):
    collection = records[0]["documents"] if index == 0 else records[index]
    collection.pop()
    with pytest.raises(corpus.CorpusValidationError, match=message):
        validate(records)


@pytest.mark.parametrize(("field", "message"), [
    ("content_hash", "content hash mismatch"),
    ("chunk_id", "deterministic chunk ID mismatch"),
])
def test_chunk_hashes_are_recomputed(records, field, message):
    records[1][0][field] = "0" * 64
    with pytest.raises(corpus.CorpusValidationError, match=message):
        validate(records)


def test_duplicate_chunk_id(records):
    records[1][1] = records[1][0].copy()
    with pytest.raises(corpus.CorpusValidationError, match="Duplicate frozen chunk ID"):
        validate(records)


def test_missing_or_wrong_case_source(records):
    paths = records[3].copy()
    source = records[0]["documents"][0]["path"]
    paths.remove(source)
    paths.add(source.lower())
    with pytest.raises(corpus.CorpusValidationError, match="filename casing"):
        validate(records, available_paths=paths)


def test_missing_chunk_source(records):
    chunks = records[1]
    missing = chunks[-1]["source_path"]
    for index, chunk in enumerate(chunks):
        if chunk["source_path"] == missing:
            replacement = chunks[1].copy()
            replacement["start_line"] = replacement["end_line"] = index + 1000
            digest = hashlib.sha256(
                f"{replacement['source_path']}|{index + 1000}|{replacement['text']}".encode()
            ).hexdigest()
            replacement["content_hash"] = replacement["chunk_id"] = digest
            chunks[index] = replacement
    with pytest.raises(corpus.CorpusValidationError, match="cover all 44"):
        validate(records)


def test_missing_required_source(records):
    for question in records[2]:
        if question["expected_sources"] == ["knowledge_base/fixture/Source0.md"]:
            question["expected_sources"] = ["knowledge_base/fixture/absent.md"]
    with pytest.raises(corpus.CorpusValidationError, match="coverage is incomplete"):
        validate(records)


def test_rejects_wrong_case_in_required_source(records):
    path = records[2][0]["expected_sources"][0]
    records[2][0]["expected_sources"] = [path.lower()]
    with pytest.raises(corpus.CorpusValidationError, match="question source filename casing"):
        validate(records)


@pytest.mark.parametrize("path", [
    "/knowledge_base/fixture.md", "C:/knowledge_base/fixture.md",
    "knowledge_base/../fixture.md", "knowledge_base/./fixture.md",
    "knowledge_base//fixture.md", "knowledge_base/fixture.md ",
    "knowledge_base/fixture.md.", "knowledge_base/NUL.md",
    "knowledge_base\\fixture.md",
])
def test_rejects_noncanonical_paths(records, path):
    records[0]["documents"][0]["path"] = path
    with pytest.raises(corpus.CorpusValidationError, match="Invalid benchmark source path"):
        validate(records)


def test_rejects_normalized_duplicate_paths(records):
    documents = records[0]["documents"]
    documents[1]["path"] = documents[0]["path"].lower()
    with pytest.raises(corpus.CorpusValidationError, match="Duplicate normalized manifest"):
        validate(records)


@pytest.mark.parametrize("field", ["doc_type", "repo", "source_path"])
def test_requires_chunk_metadata_to_match_manifest(records, field):
    records[1][0][field] = (
        "knowledge_base/fixture/unlisted.md" if field == "source_path" else "other"
    )
    with pytest.raises(corpus.CorpusValidationError, match="metadata differs"):
        validate(records)


def test_requires_complete_chunk_record(records):
    del records[1][0]["text"]
    with pytest.raises(corpus.CorpusValidationError, match="Malformed frozen chunk"):
        validate(records)


def test_lf_checkout_identity_and_stable_ordering(records, tmp_path, monkeypatch):
    manifest, chunks, questions, paths = records
    texts = {
        corpus.MANIFEST_PATH: json.dumps(manifest, indent=2) + "\n",
        corpus.CHUNKS_PATH: "".join(json.dumps(row) + "\n" for row in chunks),
        corpus.QUESTIONS_PATH: json.dumps(questions, indent=2) + "\n",
    }
    for name in {*texts, *paths}:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(texts.get(name, "fixture").encode())
    blobs = {
        name: hashlib.sha256(text.encode()).hexdigest() for name, text in texts.items()
    }
    order = sorted(set(texts) | paths)

    def fake_git(_root, action, *args):
        if action == "ls-tree":
            return b"".join(
                f"100644 blob {blobs.get(name, '0' * 64)}\t{name}\0".encode()
                for name in order
            )
        assert action == "cat-file" and args[0] == "blob"
        return next(texts[name].encode() for name, blob in blobs.items() if blob == args[1])

    monkeypatch.setattr(corpus, "_git", fake_git)
    lf_preview = provision.build_preview(tmp_path)
    order.reverse()
    for name, text in texts.items():
        (tmp_path / name).write_bytes(text.replace("\n", "\r\n").encode())
    assert provision.build_preview(tmp_path) == lf_preview

    (tmp_path / corpus.QUESTIONS_PATH).write_bytes(b"private unexpected content")
    with pytest.raises(corpus.CorpusValidationError, match="differs from HEAD") as failure:
        provision.build_preview(tmp_path)
    assert "private unexpected content" not in str(failure.value)


@pytest.fixture
def recipe():
    return {
        "model_sha256": "a" * 64, "tokenizer_sha256": "b" * 64,
        "model_provenance": "fixture export", "tokenizer_provenance": "fixture revision",
        "tokenization": "fixture tokenizer with special tokens",
        "truncation": "right at 512 tokens", "pooling": "CLS", "normalization": "L2",
        "document_input": "unchanged chunk", "query_input": "unchanged question",
        "dimensions": 384, "runtime_provider": "CPUExecutionProvider",
        "dependency_versions": {"python": "3.10", "numpy": "2", "onnxruntime": "1", "tokenizers": "0.23"},
    }


def test_recipe_identity_canonicalizes_mapping_order(recipe):
    digest = corpus.embedding_recipe_sha256(recipe)
    recipe["dependency_versions"] = dict(reversed(list(recipe["dependency_versions"].items())))
    assert corpus.embedding_recipe_sha256(dict(reversed(list(recipe.items())))) == digest


@pytest.mark.parametrize("field", ["model_provenance", "tokenizer_sha256", "truncation"])
def test_incomplete_embedding_recipe_is_rejected(recipe, field):
    del recipe[field]
    with pytest.raises(corpus.CorpusValidationError, match="embedding recipe"):
        corpus.embedding_recipe_sha256(recipe)


@pytest.mark.parametrize(("field", "value"), [
    ("model_sha256", "c" * 64), ("tokenizer_sha256", "c" * 64),
    ("query_input", "prefix the question"), ("runtime_provider", "other provider"),
])
def test_recipe_changes_change_benchmark_identity(recipe, field, value):
    first = corpus.benchmark_identity("0" * 64, corpus.embedding_recipe_sha256(recipe))
    recipe[field] = value
    second = corpus.benchmark_identity("0" * 64, corpus.embedding_recipe_sha256(recipe))
    assert first != second
    for name, digest in (first, second):
        assert corpus.validate_benchmark_schema_name(name) == f"bench_{digest[:16]}"
        assert len(digest) == 64


@pytest.mark.parametrize("name", [
    None, "public", "abl_12345678", "bench_12345678", "bench_1234567890ABCDE0",
    "bench_1234567890abcdef;drop", "bench_1234567890abcdef\n",
])
def test_rejects_invalid_schema_identifiers(name):
    with pytest.raises(corpus.CorpusValidationError, match="Schema must match"):
        corpus.validate_benchmark_schema_name(name)


def test_offline_preview_does_not_import_runtime_clients_or_access_network():
    code = """
import sys

def audit(event, args):
    if event.startswith("socket."):
        raise AssertionError("Unexpected network access")
    if event == "import" and args[0].split(".")[0] in {
        "backend", "pg8000", "dotenv", "onnxruntime", "tokenizers", "httpx", "openai"
    }:
        raise AssertionError("Unexpected runtime import")
    if event == "open" and isinstance(args[0], str) and ".env" in args[0]:
        raise AssertionError("Unexpected dotenv file access")

sys.addaudithook(audit)
import json
from scripts.review_frozen_corpus import review_candidate
print(json.dumps(review_candidate()))
"""
    result = subprocess.run(
        [sys.executable, "-B", "-c", code], cwd=corpus.PROJECT_ROOT,
        check=True, capture_output=True, text=True,
    )
    assert json.loads(result.stdout) == review_candidate()
    assert not result.stderr


def test_cli_rejects_unsupported_arguments_without_echoing_values(capsys):
    with pytest.raises(SystemExit) as failure:
        provision.main(["--apply", "private connection value"])
    assert failure.value.code == 2
    message = capsys.readouterr().err
    assert "Invalid provisioning arguments" in message
    assert "private connection value" not in message


def test_cli_validation_errors_are_sanitized(records, monkeypatch, capsys):
    records[0]["documents"][0]["path"] = "postgresql://user:private@example.invalid/db"
    monkeypatch.setattr(provision, "validate_frozen_corpus", lambda _root: validate(records))
    with pytest.raises(SystemExit) as failure:
        provision.main([])
    assert failure.value.code == 1
    output = capsys.readouterr()
    assert not output.out
    assert output.err == "Frozen corpus provisioning failed: Invalid benchmark source path\n"
