"""Mocked contract tests for bounded source-filter discovery endpoints.

All database access is mocked. Discovery is over distinct metadata on
public.chunks, the searchable index.
"""

import httpx
import pytest

from backend import db, library, main, retrieval


@pytest.fixture
def anyio_backend():
    return "asyncio"


class DiscoveryCursor:
    """Small DB-API fake which records SELECTs and returns configured rows."""

    def __init__(self, rows):
        self.rows = rows
        self.statements = []
        self.closed = False

    def execute(self, sql, params=()):
        self.statements.append((sql, tuple(params)))

    def fetchall(self):
        return self.rows

    def close(self):
        self.closed = True


class DiscoveryConnection:
    def __init__(self, rows):
        self.db_cursor = DiscoveryCursor(rows)
        self.writes = 0
        self.closed = False

    def cursor(self):
        return self.db_cursor

    def commit(self):
        self.writes += 1

    def close(self):
        self.closed = True


async def request(path, **params):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main.app), base_url="http://test"
    ) as client:
        return await client.get(path, params=params)


def mock_connection(monkeypatch, factory):
    """Patch common DB access bindings so no future route can reach a live DB."""
    monkeypatch.setattr(db, "get_connection", factory)
    monkeypatch.setattr(retrieval, "get_connection", factory)
    monkeypatch.setattr(library, "get_connection", factory)
    monkeypatch.setattr(main, "get_connection", factory, raising=False)


@pytest.mark.anyio
async def test_repositories_default_page_uses_searchable_chunks_and_bounded_distinct_query(monkeypatch):
    connection = DiscoveryConnection([("alpha",), ("beta",), ("gamma",)])
    mock_connection(monkeypatch, lambda: connection)

    response = await request("/filter-options/repos")

    assert response.status_code == 200
    assert response.json() == {
        "items": ["alpha", "beta", "gamma"],
        "has_more": False,
        "next_cursor": None,
    }
    sql, params = connection.db_cursor.statements[0]
    assert "SELECT DISTINCT" in sql.upper()
    assert "PUBLIC.CHUNKS" in sql.upper()
    assert "PUBLIC.DOCUMENTS" not in sql.upper()
    assert sql.lstrip().upper().startswith("SELECT")
    assert "REPO IS NOT NULL" in sql.upper()
    assert "BTRIM" in sql.upper()
    assert "ORDER BY" in sql.upper()
    assert "LIMIT" in sql.upper()
    assert params[-1] == 21  # limit + 1; default page size is 20
    assert connection.writes == 0
    assert connection.closed and connection.db_cursor.closed


@pytest.mark.parametrize("limit", [0, -1, 101, "not-a-number"])
@pytest.mark.anyio
async def test_repository_limit_must_be_between_one_and_one_hundred(limit):
    response = await request("/filter-options/repos", limit=limit)
    assert response.status_code == 422


@pytest.mark.anyio
async def test_repository_valid_custom_limit_and_keyset_cursor(monkeypatch):
    connection = DiscoveryConnection([("repo-c",), ("repo-d",), ("repo-e",)])
    mock_connection(monkeypatch, lambda: connection)

    response = await request("/filter-options/repos", limit=2, cursor="repo-b")

    assert response.status_code == 200
    assert response.json() == {
        "items": ["repo-c", "repo-d"],
        "has_more": True,
        "next_cursor": "repo-d",
    }
    assert set(response.json()) == {"items", "has_more", "next_cursor"}
    sql, params = connection.db_cursor.statements[0]
    assert "repo-b" not in sql
    assert "repo-b" in params
    assert params[-1] == 3


@pytest.mark.anyio
async def test_keyset_pages_do_not_repeat_values_in_a_stable_corpus(monkeypatch):
    connections = iter([
        DiscoveryConnection([("alpha",), ("bravo",), ("charlie",)]),
        DiscoveryConnection([("charlie",), ("delta",)]),
    ])
    mock_connection(monkeypatch, lambda: next(connections))

    first = await request("/filter-options/repos", limit=2)
    second = await request(
        "/filter-options/repos", limit=2, cursor=first.json()["next_cursor"]
    )

    assert first.status_code == second.status_code == 200
    first_items = first.json()["items"]
    second_items = second.json()["items"]
    assert first_items == ["alpha", "bravo"]
    assert second_items == ["charlie", "delta"]
    assert set(first_items).isdisjoint(second_items)


@pytest.mark.parametrize("params", [
    {"cursor": ""}, {"cursor": "   "},
    {"search": ""}, {"search": "   "}, {"search": "x" * 129},
])
@pytest.mark.anyio
async def test_blank_or_overlong_repository_discovery_values_are_rejected(params):
    response = await request("/filter-options/repos", **params)
    assert response.status_code == 422


@pytest.mark.anyio
async def test_repository_search_is_literal_substring_and_bound(monkeypatch):
    connection = DiscoveryConnection([])
    mock_connection(monkeypatch, lambda: connection)

    response = await request("/filter-options/repos", search=r"a%_\b")

    assert response.status_code == 200
    assert response.json() == {"items": [], "has_more": False, "next_cursor": None}
    sql, params = connection.db_cursor.statements[0]
    assert "ILIKE" in sql.upper()
    assert "ESCAPE" in sql.upper()
    assert params[0] == r"%a\%\_\\b%"
    assert r"a%_\b" not in sql


@pytest.mark.anyio
async def test_path_discovery_preserves_exact_values_and_combined_scope(monkeypatch):
    stored_path = r"Repo_X/src/part%_name\file.py"
    connection = DiscoveryConnection([(stored_path,), (r"Repo_X/src/other.py",)])
    mock_connection(monkeypatch, lambda: connection)

    response = await request(
        "/filter-options/paths", repo="Repo_X", doc_type="code",
        search="part%_name", limit=10,
    )

    assert response.status_code == 200
    assert response.json() == {
        "items": [stored_path, r"Repo_X/src/other.py"],
        "has_more": False,
        "next_cursor": None,
    }
    sql, params = connection.db_cursor.statements[0]
    assert "SELECT DISTINCT" in sql.upper()
    assert "PUBLIC.CHUNKS" in sql.upper()
    assert "REPO" in sql.upper() and "DOC_TYPE" in sql.upper()
    assert "ILIKE" in sql.upper() and "ESCAPE" in sql.upper()
    assert "ORDER BY" in sql.upper() and "LIMIT" in sql.upper()
    assert "SOURCE_PATH IS NOT NULL" in sql.upper()
    assert "BTRIM" in sql.upper()
    assert "Repo_X" not in sql and "code" not in sql
    assert "Repo_X" in params and "code" in params
    assert r"%part\%\_name%" in params
    assert params[-1] == 11
    assert connection.writes == 0
    assert set(response.json()) == {"items", "has_more", "next_cursor"}


@pytest.mark.anyio
async def test_path_default_page_is_bounded_to_twenty(monkeypatch):
    connection = DiscoveryConnection([(f"path-{index}",) for index in range(21)])
    mock_connection(monkeypatch, lambda: connection)

    response = await request("/filter-options/paths")

    assert response.status_code == 200
    assert len(response.json()["items"]) == 20
    assert response.json()["has_more"] is True
    assert response.json()["next_cursor"] == "path-19"
    assert connection.db_cursor.statements[0][1][-1] == 21


@pytest.mark.parametrize("query", [
    {"repo": "repo-x"}, {"doc_type": "issue"},
    {"repo": "repo-x", "doc_type": "incident"},
])
@pytest.mark.anyio
async def test_path_scope_filters_are_parameterized(query, monkeypatch):
    connection = DiscoveryConnection([])
    mock_connection(monkeypatch, lambda: connection)

    response = await request("/filter-options/paths", **query)

    assert response.status_code == 200
    sql, params = connection.db_cursor.statements[0]
    assert "repo-x" not in sql and "issue" not in sql and "incident" not in sql
    assert all(value in params for value in query.values())


@pytest.mark.parametrize("query", [
    {"repo": ""}, {"repo": "   "}, {"doc_type": "manual"},
    {"doc_type": ["code", "code"]}, {"repo": ["repo-x", "repo-x"]},
    {"search": ""}, {"search": "   "}, {"search": "x" * 129},
    {"cursor": ""}, {"cursor": " "},
    {"limit": 0}, {"limit": -1}, {"limit": 101},
])
@pytest.mark.anyio
async def test_invalid_path_scope_search_and_pagination_return_422(query):
    response = await request("/filter-options/paths", **query)
    assert response.status_code == 422


@pytest.mark.anyio
async def test_valid_nonexistent_scope_and_empty_corpus_return_empty_without_broadening(monkeypatch):
    connection = DiscoveryConnection([])
    mock_connection(monkeypatch, lambda: connection)

    response = await request(
        "/filter-options/paths", repo="missing-repo", doc_type="doc",
        search="no-such-path",
    )

    assert response.status_code == 200
    assert response.json() == {"items": [], "has_more": False, "next_cursor": None}
    sql, params = connection.db_cursor.statements[0]
    assert "fallback" not in sql.lower()
    assert "missing-repo" in params and "doc" in params


@pytest.mark.parametrize("path", ["/filter-options/repos", "/filter-options/paths"])
@pytest.mark.anyio
async def test_long_metadata_cursor_round_trips_without_truncation(path, monkeypatch):
    cursor = "stored-value/" + ("x" * 700)
    connection = DiscoveryConnection([])
    mock_connection(monkeypatch, lambda: connection)

    response = await request(path, cursor=cursor)

    assert response.status_code == 200
    sql, params = connection.db_cursor.statements[0]
    assert cursor in params
    assert cursor not in sql


@pytest.mark.anyio
async def test_database_errors_are_sanitized_not_returned_as_empty_options(monkeypatch):
    class BrokenCursor(DiscoveryCursor):
        def execute(self, sql, params=()):
            raise RuntimeError("sensitive database diagnostic")

    class BrokenConnection:
        closed = False

        def cursor(self):
            return BrokenCursor([])

        def close(self):
            self.closed = True

    connection = BrokenConnection()

    mock_connection(monkeypatch, lambda: connection)

    response = await request("/filter-options/repos")

    assert response.status_code == 500
    assert "sensitive database diagnostic" not in response.text
    assert connection.closed


@pytest.mark.anyio
async def test_discovery_never_calls_embedding_or_llm(monkeypatch):
    connection = DiscoveryConnection([])
    mock_connection(monkeypatch, lambda: connection)
    monkeypatch.setattr(main, "search_chunks", lambda *_args, **_kwargs: pytest.fail("retrieval called"))
    monkeypatch.setattr(main, "get_llm_client", lambda: pytest.fail("LLM called"))

    response = await request("/filter-options/repos")

    assert response.status_code == 200
    assert response.json()["items"] == []
