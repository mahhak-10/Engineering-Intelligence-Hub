"""Contract tests for richer, historical-safe source attribution.

Source provenance fields are additive optional metadata. Invalid optional
values must not invalidate the retrieved source or change its citation slot.
"""

import copy
import json

import pytest

from backend import db, main, retrieval
from backend.chat import StaticLLMClient, prepare_context, public_sources
from backend.history import save_exchange


SUPPORTED_TYPES = ("code", "doc", "issue", "incident")
RETRIEVAL_MODES = (
    "vector", "hybrid", "keyword", "keyword_or",
    "keyword_identifier", "keyword_combined",
)


def source_row(chunk_id="chunk-1", **overrides):
    return {
        "chunk_id": chunk_id,
        "source_path": f"knowledge_base/example/{chunk_id}.md",
        "repo": "example-repo",
        "doc_type": "doc",
        "heading_path": "Reference > Details",
        "symbol": "Example.run",
        "start_line": 4,
        "end_line": 12,
        "page_number": None,
        "text": "A source excerpt with useful context.",
        "similarity": 0.82,
        "keyword_score": 0.13,
        "hybrid_score": 0.031,
        **overrides,
    }


def test_public_sources_exposes_verified_optional_provenance_without_mutating_rows():
    row = source_row(repo="répo-東京", source_path="indexed/δ/feature file.py", symbol="Café.run")
    before = copy.deepcopy(row)

    source = public_sources([row], "vector")[0]

    assert source["repo"] == "répo-東京"
    assert source["type"] == "doc"
    assert source["symbol"] == "Café.run"
    assert source["id"] == "chunk-1"
    assert source["path"] == "indexed/δ/feature file.py"
    assert source["heading"] == "Reference > Details"
    assert source["start_line"] == 4
    assert source["end_line"] == 12
    assert source["page_number"] is None
    assert source["snippet"] == row["text"]
    assert source["score"] == 0.82
    assert source["score_metadata"]["metric"] == "cosine_similarity"
    assert not {"url", "repository_url", "branch", "commit", "revision", "language", "title"} & source.keys()
    assert row == before


@pytest.mark.parametrize("doc_type", SUPPORTED_TYPES)
def test_public_sources_maps_each_supported_doc_type_to_type(doc_type):
    source = public_sources([source_row(doc_type=doc_type)], "keyword")[0]
    assert source["type"] == doc_type
    assert "doc_type" not in source


@pytest.mark.parametrize(
    "overrides",
    [
        {"symbol": None},
        {"repo": None, "doc_type": None},
        {"repo": "  ", "symbol": ""},
        {"repo": 123, "symbol": ["not", "text"]},
        {"doc_type": "unknown"},
        {"repo": {"name": "repo"}, "doc_type": None, "symbol": False},
    ],
    ids=["missing-symbol", "missing-repo-type", "blank-strings", "wrong-types", "unknown-type", "malformed-metadata"],
)
def test_invalid_or_missing_optional_provenance_is_omitted_not_inferred(overrides):
    source = public_sources([source_row(**overrides)], "vector")[0]
    expected = {
        "repo": overrides.get("repo", "example-repo"),
        "type": overrides.get("doc_type", "doc"),
        "symbol": overrides.get("symbol", "Example.run"),
    }
    for key, value in expected.items():
        if isinstance(value, str) and value.strip() and (key != "type" or value in SUPPORTED_TYPES):
            assert source.get(key) == value
        else:
            assert key not in source
    assert source["id"] == "chunk-1"
    assert source["path"] == "knowledge_base/example/chunk-1.md"
    assert source["snippet"] == "A source excerpt with useful context."


def test_long_stored_provenance_is_not_trimmed_truncated_or_checked_as_a_filter():
    repo = "仓庫-" + "r" * 1100
    path = "indexed/" + "segment" * 800 + "/源.py"
    symbol = "Δ" + "VeryLongSymbol" * 70

    source = public_sources([source_row(repo=repo, source_path=path, symbol=symbol)], "vector")[0]

    assert source["repo"] == repo
    assert source["path"] == path
    assert source["symbol"] == symbol


def test_public_sources_keeps_source_identity_order_and_legacy_score_fields():
    rows = [
        source_row("first", repo="repo-A", doc_type="code", symbol="First.run"),
        source_row("second", repo="repo-B", doc_type="issue", symbol=None, similarity=0.41),
    ]

    sources = public_sources(rows, "hybrid")

    assert [item["id"] for item in sources] == ["first", "second"]
    assert [(item["repo"], item["type"], item.get("symbol")) for item in sources] == [
        ("repo-A", "code", "First.run"),
        ("repo-B", "issue", None),
    ]
    assert [item["score"] for item in sources] == [0.82, 0.41]
    assert [item["score_metadata"]["ranking_metric"] for item in sources] == [
        "reciprocal_rank_fusion", "reciprocal_rank_fusion",
    ]


@pytest.mark.parametrize("mode", RETRIEVAL_MODES)
def test_each_retrieval_sql_projection_contains_source_provenance(mode):
    sql = {
        "vector": retrieval.VECTOR_SEARCH_SQL,
        "hybrid": retrieval.HYBRID_SEARCH_SQL,
        "keyword": retrieval.KEYWORD_SEARCH_SQL,
        "keyword_or": retrieval.KEYWORD_TSQUERY_SQL,
        "keyword_identifier": retrieval.KEYWORD_TSQUERY_SQL,
        "keyword_combined": retrieval.KEYWORD_COMBINED_SQL,
    }[mode]

    assert "repo" in sql
    assert "doc_type" in sql
    assert "symbol" in sql


@pytest.mark.parametrize("mode", RETRIEVAL_MODES)
def test_context_preparation_and_serialization_preserve_retrieved_provenance(mode):
    rows = [
        source_row("first", repo="axios", doc_type="code", symbol="Axios.request"),
        source_row("second", repo="requests", doc_type="issue", symbol=None),
    ]

    context, truncated = prepare_context(rows)
    sources = public_sources(context, mode)

    assert not truncated
    assert [(item["id"], item["repo"], item["type"]) for item in sources] == [
        ("first", "axios", "code"), ("second", "requests", "issue"),
    ]
    assert [item.get("symbol") for item in sources] == ["Axios.request", None]


async def extract_final(response):
    frames = [
        part.decode() if isinstance(part, bytes) else part
        async for part in response.body_iterator
    ]
    return next(
        json.loads(line.removeprefix("data: "))
        for frame in frames if frame.startswith("event: final")
        for line in frame.splitlines() if line.startswith("data: ")
    )


@pytest.mark.anyio
async def test_normal_streaming_and_persistence_keep_identical_scoped_source_provenance(monkeypatch):
    monkeypatch.setenv("EIH_TEST_STUB_LLM", "0")
    monkeypatch.setenv("CHAT_ABSTENTION_ENABLED", "false")
    rows = [
        source_row("first", repo="axios", doc_type="code", symbol="Axios.request"),
        source_row("second", repo="axios", doc_type="doc", symbol=None),
    ]
    monkeypatch.setattr(main, "embedding_client", object())
    monkeypatch.setattr(main, "search_chunks", lambda *args, **kwargs: rows)
    monkeypatch.setattr(main, "get_llm_client", lambda: StaticLLMClient(json.dumps({
        "answer": "Claims [1] and [2].", "citations": [1, 2], "insufficient_evidence": False,
    })))
    monkeypatch.setattr(main.history_store, "ensure_conversation", lambda *_: "00000000-0000-0000-0000-000000000095")
    monkeypatch.setattr(main.history_store, "get_history", lambda *_: [])
    saved = []
    monkeypatch.setattr(main.history_store, "save_exchange", lambda *args, **kwargs: saved.append((args, kwargs)))

    request = main.ChatRequest(
        question="Explain the API", mode="hybrid", top_k=2,
        filters=main.SearchFilters(repo="axios", doc_type="code"),
    )
    normal = main.chat(request)
    streamed = await extract_final(await main.chat_stream(request))

    assert normal["sources"] == streamed["sources"]
    assert [(source["repo"], source["type"], source.get("symbol")) for source in normal["sources"]] == [
        ("axios", "code", "Axios.request"), ("axios", "doc", None),
    ]
    assert normal["citations"] == streamed["citations"] == [1, 2]
    assert normal["config"]["filters"] == streamed["config"]["filters"] == {"repo": "axios", "doc_type": "code"}
    assert [source["id"] for source in normal["sources"]] == ["first", "second"]
    assert saved[0][0][4] == normal["sources"]
    assert saved[1][0][4] == streamed["sources"]


@pytest.mark.anyio
async def test_scoped_zero_hit_keeps_empty_sources_citations_and_scope(monkeypatch):
    monkeypatch.setattr(main, "embedding_client", object())
    monkeypatch.setattr(main, "search_chunks", lambda *args, **kwargs: [])
    monkeypatch.setattr(main, "get_llm_client", lambda: (_ for _ in ()).throw(AssertionError("no answer generation expected")))
    monkeypatch.setattr(main.history_store, "ensure_conversation", lambda *_: "00000000-0000-0000-0000-000000000095")
    monkeypatch.setattr(main.history_store, "get_history", lambda *_: [])
    monkeypatch.setattr(main.history_store, "save_exchange", lambda *args, **kwargs: None)

    request = main.ChatRequest(question="No match", filters=main.SearchFilters(repo="missing"))
    normal = main.chat(request)
    streamed = await extract_final(await main.chat_stream(request))

    for response in (normal, streamed):
        assert response["sources"] == []
        assert response["citations"] == []
        assert response["insufficient_evidence"] is True
        assert response["config"]["filters"] == {"repo": "missing"}


def test_enriched_sources_round_trip_through_jsonb_save_and_history_response(monkeypatch):
    class SaveCursor:
        def __init__(self, connection):
            self.connection = connection

        def execute(self, query, params=None):
            self.connection.executions.append((query, params))

        def close(self):
            pass

    class SaveConnection:
        def __init__(self):
            self.executions = []
            self.closed = False

        def cursor(self):
            return SaveCursor(self)

        def commit(self):
            pass

        def rollback(self):
            raise AssertionError("unexpected rollback")

        def close(self):
            self.closed = True

    saved_connection = SaveConnection()
    monkeypatch.setattr("backend.history.get_connection", lambda: saved_connection)
    sources = public_sources([
        source_row("unicode", repo="répo", doc_type="code", symbol="温度.read"),
        source_row("legacy-like", repo="archive", doc_type="incident", symbol=None),
    ], "keyword_identifier")
    filters = {"repo": "répo", "source_path": "indexed/温度.py"}

    save_exchange(
        "conversation", "question", "answer [1]", [1], sources, 17,
        "keyword_identifier", True, filters=filters,
    )
    assistant_insert = next(
        params for query, params in saved_connection.executions if "'assistant'" in query
    )
    persisted = json.loads(assistant_insert[2])

    class HistoryCursor:
        description = [("id",), ("role",), ("content",), ("citations",), ("latency_ms",), ("created_at",)]

        def execute(self, *_args):
            pass

        def fetchall(self):
            return [(1, "assistant", "answer [1]", persisted, 17, None)]

        def close(self):
            pass

    class HistoryConnection:
        def cursor(self):
            return HistoryCursor()

        def close(self):
            pass

    monkeypatch.setattr(db, "get_connection", lambda: HistoryConnection())
    result = main.conversation_messages("00000000-0000-0000-0000-000000000095")
    historical = result["messages"][0]["citations"]

    assert historical["sources"] == sources
    assert historical["sources"][0]["repo"] == "répo"
    assert historical["sources"][0]["symbol"] == "温度.read"
    assert historical["sources"][1]["type"] == "incident"
    assert historical["sources"][1].get("symbol") is None
    assert historical["filters"] == filters
    assert historical["retrieval_mode"] == "keyword_identifier"
    assert historical["insufficient_evidence"] is True
    assert historical["indices"] == [1]
    assert saved_connection.closed

