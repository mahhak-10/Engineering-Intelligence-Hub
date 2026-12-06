"""Offline tests for discovery and exact chat-filter length compatibility."""

import json
from itertools import count

import httpx
import pytest
from pydantic import ValidationError

from backend import filter_options, history, main

_client_ids = count(1)


@pytest.fixture
def anyio_backend():
    return "asyncio"


async def request(path, *, method="GET", json_body=None, params=None):
    client_ip = f"127.0.1.{next(_client_ids)}"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main.app, client=(client_ip, 12345)), base_url="http://test"
    ) as client:
        return await client.request(method, path, json=json_body, params=params)


@pytest.mark.parametrize(
    "field,value",
    [
        ("repo", "r" * 63),
        ("repo", "r" * 64),
        ("repo", "r" * 65),
        ("source_path", "p" * 511),
        ("source_path", "p" * 512),
        ("source_path", "p" * 513),
        ("source_path", "src/" + "long-segment/" * 300),
        ("repo", "é" * 65),
        ("source_path", "源/" + "🚀" * 513),
    ],
)
def test_chat_filter_values_above_legacy_caps_are_valid_and_exact(field, value):
    parsed = main.SearchFilters(**{field: value})
    assert getattr(parsed, field) == value


@pytest.mark.parametrize(
    "field,value",
    [
        ("repo", "r" * 1025),
        ("source_path", "p" * 4097),
    ],
)
def test_filter_values_above_shared_safety_caps_are_rejected(field, value):
    with pytest.raises(ValidationError):
        main.SearchFilters(**{field: value})


def test_shared_filter_caps_use_unicode_codepoint_counts_and_preserve_values():
    repo = "é" * 1024
    path = "源/" + "🚀" * 4094
    parsed = main.SearchFilters(repo=repo, source_path=path)
    assert len(repo) == 1024
    assert len(path) == 4096
    assert parsed.repo == repo
    assert parsed.source_path == path


@pytest.mark.anyio
async def test_unicode_filter_boundaries_fit_existing_request_body_limit(monkeypatch):
    repo = "é" * 1024
    path = "源/" + "🚀" * 4094
    scope = {"repo": repo, "source_path": path}
    seen = []
    monkeypatch.setattr(main, "embedding_client", object())
    monkeypatch.setattr(main, "search_chunks", lambda *args, **kwargs: (seen.append(kwargs["filters"]) or []))
    monkeypatch.setattr(main.history_store, "ensure_conversation", lambda *_: "00000000-0000-0000-0000-000000000001")
    monkeypatch.setattr(main.history_store, "get_history", lambda *_: [])
    monkeypatch.setattr(main.history_store, "save_exchange", lambda *args, **kwargs: None)
    response = await request(
        "/chat", method="POST",
        json_body={"question": "Q", "mode": "keyword_or", "filters": scope},
    )
    assert response.status_code == 200
    assert seen == [scope]


@pytest.mark.anyio
@pytest.mark.parametrize("endpoint", ["/search", "/chat", "/chat/stream"])
@pytest.mark.parametrize(
    "scope",
    [
        {"repo": "r" * 1025},
        {"source_path": "p" * 4097},
    ],
)
async def test_values_beyond_shared_safety_caps_return_422_before_retrieval(endpoint, scope, monkeypatch):
    def unexpected_retrieval(*args, **kwargs):
        raise AssertionError("invalid filter lengths must be rejected before retrieval")

    monkeypatch.setattr(main, "search_chunks", unexpected_retrieval)
    body = {"query": "Question?", "question": "Question?", "filters": scope}
    response = await request(endpoint, method="POST", json_body=body)
    assert response.status_code == 422


@pytest.mark.anyio
@pytest.mark.parametrize("endpoint", ["/search", "/chat", "/chat/stream"])
async def test_long_discovered_values_are_accepted_by_retrieval_endpoints(endpoint, monkeypatch):
    repo = "Repo_" + "r" * 100
    path = "src/" + "subdir/" * 400 + "File_KeepCase.ts"
    scope = {"repo": repo, "doc_type": "code", "source_path": path}
    seen = []
    monkeypatch.setattr(main, "embedding_client", object())
    monkeypatch.setattr(main, "search_chunks", lambda *args, **kwargs: (seen.append(kwargs["filters"]) or []))
    monkeypatch.setattr(main.history_store, "ensure_conversation", lambda *_: "00000000-0000-0000-0000-000000000001")
    monkeypatch.setattr(main.history_store, "get_history", lambda *_: [])
    monkeypatch.setattr(main.history_store, "save_exchange", lambda *args, **kwargs: None)
    payload = {"question": "Question?", "query": "Question?", "mode": "keyword_or", "filters": scope}

    if endpoint == "/search":
        response = await request(endpoint, method="POST", json_body=payload)
    elif endpoint == "/chat":
        response = await request(endpoint, method="POST", json_body=payload)
    else:
        response = await request(endpoint, method="POST", json_body=payload)

    assert response.status_code == 200
    assert seen == [scope]
    if endpoint == "/chat/stream":
        events = response.text.split("\n\n")
        final = next(json.loads(event.split("data: ", 1)[1]) for event in events if event.startswith("event: final"))
        assert final["config"]["filters"] == scope
    elif endpoint == "/chat":
        assert response.json()["config"]["filters"] == scope
    else:
        assert response.json()["count"] == 0


@pytest.mark.anyio
async def test_discovery_returns_long_values_without_truncation(monkeypatch):
    repo = "repo/" + "r" * 200
    path = "src/" + "segment/" * 500 + "File.ts"
    monkeypatch.setattr(filter_options, "list_repositories", lambda **_: {
        "items": [repo], "has_more": False, "next_cursor": None,
    })
    monkeypatch.setattr(filter_options, "list_source_paths", lambda **_: {
        "items": [path], "has_more": False, "next_cursor": None,
    })

    repos = await request("/filter-options/repos")
    paths = await request("/filter-options/paths", params={"repo": repo, "doc_type": "code"})

    assert repos.status_code == paths.status_code == 200
    assert repos.json()["items"] == [repo]
    assert paths.json()["items"] == [path]


@pytest.mark.anyio
async def test_path_discovery_rejects_repository_scope_above_chat_filter_bound(monkeypatch):
    monkeypatch.setattr(
        filter_options, "list_source_paths",
        lambda **_: (_ for _ in ()).throw(AssertionError("invalid scope must not query discovery")),
    )
    response = await request(
        "/filter-options/paths", params={"repo": "r" * 1025}
    )
    assert response.status_code == 422


@pytest.mark.anyio
async def test_path_discovery_preserves_long_supported_repository_scope(monkeypatch):
    repo = "Repo_" + "r" * 200
    seen = []
    monkeypatch.setattr(
        filter_options, "list_source_paths",
        lambda **kwargs: (seen.append(kwargs) or {"items": [], "has_more": False, "next_cursor": None}),
    )
    response = await request("/filter-options/paths", params={"repo": repo, "doc_type": "code"})
    assert response.status_code == 200
    assert seen[0]["repo"] == repo
    assert seen[0]["doc_type"] == "code"


def test_historical_filter_metadata_accepts_long_exact_values():
    scope = {
        "repo": "R" * 512,
        "source_path": "Src/" + "folder/" * 1000 + "Keep_Case.ts",
    }
    serialized = json.dumps(scope, ensure_ascii=False)
    restored = json.loads(serialized)
    assert history._is_valid_filter_metadata(restored)
    assert restored == scope


def test_long_scope_survives_real_history_jsonb_serialization(monkeypatch):
    executions = []

    class Cursor:
        rowcount = 1

        def execute(self, query, params=None):
            executions.append((query, params))

        def close(self):
            pass

    class Connection:
        def cursor(self):
            return Cursor()

        def commit(self):
            pass

        def rollback(self):
            pass

        def close(self):
            pass

    scope = {"repo": "r" * 1024, "source_path": "源/" + "🚀" * 4094}
    monkeypatch.setattr(history, "get_connection", Connection)
    history.save_exchange(
        "conversation", "Question", "Answer", [], [], 1, "vector", False, filters=scope
    )
    saved_json = next(params[2] for query, params in executions if "'assistant'" in query and "%s::jsonb" in query)
    assert json.loads(saved_json)["filters"] == scope


@pytest.mark.anyio
@pytest.mark.parametrize(
    "filters",
    [
        {"repo": ""},
        {"repo": "   "},
        {"source_path": ""},
        {"source_path": "\t\n"},
        {"repo": 4},
        {"source_path": ["path"]},
    ],
)
async def test_blank_and_malformed_filters_remain_rejected(filters):
    response = await request(
        "/chat", method="POST", json_body={"question": "Question?", "filters": filters}
    )
    assert response.status_code == 422

