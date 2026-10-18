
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
        lambda query, match_count, client: expected_results[:match_count],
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


def test_search_rejects_invalid_match_count():
    try:
        main.SearchRequest(query="test query", match_count=21)
    except ValidationError:
        pass
    else:
        raise AssertionError("SearchRequest accepted match_count above 20")
