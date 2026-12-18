"""Compute review-only identities for the synthetic incident candidate without Git writes."""

import json
import subprocess
from collections import Counter
from pathlib import Path

from evaluation import benchmark_corpus as corpus
from evaluation.provision_staging_corpus import APPROVED_CORPUS, load_approval


HISTORICAL_CHECKPOINT = "a6231f37f12ecf5cd138d556c1fc1f2343e29879"
INCIDENTS = frozenset({
    "knowledge_base/incidents/axios-interceptor-incident.md",
    "knowledge_base/incidents/requests-timeout-incident.md",
    "knowledge_base/incidents/ssl-certificate-incident.md",
})


def review_candidate(root=corpus.PROJECT_ROOT):
    root = Path(root).resolve()
    raw = {}
    artifacts = {}
    for path in corpus.ARTIFACT_PATHS:
        raw[path] = corpus.canonical_text((root / path).read_bytes())
        blob = subprocess.check_output(
            ["git", "hash-object", "--stdin"], input=raw[path], cwd=root, timeout=30,
        ).decode("ascii").strip()
        artifacts[path] = {"git_blob": blob, "lf_sha256": corpus._sha256(raw[path])}
    manifest = corpus._read_json(raw[corpus.MANIFEST_PATH])
    current_lines = raw[corpus.CHUNKS_PATH].splitlines(keepends=True)
    historic_lines = corpus.canonical_text(corpus._git(
        root, "show", f"{HISTORICAL_CHECKPOINT}:{corpus.CHUNKS_PATH}",
    )).splitlines(keepends=True)
    records = [corpus._read_json(line) for line in current_lines]
    current_unchanged = [
        line for line, record in zip(current_lines, records) if record["source_path"] not in INCIDENTS
    ]
    historic_unchanged = [
        line for line in historic_lines if corpus._read_json(line)["source_path"] not in INCIDENTS
    ]
    if current_unchanged != historic_unchanged or len(current_unchanged) != 608:
        raise corpus.CorpusValidationError("Candidate changed a non-incident chunk")
    tracked = {
        p.decode("utf-8") for p in corpus._git(
            root, "ls-tree", "-rz", "--name-only", HISTORICAL_CHECKPOINT, "--", "knowledge_base",
        ).split(b"\0") if p
    }
    available = {
        p.relative_to(root).as_posix()
        for p in (root / "knowledge_base").rglob("*") if p.is_file() and p.resolve() == p
    }
    questions = corpus._read_json(raw[corpus.QUESTIONS_PATH])
    historical_questions = corpus._read_json(corpus._git(
        root, "show", f"{HISTORICAL_CHECKPOINT}:{corpus.QUESTIONS_PATH}",
    ))
    changed = [before["id"] for before, after in zip(historical_questions, questions)
               if before != after]
    if ([q["id"] for q in questions] != [q["id"] for q in historical_questions]
            or changed != ["q030", "q031", "q033"]
            or any(before["expected_sources"] != after["expected_sources"]
                   for before, after in zip(historical_questions, questions))):
        raise corpus.CorpusValidationError("Candidate changed question IDs, sources, or unrelated questions")
    sources, coverage = corpus.validate_records(
        manifest, records, questions, tracked_paths=tracked, available_paths=available,
    )
    for path in INCIDENTS:
        if b"fictional, synthetic benchmark material" not in (root / path).read_bytes():
            raise corpus.CorpusValidationError("Candidate incident lacks a fiction designation")
    recipe = load_approval(root, APPROVED_CORPUS)["recipe_sha256"]
    candidate = corpus._identity("frozen-corpus-v1", {"artifacts": artifacts})
    status = "approved_revision" if candidate == APPROVED_CORPUS else "review_only_unapproved"
    schema, publication = corpus.benchmark_identity(candidate, recipe)
    return {
        "status": status,
        "historical_checkpoint": HISTORICAL_CHECKPOINT,
        "corpus_sha256": candidate,
        "embedding_recipe_sha256": recipe,
        "publication_sha256": publication,
        "schema": schema,
        "document_count": len(manifest["documents"]),
        "chunk_count": len(records),
        "chunk_source_count": sources,
        "required_sources_covered": coverage,
        "question_count": len(questions),
        "revised_questions": changed,
        "unaffected_chunks": len(current_unchanged),
        "replacement_chunks_by_source": dict(Counter(
            r["source_path"] for r in records if r["source_path"] in INCIDENTS
        )),
        "artifacts": artifacts,
    }


if __name__ == "__main__":
    print(json.dumps(review_candidate(), indent=2, sort_keys=True))
