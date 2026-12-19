"""Explicit routing for the approved frozen corpus, separate from app and ablations."""

import math
import os
import sys
from dataclasses import dataclass
from pathlib import Path

from evaluation.benchmark_corpus import (
    EMBEDDING_DIMENSIONS,
    PROJECT_ROOT,
    benchmark_identity,
    validate_benchmark_schema_name,
    validate_frozen_corpus,
)
from evaluation.benchmark_publication import PublicationError, inspect_destination, verify_expected_embeddings
from evaluation.provision_staging_corpus import (
    APPROVED_CORPUS,
    APPROVED_RECIPE,
    _configured_pooler,
    _configured_target,
    _load_local,
    _prepare,
    _transaction,
    load_approval,
)


class BenchmarkRoutingError(ValueError):
    """An evaluation routing error safe to surface to the operator."""


@dataclass(frozen=True)
class BenchmarkRoute:
    schema: str
    publication_sha256: str
    isolated: bool = False

    def __post_init__(self):
        expected_schema, expected_digest = benchmark_identity(APPROVED_CORPUS, APPROVED_RECIPE)
        if (type(self.schema) is not str or type(self.publication_sha256) is not str
                or type(self.isolated) is not bool
                or self.schema != expected_schema or self.publication_sha256 != expected_digest):
            raise BenchmarkRoutingError("Frozen benchmark schema or publication identity is not approved")
        validate_benchmark_schema_name(self.schema)

    def provenance(self, mode):
        return {
            "schema": self.schema,
            "publication_sha256": self.publication_sha256,
            "corpus_sha256": APPROVED_CORPUS,
            "embedding_recipe_sha256": APPROVED_RECIPE,
            "retrieval_mode": mode,
        }

def bootstrap_benchmark_cli():
    if any(arg.split("=", 1)[0] in ("--frozen-benchmark", "--publication-sha256")
           for arg in sys.argv[1:]):
        os.environ["PYTHON_DOTENV_DISABLED"] = "1"


def add_benchmark_arguments(parser):
    parser.add_argument("--frozen-benchmark", action="store_true")
    parser.add_argument("--publication-sha256")
    parser.add_argument("--isolated-evaluation", action="store_true")


def parse_benchmark_route(args):
    if not args.frozen_benchmark:
        if args.publication_sha256 is not None or getattr(args, "isolated_evaluation", False):
            raise BenchmarkRoutingError("Benchmark routing options require --frozen-benchmark")
        return None
    if getattr(args, "schema", None) is not None:
        raise BenchmarkRoutingError("--frozen-benchmark cannot be combined with --schema")
    schema, _ = benchmark_identity(APPROVED_CORPUS, APPROVED_RECIPE)
    isolated = bool(getattr(args, "isolated_evaluation", False))
    if isolated and getattr(args, "staging", False):
        raise BenchmarkRoutingError("Isolated evaluation cannot be combined with --staging")
    return BenchmarkRoute(schema, args.publication_sha256, isolated)


def _require_database_integration(isolated=False):
    # Managed staging remains blocked; only the explicitly selected local target is enabled.
    if isolated is not True:
        raise BenchmarkRoutingError("Frozen benchmark execution requires --isolated-evaluation")


@dataclass(frozen=True)
class VerifiedBenchmarkExecution:
    """Own a fresh, independently verified read-only snapshot for each operation."""

    route: BenchmarkRoute
    root: Path = PROJECT_ROOT

    def __post_init__(self):
        if not self.route.isolated:
            _require_database_integration()
        if type(self.route) is not BenchmarkRoute:
            raise BenchmarkRoutingError("A validated benchmark route is required")
        local = _load_local(self.root)
        publication = local.publication
        if (publication.schema != self.route.schema
                or publication.publication_sha256 != self.route.publication_sha256):
            raise BenchmarkRoutingError("Local frozen publication does not match the requested route")
        target = (_configured_target(True, role="eih_reader") if self.route.isolated
                  else _configured_pooler())
        # Independently rederive vectors before opening any database transaction.
        prepared = _prepare(local, self.root)
        object.__setattr__(self, "_publication", publication)
        object.__setattr__(self, "_target", target)
        object.__setattr__(self, "_prepared", prepared)

    def _verified_operation(self, action):
        if not self.route.isolated:
            _require_database_integration()

        def verified_action(cursor):
            cursor.execute("SHOW transaction_isolation")
            mode = cursor.fetchone()
            if list(mode or ()) != ["repeatable read"]:
                raise PublicationError("Frozen benchmark requires repeatable read isolation")
            publication = self._publication
            state = (inspect_destination(cursor, publication, allow_reader=True)
                     if self.route.isolated else inspect_destination(cursor, publication))
            if state["kind"] != "complete":
                raise PublicationError("Frozen benchmark publication or backup failed structural verification")
            vector_schema = state["vector_extension"][0]
            verify_expected_embeddings(cursor, publication, self._prepared, vector_schema)
            return {"result": action(cursor, vector_schema)}

        try:
            return _transaction(
                self._target, writable=False, action=verified_action,
                required_role="eih_reader" if self.route.isolated else None,
            )["result"]
        except Exception as exc:
            if isinstance(exc, PublicationError):
                raise BenchmarkRoutingError(str(exc)) from None
            raise BenchmarkRoutingError(
                f"Frozen benchmark verification failed: {type(exc).__name__}"
            ) from None

    def search(self, query, match_count, *, mode="vector", filters=None,
               hybrid_keyword_mode="legacy", vector_weight=1.0, keyword_weight=1.0, rrf_k=None):
        from backend import retrieval

        if not self.route.isolated:
            _require_database_integration()
        if (type(query) is not str or type(match_count) is not int
                or type(mode) is not str or type(hybrid_keyword_mode) is not str
                or any(type(weight) not in (int, float) or not math.isfinite(weight)
                       for weight in (vector_weight, keyword_weight))
                or (rrf_k is not None and (type(rrf_k) is not int or rrf_k < 1))):
            raise BenchmarkRoutingError("Invalid frozen benchmark retrieval parameters")
        if filters is not None:
            if type(filters) is not dict or any(
                type(key) is not str or (value is not None and type(value) is not str)
                for key, value in filters.items()
            ):
                raise BenchmarkRoutingError("Invalid frozen benchmark filters")
            filters = filters.copy()
        retrieval._validate_search(match_count, mode, hybrid_keyword_mode, vector_weight, keyword_weight)

        def embed_query():
            client = getattr(self, "_query_client", None)
            if client is None:
                client = benchmark_embedding_client(self.route, mode, root=self.root)
                object.__setattr__(self, "_query_client", client)
            return benchmark_query_embedding(client, query)

        return retrieval._search_in_relation(
            query, match_count, mode, filters, hybrid_keyword_mode, vector_weight, keyword_weight,
            rrf_k, f"{self.route.schema}.chunks", self._verified_operation, embed_query,
        )

    def keyword_count(self, query, mode="keyword"):
        from backend import retrieval

        if type(query) is not str or type(mode) is not str or mode not in retrieval.KEYWORD_MODES:
            raise BenchmarkRoutingError("Invalid frozen benchmark keyword diagnostic parameters")
        return retrieval._count_in_relation(
            query, mode, f"{self.route.schema}.chunks", self._verified_operation,
        )

    def source_chunk(self, chunk_id):
        from backend import retrieval

        if type(chunk_id) is not str or not retrieval.CHUNK_ID_PATTERN.fullmatch(chunk_id):
            raise BenchmarkRoutingError("Invalid frozen benchmark chunk identifier")
        return retrieval._lookup_in_relation(
            chunk_id, f"{self.route.schema}.chunks", self._verified_operation,
        )

    def preflight(self):
        def report(_cursor, _vector_schema):
            publication = self._publication
            return {
                **self.route.provenance(None),
                "integrity": "independently_verified",
                "document_count": len(publication.membership.documents),
                "active_chunk_count": len(publication.membership.chunks),
                "backup_chunk_count": len(publication.membership.chunks),
                "required_sources": publication.required_sources,
            }

        return self._verified_operation(report)


def require_benchmark_execution(route):
    return VerifiedBenchmarkExecution(route)


def validate_local_benchmark(root):
    corpus = validate_frozen_corpus(root)
    return load_approval(root, corpus.corpus_sha256)


def benchmark_embedding_client(route, mode, *, root=PROJECT_ROOT):
    from backend.retrieval import KEYWORD_MODES

    if mode in KEYWORD_MODES:
        return None
    from backend.embedding_client import EmbeddingClient, PinnedEmbeddingAssets

    try:
        approval = validate_local_benchmark(root)
        recipe = approval["recipe"]
        model = root / "models/bge-small-en-v1.5/onnx/model.onnx"
        tokenizer = Path.home() / (
            ".cache/huggingface/hub/models--BAAI--bge-small-en-v1.5/snapshots/"
            "5c38ec7c405ec4b44b94cc5a9bb96e735b38267a/tokenizer.json"
        )
        client = EmbeddingClient(pinned_assets=PinnedEmbeddingAssets(
            model, tokenizer, recipe["model_sha256"], recipe["tokenizer_sha256"],
            recipe["model_provenance"], recipe["tokenizer_provenance"],
        ))
    except Exception as exc:
        raise BenchmarkRoutingError(
            f"Frozen benchmark embedding initialization failed: {type(exc).__name__}"
        ) from None
    if (
        getattr(client, "embedding_recipe_sha256", None) != route.provenance(mode)["embedding_recipe_sha256"]
        or client.embedding_recipe != recipe
        or client.cache is not None
    ):
        raise BenchmarkRoutingError("Frozen benchmark embedding runtime does not match the approved recipe")
    return client


def benchmark_query_embedding(client, text):
    if (
        getattr(client, "embedding_recipe_sha256", None) != APPROVED_RECIPE
        or getattr(client, "cache", False) is not None
    ):
        raise BenchmarkRoutingError("Frozen benchmark retrieval requires the approved query embedding recipe")
    vectors = client.embed([text])
    if not isinstance(vectors, (list, tuple)) or len(vectors) != 1:
        raise BenchmarkRoutingError("Frozen benchmark query embedding is invalid")
    vector = vectors[0]
    if (
        not isinstance(vector, (list, tuple)) or len(vector) != EMBEDDING_DIMENSIONS
        or any(type(value) not in (float, int) or abs(value) > 1.000001
               or not math.isfinite(value) for value in vector)
        or abs(math.hypot(*vector) - 1.0) > 1e-6
    ):
        raise BenchmarkRoutingError("Frozen benchmark query embedding is invalid")
    return vector
