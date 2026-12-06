"""Offline contract tests for source filters (no live database or LLM calls)."""

import json

import httpx
import pytest

from backend import main, retrieval
from backend.chat import StaticLLMClient


@pytest.fixture
def anyio_backend():
    return "asyncio"


FILTERS = {"repo": "axios", "doc_type": "code", "source_path": "src/client.js"}
MODES = ["vector", "hybrid", "keyword", "keyword_or", "keyword_identifier", "keyword_combined"]


def _payload_filters(filters):
    return {"question": "How does it work?", "mode": "keyword_or", "filters": filters}


@pytest.mark.parametrize(("field", "value"), [
    ("repo", ""), ("repo", "   "),
    ("source_path", ""), ("source_path", "   "),
    ("doc_type", "manual"), ("unexpected", "value"),
    ("repo", 7), ("source_path", ["src/client.js"]), ("doc_type", True),
])
@pytest.mark.anyio
async def test_invalid_filter_values_return_422_before_search_or_llm(field, value, monkeypatch):
    calls = []
    def search(*args, **kwargs):
        calls.append("search")
        return []
    monkeypatch.setattr(main, "search_chunks", search)
    monkeypatch.setattr(main.history_store, "ensure_conversation", lambda *_: "conversation-id")
    monkeypatch.setattr(main.history_store, "get_history", lambda *_: [])
    monkeypatch.setattr(main.history_store, "save_exchange", lambda *args, **kwargs: calls.append("save"))
    monkeypatch.setattr(main, "get_llm_client", lambda: (calls.append("llm") or StaticLLMClient(
        json.dumps({"answer": "No evidence.", "citations": [], "insufficient_evidence": True})
    )))
    body = _payload_filters({field: value})
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main.app), base_url="http://test"
    ) as client:
        response = await client.post("/chat", json=body)
    assert response.status_code == 422
    assert calls == []


@pytest.mark.anyio
async def test_invalid_stream_filters_return_422_before_sse_or_retrieval(monkeypatch):
    calls = []
    monkeypatch.setattr(main, "search_chunks", lambda *args, **kwargs: (calls.append("search") or []))
    monkeypatch.setattr(main.history_store, "ensure_conversation", lambda *args: (calls.append("history") or "conversation-id"))
    monkeypatch.setattr(main.history_store, "get_history", lambda *_: [])
    monkeypatch.setattr(main.history_store, "save_exchange", lambda *args, **kwargs: calls.append("save"))
    monkeypatch.setattr(main, "get_llm_client", lambda: StaticLLMClient(json.dumps(
        {"answer": "No evidence.", "citations": [], "insufficient_evidence": True}
    )))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main.app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/chat/stream", json=_payload_filters({"source_path": "  "})
        )
    assert response.status_code == 422
    assert response.headers.get("content-type", "").startswith("application/json")
    assert calls == []


@pytest.mark.parametrize("filters", [None, {}, {"repo": "axios"},
                                      {"doc_type": "issue"},
                                      {"source_path": "src/client.js"}, FILTERS])
def test_valid_filter_models_preserve_omission_and_exact_values(filters):
    request = main.ChatRequest(question="Question?", filters=filters)
    normalized = request.filters.model_dump(exclude_none=True) if request.filters else {}
    assert normalized == (filters or {})


@pytest.mark.parametrize("filters", [
    "omitted", {}, {"repo": "axios"}, {"doc_type": "issue"},
    {"source_path": "src/client.js"}, FILTERS,
])
@pytest.mark.anyio
async def test_search_preserves_omitted_empty_individual_and_combined_filters(filters, monkeypatch):
    seen = []
    monkeypatch.setattr(main, "embedding_client", None)
    monkeypatch.setattr(main, "search_chunks", lambda query, count, client, mode, filters:
                        (seen.append(filters) or []))
    body = {"query": "find source", "mode": "keyword_or"}
    if filters != "omitted":
        body["filters"] = filters
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main.app), base_url="http://test"
    ) as client:
        response = await client.post("/search", json=body)
    assert response.status_code == 200
    assert response.json()["results"] == []
    assert seen == [filters if filters != "omitted" else {}]


@pytest.mark.anyio
async def test_nonexistent_filter_scope_is_valid_and_returned_as_empty(monkeypatch):
    seen = []
    monkeypatch.setattr(main, "embedding_client", None)
    monkeypatch.setattr(main, "search_chunks", lambda query, count, client, mode, filters:
                        (seen.append(filters) or []))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main.app), base_url="http://test"
    ) as client:
        response = await client.post("/search", json={
            "query": "not found", "mode": "keyword_or",
            "filters": {"repo": "repo-that-does-not-exist"},
        })
    assert response.status_code == 200
    assert response.json()["results"] == []
    assert seen == [{"repo": "repo-that-does-not-exist"}]


class CapturingCursor:
    def __init__(self):
        self.sql = ""
        self.params = ()
        self.description = []

    def execute(self, sql, params):
        self.sql, self.params = sql, params

    def fetchall(self):
        return []

    def close(self):
        pass


class CapturingConnection:
    def __init__(self):
        self.cur = CapturingCursor()

    def cursor(self):
        return self.cur

    def close(self):
        pass


class FixedEmbedder:
    def embed(self, _texts):
        return [[0.1, 0.2, 0.3]]


@pytest.mark.parametrize("mode", MODES)
def test_each_retrieval_mode_binds_filter_values_before_ranking_and_limits(monkeypatch, mode):
    connection = CapturingConnection()
    monkeypatch.setattr(retrieval, "get_connection", lambda: connection)
    retrieval.search_chunks(
        "timeout", 3, FixedEmbedder(), mode=mode,
        filters={"repo": "axios", "doc_type": "code", "source_path": "src/client.js"},
    )
    sql, params = connection.cur.sql, connection.cur.params
    assert "c.repo = %s" in sql
    assert "c.doc_type = %s" in sql
    assert "c.source_path = %s" in sql
    assert "c.source_path = 'src/client.js'" not in sql
    if mode != "hybrid":
        assert sql.index("c.source_path = %s") < sql.index("ORDER BY")
    assert params.count("axios") == (2 if mode == "hybrid" else 1)
    assert params.count("code") == (2 if mode == "hybrid" else 1)
    assert params.count("src/client.js") == (2 if mode == "hybrid" else 1)
    assert params[-1] == 30


@pytest.mark.parametrize("mode", MODES)
def test_filter_values_cannot_become_sql_identifiers_or_sql_fragments(monkeypatch, mode):
    connection = CapturingConnection()
    monkeypatch.setattr(retrieval, "get_connection", lambda: connection)
    attack = "axios' OR 1=1 --"
    retrieval.search_chunks("timeout", 2, FixedEmbedder(), mode=mode, filters={"repo": attack})
    assert attack not in connection.cur.sql
    assert connection.cur.params.count(attack) == (2 if mode == "hybrid" else 1)
    assert "c.repo = %s" in connection.cur.sql


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize(("name", "value"), [
    ("repo", "axios"), ("doc_type", "issue"), ("source_path", "src/client.js"),
])
def test_each_individual_filter_reaches_every_retrieval_mode_sql(monkeypatch, mode, name, value):
    connection = CapturingConnection()
    monkeypatch.setattr(retrieval, "get_connection", lambda: connection)
    retrieval.search_chunks("timeout", 2, FixedEmbedder(), mode=mode,
                            filters={name: value})
    assert f"c.{name} = %s" in connection.cur.sql
    assert connection.cur.params.count(value) == (2 if mode == "hybrid" else 1)


@pytest.mark.parametrize("mode", MODES)
def test_combined_filters_are_joined_with_and_in_every_mode(monkeypatch, mode):
    connection = CapturingConnection()
    monkeypatch.setattr(retrieval, "get_connection", lambda: connection)
    retrieval.search_chunks("timeout", 2, FixedEmbedder(), mode=mode,
                            filters={"repo": "axios", "doc_type": "code",
                                     "source_path": "src/client.js"})
    sql = connection.cur.sql
    assert " AND c.repo = %s AND c.doc_type = %s AND c.source_path = %s" in sql


@pytest.mark.parametrize("mode", MODES)
def test_valid_no_hit_scope_returns_empty_without_unfiltered_retry(monkeypatch, mode):
    connection = CapturingConnection()
    monkeypatch.setattr(retrieval, "get_connection", lambda: connection)
    results = retrieval.search_chunks(
        "timeout", 5, FixedEmbedder(), mode=mode,
        filters={"repo": "missing-repo", "source_path": "exact/file.py"},
    )
    assert results == []
    assert "c.repo = %s" in connection.cur.sql
    assert "c.source_path = %s" in connection.cur.sql


@pytest.mark.parametrize("mode", MODES)
def test_source_path_scope_uses_exact_equality_not_prefix_or_substring(monkeypatch, mode):
    connection = CapturingConnection()
    monkeypatch.setattr(retrieval, "get_connection", lambda: connection)
    retrieval.search_chunks("timeout", 2, FixedEmbedder(), mode=mode,
                            filters={"source_path": "src/client.js"})
    assert "c.source_path = %s" in connection.cur.sql
    assert "LIKE" not in connection.cur.sql.upper()
    assert "ILIKE" not in connection.cur.sql.upper()


@pytest.mark.parametrize("mode", MODES)
def test_hybrid_filter_constraints_cover_both_candidate_branches(monkeypatch, mode):
    if mode != "hybrid":
        pytest.skip("the dual-candidate property applies only to hybrid retrieval")
    connection = CapturingConnection()
    monkeypatch.setattr(retrieval, "get_connection", lambda: connection)
    retrieval.search_chunks("timeout", 2, FixedEmbedder(), mode=mode,
                            filters={"repo": "axios", "source_path": "src/client.js"})
    sql = connection.cur.sql
    assert sql.count("c.repo = %s") == 2
    assert sql.count("c.source_path = %s") == 2
    for cte in ("vector_ranked AS", "text_ranked AS"):
        branch = sql.split(cte, 1)[1].split("),", 1)[0]
        assert "c.repo = %s" in branch and "c.source_path = %s" in branch
        assert branch.index("c.source_path = %s") < branch.index("LIMIT")


def _setup_chat(monkeypatch, search_rows, mode="keyword_or", history=None):
    monkeypatch.setenv("CHAT_ABSTENTION_ENABLED", "false")
    monkeypatch.setenv("EIH_TEST_STUB_LLM", "0")
    monkeypatch.setenv("LLM_BASE_URL", "https://provider.example.test/v1")
    monkeypatch.setenv("LLM_MODEL", "offline-fixture")
    monkeypatch.setattr(main, "embedding_client", object())
    calls = {"search": [], "saved": [], "llm": []}

    def search(query, top_k, client, mode, filters):
        calls["search"].append((query, top_k, mode, filters))
        return search_rows

    monkeypatch.setattr(main, "search_chunks", search)
    monkeypatch.setattr(main.history_store, "ensure_conversation", lambda *_: "conversation-id")
    monkeypatch.setattr(main.history_store, "get_history", lambda *_: history or [])
    monkeypatch.setattr(main.history_store, "save_exchange", lambda *args, **kwargs: calls["saved"].append(args))

    class Client:
        def complete(self, messages):
            calls["llm"].append(messages)
            return json.dumps({"answer": "Answer [1].", "citations": [1],
                               "insufficient_evidence": False})

    monkeypatch.setattr(main, "get_llm_client", lambda: Client())
    return calls


def _final_frame(events):
    for frame in events:
        if frame.startswith("event: final"):
            data = next(line[6:] for line in frame.splitlines() if line.startswith("data: "))
            return json.loads(data)
    raise AssertionError("stream did not emit final event")


@pytest.mark.anyio
async def test_chat_normal_and_stream_pass_scope_after_followup_rewrite_and_keep_contract(monkeypatch):
    rows = [{"chunk_id": "chunk-a", "source_path": "src/client.js", "repo": "axios",
             "doc_type": "code", "text": "fact", "similarity": 0.75,
             "keyword_score": 0.25}]
    calls = _setup_chat(monkeypatch, rows, history=[{"role": "user", "content": "prior"}])
    rewritten = []
    monkeypatch.setattr(main, "rewrite_followup", lambda client, question, history:
                        (rewritten.append((question, history)) or "Standalone question"))
    request = main.ChatRequest(question="What about that?", mode="keyword_or", top_k=7,
                               filters=FILTERS)
    normal = main.chat(request)
    stream_response = await main.chat_stream(request)
    events = [item.decode() if isinstance(item, bytes) else item
              async for item in stream_response.body_iterator]
    final = _final_frame(events)
    assert calls["search"] == [
        ("Standalone question", 7, "keyword_or", FILTERS),
        ("Standalone question", 7, "keyword_or", FILTERS),
    ]
    assert len(rewritten) == 2
    assert normal["config"]["filters"] == FILTERS
    assert normal["citations"] == final["citations"] == [1]
    assert normal["sources"] == final["sources"]
    assert normal["sources"][0]["score_metadata"]["metric"] == "ts_rank_cd"
    assert normal["config"]["mode"] == final["config"]["mode"] == "keyword_or"
    assert final["config"].get("filters") == FILTERS
    assert len(calls["saved"]) == 2


@pytest.mark.anyio
@pytest.mark.parametrize("streaming", [False, True], ids=["normal", "streaming"])
async def test_scoped_no_hit_abstains_without_answer_generation_or_fallback(streaming, monkeypatch):
    calls = _setup_chat(monkeypatch, [], history=[])
    request = main.ChatRequest(question="Find this in this scope", mode="keyword_or",
                               filters={"repo": "axios", "source_path": "missing/file.py"})
    if streaming:
        response = await main.chat_stream(request)
        events = [item.decode() if isinstance(item, bytes) else item
                  async for item in response.body_iterator]
        final = _final_frame(events)
        answer_text = "".join(
            json.loads(line[6:])["token"]
            for event in events if event.startswith("event: token")
            for line in event.splitlines() if line.startswith("data: ")
        )
        assert any(event.startswith("event: final") for event in events)
        assert not any(event.startswith("event: error") for event in events)
    else:
        final = main.chat(request)
        answer_text = final["answer"]
    assert calls["llm"] == []
    assert final["insufficient_evidence"] is True
    assert "no matching evidence" in answer_text.lower()
    assert final["sources"] == []
    assert final["citations"] == []
    assert calls["search"] == [
        ("Find this in this scope", 5, "keyword_or",
         {"repo": "axios", "source_path": "missing/file.py"})
    ]
    assert calls["llm"] == []
    assert len(calls["saved"]) == 1
    assert calls["saved"][0][3] == []
    assert calls["saved"][0][4] == []
    assert calls["saved"][0][-1] is True

