
from pydantic import ValidationError

from backend import main


class FakeCache:
    def close(self):
        pass


class FakeEmbeddingClient:
    def __init__(self):
        self.cache = FakeCache()


def test_search_returns_results(monkeypatch):
    expected_results = [
        {
            "chunk_id": "test-chunk",
            "source_path": "knowledge_base/requests_corpus/docs/quickstart.rst",
            "doc_type": "doc",
            "repo": "requests",
            "heading_path": "Timeouts",
            "symbol": None,
            "start_line": 1,
            "end_line": 10,
            "text": "Configure a timeout for a request.",
            "similarity": 0.85,
        }
    ]

    monkeypatch.setattr(main, "embedding_client", FakeEmbeddingClient())
    monkeypatch.setattr(
        main,
        "search_chunks",
        lambda query, match_count, client, mode="vector", filters=None: expected_results[:match_count],
    )

    route = next(
        route
        for route in main.app.routes
        if getattr(route, "path", None) == "/search"
        and "POST" in getattr(route, "methods", set())
    )
    assert route.endpoint is main.search
    body = route.endpoint(
        main.SearchRequest(query="How do I set a timeout?", match_count=5)
    )
    assert body["query"] == "How do I set a timeout?"
    assert body["count"] == 1
    assert body["results"][0]["chunk_id"] == "test-chunk"
    assert body["results"][0]["similarity"] == 0.85


def test_keyword_mode_debug_uses_simple_config(monkeypatch):
    expected_results = [{"chunk_id": "identifier-hit", "similarity": 0.5}]
    monkeypatch.setattr(main, "embedding_client", None)
    monkeypatch.setattr(
        main,
        "search_chunks",
        lambda query, match_count, client, mode="vector", filters=None: expected_results,
    )

    body = main.search(
        main.SearchRequest(
            query="ECONNABORTED", mode="keyword", debug=True
        )
    )

    assert body["count"] == 1
    assert body["results"] == expected_results
    assert body["debug"] == {
        "mode": "keyword",
        "text_search_config": "simple",
        "filters": {},
    }


def test_search_request_rejects_unknown_mode():
    try:
        main.SearchRequest(query="identifier", mode="lexical")
    except ValidationError:
        pass
    else:
        raise AssertionError("SearchRequest accepted an unknown retrieval mode")


def test_search_filter_schema_rejects_unknown_fields():
    try:
        main.SearchRequest(
            query="query", filters={"repo": "requests", "embedding": "bad"}
        )
    except ValidationError:
        pass
    else:
        raise AssertionError("SearchRequest silently accepted an unknown filter")


def test_search_rejects_invalid_match_count():
    try:
        main.SearchRequest(query="test query", match_count=21)
    except ValidationError:
        pass
    else:
        raise AssertionError("SearchRequest accepted match_count above 20")


def test_source_endpoint_validates_id_and_returns_metadata(monkeypatch):
    row = {
        "chunk_id": "a" * 64, "source_path": "src/client.js", "repo": "axios",
        "doc_type": "code", "heading_path": "dispatchRequest", "symbol": None,
        "start_line": 10, "end_line": 20, "text": "full source text",
    }
    monkeypatch.setattr(main, "get_source_chunk", lambda chunk_id: row)
    result = main.source("a" * 64)
    assert result["id"] == "a" * 64
    assert result["path"] == "src/client.js"
    assert result["text"] == "full source text"


def test_source_endpoint_returns_404_for_unknown_id(monkeypatch):
    from fastapi import HTTPException
    monkeypatch.setattr(main, "get_source_chunk", lambda chunk_id: None)
    try:
        main.source("a" * 64)
    except HTTPException as exc:
        assert exc.status_code == 404
    else:
        raise AssertionError("Unknown source id did not return 404")


def test_source_endpoint_rejects_malformed_id():
    from fastapi import HTTPException
    try:
        main.source("../../etc/passwd")
    except HTTPException as exc:
        assert exc.status_code == 422
    else:
        raise AssertionError("Malformed source id was accepted")
